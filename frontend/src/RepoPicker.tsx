import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  type GithubRepoData,
  type RepoData,
  deselectRepo,
  listGithubRepos,
  listRepos,
  retryRepo,
  selectRepo,
} from "./api";

// Must match the backend repository limit constant.
const MAX_SELECTED_REPOS = 100;

interface RowState {
  busy?: boolean;
  error?: string;
  confirmRemove?: boolean;
}

interface BulkState {
  running: boolean;
  message: string | null;
}

function formatIngestBadge(status: string): string {
  switch (status) {
    case "pending":
      return "Queued";
    case "running":
      return "Indexing";
    case "ready":
      return "Ready";
    case "failed":
      return "Failed";
    default:
      return status;
  }
}

function formatGithubBannerError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 409) {
      return "Your GitHub account isn't linked to this login. Sign out and sign in with GitHub again.";
    }
    if (err.status === 503) {
      if (err.retryAfter !== null) {
        return `GitHub is busy right now. Try again in about ${err.retryAfter} seconds.`;
      }
      return "GitHub is temporarily unavailable. Try again shortly.";
    }
    if (err.status === 404) {
      return "Could not find your GitHub account.";
    }
  }
  return "Could not load your GitHub repositories.";
}

function formatAddError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 503 && err.retryAfter !== null) {
      return `${err.message} Try again in about ${err.retryAfter} seconds.`;
    }
    return err.message;
  }
  return err instanceof Error ? err.message : "Could not add repository";
}

