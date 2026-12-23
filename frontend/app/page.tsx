"use client";

import { Fragment, FormEvent, useEffect, useRef, useState } from "react";
import { Answer, Citation, lineRange, sourceUrl } from "./answer";
import { Preview } from "./preview";

const api = process.env.NEXT_PUBLIC_API_URL || "/api/v1";

type Repo = {
  id: string;
  name: string;
  url: string;
  default_branch: string;
  status: string;
  stats: {
    chunks?: number;
    languages?: Record<string, number>;
  };
};

type ChatMessage = {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
};

export default function Home() {
  const [token, setToken] = useState("");
  const [email, setEmail] = useState("demo@example.com");
  const [password, setPassword] = useState("demopassword123");
  const [isRegistering, setIsRegistering] = useState(false);
  const [repos, setRepos] = useState<Repo[]>([]);
  const [url, setUrl] = useState("");
  const [active, setActive] = useState<Repo>();
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [adding, setAdding] = useState(false);
  const historyRef = useRef<HTMLDivElement>(null);
  const followRef = useRef(true);

  // Follow the answer as it streams, unless the reader has scrolled up.
  useEffect(() => {
    const el = historyRef.current;
    if (el && followRef.current) el.scrollTop = el.scrollHeight;
  }, [messages]);

  useEffect(() => {
    try {
      const savedToken = localStorage.getItem("reposage_token");
      const savedEmail = localStorage.getItem("reposage_email");
      if (savedToken) setToken(savedToken);
      if (savedEmail) setEmail(savedEmail);
    } catch {}
  }, []);

  async function authenticate(e: FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const endpoint = isRegistering ? "register" : "login";
      const r = await fetch(`${api}/auth/${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });
      if (!r.ok) {
        setError(
          isRegistering
            ? "Could not create the account. Use an email that is not registered yet and a password of at least 10 characters."
            : "Sign in failed. Check your email and password."
        );
        return;
      }
      const data = await r.json();
      setToken(data.access_token);
      try {
        localStorage.setItem("reposage_token", data.access_token);
        localStorage.setItem("reposage_email", email);
      } catch {}
      loadRepos(data.access_token);
    } catch {
      setError("Cannot reach the API. Check that the backend is running.");
    } finally {
      setLoading(false);
    }
  }

  async function loadRepos(t = token) {
    if (!t) return;
    try {
      const r = await fetch(`${api}/repositories`, {
        headers: { Authorization: `Bearer ${t}` },
      });
      if (r.status === 401) {
        handleSignOut();
        return;
      }
      if (r.ok) {
        const next: Repo[] = await r.json();
        setRepos(next);
        setActive((current) =>
          current ? next.find((repo) => repo.id === current.id) ?? current : next[0]
        );
      }
    } catch {}
  }

  useEffect(() => {
    if (!token) return;
    loadRepos();
    const timer = window.setInterval(() => loadRepos(), 4000);
    return () => window.clearInterval(timer);
  }, [token]);

  async function addRepo(e: FormEvent) {
    e.preventDefault();
    if (!url.trim() || adding) return;
    setError("");
    setAdding(true);
    try {
      const r = await fetch(`${api}/repositories`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ url: url.trim() }),
      });
      if (r.ok) {
        setUrl("");
        loadRepos();
      } else {
        const body = await r.json().catch(() => null);
        setError(typeof body?.detail === "string" ? body.detail : "Enter a public URL like https://github.com/owner/repo");
      }
    } catch {
      setError("Cannot reach the API. The repository was not added.");
    } finally {
      setAdding(false);
    }
  }

  // Immutable update of the last (assistant) message. Mutating state in place
  // duplicates streamed tokens because React StrictMode runs updaters twice.
  function updateLast(fn: (m: ChatMessage) => ChatMessage) {
    setMessages((prev) => {
      if (!prev.length) return prev;
      const next = prev.slice();
      next[next.length - 1] = fn(next[next.length - 1]);
      return next;
    });
  }

  async function ask(e?: FormEvent, promptText?: string) {
    if (e) e.preventDefault();
    const query = promptText || question;
    if (!active || !query.trim() || loading) return;

    const userMsg: ChatMessage = { role: "user", content: query.trim() };
    const assistantMsg: ChatMessage = { role: "assistant", content: "", citations: [] };

    setMessages((prev) => [...prev, userMsg, assistantMsg]);
    setQuestion("");
    followRef.current = true;
    setLoading(true);

    try {
      const r = await fetch(`${api}/repositories/${active.id}/chat`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ question: query.trim() }),
      });
      if (!r.ok) {
        if (r.status === 401) {
          handleSignOut();
          setError("Your session expired. Please sign in again.");
          return;
        }
        const errJson = await r.json().catch(() => null);
        updateLast((m) => ({ ...m, content: `Error (${r.status}): ${errJson?.detail || "the API did not return an answer"}` }));
        return;
      }
      const reader = r.body?.getReader();
      if (!reader) return;
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const x = await reader.read();
        if (x.done) break;
        buffer += decoder.decode(x.value, { stream: true }).replace(/\r\n/g, "\n");
        const events = buffer.split("\n\n");
        buffer = events.pop() ?? "";
        for (const event of events) {
          const line = event.split("\n").find((l) => l.startsWith("data: "));
          if (!line) continue;
          const dataStr = line.slice(6);
          if (event.includes("event: citations")) {
            try {
              const parsed = JSON.parse(dataStr);
              updateLast((m) => ({ ...m, citations: parsed }));
            } catch {}
          } else if (event.includes("event: token")) {
            try {
              const tokenVal = JSON.parse(dataStr);
              if (typeof tokenVal === "string") updateLast((m) => ({ ...m, content: m.content + tokenVal }));
            } catch {}
          }
        }
      }
    } catch {
      updateLast((m) => ({ ...m, content: m.content ? m.content + "\n\nConnection interrupted" : "The connection to the API failed. Ask again." }));
    } finally {
      setLoading(false);
    }
  }

  function handleSignOut() {
    setToken("");
    try {
      localStorage.removeItem("reposage_token");
    } catch {}
    setRepos([]);
    setActive(undefined);
    setMessages([]);
  }

  const errorNote = error && <p className="error" role="alert">{error}</p>;

  if (!token) {
    return (
      <main className="auth">
        <div className="auth-intro">
          <p className="wordmark">RepoSage</p>
          <h1>Ask a repository, get the file and line</h1>
          <p className="lede">
            RepoSage indexes a public GitHub repository and answers questions about it, citing the lines each answer came from
          </p>
        </div>

        <Preview />

        <form onSubmit={authenticate} className="auth-form">
          <div className="tabs">
            {[false, true].map((register) => (
              <button
                key={String(register)}
                type="button"
                aria-pressed={isRegistering === register}
                onClick={() => {
                  setIsRegistering(register);
                  setError("");
                }}
              >
                {register ? "Create account" : "Sign in"}
              </button>
            ))}
          </div>

          {errorNote}

          <div className="field">
            <label htmlFor="email">Email</label>
            <input id="email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>

          <div className="field">
            <label htmlFor="password">Password</label>
            <input
              id="password"
              type="password"
              autoComplete={isRegistering ? "new-password" : "current-password"}
              aria-describedby="password-hint"
              minLength={10}
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <span id="password-hint" className="hint">At least 10 characters</span>
          </div>

          <div className="stack">
            <button className="btn primary" type="submit" disabled={loading}>
              {loading ? "Working" : isRegistering ? "Create account" : "Sign in"}
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => {
                setEmail("demo@example.com");
                setPassword("demopassword123");
                setIsRegistering(false);
              }}
            >
              Fill in demo account
            </button>
          </div>
        </form>
      </main>
    );
  }

  const ready = active?.status === "ready";
  const chunkCount = (r: Repo) => `${(r.stats?.chunks ?? 0).toLocaleString("en-US")} chunks`;

  return (
    <main className="shell">
      <aside className="sidebar">
        <p className="wordmark">RepoSage</p>

        <div className="side-group">
          <h2 className="side-label">Repositories <span>{repos.length}</span></h2>
          {repos.length === 0 && <p className="hint">None yet. Add a public GitHub URL below.</p>}
          <div className="repo-list">
            {repos.map((r) => (
              <button
                key={r.id}
                type="button"
                className="repo-row"
                aria-current={active?.id === r.id}
                disabled={loading}
                onClick={() => {
                  if (active?.id === r.id) return;
                  setActive(r);
                  setMessages([]);
                }}
              >
                <span className="repo-name">{r.name}</span>
                <span className={`repo-meta ${r.status}`}>{r.status === "ready" ? chunkCount(r) : r.status}</span>
              </button>
            ))}
          </div>
        </div>

        <form onSubmit={addRepo} className="side-group add-repo">
          <label className="side-label" htmlFor="repo-url">Add a repository</label>
          <input id="repo-url" type="text" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://github.com/owner/repo" />
          <button className="btn" type="submit" disabled={adding || !url.trim()}>{adding ? "Indexing" : "Index repository"}</button>
          {errorNote}
        </form>

        <div className="account">
          <span title={email}>{email}</span>
          <button className="text-btn" type="button" onClick={handleSignOut}>Sign out</button>
        </div>
      </aside>

      <section className="workspace">
        {!active ? (
          <div className="empty">
            <h1>No repository selected</h1>
            <p>Paste a public GitHub URL in the sidebar. Once it is indexed you can ask about its code.</p>
          </div>
        ) : (
          <>
            <header className="repo-header">
              <h1>{active.name}</h1>
              <a href={active.url} target="_blank" rel="noreferrer">{active.url.replace(/^https?:\/\//, "")}</a>
              <span className="langs">{ready ? Object.keys(active.stats?.languages ?? {}).join(", ") : active.status}</span>
              <div className="header-actions">
                <button className="text-btn" type="button" onClick={() => loadRepos()}>Refresh</button>
                {messages.length > 0 && (
                  <button className="text-btn" type="button" disabled={loading} onClick={() => setMessages([])}>Clear chat</button>
                )}
              </div>
            </header>

            <div
              className="history"
              ref={historyRef}
              onScroll={(e) => {
                const el = e.currentTarget;
                followRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
              }}
            >
              {active.status === "failed" ? (
                <div className="empty">
                  <h2>Indexing failed</h2>
                  <p>Check that the repository is public, then add the same URL again to retry.</p>
                </div>
              ) : !ready ? (
                <div className="empty">
                  <h2>Indexing {active.name}</h2>
                  <p>The files are being downloaded and split into chunks. You can ask questions as soon as this finishes.</p>
                  <button className="btn" type="button" onClick={() => loadRepos()}>Check status</button>
                </div>
              ) : messages.length === 0 ? (
                <div className="empty">
                  <h2>Ask about {active.name}</h2>
                  <p>Answers cite the files and lines they came from. Start with one of these or write your own.</p>
                  <div className="prompts">
                    {[
                      "Where is authentication implemented?",
                      "Explain the high-level architecture",
                      "Show all API route declarations",
                      "How is the database session managed?",
                    ].map((promptText) => (
                      <button key={promptText} type="button" onClick={() => ask(undefined, promptText)}>{promptText}</button>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="thread">
                  {messages.map((m, idx) => {
                    if (m.role === "user") return <h2 key={idx} className="question">{m.content}</h2>;
                    const sources = m.citations ?? [];
                    const link = (c: Citation) => sourceUrl(active.url, active.default_branch, c);
                    return (
                      <div key={idx} className="exchange">
                        {m.content ? (
                          <Answer
                            content={m.content}
                            linkFor={(n, from, to = from) => {
                              const source = sources[n - 1];
                              if (!source) return undefined;
                              // Trust narrower line numbers only when they fall inside the cited chunk.
                              const inside = from && to && from >= source.start_line && to <= source.end_line && from <= to;
                              const c = inside ? { ...source, start_line: from, end_line: to } : source;
                              return { href: link(c), label: `${c.path} ${lineRange(c)}` };
                            }}
                          />
                        ) : (
                          <p className="hint">{sources.length ? "Reading the sources" : "Searching the code"}</p>
                        )}
                        {sources.length > 0 && (
                          <aside className="sources" aria-label="Sources">
                            <h3>Sources</h3>
                            <ol>
                              {sources.map((c, n) => (
                                <li key={n}>
                                  <a href={link(c)} target="_blank" rel="noreferrer">
                                    <span className="ref">[{n + 1}]</span>
                                    <span className="source-path">
                                      {c.path.split("/").map((part, i) => <Fragment key={i}>{i > 0 && <>/<wbr /></>}{part}</Fragment>)}
                                      <span className="range">{lineRange(c)}{c.symbol ? ` ${c.symbol}` : ""}</span>
                                    </span>
                                  </a>
                                </li>
                              ))}
                            </ol>
                          </aside>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <form onSubmit={ask} className="composer">
              <input
                type="text"
                aria-label={`Question about ${active.name}`}
                disabled={!ready || loading}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder={ready ? `Ask about ${active.name}` : "Available once indexing finishes"}
              />
              <button className="btn primary" disabled={!ready || loading || !question.trim()} type="submit">
                {loading ? "Answering" : "Ask"}
              </button>
            </form>
          </>
        )}
      </section>
    </main>
  );
}
