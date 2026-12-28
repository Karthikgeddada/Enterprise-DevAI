import { API_BASE, api } from "./client";
import { getAccessToken } from "../auth/supabase";
import type { RunState } from "./types";

/**
 * SSE over fetch (not EventSource): EventSource cannot send Authorization
 * headers, and the backend must never accept tokens via query params.
 * Parses `data: {...}` frames; ignores `: ping` keepalives.
 */
export async function streamRun(
  runId: string,
  onState: (state: RunState) => void,
  signal: AbortSignal
): Promise<void> {
  const token = await getAccessToken();
  const res = await fetch(`${API_BASE}/stream/${runId}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    credentials: "include",
    signal,
  });
  if (!res.ok || !res.body) throw new Error(`stream failed (${res.status})`);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      const line = frame.split("\n").find((l) => l.startsWith("data: "));
      if (!line) continue; // keepalive comment or empty frame
      try {
        onState(JSON.parse(line.slice(6)) as RunState);
      } catch { /* tolerate a partial frame */ }
    }
  }
}

/** POST /generate then attach the SSE stream. Returns the run id. */
export async function startRun(body: Record<string, unknown>): Promise<string> {
  const res = await api("/generate", { method: "POST", body: JSON.stringify(body) });
  const data = (await res.json()) as { run_id: string };
  return data.run_id;
}