function formatPushedDate(pushedAt: string | null): string | null {
  if (!pushedAt) return null;
  const date = new Date(pushedAt);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

export function RepoPicker() {
  const [selected, setSelected] = useState<RepoData[]>([]);
  const [available, setAvailable] = useState<GithubRepoData[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [githubError, setGithubError] = useState<string | null>(null);
  const [githubLoading, setGithubLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [visibleCount, setVisibleCount] = useState(50);
  const [rowState, setRowState] = useState<Record<string, RowState>>({});
  const [bulk, setBulk] = useState<BulkState>({ running: false, message: null });
  const [reloadToken, setReloadToken] = useState(0);
  const [pollPaused, setPollPaused] = useState(false);

  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    setGithubError(null);

    Promise.allSettled([listRepos(), listGithubRepos()]).then(
      ([reposResult, githubResult]) => {
        if (cancelled) return;

        if (reposResult.status === "rejected") {
          setLoadError(
            reposResult.reason instanceof Error
              ? reposResult.reason.message
              : "Could not load repositories",
          );
          setLoading(false);
          return;
        }

        setSelected(reposResult.value);

        if (githubResult.status === "fulfilled") {
          setAvailable(githubResult.value);
          setGithubError(null);
        } else {
          setAvailable(null);
          setGithubError(formatGithubBannerError(githubResult.reason));
        }
        setLoading(false);
      },
    );

    return () => {
      cancelled = true;
    };
  }, [reloadToken]);

  const needsPolling =
    !loading &&
    !loadError &&
    selected.some(
      (r) => r.ingest_status === "pending" || r.ingest_status === "running",
    );

  useEffect(() => {
    if (!needsPolling) {
      setPollPaused(false);
      return;
    }

    let cancelled = false;
    let inFlight = false;
    let timerId: number | undefined;
    let failures = 0;
    const startedAt = Date.now();

    const nextDelay = (failureCount: number): number | null => {
      const elapsed = Date.now() - startedAt;
      if (elapsed >= 10 * 60 * 1000) {
        return null;
      }
      const base = elapsed < 60 * 1000 ? 3000 : 10000;
      const backoff = failureCount > 0 ? 3000 * 2 ** (failureCount - 1) : 0;
      return Math.max(base, backoff);
    };

    const schedule = (failureCount: number) => {
      if (cancelled) return;
      const delayMs = nextDelay(failureCount);
      if (delayMs === null) {
        setPollPaused(true);
        return;
      }
      timerId = window.setTimeout(tick, delayMs);
    };

    const tick = async () => {
      if (cancelled || document.hidden || inFlight) return;
      inFlight = true;
      try {
        const fresh = await listRepos();
        if (cancelled || !mountedRef.current) return;
        failures = 0;
        setPollPaused(false);
        const byId = new Map(fresh.map((r) => [r.id, r]));
        setSelected((prev) =>
          prev.map((row) => {
            const updated = byId.get(row.id);
            return updated
              ? { ...row, ingest_status: updated.ingest_status }
              : row;
          }),
        );
        schedule(0);
      } catch {
        if (cancelled || !mountedRef.current) return;
        failures += 1;
        if (failures >= 5) {
          setPollPaused(true);
          return;
        }
        schedule(failures);
      } finally {
        inFlight = false;
      }
    };

    const handleVisibilityChange = () => {
      if (cancelled || document.hidden) return;
      if (timerId !== undefined) {
        window.clearTimeout(timerId);
        timerId = undefined;
      }
      void tick();
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);
    if (!document.hidden) {
      schedule(0);
    }

    return () => {
      cancelled = true;
      if (timerId !== undefined) {
        window.clearTimeout(timerId);
      }
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [needsPolling]);

  async function handleRetry(repo: RepoData) {
    const key = repo.full_name.toLowerCase();
    setRowState((prev) => ({
      ...prev,
      [key]: { ...prev[key], busy: true, error: undefined },
    }));
    try {
      const updated = await retryRepo(repo.id);
      if (!mountedRef.current) return;
      setSelected((prev) =>
        prev.map((r) => (r.id === updated.id ? updated : r)),
      );
      setRowState((prev) => ({
        ...prev,
        [key]: { ...prev[key], busy: false, error: undefined },
      }));
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      setRowState((prev) => ({
        ...prev,
        [key]: {
          ...prev[key],
          busy: false,
          error:
            err instanceof Error ? err.message : "Could not retry repository",
        },
      }));
    }
  }

  async function retryGithubOnly() {
    setGithubLoading(true);
    setGithubError(null);
    try {
      const repos = await listGithubRepos();
      if (!mountedRef.current) return;
      setAvailable(repos);
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      setGithubError(formatGithubBannerError(err));
    } finally {
      if (mountedRef.current) {
        setGithubLoading(false);
      }
    }
  }

  function updateRow(key: string, patch: RowState) {
    setRowState((prev) => ({
      ...prev,
      [key]: { ...prev[key], ...patch },
    }));
  }

  function clearRow(key: string) {
    setRowState((prev) => {
      if (!(key in prev)) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
  }

  async function handleConfirmRemove(repo: RepoData) {
    const key = repo.full_name.toLowerCase();
    updateRow(key, { busy: true, error: undefined });
    try {
      await deselectRepo(repo.id);
      if (!mountedRef.current) return;
      setSelected((prev) => prev.filter((r) => r.id !== repo.id));
      clearRow(key);
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      updateRow(key, {
        busy: false,
        confirmRemove: false,
        error:
          err instanceof Error ? err.message : "Could not remove repository",
      });
    }
  }

  async function handleAdd(repo: GithubRepoData) {
    const key = repo.full_name.toLowerCase();
    updateRow(key, { busy: true, error: undefined });
    try {
      const created = await selectRepo(repo.full_name);
      if (!mountedRef.current) return;
      setSelected((prev) => {
        const idx = prev.findIndex((r) => r.id === created.id);
        if (idx >= 0) {
          const next = [...prev];
          next[idx] = created;
          return next;
        }
        return [...prev, created];
      });
      clearRow(key);
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      updateRow(key, {
        busy: false,
        error: formatAddError(err),
      });
    }
  }

  async function handleBulkAdd(targets: GithubRepoData[]) {
    const total = targets.length;
    if (total === 0 || bulk.running) return;

    let added = 0;
    let skipped = 0;
    let stoppedReason: string | null = null;

    setBulk({ running: true, message: `Adding 1 of ${total}...` });

    for (let i = 0; i < targets.length; i += 1) {
      if (!mountedRef.current) return;
      const repo = targets[i];
      setBulk({ running: true, message: `Adding ${i + 1} of ${total}...` });

      try {
        const created = await selectRepo(repo.full_name);
        if (!mountedRef.current) return;
        setSelected((prev) => {
          const idx = prev.findIndex((r) => r.id === created.id);
          if (idx >= 0) {
            const next = [...prev];
            next[idx] = created;
            return next;
          }
          return [...prev, created];
        });
        clearRow(repo.full_name.toLowerCase());
        added += 1;
      } catch (err: unknown) {
        if (!mountedRef.current) return;
        if (err instanceof ApiError && (err.status === 403 || err.status === 404)) {
          skipped += 1;
          continue;
        }
        stoppedReason =
          err instanceof Error ? err.message : "Network error";
        break;
      }
    }

    if (!mountedRef.current) return;
    let summary = `Added ${added} of ${total}.`;
    if (stoppedReason) {
      summary += ` Stopped: ${stoppedReason}.`;
    } else if (skipped > 0) {
      summary += ` Skipped ${skipped}.`;
    }
    setBulk({ running: false, message: summary });
  }

  if (loading) {
    return (
      <section className="repo-section">
        <p>Loading repositories...</p>
      </section>
    );
  }

  if (loadError) {
    return (
      <section className="repo-section">
        <p role="alert" className="field-error">
          {loadError}
        </p>
        <button type="button" onClick={() => setReloadToken((n) => n + 1)}>
          Retry
        </button>
      </section>
    );
  }

  const selectedNames = new Set(selected.map((r) => r.full_name.toLowerCase()));
  const slotsLeft = Math.max(0, MAX_SELECTED_REPOS - selected.length);
  const trimmedQuery = query.trim().toLowerCase();

  const matchingUnselected = (available ?? []).filter((repo) => {
    if (selectedNames.has(repo.full_name.toLowerCase())) return false;
    if (!trimmedQuery) return true;
    const haystack = [
      repo.full_name,
      repo.description ?? "",
      repo.language ?? "",
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(trimmedQuery);
  });

  const visibleRepos = matchingUnselected.slice(0, visibleCount);
  const bulkCount = Math.min(matchingUnselected.length, slotsLeft);
  const showBulkButton =
    bulkCount > 0 &&
    (trimmedQuery.length > 0 || matchingUnselected.length <= slotsLeft);

  return (
    <section className="repo-section">
      <div className="entry-header">
        <h2>Repositories</h2>
        <button
          type="button"
          disabled={bulk.running}
          onClick={() => setReloadToken((n) => n + 1)}
        >
          Reload
        </button>
      </div>

      <div className="entries-group">
        <h3>
          Selected repositories ({selected.length} of {MAX_SELECTED_REPOS}{" "}
          selected)
        </h3>
        {pollPaused && (
          <p className="muted-text">
            Status updates paused. Reload to resume.
          </p>
        )}

        {selected.length === 0 ? (
          <p className="muted-text">No repositories selected yet.</p>
        ) : (
          <ul className="repo-list">
            {selected.map((repo) => {
              const key = repo.full_name.toLowerCase();
              const state = rowState[key] ?? {};
              const disabled = Boolean(state.busy || bulk.running);

              return (
                <li key={repo.id} className="repo-row">
                  <div>
                    <span className="repo-name">{repo.full_name}</span>{" "}
                    <span className="repo-badge">
                      {formatIngestBadge(repo.ingest_status)}
                    </span>
                    {repo.ingest_status === "failed" && (
                      <>
                        {" "}
                        <button
                          type="button"
                          aria-label={`Retry indexing ${repo.full_name}`}
                          disabled={disabled}
                          onClick={() => handleRetry(repo)}
                        >
                          Retry
                        </button>
                      </>
                    )}
                    {state.error && (
                      <p role="alert" className="field-error">
                        {state.error}
                      </p>
                    )}
                  </div>

                  <div className="entry-actions">
                    {!state.confirmRemove ? (
                      <button
                        type="button"
                        aria-label={`Remove ${repo.full_name}`}
                        disabled={disabled}
                        onClick={() => updateRow(key, { confirmRemove: true })}
                      >
                        Remove
                      </button>
                    ) : (
                      <span className="entry-actions">
                        <span className="muted-text">
                          Remove this repository? Its indexed data and any
                          generated documents will be deleted.
                        </span>
                        <button
                          type="button"
                          aria-label={`Confirm remove ${repo.full_name}`}
                          disabled={disabled}
                          onClick={() => handleConfirmRemove(repo)}
                        >
                          {state.busy ? "Removing..." : "Yes"}
                        </button>
                        <button
                          type="button"
                          aria-label={`Cancel remove ${repo.full_name}`}
                          disabled={disabled}
                          onClick={() => updateRow(key, { confirmRemove: false })}
                        >
                          No
                        </button>
                      </span>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="entries-group">
        <div className="entry-header">
          <h3>Add from GitHub</h3>
          <span className="muted-text">{slotsLeft} slots left</span>
        </div>

        {slotsLeft === 0 && (
          <p role="status" className="muted-text">
            Repository limit reached. Remove one to add another.
          </p>
        )}

        {githubError ? (
          <div className="repo-banner">
            <p role="alert" className="field-error">
              {githubError}
            </p>
            <button
              type="button"
              disabled={githubLoading}
              onClick={retryGithubOnly}
            >
              {githubLoading ? "Retrying..." : "Retry"}
            </button>
          </div>
        ) : (
          <>
            <div className="form-field">
              <label htmlFor="repo-search">Filter GitHub repositories</label>
              <input
                id="repo-search"
                type="text"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setVisibleCount(50);
                }}
                placeholder="Search by name, description, or language"
              />
            </div>

            {showBulkButton && (
              <div className="entry-actions">
                <button
                  type="button"
                  disabled={bulk.running}
                  onClick={() =>
                    handleBulkAdd(matchingUnselected.slice(0, bulkCount))
                  }
                >
                  Add all {bulkCount} matching
                </button>
              </div>
            )}

            {bulk.message && (
              <p role="status" className="muted-text">
                {bulk.message}
              </p>
            )}

            {visibleRepos.length === 0 ? (
              <p className="muted-text">No matching repositories.</p>
            ) : (
              <ul className="repo-list">
                {visibleRepos.map((repo) => {
                  const key = repo.full_name.toLowerCase();
                  const state = rowState[key] ?? {};
                  const updatedText = formatPushedDate(repo.pushed_at);
                  const disabled = Boolean(
                    state.busy || bulk.running || slotsLeft === 0,
                  );

                  return (
                    <li key={repo.full_name} className="repo-row">
                      <div style={{ minWidth: 0, flex: "1 1 300px" }}>
                        <div>
                          <span className="repo-name">{repo.full_name}</span>{" "}
                          {repo.archived && (
                            <span className="repo-badge">Archived</span>
                          )}
                        </div>
                        {repo.description && (
                          <p className="repo-desc">{repo.description}</p>
                        )}
                        <div className="entry-meta">
                          {[
                            repo.language,
                            updatedText ? `Updated ${updatedText}` : null,
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </div>
                        {state.error && (
                          <p role="alert" className="field-error">
                            {state.error}
                          </p>
                        )}
                      </div>

                      <div className="entry-actions">
                        <button
                          type="button"
                          aria-label={`Add ${repo.full_name}`}
                          disabled={disabled}
                          onClick={() => handleAdd(repo)}
                        >
                          {state.busy ? "Adding..." : "Add"}
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}

            {matchingUnselected.length > visibleCount && (
              <div>
                <button
                  type="button"
                  onClick={() => setVisibleCount((n) => n + 50)}
                >
                  Show more
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}
