from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from app.prompts.resume import (
    RESUME_SYSTEM_PROMPT,
    build_repair_prompt,
    build_user_prompt,
    neutralize_delimiters,
)
from app.schemas.resume import (
    GeneratedBullet,
    GeneratedItem,
    GeneratedResume,
    ResumeContent,
    assemble_resume,
)
from app.services.evidence import EvidenceSet, RepoCardInput, build_evidence
from app.services.resume_validate import (
    ValidationConstraints,
    ValidationError,
    drop_invalid,
    validate,
)

POOL_SIZE = 8
MAX_OPTIONAL = 5
_INTEGRITY_ERROR_CODES = {
    "unknown_anchor",
    "unknown_evidence",
    "no_evidence",
    "unsupported_number",
    "empty_bullet",
    "duplicate_anchor",
}


class GenerationError(Exception):
    pass


@dataclass(frozen=True)
class GenerationResult:
    content: ResumeContent
    sources: list[dict[str, Any]]
    notices: list[str]
    dropped_count: int
    attempts: int


class _ResumeGraphState(TypedDict):
    jd_title: str
    jd_company: str | None
    jd_text: str
    entries: Sequence[Any]
    repo_cards: Sequence[RepoCardInput]
    evidence_set: EvidenceSet
    constraints: ValidationConstraints
    pool_labels: list[str]
    generated: GeneratedResume
    errors: list[ValidationError]
    attempts: int
    notices: list[str]
    dropped_count: int
    content: ResumeContent
    sources: list[dict[str, Any]]


def _user_prompt(state: _ResumeGraphState) -> str:
    constraints = state["constraints"]
    company = state["jd_company"]
    return build_user_prompt(
        jd_title=neutralize_delimiters(state["jd_title"]),
        jd_company=neutralize_delimiters(company) if company else None,
        jd_text=state["jd_text"],
        evidence_text=state["evidence_set"].render_for_prompt(),
        required_labels=sorted(constraints.required_anchors),
        pool_labels=state["pool_labels"],
        max_optional=constraints.max_optional,
        min_optional=constraints.min_optional,
    )


