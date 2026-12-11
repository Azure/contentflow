/**
 * API type definitions for the ContentFlow health endpoint.
 */

export interface HealthCheck {
  status: "connected" | "degraded" | "error";
  version: string;
  timestamp: string;
  services: {
    app_config?: ServiceStatus;
    cosmos_db?: ServiceStatus;
    blob_storage?: ServiceStatus;
    storage_queue?: ServiceStatus;
    worker?: ServiceStatus;
  };
}

export interface ServiceStatus {
  name: string;
  status: "connected" | "error";
  response_time_ms?: number;
  message?: string;
  error?: string;
  details?: Record<string, unknown>;
  last_checked?: string;
  endpoint?: string;
}
