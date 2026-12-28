import { useState } from "react";
import { useProviders } from "../api/hooks";
import type { RunStatus } from "../api/types";
import { cx } from "../lib/cx";

interface Props {
  currentRunId: string | null;
  status: RunStatus | null;
  onStart: (prompt: string, provider: string, modelTier: string | null, baseRunId: string | null) => void;
  starting: boolean;
  hasFiles: boolean;
}

const STATUS_LABELS: Record<string, string> = {
  starting: "Starting",
  analyzing_requirements: "Analyzing requirements",
  designing_architecture: "Designing architecture",
  generating_code: "Generating code",
  reviewing: "Reviewing",
  debugging: "Debugging",
  testing: "Writing tests",
  documenting: "Writing docs",
  completed: "Completed",
  failed: "Failed",
};

export function statusLabel(s: string | null | undefined): string {
  if (!s) return "Idle";
  return STATUS_LABELS[s] ?? s;
}

export default function GeneratePanel({ currentRunId, status, onStart, starting, hasFiles }: Props) {
  const [prompt, setPrompt] = useState("");
  const [provider, setProvider] = useState("auto");
  const [tier, setTier] = useState("");
  const { data } = useProviders();
  const running = status != null && !["completed", "failed"].includes(status);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim()) return;
    onStart(prompt.trim(), provider === "auto" ? "" : provider, tier || null, hasFiles ? currentRunId : null);
  };

  return (
    <form className="panel flex flex-col gap-3 p-4" onSubmit={submit}>
      <div>
        <label className="label" htmlFor="prompt">What should the team build?</label>
        <textarea
          id="prompt" rows={3} className="input resize-y" required minLength={10}
          placeholder="Build a CLI todo app in Python with JSON storage and tests"
          value={prompt} onChange={(e) => setPrompt(e.target.value)}
        />
        <p className="mt-1 text-[11px] text-slate-500">
          A build costs 6-7 LLM requests — prompts under 10 characters are rejected.
        </p>
      </div>

      <div className="flex flex-wrap gap-3">
        <div className="min-w-[10rem] flex-1">
          <label className="label" htmlFor="provider">Provider</label>
          <select id="provider" className="input" value={provider} onChange={(e) => setProvider(e.target.value)}>
            {(data?.choices ?? [{ id: "auto", label: "Auto" }]).map((c) => (
              <option key={c.id} value={c.id}>{c.label}</option>
            ))}
          </select>
        </div>
        <div className="min-w-[8rem]">
          <label className="label" htmlFor="tier">Model tier</label>
          <select id="tier" className="input" value={tier} onChange={(e) => setTier(e.target.value)}>
            <option value="">Default</option>
            <option value="free">Free</option>
            <option value="premium">Premium</option>
          </select>
        </div>
      </div>

      <div className="flex items-center gap-3">
        <button type="submit" className="btn-primary" disabled={starting || running || prompt.trim().length < 10}>
          {starting || running ? "Building…" : hasFiles ? "Continue development" : "Generate project"}
        </button>
        {status && (
          <span className={cx("text-xs", status === "completed" && "text-ok", status === "failed" && "text-err", !["completed", "failed"].includes(status) && "text-slate-400")}>
            {statusLabel(status)}
          </span>
        )}
      </div>
      {hasFiles && !running && (
        <p className="text-[11px] text-slate-500">
          Next build continues from this project's current files (your editor edits are included).
        </p>
      )}
    </form>
  );
}
