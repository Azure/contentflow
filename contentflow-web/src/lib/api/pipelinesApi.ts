import { apiClient, buildQueryParams } from './apiClient';
import {
  PaginatedResponse,
} from './apiTypes';
import type {   
  Pipeline,
  SavePipelineRequest,
  PipelineExecutionRequest,
  PipelineExecutionResponse,
  PipelineExecution,
  PipelineExecutionEvent } from '@/types/components';

/**
 * Pipelines API
 * Functions to interact with pipeline endpoints
 */

/**
 * Get all pipelines with optional filters and pagination
 */
export const getPipelines = async (): Promise<Pipeline[]> => {
  const response = await apiClient.get<Pipeline[]>(
    `/pipelines`
  );
  return response;
};

/**
 * Get a specific pipeline by ID
 */
export const getPipelineById = async (pipelineId: string): Promise<Pipeline> => {
  const response = await apiClient.get<Pipeline>(`/pipelines/${pipelineId}`);
  return response;
};

/**
 * Save a pipeline, either creating a new one or updating an existing one
 */
export const savePipeline = async (pipeline: SavePipelineRequest): Promise<Pipeline> => {
  const response = await apiClient.post<Pipeline>('/pipelines', pipeline);
  return response;
};

/**
 * Delete a pipeline
 */
export const deletePipeline = async (pipelineId: string): Promise<void> => {
  await apiClient.delete(`/pipelines/${pipelineId}`);
};

/**
 * Validate pipeline yaml configuration
 */
export const validatePipeline = async (yaml: string): Promise<{
  valid: boolean;
  errors?: string[];
  warnings?: string[];
}> => {
  const response = await apiClient.post<
    { valid: boolean; errors?: string[]; warnings?: string[] }
  >('/pipelines/validate', { yaml });
  return response;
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
 * ${inputs.<name>} placeholders declared by the pipeline.
 */
export const executePipeline = async (
  pipelineId: string,
  inputs?: { content?: Record<string, any>[]; parameters?: Record<string, string | number | boolean> },
  idempotencyKey?: string
): Promise<ExecutePipelineResponse> => {
  return apiClient.post<ExecutePipelineResponse>(
    `/pipelines/${pipelineId}/execute`,
    { inputs: inputs ?? {} },
    idempotencyKey ? { headers: { 'Idempotency-Key': idempotencyKey } } : undefined
  );
};

/**
 * Approve the current revision of a pipeline for execution
 */
export const approvePipeline = async (pipelineId: string, revision: number): Promise<Pipeline> => {
  return apiClient.post<Pipeline>(`/pipelines/${pipelineId}/approve`, { revision });
};

/**
 * Get pipeline execution status
 */
export const getExecutionStatus = async (executionId: string): Promise<PipelineExecution> => {
  const response = await apiClient.get<PipelineExecution>(
    `/pipelines/executions/${executionId}`
  );
  return response;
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
    const response = await apiClient.stream(`/pipelines/executions/${executionId}/stream`, controller.signal);
    if (!response.body) return;
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let boundary = buffer.indexOf('\n\n');
      while (boundary >= 0) {
        const chunk = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const data = chunk
          .split('\n')
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart())
          .join('\n');
        if (data) {
          try {
            onEvent(JSON.parse(data) as PipelineExecutionEvent);
          } catch {
            onError?.(new Error('Failed to parse event data'));
          }
        }
        boundary = buffer.indexOf('\n\n');
      }
    }
  };

  run()
    .then(() => {
      if (!controller.signal.aborted) onEnd?.();
    })
    .catch((error: unknown) => {
      if (!controller.signal.aborted) {
        onError?.(error instanceof Error ? error : new Error((error as { message?: string })?.message || 'Stream error'));
      }
    });

  return { close: () => controller.abort() };
};

/**
 * Cancel a running pipeline execution
 */
export const cancelExecution = async (executionId: string): Promise<void> => {
  await apiClient.post(`/pipelines/executions/${executionId}/cancel`);
};

/**
 * Get pipeline execution history
 */
export const getExecutionHistory = async (
  pipelineId: string,
  limit?: number
): Promise<PipelineExecution[]> => {
  const response = await apiClient.get<PipelineExecution[]>(
    `/pipelines/${pipelineId}/executions`,
    { params: { limit } }
  );
  return response;
};

/**
 * Duplicate/clone a pipeline
 */
export const duplicatePipeline = async (
  pipelineId: string,
  newName?: string
): Promise<Pipeline> => {
  const response = await apiClient.post<Pipeline>(`/pipelines/${pipelineId}/duplicate`, {
    name: newName,
  });
  return response;
};

/**
 * Export pipeline as YAML file
 */
export const exportPipelineYaml = async (pipelineId: string): Promise<Blob> => {
  return await apiClient.get<Blob>(`/pipelines/${pipelineId}/export`, {
    responseType: 'blob',
  });
};

/**
 * Import pipeline from YAML file
 */
export const importPipelineYaml = async (
  file: File,
  name?: string,
  description?: string
): Promise<Pipeline> => {
  const formData = new FormData();
  formData.append('file', file);
  if (name) formData.append('name', name);
  if (description) formData.append('description', description);

  const response = await apiClient.post<Pipeline>('/pipelines/import', formData);
  return response;
};

/**
 * Get pipeline tags
 */
export const getPipelineTags = async (): Promise<string[]> => {
  const response = await apiClient.get<string[]>('/pipelines/tags');
  return response;
};

/**
 * Search pipelines
 */
export const searchPipelines = async (
  query: string,
  page?: number,
  pageSize?: number
): Promise<PaginatedResponse<Pipeline>> => {
  const response = await apiClient.get<PaginatedResponse<Pipeline>>(
    `/pipelines/search`,
    { params: { q: query, page, pageSize } }
  );
  return response;
};
