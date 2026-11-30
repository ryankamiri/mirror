"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { agentHref } from "@/lib/markdown";
import {
  ending,
  finalText,
  reasoningLevel,
  reasoningText,
  runHref,
  statusLabels,
  stepText,
  summary,
  type Summary,
  type Trace,
  type Turn,
} from "@/lib/trace";

async function get<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, { cache: "no-store", signal });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Could not load traces.");
  return data;
}
function Prose({ text }: { text: string }) {
  return (
    <Markdown remarkPlugins={[remarkGfm]} disallowedElements={["img"]} skipHtml>
      {text}
    </Markdown>
  );
}
function Message({
  turn,
  index,
  trace,
}: {
  turn: Turn;
  index: number;
  trace: Trace;
}) {
  const side = turn.agent === trace.config.agents[1].name ? "b" : "a";
  const reason = ending(turn);
  const steps = (turn.steps || []).map(stepText).filter(Boolean);
  const thoughts = reasoningText(turn.reasoning || turn.reasoning_content);
  const content = finalText(turn);
  const name =
    turn.agent?.toLowerCase() === side ? "" : `${turn.agent || side} · `;
  return (
    <article
      className={`message ${side}`}
      aria-label={`${side.toUpperCase()} turn ${turn.turn ?? index + 1}`}
    >
      <div className="message-label">
        <span className="avatar">{side.toUpperCase()}</span>
        <span>
          {name}Turn {turn.turn ?? index + 1}
        </span>
      </div>
      {reason === null &&
        (steps.length || thoughts ? (
          <details className="reasoning">
            <summary title="Elapsed model response time, when recorded">
              {typeof turn.elapsed_seconds === "number"
                ? `Worked for ${Math.round(turn.elapsed_seconds)}s`
                : "Reasoning"}
            </summary>
            <div className="reasoning-body content">
              {steps.length ? (
                steps.map((text, i) => (
                  <section className="reasoning-step" key={i}>
                    <span className="step-label">Step {i + 1}</span>
                    <Prose text={text} />
                  </section>
                ))
              ) : (
                <Prose text={thoughts} />
              )}
            </div>
          </details>
        ) : (
          <div className="unavailable">Reasoning not recorded</div>
        ))}
      {reason !== null ? (
        <div className="ended">
          <strong>Conversation ended by {side.toUpperCase()}</strong>
          <p>{reason}</p>
        </div>
      ) : (
        <div className="content final-reply">
          {content ? (
            <Prose text={content} />
          ) : (
            <span className="blank">
              {turn.status === "reasoning"
                ? "No final message yet"
                : "Empty reply"}
            </span>
          )}
        </div>
      )}
    </article>
  );
}

