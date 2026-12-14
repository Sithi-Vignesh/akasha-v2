import { type FormEvent, useEffect, useState } from "react";
import {
  ApiError,
  type EntryData,
  type EntryDetails,
  type EntryInput,
  type EntryKind,
  createEntry,
  deleteEntry,
  listEntries,
  updateEntry,
} from "./api";

type DatesMode = "range" | "single" | "none";

interface KindConfig {
  heading: string;
  addLabel: string;
  titleLabel: string;
  orgLabel: string | null;
  dates: DatesMode;
  hasScore?: boolean;
  hasBullets?: boolean;
  maxBullets?: number;
  hasTech?: boolean;
  hasUrl?: boolean;
  hasItems?: boolean;
}

const KIND_ORDER: readonly EntryKind[] = [
  "education",
  "experience",
  "project",
  "skill",
  "achievement",
];

const KIND_CONFIG: Record<EntryKind, KindConfig> = {
  education: {
    heading: "Education",
    addLabel: "Education",
    titleLabel: "Degree or course",
    orgLabel: "Institution",
    dates: "range",
    hasScore: true,
    hasBullets: true,
    maxBullets: 8,
  },
  experience: {
    heading: "Experience",
    addLabel: "Experience",
    titleLabel: "Role",
    orgLabel: "Company",
    dates: "range",
    hasBullets: true,
    maxBullets: 8,
  },
  project: {
    heading: "Projects",
    addLabel: "Project",
    titleLabel: "Project name",
    orgLabel: "Context (optional)",
    dates: "range",
    hasBullets: true,
    maxBullets: 8,
    hasTech: true,
    hasUrl: true,
  },
  skill: {
    heading: "Skills",
    addLabel: "Skill",
    titleLabel: "Category (e.g. Languages)",
    orgLabel: null,
    dates: "none",
    hasItems: true,
  },
  achievement: {
    heading: "Achievements",
    addLabel: "Achievement",
    titleLabel: "Achievement",
    orgLabel: "Event or issuer",
    dates: "single",
    hasBullets: true,
    maxBullets: 3,
  },
};

function splitList(text: string, sep: "\n" | ","): string[] {
  return text
    .split(sep)
    .map((s) => s.trim())
    .filter((s) => s.length > 0);
}

function joinList(items: string[] | undefined, sep: "\n" | ", "): string {
  return items && items.length > 0 ? items.join(sep) : "";
}

interface CardDraft {
  title: string;
  org: string;
  start: string;
  end: string;
  score: string;
  bullets: string;
  tech: string;
  url: string;
  items: string;
}

function entryToDraft(entry?: EntryData): CardDraft {
  return {
    title: entry?.title ?? "",
    org: entry?.org ?? "",
    start: entry?.start ?? "",
    end: entry?.end ?? "",
    score: entry?.details.score ?? "",
    bullets: joinList(entry?.details.bullets, "\n"),
    tech: joinList(entry?.details.tech, ", "),
    url: entry?.details.url ?? "",
    items: joinList(entry?.details.items, ", "),
  };
}

function buildInput(draft: CardDraft, config: KindConfig): EntryInput {
  const details: EntryDetails = {};
  if (config.hasScore) {
    const s = draft.score.trim();
    if (s) details.score = s;
  }
  if (config.hasBullets) {
    const b = splitList(draft.bullets, "\n");
    if (b.length > 0) details.bullets = b;
  }
  if (config.hasTech) {
    const t = splitList(draft.tech, ",");
    if (t.length > 0) details.tech = t;
  }
  if (config.hasUrl) {
    const u = draft.url.trim();
    if (u) details.url = u;
  }
  if (config.hasItems) {
    const it = splitList(draft.items, ",");
    if (it.length > 0) details.items = it;
  }

  return {
    title: draft.title.trim(),
    org: config.orgLabel ? draft.org.trim() || null : null,
    start: config.dates !== "none" ? draft.start.trim() || null : null,
    end: config.dates === "range" ? draft.end.trim() || null : null,
    details,
  };
}

