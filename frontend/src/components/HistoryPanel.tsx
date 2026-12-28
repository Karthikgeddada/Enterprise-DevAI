import { useRuns } from "../api/hooks";
import { cx } from "../lib/cx";

interface Props {
  onOpen: (runId: string) => void;
  onClose: () => void;
  currentRunId: string | null;
}

/** Run history (scoped to the signed-in user by the backend). */
export default function HistoryPanel({ onOpen, onClose, currentRunId }: Props) {
  const { data, isLoading } = useRuns();
  const runs = data?.runs ?? [];

  return (
    <div className="absolute inset-y-0 left-16 z-20 w-80 border-r border-surface-3 bg-surface-1 p-3 shadow-xl">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-xs uppercase tracking-wide text-slate-400">Run history</span>
        <button className="btn-ghost !px-2 !py-0.5" onClick={onClose}>✕</button>
      </div>
      <div className="space-y-1 overflow-y-auto">
        {isLoading && <p className="text-xs text-slate-500">Loading…</p>}
        {!isLoading && runs.length === 0 && (
          <p className="text-xs text-slate-500">No runs yet — generate your first project.</p>
        )}
        {runs.map((r) => (
          <button
            key={r.run_id}
            onClick={() => onOpen(r.run_id)}
            className={cx("w-full rounded-md p-2 text-left text-xs",
                          r.run_id === currentRunId ? "bg-surface-3" : "hover:bg-surface-2")}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="truncate font-mono text-[11px] text-slate-400">{r.run_id}</span>
              <span className={cx("shrink-0 rounded px-1.5 py-0.5 text-[10px]",
                r.status === "completed" && "bg-ok/15 text-ok",
                r.status === "failed" && "bg-err/15 text-err",
                r.status !== "completed" && r.status !== "failed" && "bg-surface-3 text-slate-300")}>
                {r.status}
              </span>
            </div>
            <p className="mt-1 line-clamp-2 text-slate-300">{r.prompt}</p>
          </button>
        ))}
      </div>
    </div>
  );
}
