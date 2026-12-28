import { useEffect, useState } from "react";
import { apiJson } from "../api/client";
import type { Scorecard } from "../api/types";

const CHECK_LABELS: Record<string, string> = {
  readme: "README",
  architecture_doc: "Architecture doc",
  architecture_diagram: "Mermaid diagram",
  tests: "Tests",
};

/** Post-run scorecard: files/lines/languages, quality checks, duration. */
export default function ScorecardModal({ runId, onClose }: { runId: string; onClose: () => void }) {
  const [card, setCard] = useState<Scorecard | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    apiJson<Scorecard>(`/scorecard/${runId}`)
      .then((c) => live && setCard(c))
      .catch((e) => live && setError(e instanceof Error ? e.message : String(e)));
    return () => { live = false; };
  }, [runId]);

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/60 p-4" onClick={onClose}>
      <div className="panel max-h-[85vh] w-full max-w-lg overflow-y-auto p-5" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-base font-semibold">Scorecard</h2>
          <button className="btn-ghost" onClick={onClose}>✕</button>
        </div>
        {error && <p className="text-sm text-err">{error}</p>}
        {!card && !error && <p className="text-sm text-slate-400">Computing…</p>}
        {card && (
          <div className="space-y-4 text-sm">
            <div className="grid grid-cols-3 gap-2 text-center">
              <div className="rounded bg-surface-2 p-3">
                <div className="text-xl font-semibold">{card.total_files ?? "—"}</div>
                <div className="text-[11px] text-slate-400">files</div>
              </div>
              <div className="rounded bg-surface-2 p-3">
                <div className="text-xl font-semibold">{card.total_lines ?? "—"}</div>
                <div className="text-[11px] text-slate-400">lines</div>
              </div>
              <div className="rounded bg-surface-2 p-3">
                <div className="text-xl font-semibold">
                  {card.duration_seconds != null ? `${card.duration_seconds}s` : "—"}
                </div>
                <div className="text-[11px] text-slate-400">build time</div>
              </div>
            </div>
            {card.checks && (
              <ul className="space-y-1">
                {Object.entries(card.checks).map(([k, ok]) => (
                  <li key={k} className={ok ? "text-ok" : "text-slate-500"}>
                    {ok ? "✓" : "—"} {CHECK_LABELS[k] ?? k}
                  </li>
                ))}
              </ul>
            )}
            {card.languages && (
              <div>
                <div className="label">Languages</div>
                <ul className="space-y-0.5 font-mono text-xs">
                  {Object.entries(card.languages).map(([lang, d]) => (
                    <li key={lang} className="flex justify-between text-slate-300">
                      <span>.{lang}</span>
                      <span>{d.files} file(s), {d.lines} line(s)</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
