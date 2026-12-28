import { useState } from "react";
import { api } from "../api/client";
import { cx } from "../lib/cx";

interface Props {
  runId: string;
  onClose: () => void;
  onDone: (msg: string) => void;
}

/** GitHub export: the user's own PAT (never a server token — Phase 1, D9)
 *  goes straight into the POST body over the wire. */
export default function ExportDialog({ runId, onClose, onDone }: Props) {
  const [repoName, setRepoName] = useState("");
  const [token, setToken] = useState("");
  const [mode, setMode] = useState("new"); // "new" | "pr"
  const [target, setTarget] = useState(""); // pr mode: owner/name
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const res = await api("/export/github", {
        method: "POST",
        body: JSON.stringify({
          run_id: runId,
          repo_name: repoName || null,
          token: token || null,
          mode: mode === "pr" ? "pr" : null,
        }),
      });
      const data = (await res.json()) as { repo_name?: string; repo_url?: string; pr_url?: string };
      onDone(`Exported to GitHub: ${data.repo_url ?? data.pr_url ?? data.repo_name ?? "done"}`);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/60 p-4" onClick={onClose}>
      <form className="panel w-full max-w-md space-y-4 p-5" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold">Export to GitHub</h2>
          <button type="button" className="btn-ghost" onClick={onClose}>✕</button>
        </div>

        <div className="flex gap-2 text-xs">
          <button type="button" className={cx("btn-ghost", mode === "new" && "!bg-surface-3")}
                  onClick={() => setMode("new")}>New public repo</button>
          <button type="button" className={cx("btn-ghost", mode === "pr" && "!bg-surface-3")}
                  onClick={() => setMode("pr")}>Pull request</button>
        </div>

        {mode === "new" ? (
          <div>
            <label className="label" htmlFor="repoName">Repository name</label>
            <input id="repoName" className="input" placeholder="my-generated-project"
                   value={repoName} onChange={(e) => setRepoName(e.target.value)} />
          </div>
        ) : (
          <div>
            <label className="label" htmlFor="target">Existing repo (owner/name)</label>
            <input id="target" className="input" placeholder="octocat/my-repo"
                   value={target} onChange={(e) => setTarget(e.target.value)} required />
            <p className="mt-1 text-[11px] text-slate-500">Opens a PR against the default branch.</p>
          </div>
        )}

        <div>
          <label className="label" htmlFor="pat">Your GitHub personal access token</label>
          <input id="pat" type="password" className="input font-mono" required
                 placeholder="ghp_… (repo scope)" value={token} onChange={(e) => setToken(e.target.value)} />
          <p className="mt-1 text-[11px] text-slate-500">
            Sent once in the request body, never stored, never logged. The server's own
            GitHub credentials are never used for your exports.
          </p>
        </div>

        {error && <p className="text-sm text-err">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-ghost" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn-primary" disabled={busy || !token}>
            {busy ? "Exporting…" : "Export"}
          </button>
        </div>
      </form>
    </div>
  );
}
