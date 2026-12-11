import { apiClient } from "./apiClient";
import type { ExecutorCatalogDefinition } from "@/types/components";

/**
 * Executors API: the executor catalog.
 */

export const getExecutors = async (): Promise<ExecutorCatalogDefinition[]> => {
  return apiClient.get<ExecutorCatalogDefinition[]>("/executors/");
};

export const getExecutorById = async (executorId: string): Promise<ExecutorCatalogDefinition> => {
  return apiClient.get<ExecutorCatalogDefinition>(`/executors/${encodeURIComponent(executorId)}`);
};
