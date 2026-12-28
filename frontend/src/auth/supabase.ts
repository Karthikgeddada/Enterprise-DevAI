import {
  createClient,
  type AuthChangeEvent,
  type Session,
  type SupabaseClient,
} from "@supabase/supabase-js";

const url = (import.meta.env.VITE_SUPABASE_URL as string | undefined) ?? "";
const anonKey = (import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined) ?? "";

// Auth is OPTIONAL: unset env vars = the backend runs in open mode and the
// UI works anonymously, exactly like the demo. When configured, the session
// access token rides along as a Bearer header on every API call (never in
// URLs, never in localStorage by us - supabase-js persists its own session).
export const authEnabled = Boolean(url && anonKey);

export const supabase: SupabaseClient | null = authEnabled
  ? createClient(url, anonKey, {
      auth: { flowType: "pkce", persistSession: true, autoRefreshToken: true },
    })
  : null;

let currentSession: Session | null = null;
const listeners = new Set<(s: Session | null) => void>();

if (supabase) {
  supabase.auth.getSession().then((res: { data: { session: Session | null } }) => {
    currentSession = res.data.session;
    listeners.forEach((fn) => fn(currentSession));
  });
  supabase.auth.onAuthStateChange((_event: AuthChangeEvent, session: Session | null) => {
    currentSession = session;
    listeners.forEach((fn) => fn(currentSession));
  });
}

export function onSession(fn: (s: Session | null) => void): () => void {
  listeners.add(fn);
  fn(currentSession);
  return () => {
    listeners.delete(fn);
  };
}

export async function getAccessToken(): Promise<string | null> {
  return currentSession?.access_token ?? null;
}

export async function signIn(email: string): Promise<void> {
  if (!supabase) throw new Error("Supabase is not configured on this deployment.");
  const { error } = await supabase.auth.signInWithOtp({ email });
  if (error) throw error;
}

export async function signOut(): Promise<void> {
  if (supabase) await supabase.auth.signOut();
}