def _build_graph(model: Any, config: Any = None):
    def build_pool(state: _ResumeGraphState) -> dict[str, Any]:
        evidence_set = build_evidence(state["entries"], state["repo_cards"])
        required_anchors: set[str] = set()
        pool_candidates: list[str] = []
        entry_titles: dict[str, str] = {}

        for item in evidence_set.items:
            if item.type == "profile_entry" and item.kind == "experience":
                required_anchors.add(item.label)
                entry_titles[item.label] = item.title
            elif item.type == "profile_entry" and item.kind == "project":
                pool_candidates.append(item.label)

        # Preserve caller-supplied retrieval order for repo cards after profile projects.
        repo_labels_by_id = {
            item.ref_id: item.label
            for item in evidence_set.items
            if item.type == "repo"
        }
        for repo in state["repo_cards"]:
            label = repo_labels_by_id.get(repo.repo_id)
            if label is not None:
                pool_candidates.append(label)

        pool_labels = pool_candidates[:POOL_SIZE]
        constraints = ValidationConstraints(
            required_anchors=required_anchors,
            pool_anchors=set(pool_labels),
            max_optional=MAX_OPTIONAL,
            min_optional=1 if pool_labels else 0,
            min_bullets=1,
            max_bullets=4,
            entry_titles=entry_titles,
        )
        return {
            "evidence_set": evidence_set,
            "constraints": constraints,
            "pool_labels": pool_labels,
            "attempts": 0,
            "notices": [],
            "dropped_count": 0,
        }

    def generate_node(state: _ResumeGraphState) -> dict[str, Any]:
        messages = [
            SystemMessage(content=RESUME_SYSTEM_PROMPT),
            HumanMessage(content=_user_prompt(state)),
        ]
        try:
            generated = model.invoke(messages, config=config)
        except Exception as exc:
            raise GenerationError(f"Resume generation failed: {type(exc).__name__}") from exc
        if generated is None:
            raise GenerationError("Resume generation failed: empty model output")
        return {
            "generated": generated,
            "attempts": state["attempts"] + 1,
        }

    def validate_node(state: _ResumeGraphState) -> dict[str, Any]:
        errors = validate(state["generated"], state["evidence_set"], state["constraints"])
        return {"errors": errors}

    def route_after_validate(state: _ResumeGraphState) -> str:
        if state["errors"] and state["attempts"] == 1:
            return "repair"
        return "finalize"

    def repair_node(state: _ResumeGraphState) -> dict[str, Any]:
        repair_prompt = build_repair_prompt(
            state["generated"].model_dump(),
            [e.message for e in state["errors"]],
        )
        # The model has no memory: resend the evidence, JD and limits with the errors.
        messages = [
            SystemMessage(content=RESUME_SYSTEM_PROMPT),
            HumanMessage(content=f"{_user_prompt(state)}\n\n{repair_prompt}"),
        ]
        try:
            repaired = model.invoke(messages, config=config)
        except Exception:  # noqa: BLE001
            repaired = None
        if repaired is None:
            return {
                "notices": [*state["notices"], "Repair retry failed; finalizing with initial output."],
                "attempts": state["attempts"] + 1,
            }
        return {
            "generated": repaired,
            "attempts": state["attempts"] + 1,
        }

    def finalize_node(state: _ResumeGraphState) -> dict[str, Any]:
        notices = list(state["notices"])
        constraints = state["constraints"]
        evidence_set = state["evidence_set"]

        cleaned, dropped_count = drop_invalid(state["generated"], state["errors"])
        if dropped_count > 0:
            notices.append(f"Removed {dropped_count} unverifiable bullet(s).")

        # Check model-written items only. The user's own profile text is added after.
        integrity_errors = [
            e
            for e in validate(cleaned, evidence_set, constraints)
            if e.code in _INTEGRITY_ERROR_CODES
        ]
        if integrity_errors:
            raise GenerationError(
                f"Final validation failed: {integrity_errors[0].message}"
            )

        entries_by_id = {e.id: e for e in state["entries"]}
        present_anchors = {item.anchor for item in cleaned.items}
        final_items = list(cleaned.items)

        for req_label in sorted(constraints.required_anchors):
            if req_label in present_anchors:
                continue
            ev = evidence_set.lookup(req_label)
            if ev is None:
                continue
            entry = entries_by_id.get(ev.ref_id)
            raw_bullets = []
            if entry is not None and isinstance(getattr(entry, "details", None), dict):
                raw_bullets = entry.details.get("bullets") or []
            final_items.append(
                GeneratedItem(
                    anchor=req_label,
                    bullets=[
                        GeneratedBullet(text=b, evidence=[req_label])
                        for b in raw_bullets
                        if b.strip()
                    ],
                )
            )
            notices.append(
                f"{ev.title} was added from your profile because it could not be generated."
            )

        has_optional = any(item.anchor in constraints.pool_anchors for item in final_items)
        if constraints.pool_anchors and not has_optional:
            notices.append("No optional project or repository items remained after validation.")

        final_generated = GeneratedResume(items=final_items)
        return {
            "generated": final_generated,
            "notices": notices,
            "dropped_count": dropped_count,
            "content": assemble_resume(final_generated, evidence_set, state["entries"]),
            "sources": evidence_set.sources_for_storage(),
        }

    graph = StateGraph(_ResumeGraphState)
    graph.add_node("build_pool", build_pool)
    graph.add_node("generate", generate_node)
    graph.add_node("validate", validate_node)
    graph.add_node("repair", repair_node)
    graph.add_node("finalize", finalize_node)

    graph.add_edge(START, "build_pool")
    graph.add_edge("build_pool", "generate")
    graph.add_edge("generate", "validate")
    graph.add_conditional_edges(
        "validate",
        route_after_validate,
        {"repair": "repair", "finalize": "finalize"},
    )
    graph.add_edge("repair", "validate")
    graph.add_edge("finalize", END)
    return graph.compile()


def generate_resume_content(
    model: Any,
    *,
    jd_title: str,
    jd_company: str | None,
    jd_text: str,
    entries: Sequence[Any],
    repo_cards: Sequence[RepoCardInput],
    config: Any = None,
) -> GenerationResult:
    app = _build_graph(model, config=config)
    final_state = app.invoke(
        {
            "jd_title": jd_title,
            "jd_company": jd_company,
            "jd_text": jd_text,
            "entries": entries,
            "repo_cards": repo_cards,
        }
    )
    return GenerationResult(
        content=final_state["content"],
        sources=final_state["sources"],
        notices=final_state["notices"],
        dropped_count=final_state["dropped_count"],
        attempts=final_state["attempts"],
    )