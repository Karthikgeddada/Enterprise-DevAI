import { useEffect, useState } from "react";
import { apiJson } from "../api/client";
import type { DiffResponse } from "../api/types";

const CHANGE_STYLE: Record<string, string> = {
  added: "bg-ok/15 text-ok",
  removed: "bg-err/15 text-err",
  modified: "bg-brand/15 text-brand",
};

function DiffBody({ diff }: { diff: string }) {
  return (
    <pre className="overflow-x-auto rounded bg-surface-0 p-3 font-mono text-[11px] leading-5">
      {diff.split("\n").map((ln, i) => (
        <div key={i} className={
          ln.startsWith("+++") || ln.startsWith("---") || ln.startsWith("@@")
            ? "text-slate-500"
            : ln.startsWith("+")
              ? "text-ok bg-ok/10"
              : ln.startsWith("-")
                ? "text-err bg-err/10"
                : "text-slate-300"
        }>
          {ln || " "}
        </div>
      ))}
    </pre>
  );
}

/** Shows what a continue-run changed vs its base project (GET /diff). */
export default function DiffModal({ runId, onClose }: { runId: string; onClose: () => void }) {
  const [data, setData] = useState<DiffResponse | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    apiJson<DiffResponse>(`/diff/${runId}`)
      .then((d) => live && setData(d))
      .catch((e) => live && setError(e instanceof Error ? e.message : String(e)));
    return () => { live = false; };
  }, [runId]);

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/60 p-4" onClick={onClose}>
      <div className="panel flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden p-5" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-base font-semibold">
            Changes vs base run
            {data && (
              <span className="ml-2 font-mono text-xs text-slate-400">
                {data.summary.additions}+ / {data.summary.deletions}− across {data.summary.files_changed} file(s)
              </span>
            )}
          </h2>
          <button className="btn-ghost" onClick={onClose}>✕</button>
        </div>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1">
          {error && <p className="text-sm text-err">{error}</p>}
          {!data && !error && <p className="text-sm text-slate-400">Computing diff…</p>}
          {data?.files.map((f) => (
            <div key={f.path}>
              <div className="mb-1 flex items-center gap-2">
                <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${CHANGE_STYLE[f.change]}`}>
                  {f.change}
                </span>
                <span className="font-mono text-xs text-slate-300">{f.path}</span>
                <span className="ml-auto font-mono text-[10px] text-slate-500">
                  +{f.additions} −{f.deletions}
                </span>
              </div>
              <DiffBody diff={f.diff} />
            </div>
          ))}
          {data && data.files.length === 0 && (
            <p className="text-sm text-slate-400">No file changes detected against the base run.</p>
          )}
        </div>
      </div>
    </div>
  );
}