function isDraftDirty(
  draft: CardDraft,
  entry: EntryData | undefined,
  config: KindConfig,
): boolean {
  if (!entry) return true;
  const current = buildInput(draft, config);
  const stored = buildInput(entryToDraft(entry), config);
  return JSON.stringify(current) !== JSON.stringify(stored);
}

interface EntryCardProps {
  kind: EntryKind;
  entry?: EntryData;
  onSaved: (saved: EntryData, isNew: boolean) => void;
  onDeleted: (id: string) => void;
  onCancelNew?: () => void;
}

function EntryCard({
  kind,
  entry,
  onSaved,
  onDeleted,
  onCancelNew,
}: EntryCardProps) {
  const isNew = !entry;
  const config = KIND_CONFIG[kind];
  const prefix = entry ? entry.id : `new-${kind}`;

  const [editing, setEditing] = useState(isNew);
  const [draft, setDraft] = useState<CardDraft>(() => entryToDraft(entry));
  const [saving, setSaving] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [cardMessage, setCardMessage] = useState<{
    kind: "ok" | "error";
    text: string;
  } | null>(null);

  function updateField(field: keyof CardDraft, value: string) {
    setDraft((prev) => ({ ...prev, [field]: value }));
    setFieldErrors((prev) => {
      if (!(field in prev)) return prev;
      const next = { ...prev };
      delete next[field];
      return next;
    });
    setCardMessage(null);
  }

  function validateClient(input: EntryInput): Record<string, string> {
    const errors: Record<string, string> = {};
    if (!input.title) {
      errors.title = "Title is required";
    }
    if (
      config.hasUrl &&
      input.details.url &&
      !input.details.url.startsWith("http://") &&
      !input.details.url.startsWith("https://")
    ) {
      errors.url = "URL must start with http:// or https://";
    }
    if (config.hasScore && input.details.score && input.details.score.length > 50) {
      errors.score = "Score must be at most 50 characters";
    }
    if (config.hasBullets && input.details.bullets) {
      const maxB = config.maxBullets ?? 8;
      if (input.details.bullets.length > maxB) {
        errors.bullets = `At most ${maxB} bullets allowed`;
      } else if (input.details.bullets.some((b) => b.length > 300)) {
        errors.bullets = "Each bullet must be at most 300 characters";
      }
    }
    if (config.hasTech && input.details.tech) {
      if (input.details.tech.length > 20) {
        errors.tech = "At most 20 tech items allowed";
      } else if (input.details.tech.some((t) => t.length > 40)) {
        errors.tech = "Each tech item must be at most 40 characters";
      }
    }
    if (config.hasItems && input.details.items) {
      if (input.details.items.length > 40) {
        errors.items = "At most 40 items allowed";
      } else if (input.details.items.some((it) => it.length > 40)) {
        errors.items = "Each item must be at most 40 characters";
      }
    }
    return errors;
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const dirty = isDraftDirty(draft, entry, config);
    if (!dirty || saving) return;

    const input = buildInput(draft, config);
    const clientErrors = validateClient(input);
    if (Object.keys(clientErrors).length > 0) {
      setFieldErrors(clientErrors);
      setCardMessage({
        kind: "error",
        text: "Please fix the highlighted fields",
      });
      return;
    }

    setSaving(true);
    setCardMessage(null);
    try {
      const saved = isNew
        ? await createEntry(kind, input)
        : await updateEntry(entry.id, input);
      setFieldErrors({});
      setDraft(entryToDraft(saved));
      setEditing(false);
      onSaved(saved, isNew);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 422) {
        const nextErrors = { ...err.fieldErrors };
        const formErr = nextErrors._form;
        delete nextErrors._form;
        setFieldErrors(nextErrors);
        setCardMessage({
          kind: "error",
          text: formErr ?? err.message,
        });
      } else {
        setCardMessage({
          kind: "error",
          text: err instanceof Error ? err.message : "Could not save entry",
        });
      }
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete() {
    if (!entry || deleting) return;
    setDeleting(true);
    setCardMessage(null);
    try {
      await deleteEntry(entry.id);
      onDeleted(entry.id);
    } catch (err: unknown) {
      setCardMessage({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not delete entry",
      });
      setConfirmingDelete(false);
    } finally {
      setDeleting(false);
    }
  }

  function handleCancel() {
    if (isNew) {
      onCancelNew?.();
      return;
    }
    setDraft(entryToDraft(entry));
    setFieldErrors({});
    setCardMessage(null);
    setEditing(false);
  }

  if (!editing && entry) {
    const dateText =
      config.dates === "range"
        ? [entry.start, entry.end].filter(Boolean).join(" – ")
        : config.dates === "single"
          ? entry.start ?? ""
          : "";

    return (
      <article className="entry-card">
        <div className="entry-header">
          <div>
            <strong>{entry.title}</strong>
            {entry.org && <div className="entry-meta">{entry.org}</div>}
            {dateText && <div className="entry-meta">{dateText}</div>}
          </div>
          <div className="entry-actions">
            <button
              type="button"
              onClick={() => {
                setDraft(entryToDraft(entry));
                setEditing(true);
              }}
            >
              Edit
            </button>
            {!confirmingDelete ? (
              <button
                type="button"
                onClick={() => setConfirmingDelete(true)}
              >
                Delete
              </button>
            ) : (
              <span className="entry-actions">
                <span className="muted-text">Delete this entry?</span>
                <button
                  type="button"
                  onClick={handleDelete}
                  disabled={deleting}
                >
                  {deleting ? "Deleting..." : "Yes"}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmingDelete(false)}
                  disabled={deleting}
                >
                  No
                </button>
              </span>
            )}
          </div>
        </div>

        {entry.details.score && (
          <p className="entry-meta">Score: {entry.details.score}</p>
        )}
        {entry.details.url && (
          <p className="entry-meta">{entry.details.url}</p>
        )}
        {entry.details.tech && entry.details.tech.length > 0 && (
          <p className="entry-meta">Tech: {entry.details.tech.join(", ")}</p>
        )}
        {entry.details.items && entry.details.items.length > 0 && (
          <p className="entry-meta">{entry.details.items.join(", ")}</p>
        )}
        {entry.details.bullets && entry.details.bullets.length > 0 && (
          <ul className="entry-bullets">
            {entry.details.bullets.map((b, idx) => (
              <li key={idx}>{b}</li>
            ))}
          </ul>
        )}

        <div
          role="status"
          className={
            cardMessage?.kind === "error" ? "field-error" : "muted-text"
          }
        >
          {cardMessage?.text ?? ""}
        </div>
      </article>
    );
  }

  const dirty = isDraftDirty(draft, entry, config);

  return (
    <article className="entry-card">
      <form onSubmit={handleSubmit} className="profile-form" noValidate>
        <div className="form-field">
          <label htmlFor={`${prefix}-title`}>{config.titleLabel}</label>
          <input
            id={`${prefix}-title`}
            type="text"
            maxLength={200}
            value={draft.title}
            onChange={(e) => updateField("title", e.target.value)}
            aria-invalid={fieldErrors.title ? true : undefined}
            aria-describedby={
              fieldErrors.title ? `${prefix}-title-error` : undefined
            }
          />
          {fieldErrors.title && (
            <p id={`${prefix}-title-error`} role="alert" className="field-error">
              {fieldErrors.title}
            </p>
          )}
        </div>

        {config.orgLabel && (
          <div className="form-field">
            <label htmlFor={`${prefix}-org`}>{config.orgLabel}</label>
            <input
              id={`${prefix}-org`}
              type="text"
              maxLength={200}
              value={draft.org}
              onChange={(e) => updateField("org", e.target.value)}
              aria-invalid={fieldErrors.org ? true : undefined}
              aria-describedby={
                fieldErrors.org ? `${prefix}-org-error` : undefined
              }
            />
            {fieldErrors.org && (
              <p id={`${prefix}-org-error`} role="alert" className="field-error">
                {fieldErrors.org}
              </p>
            )}
          </div>
        )}

        {config.dates !== "none" && (
          <div className="form-field">
            <label htmlFor={`${prefix}-start`}>
              {config.dates === "single" ? "Date" : "Start"}
            </label>
            <input
              id={`${prefix}-start`}
              type="text"
              maxLength={30}
              value={draft.start}
              onChange={(e) => updateField("start", e.target.value)}
              aria-invalid={fieldErrors.start ? true : undefined}
              aria-describedby={
                fieldErrors.start ? `${prefix}-start-error` : undefined
              }
            />
            {fieldErrors.start && (
              <p
                id={`${prefix}-start-error`}
                role="alert"
                className="field-error"
              >
                {fieldErrors.start}
              </p>
            )}
          </div>
        )}

        {config.dates === "range" && (
          <div className="form-field">
            <label htmlFor={`${prefix}-end`}>End</label>
            <input
              id={`${prefix}-end`}
              type="text"
              maxLength={30}
              value={draft.end}
              onChange={(e) => updateField("end", e.target.value)}
              aria-invalid={fieldErrors.end ? true : undefined}
              aria-describedby={
                fieldErrors.end ? `${prefix}-end-error` : undefined
              }
            />
            {fieldErrors.end && (
              <p id={`${prefix}-end-error`} role="alert" className="field-error">
                {fieldErrors.end}
              </p>
            )}
          </div>
        )}

        {config.hasScore && (
          <div className="form-field">
            <label htmlFor={`${prefix}-score`}>Score (optional)</label>
            <input
              id={`${prefix}-score`}
              type="text"
              maxLength={50}
              value={draft.score}
              onChange={(e) => updateField("score", e.target.value)}
              aria-invalid={fieldErrors.score ? true : undefined}
              aria-describedby={
                fieldErrors.score ? `${prefix}-score-error` : undefined
              }
            />
            {fieldErrors.score && (
              <p
                id={`${prefix}-score-error`}
                role="alert"
                className="field-error"
              >
                {fieldErrors.score}
              </p>
            )}
          </div>
        )}

        {config.hasUrl && (
          <div className="form-field">
            <label htmlFor={`${prefix}-url`}>URL (optional)</label>
            <input
              id={`${prefix}-url`}
              type="text"
              maxLength={300}
              value={draft.url}
              onChange={(e) => updateField("url", e.target.value)}
              aria-invalid={fieldErrors.url ? true : undefined}
              aria-describedby={
                fieldErrors.url ? `${prefix}-url-error` : undefined
              }
            />
            {fieldErrors.url && (
              <p id={`${prefix}-url-error`} role="alert" className="field-error">
                {fieldErrors.url}
              </p>
            )}
          </div>
        )}

        {config.hasTech && (
          <div className="form-field">
            <label htmlFor={`${prefix}-tech`}>Tech (comma-separated)</label>
            <input
              id={`${prefix}-tech`}
              type="text"
              value={draft.tech}
              onChange={(e) => updateField("tech", e.target.value)}
              aria-invalid={fieldErrors.tech ? true : undefined}
              aria-describedby={
                fieldErrors.tech ? `${prefix}-tech-error` : undefined
              }
            />
            {fieldErrors.tech && (
              <p
                id={`${prefix}-tech-error`}
                role="alert"
                className="field-error"
              >
                {fieldErrors.tech}
              </p>
            )}
          </div>
        )}

        {config.hasItems && (
          <div className="form-field">
            <label htmlFor={`${prefix}-items`}>Items (comma-separated)</label>
            <input
              id={`${prefix}-items`}
              type="text"
              value={draft.items}
              onChange={(e) => updateField("items", e.target.value)}
              aria-invalid={fieldErrors.items ? true : undefined}
              aria-describedby={
                fieldErrors.items ? `${prefix}-items-error` : undefined
              }
            />
            {fieldErrors.items && (
              <p
                id={`${prefix}-items-error`}
                role="alert"
                className="field-error"
              >
                {fieldErrors.items}
              </p>
            )}
          </div>
        )}

        {config.hasBullets && (
          <div className="form-field">
            <label htmlFor={`${prefix}-bullets`}>
              Bullets (one per line, max {config.maxBullets ?? 8})
            </label>
            <textarea
              id={`${prefix}-bullets`}
              rows={4}
              value={draft.bullets}
              onChange={(e) => updateField("bullets", e.target.value)}
              aria-invalid={fieldErrors.bullets ? true : undefined}
              aria-describedby={
                fieldErrors.bullets ? `${prefix}-bullets-error` : undefined
              }
            />
            {fieldErrors.bullets && (
              <p
                id={`${prefix}-bullets-error`}
                role="alert"
                className="field-error"
              >
                {fieldErrors.bullets}
              </p>
            )}
          </div>
        )}

        <div className="form-actions">
          <button type="submit" disabled={!dirty || saving}>
            {saving ? "Saving..." : "Save"}
          </button>
          <button type="button" onClick={handleCancel} disabled={saving}>
            Cancel
          </button>
          <span
            role="status"
            className={
              cardMessage?.kind === "error" ? "field-error" : "muted-text"
            }
          >
            {cardMessage?.text ?? ""}
          </span>
        </div>
      </form>
    </article>
  );
}

