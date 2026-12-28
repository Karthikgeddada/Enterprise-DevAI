import { useEffect, useState } from "react";
import { authEnabled, onSession, signIn, signOut } from "../auth/supabase";
import type { Session } from "@supabase/supabase-js";
import QuotaRing from "./QuotaRing";
import { cx } from "../lib/cx";

interface Props {
  view: "workspace" | "dashboard";
  onSwitchView: (v: "workspace" | "dashboard") => void;
  onOpenExport: () => void;
  onDownload: (format: "zip" | "vscode") => void;
  canDownload: boolean;
}

export default function TopBar({ view, onSwitchView, onOpenExport, onDownload, canDownload }: Props) {
  const [session, setSession] = useState<Session | null>(null);
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => onSession(setSession), []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await signIn(email);
      setSent(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <header className="flex h-12 shrink-0 items-center gap-3 border-b border-surface-3 bg-surface-1 px-4">
      <div className="flex items-center gap-2 font-semibold">
        <span className="grid h-6 w-6 place-items-center rounded bg-brand text-xs text-white">D</span>
        DevTeam AI
      </div>

      <nav className="ml-2 flex gap-1 text-sm">
        <button className={cx("btn-ghost", view === "workspace" && "!bg-surface-3")} onClick={() => onSwitchView("workspace")}>
          Workspace
        </button>
        <button className={cx("btn-ghost", view === "dashboard" && "!bg-surface-3")} onClick={() => onSwitchView("dashboard")}>
          Dashboard
        </button>
      </nav>

      <div className="ml-auto flex items-center gap-3">
        {canDownload && (
          <>
            <button className="btn-ghost" onClick={() => onDownload("zip")}>Download ZIP</button>
            <button className="btn-ghost" onClick={() => onDownload("vscode")}>VS Code bundle</button>
            <button className="btn-ghost" onClick={onOpenExport}>Export to GitHub</button>
          </>
        )}
        <QuotaRing />

        {authEnabled ? (
          session ? (
            <div className="flex items-center gap-2 text-xs text-slate-400">
              <span className="max-w-[14rem] truncate">{session.user?.email ?? "signed in"}</span>
              <button className="btn-ghost" onClick={() => void signOut()}>Sign out</button>
            </div>
          ) : sent ? (
            <span className="text-xs text-ok">Magic link sent — check your inbox</span>
          ) : (
            <form className="flex items-center gap-2" onSubmit={submit}>
              <input
                className="input !w-44 !py-1" type="email" required placeholder="you@example.com"
                value={email} onChange={(e) => setEmail(e.target.value)}
              />
              <button className="btn-primary" disabled={busy}>{busy ? "Sending…" : "Sign in"}</button>
            </form>
          )
        ) : null}
        {error && <span className="text-xs text-err">{error}</span>}
      </div>
    </header>
  );
}
