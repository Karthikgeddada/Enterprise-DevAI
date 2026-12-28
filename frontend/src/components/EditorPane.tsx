import Editor, { type OnMount } from "@monaco-editor/react";
import { useCallback } from "react";
import type { ProjectFile } from "../api/types";

interface Props {
  file: ProjectFile | null;
  edits: Record<string, string>;
  onEdit: (path: string, content: string) => void;
}

function languageOf(path: string): string {
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  const map: Record<string, string> = {
    py: "python", ts: "typescript", tsx: "typescript", js: "javascript", jsx: "javascript",
    json: "json", md: "markdown", mmd: "markdown", yml: "yaml", yaml: "yaml",
    html: "html", css: "css", sql: "sql", sh: "shell", toml: "ini", txt: "plaintext",
  };
  return map[ext] ?? "plaintext";
}

/** Monaco editor: read-only until the run completes, then editable — edits
 *  feed the next continue-run as edited_files (POST /generate). */
export default function EditorPane({ file, edits, onEdit }: Props) {
  const handleMount: OnMount = useCallback((editor) => {
    editor.focus();
  }, []);

  if (!file) {
    return (
      <div className="grid flex-1 place-items-center bg-surface-0 text-sm text-slate-500">
        Select a file in the explorer to view it here.
      </div>
    );
  }

  const dirty = file.path in edits;

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col bg-surface-0">
      <div className="flex h-9 shrink-0 items-center gap-2 border-b border-surface-3 bg-surface-1 px-3 font-mono text-xs">
        <span className="text-slate-300">{file.path}</span>
        {dirty && <span className="text-warn" title="Edited locally — included in your next continue-run">● edited</span>}
      </div>
      <Editor
        height="100%"
        language={languageOf(file.path)}
        value={edits[file.path] ?? file.content}
        onMount={handleMount}
        theme="vs-dark"
        onChange={(value) => onEdit(file.path, value ?? "")}
        options={{ readOnly: false, minimap: { enabled: true }, fontSize: 13, scrollBeyondLastLine: false }}
        loading={<div className="grid place-items-center text-xs text-slate-500">Loading editor…</div>}
      />
    </div>
  );
}
