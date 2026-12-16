import { apiClient, requireApiData } from "@/lib/api/typedClient";
import type {
  AgentRun,
  CommandRequest,
  CommandRun,
  PrimaryConversationPage,
} from "@/lib/api/types";

export async function getPrimaryConversation(before?: string): Promise<PrimaryConversationPage> {
  const { data } = await apiClient.GET("/api/conversation", {
    params: { query: { before, limit: 30 } },
  });
  return requireApiData(data);
}

export async function getRun(runId: string): Promise<AgentRun> {
  const { data } = await apiClient.GET("/api/runs/{run_id}", {
    params: { path: { run_id: runId } },
  });
  return requireApiData(data);
}

export async function createCommandRun(
  body: CommandRequest,
): Promise<CommandRun> {
  const { data } = await apiClient.POST("/api/conversation/messages", {
    params: {
      header: { "Idempotency-Key": crypto.randomUUID() },
    },
    body,
  });
  return requireApiData(data);
}

export async function cancelRun(runId: string): Promise<AgentRun> {
  const { data } = await apiClient.POST("/api/runs/{run_id}/cancel", {
    params: { path: { run_id: runId } },
  });
  return requireApiData(data);
}
