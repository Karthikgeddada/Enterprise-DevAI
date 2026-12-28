import { useQuota } from "../api/hooks";

/** Free-tier limit tracker. Server reads OpenRouter's key endpoint (60s
 *  cache) — only the counts ever reach the browser, never the key. */
export default function QuotaRing() {
  const { data } = useQuota();
  if (!data) return null;
  const { available, used, limit, remaining } = data;
  const pct = available && limit && used != null ? Math.min(100, Math.round((used / limit) * 100)) : null;

  return (
    <div title={available ? `${remaining} free requests left today` : "Free-tier counter unavailable"} className="flex items-center gap-2 text-xs text-slate-400">
      <div className="relative h-8 w-8">
        <svg viewBox="0 0 36 36" className="h-8 w-8 -rotate-90">
          <circle cx="18" cy="18" r="15.5" fill="none" stroke="currentColor" className="text-surface-3" stroke-width="3.5" />
          {pct != null && (
            <circle
              cx="18" cy="18" r="15.5" fill="none" stroke="currentColor" stroke-width="3.5"
              className={pct > 80 ? "text-err" : pct > 50 ? "text-warn" : "text-ok"}
              stroke-dasharray={`${(pct / 100) * 97.4} 97.4`}
              stroke-linecap="round"
            />
          )}
        </svg>
        {available && remaining != null && (
          <span className="absolute inset-0 grid place-items-center text-[9px] text-slate-300">{remaining}</span>
        )}
      </div>
      <span className="hidden sm:inline">
        {available ? "free req left" : "quota n/a"}
      </span>
    </div>
  );
}