export default function TraceViewer({
  runId,
  demoMode = false,
}: {
  runId?: string;
  demoMode?: boolean;
}) {
  const router = useRouter();
  const [runs, setRuns] = useState<Summary[]>([]),
    [run, setRun] = useState<Trace | null>(null);
  const [query, setQuery] = useState(""),
    [unreadable, setUnreadable] = useState(0),
    [storage, setStorage] = useState("local");
  const [listError, setListError] = useState(""),
    [traceError, setTraceError] = useState("");
  const [refresh, setRefresh] = useState(0),
    [sidebar, setSidebar] = useState(false),
    [copied, setCopied] = useState(false),
    [copiedAgent, setCopiedAgent] = useState(false);
  useEffect(() => {
    if (!runId && location.hash) {
      const hash = location.hash.slice(1);
      router.replace(
        runHref(
          decodeURIComponent(hash.startsWith("demo:") ? hash.slice(5) : hash),
          hash.startsWith("demo:"),
        ),
      );
    }
  }, [runId, router]);
  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      try {
        if (demoMode) {
          const data = await get<Trace[]>("/api/demos", controller.signal);
          setRuns(data.map((d) => summary(d.id!, d)));
          setUnreadable(0);
          if (!runId && data[0]) router.replace(runHref(data[0].id!, true));
        } else {
          const data = await get<{
            runs: Summary[];
            unreadable: string[];
            storage: string;
          }>("/api/runs", controller.signal);
          setRuns(data.runs);
          setUnreadable(data.unreadable.length);
          setStorage(data.storage);
          if (!runId && data.runs[0]) router.replace(runHref(data.runs[0].id));
        }
        setListError("");
      } catch (error) {
        if (!controller.signal.aborted) setListError((error as Error).message);
      }
    };
    void load();
    return () => {
      controller.abort();
    };
  }, [demoMode, runId, refresh, router]);
  useEffect(() => {
    setRun(null);
    setTraceError("");
    setCopied(false);
    setCopiedAgent(false);
    setSidebar(false);
  }, [runId, demoMode]);
  useEffect(() => {
    if (!runId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const schedule = () => {
      timer = setTimeout(() => {
        if (document.hidden) schedule();
        else void load();
      }, 15000);
    };
    const load = async () => {
      try {
        let data: Trace;
        if (demoMode) {
          const all = await get<Trace[]>("/api/demos", controller.signal);
          const found = all.find((d) => d.id === runId);
          if (!found) throw new Error("Demo trace not found.");
          data = found;
        } else
          data = await get<Trace>(
            `/api/runs/${runId.split("/").map(encodeURIComponent).join("/")}`,
            controller.signal,
          );
        setRun((previous) =>
          JSON.stringify(previous) === JSON.stringify(data) ? previous : data,
        );
        setTraceError("");
        if (!demoMode && !controller.signal.aborted && ["pending", "running"].includes(data.status)) schedule();
      } catch (error) {
        if (!controller.signal.aborted) setTraceError((error as Error).message);
      }
    };
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [runId, demoMode, refresh]);
  useEffect(() => {
    document.body.classList.toggle("sidebar-open", sidebar);
    return () => document.body.classList.remove("sidebar-open");
  }, [sidebar]);
  const endAgent =
    run?.ended_by ||
    [...(run?.turns || [])].reverse().find((t) => ending(t) !== null)?.agent;
  const endSide = endAgent === run?.config.agents[1].name ? "B" : "A";
  const status = run
    ? run.status === "end_conversation"
      ? `Ended by ${endSide}`
      : statusLabels[run.status] || run.status
    : "Ready";
  const title = run?.title || runId?.replace(/\.json$/, "") || "Mirror";
  const filtered = runs.filter((r) =>
    `${r.title} ${r.agents.map((a) => a.model).join(" ")}`
      .toLowerCase()
      .includes(query.toLowerCase()),
  );
  async function copyLink(agent = false) {
    try {
      const url = agent && runId
        ? new URL(agentHref(runId, demoMode), location.origin).href
        : location.href;
      await navigator.clipboard.writeText(url);
      setCopied(!agent);
      setCopiedAgent(agent);
    } catch {
      setTraceError(
        "Could not copy the link. Copy the address from your browser instead.",
      );
    }
  }
  return (
    <>
      <aside id="sidebar">
        <div className="brand">
          <span className="mirror-icon">◒</span> mirror{" "}
          <span className="brand-tag">traces</span>
          <button
            id="close-sidebar"
            className="icon-button"
            aria-label="Close sidebar"
            onClick={() => setSidebar(false)}
          >
            ×
          </button>
        </div>
        <div className="search-wrap">
          <span aria-hidden="true">⌕</span>
          <input
            placeholder="Search runs"
            aria-label="Search runs"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <div className="list-heading">
          <span>
            {demoMode ? "Demo traces" : "Conversations"} · {listError ? "unavailable" : runs.length}
          </span>
          <button
            className="icon-button"
            aria-label="Refresh runs"
            title="Refresh runs"
            onClick={() => setRefresh((n) => n + 1)}
          >
            ↻
          </button>
        </div>
        <nav aria-label="Conversation runs">
          {filtered.map((r) => (
            <Link
              className="run-button"
              aria-current={r.id === runId ? "true" : undefined}
              key={r.id}
              href={runHref(r.id, demoMode)}
            >
              <span className="run-title">{r.title}</span>
              <span className="run-subtitle">
                {r.turns} turns · {statusLabels[r.status] || r.status}
              </span>
            </Link>
          ))}
          {!filtered.length && (
            <p className="unavailable no-runs">
              {listError ? "Run list temporarily unavailable." : query ? "No matching conversations." : "No runs yet."}
            </p>
          )}
        </nav>
        {unreadable > 0 && (
          <div id="list-note" role="status">
            {unreadable} unreadable JSON file(s) skipped
          </div>
        )}
        <footer>
          <span className="local-dot" />
          {storage === "local" ? "Local workspace" : "Shared traces"}
          <Link href={demoMode ? "/" : "/demos"}>
            {demoMode ? "Back to my runs" : "Explore demos"}
          </Link>
        </footer>
      </aside>
      <div id="overlay" onClick={() => setSidebar(false)} />
      <main key={runId || "home"}>
        <header>
          <button
            id="open-sidebar"
            className="icon-button"
            aria-label="Open sidebar"
            onClick={() => setSidebar(true)}
          >
            ☰
          </button>
          <div>
            <span className="eyebrow">CONVERSATION TRACE</span>
            <h1>{title}</h1>
          </div>
          <div className="header-actions">
            {run && (
              <button className="copy-link" onClick={() => copyLink()}>
                {copied ? "Copied" : "Copy link"}
              </button>
            )}
            {run && runId && (
              <button className="copy-link" onClick={() => copyLink(true)}
                title="Copy a Markdown transcript link that agents can read without JavaScript">
                {copiedAgent ? "Agent link copied" : "Copy agent link"}
              </button>
            )}
            <span className="status">{status}</span>
          </div>
        </header>
        {run && (
          <>
            <section id="metadata" aria-label="Run details">
              {run.config.agents.map((a, i) => (
                <div className="model-info" key={a.name}>
                  <span className="model-label">
                    {i ? "B · user side" : "A · assistant side"}
                  </span>
                  <span className="model-name">{a.model}</span>
                  <span className="model-reasoning">
                    Reasoning: {reasoningLevel(a)}
                  </span>
                </div>
              ))}
              <div className="run-settings">
                <span>
                  End conversation tool{" "}
                  <strong>
                    {run.config.end_conversation_tool ? "On" : "Off"}
                  </strong>
                </span>
                <span>
                  <strong>{run.turns.length}</strong> /{" "}
                  {run.config.max_turns ?? "—"} turns
                </span>
              </div>
            </section>
            {demoMode && (
              <div id="demo-banner">
                Demo trace · Illustrative data for exploring the viewer. No
                model API was called.
              </div>
            )}
            <section
              id="conversation"
              aria-label="Conversation messages"
              aria-live="polite"
            >
              {run.config.initial_message && (
                <details className="reasoning">
                  <summary>Initial prompt</summary>
                  <div className="reasoning-body seed">
                    {run.config.initial_message}
                  </div>
                </details>
              )}
              {run.turns.map((turn, index) => (
                <Message
                  key={`${runId}-${index}`}
                  turn={turn}
                  index={index}
                  trace={run}
                />
              ))}
              {run.status === "end_conversation" &&
                !run.turns.some((t) => ending(t) !== null) && (
                  <div className="ended">
                    <strong>Conversation ended by {endSide}</strong>
                    <p>{run.reason || "No reason recorded."}</p>
                  </div>
                )}
            </section>
            {run.status !== "end_conversation" && (
              <div id="bottom-note">
                {run.status === "max_turns"
                  ? "Turn limit reached"
                  : run.status === "running"
                    ? "Conversation in progress"
                    : statusLabels[run.status] || "End of trace"}
                <span>
                  {run.status === "max_turns"
                    ? `${run.turns.length} / ${run.config.max_turns} participant turns`
                    : "Only final tool messages are relayed between models."}
                </span>
              </div>
            )}
          </>
        )}
        {!run && !runId && (
          <div id="empty">
            <div className="empty-icon">◒</div>
            <h2>A conversation, reflected.</h2>
            <p>
              Select a trace to follow two models in conversation.
              <br />
              Final replies up front. Reasoning a click away.
            </p>
            <Link className="primary" href="/demos">
              Explore demo traces
            </Link>
            <span className="empty-note">
              Your JSON runs appear here automatically.
            </span>
          </div>
        )}
        {!run && runId && !traceError && (
          <div className="loading" role="status">
            Loading trace…
          </div>
        )}
        {(traceError || listError || run?.error) && (
          <div id="error" role="alert">
            {traceError ||
              listError ||
              `${run?.error?.type || "Error"}: ${run?.error?.message || "Run could not continue."}`}
          </div>
        )}
      </main>
    </>
  );
}
