import { api } from "../api/client";

/**
 * Downloads go through fetch + blob with header auth — the old static app
 * built `?api_key=` URLs, which the hardened backend (Phase 1, D8) rejects;
 * tokens must never appear in URLs.
 */
async function saveBlob(res: Response, fallbackName: string) {
  const blob = await res.blob();
  const dispo = res.headers.get("content-disposition") ?? "";
  const match = /filename="?([^";]+)"?/.exec(dispo);
  const name = match?.[1] ?? fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export async function downloadProject(runId: string, format: "zip" | "vscode" = "zip") {
  const res = await api(`/download/${runId}${format === "vscode" ? "?format=vscode" : ""}`);
  await saveBlob(res, `${runId}.zip`);
}
