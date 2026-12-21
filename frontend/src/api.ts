import { authClient } from "./auth";

const API_BASE = (import.meta.env.VITE_API_URL ?? "/api").replace(/\/$/, "");

export async function getToken(): Promise<string> {
  const { data, error } = await authClient.getSession();
  if (error) {
    throw new Error(error.message || "Failed to fetch session");
  }
  const token = data?.session?.token;
  if (!token) {
    throw new Error("No active session token");
  }
  return token;
}

export async function apiFetch(
  path: string,
  init: RequestInit = {},
): Promise<Response> {
  const token = await getToken();
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${token}`);

  return fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
  });
}


export interface ProfileData {
  full_name: string | null;
  headline: string | null;
  email: string | null;
  phone: string | null;
  location: string | null;
  github_url: string | null;
  linkedin_url: string | null;
  website_url: string | null;
  summary: string | null;
  kb_version: number;
}

export type ProfileFields = Omit<ProfileData, "kb_version">;

export class ApiError extends Error {
  status: number;
  fieldErrors: Record<string, string>;
  retryAfter: number | null;

  constructor(
    status: number,
    message: string,
    fieldErrors: Record<string, string> = {},
    retryAfter: number | null = null,
  ) {
    super(message);
    this.status = status;
    this.fieldErrors = fieldErrors;
    this.retryAfter = retryAfter;
  }
}

export async function getProfile(): Promise<ProfileData> {
  const response = await apiFetch("/profile");
  if (!response.ok) {
    throw new ApiError(response.status, "Could not load profile");
  }
  try {
    return (await response.json()) as ProfileData;
  } catch {
    throw new ApiError(response.status, "Invalid response from server");
  }
}

export async function saveProfile(fields: ProfileFields): Promise<ProfileData> {
  const response = await apiFetch("/profile", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fields),
  });

  if (response.status === 422) {
    const fieldErrors: Record<string, string> = {};
    try {
      const data = (await response.json()) as {
        detail?: Array<{ loc?: unknown[]; msg?: string }>;
      };
      if (Array.isArray(data.detail)) {
        for (const item of data.detail) {
          const field = item.loc?.[1];
          if (typeof field === "string" && typeof item.msg === "string") {
            fieldErrors[field] = item.msg.replace(/^Value error,\s*/, "");
          }
        }
      }
    } catch {
      // Ignore malformed 422 JSON
    }
    throw new ApiError(422, "Please fix the highlighted fields", fieldErrors);
  }

  if (!response.ok) {
    throw new ApiError(response.status, "Could not save profile");
  }

  try {
    return (await response.json()) as ProfileData;
  } catch {
    throw new ApiError(response.status, "Invalid response from server");
  }
}


export type EntryKind =
  | "education"
  | "experience"
  | "project"
  | "skill"
  | "achievement";

export interface EntryDetails {
  score?: string;
  bullets?: string[];
  tech?: string[];
  url?: string;
  items?: string[];
}

export interface EntryData {
  id: string;
  kind: EntryKind;
  title: string;
  org: string | null;
  start: string | null;
  end: string | null;
  details: EntryDetails;
}

export type EntryInput = Omit<EntryData, "id" | "kind">;

async function parseEntryError(
  response: Response,
  fallbackMessage: string,
): Promise<ApiError> {
  if (response.status === 422) {
    const fieldErrors: Record<string, string> = {};
    try {
      const data = (await response.json()) as {
        detail?: Array<{ loc?: unknown[]; msg?: string }>;
      };
      if (Array.isArray(data.detail)) {
        for (const item of data.detail) {
          const loc = Array.isArray(item.loc) ? item.loc : [];
          const key =
            loc.find(
              (part): part is string =>
                typeof part === "string" &&
                part !== "body" &&
                part !== "details",
            ) ?? "_form";
          const rawMsg = typeof item.msg === "string" ? item.msg : "Invalid value";
          const stripped = rawMsg.replace(/^Value error,\s*/, "");
          fieldErrors[key] = stripped.includes("\n")
            ? "Invalid value"
            : stripped;
        }
      }
    } catch {
      // Ignore malformed 422 JSON
    }
    return new ApiError(422, "Please fix the highlighted fields", fieldErrors);
  }

  if (response.status === 409) {
    return new ApiError(409, "You have reached the 100 entry limit");
  }

  return new ApiError(response.status, fallbackMessage);
}

export async function listEntries(): Promise<EntryData[]> {
  const response = await apiFetch("/profile/entries");
  if (!response.ok) {
    throw await parseEntryError(response, "Could not load entries");
  }
  try {
    return (await response.json()) as EntryData[];
  } catch {
    throw new ApiError(response.status, "Invalid response from server");
  }
}

export async function createEntry(
  kind: EntryKind,
  input: EntryInput,
): Promise<EntryData> {
  const response = await apiFetch("/profile/entries", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind, ...input }),
  });
  if (!response.ok) {
    throw await parseEntryError(response, "Could not create entry");
  }
  try {
    return (await response.json()) as EntryData;
  } catch {
    throw new ApiError(response.status, "Invalid response from server");
  }
}

export async function updateEntry(
  id: string,
  input: EntryInput,
): Promise<EntryData> {
  const response = await apiFetch(`/profile/entries/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    throw await parseEntryError(response, "Could not update entry");
  }
  try {
    return (await response.json()) as EntryData;
  } catch {
    throw new ApiError(response.status, "Invalid response from server");
  }
}

