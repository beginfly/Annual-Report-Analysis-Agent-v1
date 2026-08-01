import type {
  AgentAnswer,
  Evidence,
  FactsResponse,
  Health,
  Overview
} from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {})
    }
  });
  if (!response.ok) {
    let detail = `请求失败（${response.status}）`;
    try {
      const payload = await response.json();
      detail = payload.detail ?? detail;
    } catch {
      // Keep the HTTP fallback.
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

export const api = {
  health: () => request<Health>("/api/health"),
  overview: () => request<Overview>("/api/overview"),
  facts: ({
    conceptId,
    year,
    scope
  }: {
    conceptId: string;
    year?: number;
    scope: "consolidated" | "parent";
  }) => {
    const params = new URLSearchParams({
      concept_id: conceptId,
      scope,
      current_only: "true",
      limit: "100"
    });
    if (year) params.append("year", String(year));
    return request<FactsResponse>(`/api/facts?${params.toString()}`);
  },
  evidence: (factId: string) =>
    request<Evidence>(`/api/facts/${encodeURIComponent(factId)}/evidence`),
  chat: (
    question: string,
    history: Array<{ role: "user" | "assistant"; content: string }>
  ) =>
    request<AgentAnswer>("/api/agent/chat", {
      method: "POST",
      body: JSON.stringify({ question, history })
    })
};
