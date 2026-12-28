import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { apiJson } from "./api/client";
import { streamRun, startRun } from "./api/sse";
import type { ProjectFile, RunState } from "./api/types";
import TopBar from "./components/TopBar";
import GeneratePanel, { statusLabel } from "./components/GeneratePanel";
import ActivityFeed from "./components/ActivityFeed";
import ExplorerPanel from "./components/ExplorerPanel";
import EditorPane from "./components/EditorPane";
import HistoryPanel from "./components/HistoryPanel";
import ScorecardModal from "./components/ScorecardModal";
import DiffModal from "./components/DiffModal";
import ExportDialog from "./components/ExportDialog";
import DashboardPage from "./components/DashboardPage";
import { downloadProject } from "./lib/download";

type View = "workspace" | "dashboard";

export default function App() {
  const qc = useQueryClient();
  const [view, setView] = useState<View>("workspace");
  const [runId, setRunId] = useState<string | null>(null);
  const [state, setState] = useState<RunState | null>(null);
  const [files, setFiles] = useState<ProjectFile[]>([]);
  const [activePath, setActivePath] = useState<string | null>(null);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [starting, setStarting] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [showExport, setShowExport] = useState(false);
  const [showScorecard, setShowScorecard] = useState<string | null>(null);
  const [showDiff, setShowDiff] = useState<string | null>(null);
  const [toast, setToast] = useState("");
  const [error, setError] = useState("");
  const abortRef = useRef<AbortController | null>(null);
  const filesRef = useRef<ProjectFile[]>([]);
  filesRef.current = files;

  const notify = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast(""), 6000);
  }, []);

  // Reset per-run state when a new run starts.
  const resetForRun = useCallback((id: string) => {
    setRunId(id);
    setState({ status: "starting", logs: ["Run started."], activity: [] });
    setFiles([]);
    setEdits({});
    setActivePath(null);
  }, []);

  const loadFiles = useCallback(async (id: string) => {
    try {
      const data = await apiJson<{ files: ProjectFile[] }>(`/files/${id}`);
      setFiles(data.files ?? []);
      setActivePath((p) => (p && data.files.some((f) => f.path === p) ? p : data.files[0]?.path ?? null));
    } catch {
      notify("Could not load generated files.");
    }
  }, [notify]);

  // ---- SSE stream + polling fallback for the active run ----
  useEffect(() => {
    if (!runId) return;
    const controller = new AbortController();
    abortRef.current = controller;
    streamRun(runId, setState, controller.signal).catch(() => {
      if (controller.signal.aborted) return;
      // SSE unavailable (proxy strips streams, etc.) — poll every 2s.
      const timer = window.setInterval(async () => {
        try {
          const s = await apiJson<RunState>(`/status/${runId}`);
          setState(s);
          if (s.status === "completed" || s.status === "failed") {
            window.clearInterval(timer);
            if (s.status === "completed") void loadFiles(runId);
          }
        } catch { /* transient */ }
      }, 2000);
      controller.signal.addEventListener("abort", () => window.clearInterval(timer));
    });

    return () => controller.abort();
  }, [runId, loadFiles]);

  // On terminal status: load files + refresh history + pick up the
  // completion-only fields the SSE payload doesn't carry (base_run_id,
  // verification) via one /status fetch.
  useEffect(() => {
    if (!runId || !state) return;
    if (state.status === "completed") {
      apiJson<RunState>(`/status/${runId}`).then((s) => setState(s)).catch(() => { /* keep stream state */ });
    }
    if (state.status === "completed" && filesRef.current.length === 0) {
      void loadFiles(runId);
      void qc.invalidateQueries({ queryKey: ["runs"] });
      void qc.invalidateQueries({ queryKey: ["stats"] });
      void qc.invalidateQueries({ queryKey: ["quota"] });
    }
    if (state.status === "failed") {
      void qc.invalidateQueries({ queryKey: ["runs"] });
    }
  }, [state?.status, runId, loadFiles, qc, state]);

  const openRun = useCallback(async (id: string) => {
    setShowHistory(false);
    resetForRun(id);
    setView("workspace");
    try {
      const s = await apiJson<RunState>(`/status/${id}`);
      setState(s);
      if (s.status === "completed") await loadFiles(id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [resetForRun, loadFiles]);

  const handleStart = useCallback(async (prompt: string, provider: string, tier: string | null, baseRunId: string | null) => {
    setError("");
    setStarting(true);
    abortRef.current?.abort();
    try {
      const editedFiles = Object.entries(edits).map(([path, content]) => ({ path, content }));
      const id = await startRun({
        prompt,
        base_run_id: baseRunId,
        provider: provider || null,
        model_tier: tier || null,
        edited_files: editedFiles.length ? editedFiles : null,
      });
      resetForRun(id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(false);
    }
  }, [edits, resetForRun]);

  const handleEdit = useCallback((path: string, content: string) => {
    setEdits((prev) => {
      const orig = filesRef.current.find((f) => f.path === path)?.content;
      if (orig === content) {
        const next = { ...prev };
        delete next[path];
        return next;
      }
      return { ...prev, [path]: content };
    });
  }, []);

  const handleDownload = useCallback(async (format: "zip" | "vscode") => {
    if (!runId) return;
    try {
      await downloadProject(runId, format);
    } catch (e) {
      notify(e instanceof Error ? e.message : "Download failed.");
    }
  }, [runId, notify]);

  const activeFile = files.find((f) => f.path === activePath) ?? null;

  return (
    <div className="flex h-full flex-col">
      <TopBar
        view={view}
        onSwitchView={setView}
        onOpenExport={() => setShowExport(true)}
        onDownload={handleDownload}
        canDownload={Boolean(runId) && state?.status === "completed"}
      />

      {view === "dashboard" ? (
        <main className="min-h-0 flex-1 overflow-y-auto">
          <DashboardPage />
        </main>
      ) : (
        <main className="relative flex min-h-0 flex-1 gap-3 p-3">
          {showHistory && (
            <HistoryPanel onOpen={openRun} onClose={() => setShowHistory(false)} currentRunId={runId} />
          )}

          <div className="flex min-h-0 w-80 shrink-0 flex-col gap-3">
            <GeneratePanel
              currentRunId={runId}
              status={state?.status ?? null}
              onStart={handleStart}
              starting={starting}
              hasFiles={files.length > 0}
            />
            <ActivityFeed state={state} />
          </div>

          <ExplorerPanel
            files={files}
            activePath={activePath}
            onSelect={setActivePath}
            dirtyPaths={new Set(Object.keys(edits))}
            onOpenHistory={() => setShowHistory((v) => !v)}
          />

          <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-2">
            <EditorPane file={activeFile} edits={edits} onEdit={handleEdit} />
            <div className="flex h-8 shrink-0 items-center gap-3 rounded bg-surface-1 px-3 text-[11px] text-slate-400">
              <span>{statusLabel(state?.status)}</span>
              {runId && <span className="font-mono">{runId}</span>}
              {Object.keys(edits).length > 0 && (
                <span className="text-warn">
                  {Object.keys(edits).length} edited file(s) will ride along on your next continue-run
                </span>
              )}
              {state?.status === "completed" && runId && (
                <>
                  <button className="btn-ghost !py-0.5" onClick={() => setShowScorecard(runId)}>
                    Scorecard
                  </button>
                  {state.base_run_id && (
                    <button className="btn-ghost !py-0.5" onClick={() => setShowDiff(runId)}>
                      Changes vs base
                    </button>
                  )}
                </>
              )}
              {state?.verification?.available && (
                <span className={state.verification.passed ? "text-ok" : "text-err"}>
                  sandbox verification: {state.verification.passed ? "passed" : `failed (exit ${state.verification.exit_code})`}
                </span>
              )}
              {state?.status === "failed" && <span className="text-err">{state.failure_message}</span>}
            </div>
          </div>

          {error && (
            <div className="absolute bottom-3 left-1/2 z-40 -translate-x-1/2 rounded border border-err/40 bg-err/10 px-4 py-2 text-sm text-err">
              {error}
            </div>
          )}
          {toast && (
            <div className="absolute bottom-3 left-1/2 z-40 -translate-x-1/2 rounded border border-ok/40 bg-ok/10 px-4 py-2 text-sm text-ok">
              {toast}
            </div>
          )}
        </main>
      )}

      {showScorecard && <ScorecardModal runId={showScorecard} onClose={() => setShowScorecard(null)} />}
      {showDiff && <DiffModal runId={showDiff} onClose={() => setShowDiff(null)} />}
      {showExport && runId && (
        <ExportDialog runId={runId} onClose={() => setShowExport(false)} onDone={notify} />
      )}
    </div>
  );
}
