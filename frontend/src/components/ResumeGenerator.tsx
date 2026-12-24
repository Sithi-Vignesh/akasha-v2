import { type FormEvent, useEffect, useRef, useState } from "react";
import { ApiError, createJobTarget, generateResume, type GeneratedResumeData, type ResumeItemData } from "../api";

const SECTIONS = ["education", "experience", "projects", "skills", "achievements"] as const;
const TITLES: Record<(typeof SECTIONS)[number], string> = {
  education: "Education", experience: "Experience", projects: "Projects", skills: "Skills", achievements: "Achievements",
};

function safeUrl(value: string | null): string | null {
  if (!value) return null;
  try { const url = new URL(value); return url.protocol === "http:" || url.protocol === "https:" ? url.href : null; }
  catch { return null; }
}

function errorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "Network error. Check your connection and try again.";
  switch (error.status) {
    case 401: return "Please sign in again to continue.";
    case 404: return error.message || "Job target not found.";
    case 409: return error.message || "A resume is already being generated.";
    case 422: return error.message || "Add profile experience, a project, or a repository first.";
    case 429: return error.message || "The daily resume generation limit has been reached.";
    case 502: return error.message || "Resume generation failed. Please try again.";
    default: return error.message || "Request failed. Please try again.";
  }
}

export function ResumeGenerator() {
  const [title, setTitle] = useState("");
  const [company, setCompany] = useState("");
  const [jd, setJd] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [result, setResult] = useState<GeneratedResumeData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const runningRef = useRef(false);
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setElapsed((n) => n + 1), 1000);
    return () => window.clearInterval(timer);
  }, [running]);

  function changed(setter: (value: string) => void, value: string) {
    setter(value); setResult(null); setJobId(null); setError(null);
  }
  async function run(regenerate: boolean) {
    if (runningRef.current) return;
    runningRef.current = true; setRunning(true); setElapsed(0); setError(null);
    try {
      let id = jobId;
      if (!regenerate || !id) {
        const created = await createJobTarget({ title: title.trim(), company: company.trim() || null, jd_text: jd.trim() });
        id = created.id; setJobId(id);
      }
      setResult(await generateResume(id, regenerate));
    } catch (err) { setError(errorMessage(err)); }
    finally { runningRef.current = false; setRunning(false); }
  }
  function submit(event: FormEvent<HTMLFormElement>) { event.preventDefault(); void run(false); }

  return <section className="resume-section">
    <h2>Resume Generator</h2>
    <form className="profile-form" onSubmit={submit}>
      <div className="form-field"><label htmlFor="resume-job-title">Job title</label><input id="resume-job-title" required maxLength={200} disabled={running} value={title} onChange={(e) => changed(setTitle, e.target.value)} /></div>
      <div className="form-field"><label htmlFor="resume-company">Company (optional)</label><input id="resume-company" maxLength={200} disabled={running} value={company} onChange={(e) => changed(setCompany, e.target.value)} /></div>
      <div className="form-field"><label htmlFor="resume-jd">Job description</label><textarea id="resume-jd" required maxLength={20000} rows={8} disabled={running} value={jd} onChange={(e) => changed(setJd, e.target.value)} /><span className="muted-text">{jd.length} / 20000 characters</span></div>
      <div className="form-actions"><button type="submit" disabled={running || !title.trim() || !jd.trim()}>{running ? "Generating..." : "Generate resume"}</button>{result && jobId && <button type="button" disabled={running} onClick={() => void run(true)}>Regenerate</button>}</div>
    </form>
    {running && <p role="status">Generating... this can take a minute or two ({elapsed}s)</p>}
    {error && <p role="alert" className="field-error">{error}</p>}
    {result && <div className="resume-result">
      <p>{result.cached ? "This resume was returned from cache." : "Resume generated."}</p>
      {result.notices.length > 0 && <ul>{result.notices.map((notice, i) => <li key={i}>{notice}</li>)}</ul>}
      {SECTIONS.map((section) => {
        const items = (result.content[section] ?? []) as ResumeItemData[];
        if (!items.length) return null;
        return <section key={section}><h3>{TITLES[section]}</h3>{items.map((item, index) => <article className="resume-item" key={`${item.heading}-${index}`}>
          <h4>{item.heading}</h4>{item.subheading && <p>{item.subheading}</p>}{item.dates && <p>{item.dates}</p>}
          {safeUrl(item.link) && <p><a href={safeUrl(item.link)!} target="_blank" rel="noopener noreferrer">{item.link}</a></p>}
          {item.bullets.length > 0 && <ul>{item.bullets.map((bullet, bulletIndex) => <li key={bulletIndex}>{bullet.text}{(() => { const names = bullet.evidence.map((label) => result.sources.find((source) => source.label === label)?.title).filter((name): name is string => Boolean(name)); return names.length ? <small className="resume-sources">Sources: {names.join(", ")}</small> : null; })()}</li>)}</ul>}
        </article>)}</section>;
      })}
    </div>}
  </section>;
}
