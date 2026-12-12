import { apiClient } from "./apiClient";
import type {
  Pipeline,
  SavePipelineRequest,
  PipelineExecution,
  PipelineExecutionEvent,
  ExecutionInputs,
  ExecutionResult,
} from "@/types/components";

/**
 * Pipelines API. Collection routes use the canonical trailing-slash form.
 */

/**
 * Get all pipelines
 */
export const getPipelines = async (): Promise<Pipeline[]> => {
  return apiClient.get<Pipeline[]>("/pipelines/");
};

/**
 * Get a specific pipeline by ID
 */
export const getPipelineById = async (pipelineId: string): Promise<Pipeline> => {
  return apiClient.get<Pipeline>(`/pipelines/${encodeURIComponent(pipelineId)}`);
};

/**
 * Save a pipeline, either creating a new one or updating an existing one
 */
export const savePipeline = async (pipeline: SavePipelineRequest): Promise<Pipeline> => {
  return apiClient.post<Pipeline>("/pipelines/", pipeline);
};

/**
 * Delete a pipeline (ContentFlow.Admin)
 */
export const deletePipeline = async (pipelineId: string): Promise<void> => {
  await apiClient.delete(`/pipelines/${encodeURIComponent(pipelineId)}`);
};

/**
 * Response returned when an execution is accepted (HTTP 202)
 */
export interface ExecutePipelineResponse {
  execution_id: string;
  status: string;
  status_url: string;
  stream_url: string;
  cancel_url: string;
  pipeline_revision?: number;
  idempotent_replay: boolean;
  message: string;
}

/**
 * Execute a pipeline.
 *
 * inputs.content lists the content items to process and inputs.parameters fills
 * ${inputs.<name>} placeholders declared by the pipeline. The idempotency key makes a retried
 * submission return the original execution instead of starting a second one.
 */
export const executePipeline = async (
  pipelineId: string,
  inputs?: ExecutionInputs,
  idempotencyKey?: string
): Promise<ExecutePipelineResponse> => {
  return apiClient.post<ExecutePipelineResponse>(
    `/pipelines/${encodeURIComponent(pipelineId)}/execute`,
    { inputs: inputs ?? {} },
    idempotencyKey ? { headers: { "Idempotency-Key": idempotencyKey } } : undefined
  );
};

/**
 * Approve the current revision of a pipeline for execution
 */
export const approvePipeline = async (pipelineId: string, revision: number): Promise<Pipeline> => {
  return apiClient.post<Pipeline>(`/pipelines/${encodeURIComponent(pipelineId)}/approve`, { revision });
};

/**
 * Get pipeline execution status
 */
export const getExecutionStatus = async (executionId: string): Promise<PipelineExecution> => {
  return apiClient.get<PipelineExecution>(`/pipelines/executions/${encodeURIComponent(executionId)}`);
};

/**
 * Get the stored result artifact (`executions/<id>/result.json`) of an execution.
 */
export const getExecutionResult = async (executionId: string): Promise<ExecutionResult> => {
  return apiClient.get<ExecutionResult>(`/pipelines/executions/${encodeURIComponent(executionId)}/result`, {
    timeout: 120000,
  });
};

/**
 * Handle to an open execution event stream
 */
export interface ExecutionEventStream {
  close: () => void;
}

/**
 * Stream pipeline execution events (Server-Sent Events) over an authenticated fetch request.
 * EventSource cannot send an Authorization header, so the stream is read and parsed manually.
 */
export const streamExecutionEvents = (
  executionId: string,
  onEvent: (event: PipelineExecutionEvent) => void,
  onError?: (error: Error) => void,
  onEnd?: () => void
): ExecutionEventStream => {
  const controller = new AbortController();

  const run = async () => {
    const response = await apiClient.stream(
      `/pipelines/executions/${encodeURIComponent(executionId)}/stream`,
      controller.signal
    );
    if (!response.body) return;
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const chunk = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const data = chunk
          .split("\n")
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trimStart())
          .join("\n");
        if (data) {
          try {
            onEvent(JSON.parse(data) as PipelineExecutionEvent);
          } catch {
            onError?.(new Error("Failed to parse event data"));
          }
        }
        boundary = buffer.indexOf("\n\n");
      }
    }
  };

  run()
    .then(() => {
      if (!controller.signal.aborted) onEnd?.();
    })
    .catch((error: unknown) => {
      if (!controller.signal.aborted) {
        onError?.(error instanceof Error ? error : new Error((error as { message?: string })?.message || "Stream error"));
      }
    });

  return { close: () => controller.abort() };
};

/**
 * Request cancellation of a pending or running execution
 */
export const cancelExecution = async (executionId: string): Promise<void> => {
  await apiClient.post(`/pipelines/executions/${encodeURIComponent(executionId)}/cancel`);
};

/**
 * Get pipeline execution history (most recent first)
 */
export const getExecutionHistory = async (pipelineId: string, limit?: number): Promise<PipelineExecution[]> => {
  return apiClient.get<PipelineExecution[]>(`/pipelines/${encodeURIComponent(pipelineId)}/executions`, {
    params: { limit },
  });
};
