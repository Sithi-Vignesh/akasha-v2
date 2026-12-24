import { useState } from "react";
import { apiFetch } from "./api";
import { authClient } from "./auth";
import { EntriesEditor } from "./EntriesEditor";
import { ProfileForm } from "./ProfileForm";
import { RepoPicker } from "./RepoPicker";
import { ResumeGenerator } from "./components/ResumeGenerator";

interface MeResult {
  status: number;
  body: string;
}

export function App() {
  const { data: session, isPending, error: sessionError } = authClient.useSession();
  const [actionPending, setActionPending] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [meResult, setMeResult] = useState<MeResult | null>(null);

  async function handleSignIn() {
    setActionPending(true);
    setActionError(null);
    try {
      const res = await authClient.signIn.social({
        provider: "github",
        callbackURL: window.location.origin,
      });
      if (res?.error) {
        setActionError(res.error.message || "Sign in failed");
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Sign in failed");
    } finally {
      setActionPending(false);
    }
  }

  async function handleSignOut() {
    setActionPending(true);
    setActionError(null);
    setMeResult(null);
    try {
      const res = await authClient.signOut();
      if (res?.error) {
        setActionError(res.error.message || "Sign out failed");
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Sign out failed");
    } finally {
      setActionPending(false);
    }
  }

  async function handleCallMe() {
    setActionPending(true);
    setActionError(null);
    setMeResult(null);
    try {
      const response = await apiFetch("/me");
      const text = await response.text();
      let formatted = text;
      try {
        formatted = JSON.stringify(JSON.parse(text), null, 2);
      } catch {
        // Keep raw text if response is not JSON
      }
      setMeResult({ status: response.status, body: formatted });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Request failed");
    } finally {
      setActionPending(false);
    }
  }

  if (isPending) {
    return (
      <main>
        <h1>Akasha V2</h1>
        <p>Loading session...</p>
      </main>
    );
  }

  return (
    <main>
      <h1>Akasha V2</h1>

      {sessionError && (
        <p role="alert">Session error: {sessionError.message}</p>
      )}
      {actionError && <p role="alert">Error: {actionError}</p>}

      {!session?.user ? (
        <section>
          <p>You are signed out.</p>
          <button type="button" onClick={handleSignIn} disabled={actionPending}>
            {actionPending ? "Signing in..." : "Sign in with GitHub"}
          </button>
        </section>
      ) : (
        <section>
          <p>
            Signed in as{" "}
            <strong>{session.user.name || session.user.email || "User"}</strong>
            {session.user.email && session.user.name
              ? ` (${session.user.email})`
              : ""}
          </p>
          <div style={{ display: "flex", gap: "0.75rem" }}>
            <button type="button" onClick={handleCallMe} disabled={actionPending}>
              {actionPending ? "Calling /me..." : "Call /me"}
            </button>
            <button type="button" onClick={handleSignOut} disabled={actionPending}>
              Sign out
            </button>
          </div>
          {meResult && (
            <div style={{ marginTop: "1rem" }}>
              <p>HTTP {meResult.status}</p>
              <pre>{meResult.body}</pre>
            </div>
          )}
          <ProfileForm />
          <EntriesEditor />
          <RepoPicker />
          <ResumeGenerator />
        </section>
      )}
    </main>
  );
}

export default App;
