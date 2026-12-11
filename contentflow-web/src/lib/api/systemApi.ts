import { apiClient } from "./apiClient";
import type { HealthCheck } from "./apiTypes";

/**
 * System API: API health endpoint (requires ContentFlow.Reader).
 */

export const getApiClientConfig = () => {
  return apiClient.getConfig();
};

/**
 * Get system health status
 */
export const getHealthCheck = async (): Promise<HealthCheck> => {
  return apiClient.get<HealthCheck>("/health/");
};
