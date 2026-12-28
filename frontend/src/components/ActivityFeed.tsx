import { useEffect, useRef } from "react";
import type { ActivityEvent, RunState } from "../api/types";

function EventRow({ ev }: { ev: ActivityEvent }) {
  if (ev.type === "thought") {
    return (
      <div className="flex gap-2 py-1 text-sm text-slate-300">
        <span className="select-none text-brand">❯</span>
        <span className="whitespace-pre-wrap break-words">{ev.text}</span>
      </div>
    );
  }
  if (ev.type === "file") {
    return (
      <div className="py-1 font-mono text-xs text-ok">
        {ev.action === "edited" ? "✎ edited" : "+ created"} {ev.path}
      </div>
    );
  }
  // tool
  const color = ev.status === "failed" ? "text-err" : ev.status === "running" ? "text-warn" : "text-ok";
  const mark = ev.status === "failed" ? "✕" : ev.status === "running" ? "… " : "✓";
  return (
    <div className="py-1 font-mono text-xs">
      <span className={color}>{mark}</span> {ev.label}
      {ev.detail && <span className="ml-1 text-slate-500">— {ev.detail}</span>}
    </div>
  );
}

/** Genie-style live feed: thoughts, file events, tool rows with spinners. */
export default function ActivityFeed({ state }: { state: RunState | null }) {
  const feedRef = useRef<HTMLDivElement>(null);
  const events = state?.activity ?? [];

  useEffect(() => {
    const el = feedRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [events.length, state?.logs.length]);

  return (
    <div className="panel flex min-h-0 flex-1 flex-col">
      <div className="border-b border-surface-3 px-4 py-2 text-xs uppercase tracking-wide text-slate-400">
        Agent activity
      </div>
      <div ref={feedRef} className="min-h-0 flex-1 overflow-y-auto px-4 py-2 font-mono">
        {events.length === 0 && (
          <p className="py-8 text-center text-sm text-slate-500">
            The live agent feed appears here once a run starts.
          </p>
        )}
        {events.map((ev, i) => (
          <EventRow key={`${ev.ts}-${i}`} ev={ev} />
        ))}
        {state?.failure_message && (
          <div className="mt-2 rounded border border-err/40 bg-err/10 px-3 py-2 text-sm text-err">
            {state.failure_message}
          </div>
        )}
      </div>
    </div>
  );
}
