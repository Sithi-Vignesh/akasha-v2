import re
from dataclasses import dataclass, field

from app.schemas.resume import GeneratedItem, GeneratedResume
from app.services.evidence import EvidenceSet

# TODO: Number words (e.g. "three", "dozens") are out of scope for v1.
# Number extraction rules:
# - Matches integers, decimals, thousands-separated numbers, percentages (e.g. "35%" or "35 %"),
#   and suffixes like K/M/x (e.g. "1.5K", "2x").
# - Normalized comparison strips commas and spaces ("35%" == "35 %"), while "1.5K" != "1500".
# - Years (e.g. "2024") are treated like any other number token.
# - Known v1 limitation: numbers are checked against ALL numbers in the cited evidence
#   (not tied to surrounding context).
_NUMBER_RE = re.compile(r"\b\d+(?:,\d{3})*(?:\.\d+)?(?:\s*%|[KkMmXx]\b|\b)")


@dataclass(frozen=True)
class ValidationConstraints:
    required_anchors: set[str] = field(default_factory=set)
    pool_anchors: set[str] = field(default_factory=set)
    max_optional: int = 5
    min_optional: int = 1
    min_bullets: int = 1
    max_bullets: int = 4
    entry_titles: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ValidationError:
    item_index: int | None
    bullet_index: int | None
    code: str
    message: str


def _normalize_number(token: str) -> str:
    return token.replace(",", "").replace(" ", "").lower()


