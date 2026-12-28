export interface ProjectFile {
  path: string;
  content: string;
}

export type RunStatus =
  | "starting"
  | "analyzing_requirements"
  | "designing_architecture"
  | "generating_code"
  | "reviewing"
  | "debugging"
  | "testing"
  | "documenting"
  | "completed"
  | "failed";

export const RUN_STATUSES: RunStatus[] = [
  "starting",
  "analyzing_requirements",
  "designing_architecture",
  "generating_code",
  "reviewing",
  "debugging",
  "testing",
  "documenting",
  "completed",
];

export interface ActivityEvent {
  ts: number;
  type: "thought" | "file" | "tool";
  text?: string;
  action?: string;
  path?: string;
  label?: string;
  status?: string;
  detail?: string;
  ended_ts?: number;
}

export interface Verification {
  available: boolean;
  passed?: boolean;
  executor?: string;
  exit_code?: number | null;
  output?: string;
  error?: string;
}

export interface RunState {
  status: RunStatus;
  logs: string[];
  activity: ActivityEvent[];
  failure_cause?: string | null;
  failure_message?: string | null;
  base_run_id?: string | null;
  verification?: Verification | null;
}

export interface DiffFile {
  path: string;
  change: "added" | "removed" | "modified";
  diff: string;
  additions: number;
  deletions: number;
}

export interface DiffResponse {
  run_id: string;
  base_run_id: string;
  files: DiffFile[];
  summary: { files_changed: number; additions: number; deletions: number };
}

export interface RunSummary {
  run_id: string;
  status: RunStatus;
  prompt: string;
  updated_at?: number;
  file_count?: number;
}

export interface ProviderChoice {
  id: string;
  label: string;
}

export interface QuotaInfo {
  available: boolean;
  used: number | null;
  limit: number | null;
  remaining: number | null;
  reset_at: string | null;
}

export interface Stats {
  runs: {
    total: number;
    by_status: Record<string, number>;
    failure_causes: Record<string, number>;
  };
  builds: {
    avg_duration_seconds: number | null;
    avg_files: number | null;
    avg_lines: number | null;
    self_heals_total: number;
  };
  languages: Record<string, { files: number; lines: number }>;
}

export interface Scorecard {
  run_id: string;
  total_files?: number;
  total_lines?: number;
  languages?: Record<string, { files: number; lines: number }>;
  checks?: Record<string, boolean>;
  self_heal_count?: number;
  duration_seconds?: number | null;
  [key: string]: unknown;
}
