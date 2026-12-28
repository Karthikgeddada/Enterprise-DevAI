import { useQuery } from "@tanstack/react-query";
import { apiJson } from "./client";
import type { ProviderChoice, QuotaInfo, RunSummary, Stats } from "./types";

export function useProviders() {
  return useQuery({
    queryKey: ["providers"],
    queryFn: () => apiJson<{ choices: ProviderChoice[] }>("/models"),
  });
}

export function useQuota() {
  return useQuery({
    queryKey: ["quota"],
    queryFn: () => apiJson<QuotaInfo>("/quota"),
    refetchInterval: 60_000, // backend caches 60s anyway
  });
}

export function useRuns() {
  return useQuery({
    queryKey: ["runs"],
    queryFn: () => apiJson<{ runs: RunSummary[] }>("/runs"),
    refetchInterval: 30_000,
  });
}

export function useStats() {
  return useQuery({
    queryKey: ["stats"],
    queryFn: () => apiJson<Stats>("/stats"),
  });
}