def validate(
    generated: GeneratedResume,
    evidence_set: EvidenceSet,
    constraints: ValidationConstraints | None = None,
) -> list[ValidationError]:
    errors: list[ValidationError] = []
    seen_anchors: set[str] = set()
    optional_count = 0

    for item_idx, item in enumerate(generated.items):
        ev = evidence_set.lookup(item.anchor)
        if constraints is not None:
            in_allowed_set = (
                item.anchor in constraints.required_anchors
                or item.anchor in constraints.pool_anchors
            )
        else:
            in_allowed_set = True

        is_valid_anchor = (
            ev is not None
            and ev.in_prompt
            and (ev.type == "repo" or ev.kind in {"experience", "project"})
            and in_allowed_set
        )
        if not is_valid_anchor:
            errors.append(
                ValidationError(
                    item_index=item_idx,
                    bullet_index=None,
                    code="unknown_anchor",
                    message=f"Item {item_idx}: anchor '{item.anchor}' is not a valid prompt-visible anchor.",
                )
            )
        elif item.anchor in seen_anchors:
            errors.append(
                ValidationError(
                    item_index=item_idx,
                    bullet_index=None,
                    code="duplicate_anchor",
                    message=f"Item {item_idx}: anchor '{item.anchor}' is duplicated.",
                )
            )
        else:
            seen_anchors.add(item.anchor)
            if constraints is not None and item.anchor in constraints.pool_anchors:
                optional_count += 1
                if optional_count > constraints.max_optional:
                    errors.append(
                        ValidationError(
                            item_index=item_idx,
                            bullet_index=None,
                            code="too_many_optional",
                            message=(
                                f"Item {item_idx}: exceeds max optional items ({constraints.max_optional})."
                            ),
                        )
                    )

        if constraints is not None:
            if len(item.bullets) < constraints.min_bullets:
                errors.append(
                    ValidationError(
                        item_index=item_idx,
                        bullet_index=None,
                        code="too_few_bullets",
                        message=f"Item {item_idx}: has {len(item.bullets)} bullets, minimum is {constraints.min_bullets}.",
                    )
                )
            elif len(item.bullets) > constraints.max_bullets:
                for extra_idx in range(constraints.max_bullets, len(item.bullets)):
                    errors.append(
                        ValidationError(
                            item_index=item_idx,
                            bullet_index=extra_idx,
                            code="too_many_bullets",
                            message=(
                                f"Item {item_idx} bullet {extra_idx}: exceeds max {constraints.max_bullets} bullets."
                            ),
                        )
                    )

        for bullet_idx, bullet in enumerate(item.bullets):
            if not bullet.text.strip():
                errors.append(
                    ValidationError(
                        item_index=item_idx,
                        bullet_index=bullet_idx,
                        code="empty_bullet",
                        message=f"Item {item_idx} bullet {bullet_idx}: bullet text must not be empty.",
                    )
                )
                continue

            if not bullet.evidence:
                errors.append(
                    ValidationError(
                        item_index=item_idx,
                        bullet_index=bullet_idx,
                        code="no_evidence",
                        message=f"Item {item_idx} bullet {bullet_idx}: must cite at least one evidence label.",
                    )
                )
                continue

            cited_texts: list[str] = []
            has_unknown = False
            for label in bullet.evidence:
                cited_ev = evidence_set.lookup(label)
                if cited_ev is None or not cited_ev.in_prompt:
                    has_unknown = True
                    errors.append(
                        ValidationError(
                            item_index=item_idx,
                            bullet_index=bullet_idx,
                            code="unknown_evidence",
                            message=f"Item {item_idx} bullet {bullet_idx}: unknown or non-prompt evidence label '{label}'.",
                        )
                    )
                else:
                    cited_texts.append(f"{cited_ev.title}\n{cited_ev.text}")

            if has_unknown or not cited_texts:
                continue

            cited_numbers = {
                _normalize_number(tok)
                for text in cited_texts
                for tok in _NUMBER_RE.findall(text)
            }
            for tok in _NUMBER_RE.findall(bullet.text):
                norm = _normalize_number(tok)
                if norm not in cited_numbers:
                    errors.append(
                        ValidationError(
                            item_index=item_idx,
                            bullet_index=bullet_idx,
                            code="unsupported_number",
                            message=(
                                f"Item {item_idx} bullet {bullet_idx}: number '{tok}' "
                                "not found in cited evidence."
                            ),
                        )
                    )

    if constraints is not None:
        for req_label in sorted(constraints.required_anchors):
            if req_label not in seen_anchors:
                title = constraints.entry_titles.get(req_label, req_label)
                errors.append(
                    ValidationError(
                        item_index=None,
                        bullet_index=None,
                        code="missing_required_item",
                        message=f"Missing required experience item '{title}' ({req_label}).",
                    )
                )
        if constraints.pool_anchors and optional_count < constraints.min_optional:
            errors.append(
                ValidationError(
                    item_index=None,
                    bullet_index=None,
                    code="too_few_optional",
                    message=(
                        f"Selected {optional_count} optional items, minimum is {constraints.min_optional}."
                    ),
                )
            )

    return errors


_NON_DROPPABLE_CODES = {"missing_required_item", "too_few_optional", "too_few_bullets"}


def drop_invalid(
    generated: GeneratedResume,
    errors: list[ValidationError],
) -> tuple[GeneratedResume, int]:
    bad_items = {
        e.item_index
        for e in errors
        if e.item_index is not None and e.bullet_index is None and e.code not in _NON_DROPPABLE_CODES
    }
    bad_bullets = {
        (e.item_index, e.bullet_index)
        for e in errors
        if e.item_index is not None and e.bullet_index is not None and e.code not in _NON_DROPPABLE_CODES
    }

    cleaned_items: list[GeneratedItem] = []
    dropped_count = 0

    for item_idx, item in enumerate(generated.items):
        if item_idx in bad_items:
            dropped_count += len(item.bullets)
            continue

        kept_bullets = []
        for bullet_idx, bullet in enumerate(item.bullets):
            if (item_idx, bullet_idx) in bad_bullets:
                dropped_count += 1
            else:
                kept_bullets.append(bullet)

        if kept_bullets:
            cleaned_items.append(GeneratedItem(anchor=item.anchor, bullets=kept_bullets))

    return GeneratedResume(items=cleaned_items), dropped_count
