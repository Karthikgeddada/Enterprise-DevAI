import { useRuns, useStats } from "../api/hooks";
import { cx } from "../lib/cx";

function fmt(n: number | null | undefined, digits = 1): string {
  return n == null ? "—" : n.toFixed(digits).replace(/\.0$/, "");
}

/** Ops dashboard: status counts, failure causes, build averages, languages
 *  and the run history — all scoped to the signed-in user by the backend. */
export default function DashboardPage() {
  const stats = useStats();
  const runs = useRuns();
  const s = stats.data;
  const statusCounts = Object.entries(s?.runs.by_status ?? {});
  const causes = Object.entries(s?.runs.failure_causes ?? {});
  const langs = Object.entries(s?.languages ?? {});

  return (
    <div className="mx-auto max-w-5xl space-y-4 p-6">
      <h1 className="text-lg font-semibold">Workspace dashboard</h1>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[
          { label: "total runs", value: s?.runs.total ?? 0 },
          { label: "avg build (s)", value: fmt(s?.builds.avg_duration_seconds) },
          { label: "avg files", value: fmt(s?.builds.avg_files, 0) },
          { label: "self-heals", value: s?.builds.self_heals_total ?? 0 },
        ].map((c) => (
          <div key={c.label} className="panel p-4 text-center">
            <div className="text-2xl font-semibold">{c.value}</div>
            <div className="text-[11px] uppercase tracking-wide text-slate-400">{c.label}</div>
          </div>
        ))}
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <div className="panel p-4">
          <h2 className="label">Runs by status</h2>
          {statusCounts.length === 0 && <p className="text-xs text-slate-500">No data yet.</p>}
          <ul className="space-y-1 text-sm">
            {statusCounts.map(([st, n]) => (
              <li key={st} className="flex items-center gap-2">
                <span className={cx("w-28 shrink-0 font-mono text-xs",
                  st === "completed" && "text-ok", st === "failed" && "text-err",
                  !["completed", "failed"].includes(st) && "text-slate-400")}>
                  {st}
                </span>
                <div className="h-2 flex-1 overflow-hidden rounded bg-surface-2">
                  <div className={cx("h-full rounded",
                      st === "completed" && "bg-ok", st === "failed" && "bg-err",
                      !["completed", "failed"].includes(st) && "bg-brand")}
                      style={{ width: `${Math.max(4, (n / Math.max(1, s?.runs.total ?? 1)) * 100)}%` }} />
                </div>
                <span className="w-8 text-right text-xs text-slate-400">{n}</span>
              </li>
            ))}
          </ul>
        </div>

        <div className="panel p-4">
          <h2 className="label">Failure causes</h2>
          {causes.length === 0 && <p className="text-xs text-slate-500">No failures recorded.</p>}
          <ul className="space-y-1 text-sm text-err">
            {causes.map(([c, n]) => <li key={c} className="flex justify-between">{c}<span>{n}</span></li>)}
          </ul>
          <h2 className="label mt-4">Top languages</h2>
          {langs.length === 0 && <p className="text-xs text-slate-500">No files yet.</p>}
          <ul className="space-y-0.5 font-mono text-xs text-slate-300">
            {langs.map(([l, d]) => <li key={l} className="flex justify-between">.{l}<span>{d.lines} ln</span></li>)}
          </ul>
        </div>
      </div>

      <div className="panel p-4">
        <h2 className="label">Recent runs</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="text-slate-400">
                <th className="py-1 pr-4">run</th><th className="py-1 pr-4">status</th>
                <th className="py-1 pr-4">files</th><th className="py-1">prompt</th>
              </tr>
            </thead>
            <tbody>
              {(runs.data?.runs ?? []).map((r) => (
                <tr key={r.run_id} className="border-t border-surface-2">
                  <td className="py-1.5 pr-4 font-mono text-slate-400">{r.run_id}</td>
                  <td className={cx("py-1.5 pr-4", r.status === "completed" && "text-ok", r.status === "failed" && "text-err", !["completed", "failed"].includes(r.status) && "text-slate-300")}>{r.status}</td>
                  <td className="py-1.5 pr-4">{r.file_count ?? "—"}</td>
                  <td className="max-w-md truncate py-1.5 text-slate-300">{r.prompt}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {(runs.data?.runs ?? []).length === 0 && (
            <p className="py-3 text-center text-xs text-slate-500">No runs yet.</p>
          )}
        </div>
      </div>
    </div>
  );
}
