import type { ProjectFile } from "../api/types";
import { cx } from "../lib/cx";

interface Props {
  files: ProjectFile[];
  activePath: string | null;
  onSelect: (path: string) => void;
  dirtyPaths: Set<string>;
  onOpenHistory: () => void;
}

/** File tree of the generated project, VS Code explorer style. */
export default function ExplorerPanel({ files, activePath, onSelect, dirtyPaths, onOpenHistory }: Props) {
  return (
    <div className="panel flex h-full w-60 shrink-0 flex-col">
      <div className="flex items-center justify-between border-b border-surface-3 px-3 py-2 text-xs uppercase tracking-wide text-slate-400">
        Explorer
        <button className="btn-ghost !px-2 !py-0.5 text-[11px]" onClick={onOpenHistory} title="Run history">
          History
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto py-1">
        {files.length === 0 && (
          <p className="px-3 py-6 text-xs text-slate-500">
            No project open. Generated files appear here.
          </p>
        )}
        {files.map((f) => {
          const active = f.path === activePath;
          const dirty = dirtyPaths.has(f.path);
          return (
            <button
              key={f.path}
              onClick={() => onSelect(f.path)}
              className={cx("flex w-full items-center gap-1.5 px-3 py-1 text-left font-mono text-xs",
                            active ? "bg-surface-3" : "hover:bg-surface-2")}
            >
              <span className={dirty ? "text-warn" : "text-slate-500"}>{dirty ? "●" : "◦"}</span>
              <span className={active ? "text-slate-100" : "text-slate-300"}>{f.path}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