export function EntriesEditor() {
  const [entries, setEntries] = useState<EntryData[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "error">(
    "loading",
  );
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [newKinds, setNewKinds] = useState<Record<EntryKind, boolean>>({
    education: false,
    experience: false,
    project: false,
    skill: false,
    achievement: false,
  });

  useEffect(() => {
    let cancelled = false;
    setStatus("loading");
    setLoadError(null);

    listEntries()
      .then((data) => {
        if (cancelled) return;
        setEntries(data);
        setStatus("ready");
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setLoadError(
          err instanceof Error ? err.message : "Could not load entries",
        );
        setStatus("error");
      });

    return () => {
      cancelled = true;
    };
  }, [reloadToken]);

  if (status === "loading") {
    return <p>Loading entries...</p>;
  }

  if (status === "error") {
    return (
      <section className="entries-section">
        <p role="alert" className="field-error">
          {loadError || "Could not load entries"}
        </p>
        <button type="button" onClick={() => setReloadToken((n) => n + 1)}>
          Retry
        </button>
      </section>
    );
  }

  function handleSaved(saved: EntryData, isNew: boolean) {
    setEntries((prev) =>
      isNew ? [...prev, saved] : prev.map((e) => (e.id === saved.id ? saved : e)),
    );
    if (isNew) {
      setNewKinds((prev) => ({ ...prev, [saved.kind]: false }));
    }
  }

  function handleDeleted(id: string) {
    setEntries((prev) => prev.filter((e) => e.id !== id));
  }

  return (
    <section className="entries-section">
      {KIND_ORDER.map((kind) => {
        const config = KIND_CONFIG[kind];
        const kindEntries = entries.filter((e) => e.kind === kind);
        const hasNew = newKinds[kind];

        return (
          <div key={kind} className="entries-group">
            <div className="entry-header">
              <h3>{config.heading}</h3>
              <button
                type="button"
                disabled={hasNew}
                onClick={() =>
                  setNewKinds((prev) => ({ ...prev, [kind]: true }))
                }
              >
                Add {config.addLabel}
              </button>
            </div>

            {kindEntries.map((entry) => (
              <EntryCard
                key={entry.id}
                kind={kind}
                entry={entry}
                onSaved={handleSaved}
                onDeleted={handleDeleted}
              />
            ))}

            {hasNew && (
              <EntryCard
                kind={kind}
                onSaved={handleSaved}
                onDeleted={handleDeleted}
                onCancelNew={() =>
                  setNewKinds((prev) => ({ ...prev, [kind]: false }))
                }
              />
            )}
          </div>
        );
      })}
    </section>
  );
}
