import { type FormEvent, useEffect, useState } from "react";
import {
  ApiError,
  type ProfileData,
  type ProfileFields,
  getProfile,
  saveProfile,
} from "./api";

type ProfileFieldKey = keyof ProfileFields;

interface FieldConfig {
  key: ProfileFieldKey;
  label: string;
  maxLength: number;
  isUrl?: boolean;
}

const FIELDS: readonly FieldConfig[] = [
  { key: "full_name", label: "Full name", maxLength: 100 },
  { key: "headline", label: "Headline", maxLength: 200 },
  { key: "email", label: "Email", maxLength: 254 },
  { key: "phone", label: "Phone", maxLength: 30 },
  { key: "location", label: "Location", maxLength: 100 },
  { key: "github_url", label: "GitHub URL", maxLength: 300, isUrl: true },
  { key: "linkedin_url", label: "LinkedIn URL", maxLength: 300, isUrl: true },
  { key: "website_url", label: "Website URL", maxLength: 300, isUrl: true },
  { key: "summary", label: "Summary", maxLength: 2000 },
];

type FormStatus = "loading" | "ready" | "load-error" | "saving";
type StatusMessage = { kind: "ok" | "error"; text: string } | null;

function toDraft(profile: ProfileData): Record<ProfileFieldKey, string> {
  return {
    full_name: profile.full_name ?? "",
    headline: profile.headline ?? "",
    email: profile.email ?? "",
    phone: profile.phone ?? "",
    location: profile.location ?? "",
    github_url: profile.github_url ?? "",
    linkedin_url: profile.linkedin_url ?? "",
    website_url: profile.website_url ?? "",
    summary: profile.summary ?? "",
  };
}

export function ProfileForm() {
  const [saved, setSaved] = useState<ProfileData | null>(null);
  const [draft, setDraft] = useState<Record<ProfileFieldKey, string> | null>(
    null,
  );
  const [status, setStatus] = useState<FormStatus>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<StatusMessage>(null);
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setStatus("loading");
    setLoadError(null);

    getProfile()
      .then((data) => {
        if (cancelled) return;
        setSaved(data);
        setDraft(toDraft(data));
        setFieldErrors({});
        setMessage(null);
        setStatus("ready");
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setLoadError(
          err instanceof Error ? err.message : "Could not load profile",
        );
        setStatus("load-error");
      });

    return () => {
      cancelled = true;
    };
  }, [reloadToken]);

  if (status === "loading") {
    return <p>Loading profile...</p>;
  }

  if (status === "load-error" || !saved || !draft) {
    return (
      <section className="profile-section">
        <p role="alert" className="field-error">
          {loadError || "Could not load profile"}
        </p>
        <button type="button" onClick={() => setReloadToken((n) => n + 1)}>
          Retry
        </button>
      </section>
    );
  }

  const dirty = FIELDS.some(
    ({ key }) => draft[key].trim() !== (saved[key] ?? ""),
  );

  function handleChange(key: ProfileFieldKey, value: string) {
    setDraft((prev) => (prev ? { ...prev, [key]: value } : prev));
    setFieldErrors((prev) => {
      if (!(key in prev)) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
    setMessage(null);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!dirty || !draft) return;

    const payload: ProfileFields = {
      full_name: draft.full_name.trim() || null,
      headline: draft.headline.trim() || null,
      email: draft.email.trim() || null,
      phone: draft.phone.trim() || null,
      location: draft.location.trim() || null,
      github_url: draft.github_url.trim() || null,
      linkedin_url: draft.linkedin_url.trim() || null,
      website_url: draft.website_url.trim() || null,
      summary: draft.summary.trim() || null,
    };

    const clientErrors: Record<string, string> = {};
    for (const field of FIELDS) {
      if (field.isUrl) {
        const val = payload[field.key];
        if (val !== null && !val.startsWith("http://") && !val.startsWith("https://")) {
          clientErrors[field.key] = "URL must start with http:// or https://";
        }
      }
    }

    if (Object.keys(clientErrors).length > 0) {
      setFieldErrors(clientErrors);
      setMessage({ kind: "error", text: "Please fix the highlighted fields" });
      return;
    }

    setStatus("saving");
    setMessage(null);
    try {
      const updated = await saveProfile(payload);
      setSaved(updated);
      setDraft(toDraft(updated));
      setFieldErrors({});
      setMessage({ kind: "ok", text: "Saved" });
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 422) {
        setFieldErrors(err.fieldErrors);
        setMessage({ kind: "error", text: err.message });
      } else {
        setMessage({
          kind: "error",
          text: err instanceof Error ? err.message : "Could not save profile",
        });
      }
    } finally {
      setStatus("ready");
    }
  }

  return (
    <section className="profile-section">
      <h2>Profile</h2>
      <form onSubmit={handleSubmit} className="profile-form" noValidate>
        {FIELDS.map(({ key, label, maxLength }) => {
          const error = fieldErrors[key];
          const errorId = `${key}-error`;
          const isSummary = key === "summary";
          return (
            <div key={key} className="form-field">
              <label htmlFor={key}>{label}</label>
              {isSummary ? (
                <textarea
                  id={key}
                  rows={5}
                  maxLength={maxLength}
                  value={draft[key]}
                  onChange={(e) => handleChange(key, e.target.value)}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? errorId : undefined}
                />
              ) : (
                <input
                  id={key}
                  type="text"
                  maxLength={maxLength}
                  value={draft[key]}
                  onChange={(e) => handleChange(key, e.target.value)}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? errorId : undefined}
                />
              )}
              {error && (
                <p id={errorId} role="alert" className="field-error">
                  {error}
                </p>
              )}
            </div>
          );
        })}

        <div className="form-actions">
          <button type="submit" disabled={!dirty || status === "saving"}>
            {status === "saving" ? "Saving..." : "Save"}
          </button>
          <span
            role="status"
            className={message?.kind === "error" ? "field-error" : "muted-text"}
          >
            {message?.text ?? ""}
          </span>
        </div>
      </form>
      <p className="muted-text">Knowledge base version {saved.kb_version}</p>
    </section>
  );
}