export async function deleteEntry(id: string): Promise<void> {
  const response = await apiFetch(`/profile/entries/${id}`, {
    method: "DELETE",
  });
  if (!response.ok && response.status !== 204) {
    throw await parseEntryError(response, "Could not delete entry");
  }
}


export interface GithubRepoData {
  full_name: string;
  description: string | null;
  language: string | null;
  default_branch: string;
  pushed_at: string | null;
  archived: boolean;
  selected: boolean;
}

export interface RepoData {
  id: string;
  full_name: string;
  default_branch: string;
  last_commit_sha: string | null;
  ingest_status: string;
}

async function parseRepoError(
  response: Response,
  fallback: string,
): Promise<ApiError> {
  let message = fallback;
  try {
    const data = (await response.json()) as { detail?: unknown };
    if (typeof data.detail === "string" && data.detail.trim()) {
      message = data.detail;
    }
  } catch {
    // Keep fallback message on invalid JSON
  }

  let retryAfter: number | null = null;
  if (response.status === 503) {
    const raw = response.headers.get("Retry-After");
    if (raw !== null) {
      const parsed = Number.parseInt(raw, 10);
      if (Number.isFinite(parsed) && parsed >= 1) {
        retryAfter = parsed;
      }
    }
  }

  return new ApiError(response.status, message, {}, retryAfter);
}

export async function listGithubRepos(): Promise<GithubRepoData[]> {
  const response = await apiFetch("/github/repos");
  if (!response.ok) {
    throw await parseRepoError(response, "Could not load GitHub repositories");
  }
  try {
    return (await response.json()) as GithubRepoData[];
  } catch {
    throw new ApiError(response.status, "Invalid response from server");
  }
}

export async function listRepos(): Promise<RepoData[]> {
  const response = await apiFetch("/repos");
  if (!response.ok) {
    throw await parseRepoError(response, "Could not load repositories");
  }
  try {
    return (await response.json()) as RepoData[];
  } catch {
    throw new ApiError(response.status, "Invalid response from server");
  }
}

export async function selectRepo(fullName: string): Promise<RepoData> {
  const response = await apiFetch("/repos", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ full_name: fullName }),
  });
  if (!response.ok) {
    throw await parseRepoError(response, "Could not add repository");
  }
  try {
    return (await response.json()) as RepoData;
  } catch {
    throw new ApiError(response.status, "Invalid response from server");
  }
}

export async function deselectRepo(id: string): Promise<void> {
  const response = await apiFetch(`/repos/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (!response.ok && response.status !== 204) {
    throw await parseRepoError(response, "Could not remove repository");
  }
}

export async function retryRepo(id: string): Promise<RepoData> {
  const response = await apiFetch(`/repos/${encodeURIComponent(id)}/retry`, {
    method: "POST",
  });
  if (!response.ok) {
    throw await parseRepoError(response, "Could not retry repository");
  }
  try {
    return (await response.json()) as RepoData;
  } catch {
    throw new ApiError(response.status, "Invalid response from server");
  }
}
