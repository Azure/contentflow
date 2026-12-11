import type { Edge, Node } from "@xyflow/react";
import type { ExecutorWithUI } from "@/lib/executorUiMapper";

// ============================================================================
// Shared value types
// ============================================================================

/** A value that survives JSON serialisation (pipeline settings, execution payloads). */
export type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };
export type JsonObject = { [key: string]: JsonValue };

/** Executor settings as written to the pipeline YAML. */
export type ExecutorSettings = Record<string, unknown>;

// ============================================================================
// Executor Types
// ============================================================================

export interface ExecutorCatalogDefinition {
  id: string;
  name: string;
  type: string;
  category: string;
  description?: string;
  version?: string;
  tags?: string[];
  settings_schema?: Record<string, ExecutorSetting>;
  ui_metadata?: ExecutorUIMetadata;
}

export interface ExecutorUIMetadata {
  description_short?: string;
  description_long?: string;
  icon?: string;
}

export interface ExecutorSetting {
  type: string;
  title: string;
  description?: string;
  placeholder?: string;
  required?: boolean;
  default?: unknown;
  ui_component?: string;
  options?: string[];
  min?: number;
  max?: number;
  increment?: number;
}

// ============================================================================
// Pipeline Types
// ============================================================================

/** UI node/edge state persisted with a pipeline (React Flow nodes minus runtime-only fields). */
export interface StoredPipelineNode {
  id: string;
  type?: string;
  position: { x: number; y: number };
  data: {
    label?: string;
    executor?: Partial<ExecutorWithUI> & { id?: string };
    config?: ExecutorNodeConfig;
    selectedPipelineId?: string;
    selectedPipelineName?: string;
  };
  width?: number;
  height?: number;
  positionAbsolute?: { x: number; y: number };
  [key: string]: unknown;
}

export interface Pipeline {
  id: string;
  name: string;
  description: string;
  yaml: string;
  nodes?: StoredPipelineNode[] | null;
  edges?: Edge[] | null;
  created_at: string;
  updated_at: string;
  created_by?: string | null;
  tags?: string[];
  version?: string | null; // free-text version label
  enabled?: boolean; // whether the pipeline is enabled
  timeout?: number; // timeout for pipeline execution in seconds
  revision?: number; // incremented whenever the definition changes
  updated_by?: string | null; // object id of the author of the current revision
  approval_status?: "draft" | "approved"; // approval state of the current revision
  approved_revision?: number | null; // revision that executions run
  approved_by?: string | null;
  approved_at?: string | null;
  approved_yaml?: string | null; // YAML of the approved revision (credential settings redacted)
  /** Names of the `${inputs.<name>}` placeholders in the revision that would run. */
  declared_parameters?: string[];
}

export interface SavePipelineRequest {
  id?: string; // id of the pipeline (optional for creation)
  name: string;
  description?: string;
  yaml: string;
  nodes?: StoredPipelineNode[];
  edges?: Edge[];
  tags?: string[];
  version?: string;
  enabled?: boolean;
  timeout?: number; // timeout in seconds
}

/** A content item passed to an execution (`inputs.content[]`). */
export interface ContentItemInput {
  id: {
    source_type?: string;
    container?: string;
    path: string;
    filename?: string;
    canonical_id?: string;
    metadata?: Record<string, string | number | boolean | null>;
  };
  data?: Record<string, unknown>;
}

export type ExecutionParameterValue = string | number | boolean;

export interface ExecutionInputs {
  content?: ContentItemInput[];
  parameters?: Record<string, ExecutionParameterValue>;
}

export type ExecutionStatus = "pending" | "running" | "completed" | "failed" | "cancelled";
export type ExecutorStatus = "pending" | "running" | "completed" | "failed" | "skipped";

export interface ExecutionOutputs {
  content_count?: number;
  content?: unknown[];
  content_truncated?: boolean;
  [key: string]: unknown;
}

export interface PipelineExecution {
  id: string;
  pipeline_id: string;
  pipeline_name: string;
  status: ExecutionStatus;
  inputs?: ExecutionInputs | null;
  configuration?: Record<string, unknown> | null;
  outputs?: ExecutionOutputs | null;
  queued_at?: string;
  started_at?: string;
  completed_at?: string;
  duration_seconds?: number;
  error?: string;
  executor_outputs?: Record<string, ExecutorOutput>;
  events?: PipelineExecutionEvent[];
  event_count?: number;
  events_truncated?: boolean;
  created_by?: string;
  pipeline_revision?: number;
  attempts?: number;
  cancel_requested?: boolean;
  result_artifact?: {
    url: string;
    container: string;
    blob_path: string;
    etag?: string;
    version_id?: string;
    size_bytes: number;
    sha256: string;
    created_at: string;
  } | null;
}

export interface ExecutorOutput {
  executor_id: string;
  timestamp: string;
  status: ExecutorStatus;
  data?: unknown;
  error?: unknown;
  duration_ms?: number;
}

export interface PipelineExecutionEvent {
  event_type: string;
  executor_id?: string | null;
  timestamp: string;
  data?: unknown;
  additional_info?: unknown;
  error?: unknown;
  status?: string;
}

/** The stored result artifact (`executions/<id>/result.json`). */
export interface ExecutionResult {
  execution_id?: string;
  pipeline_id?: string;
  pipeline_revision?: number;
  content?: unknown[];
  [key: string]: unknown;
}

// ============================================================================
// Content (execution uploads and browsing)
// ============================================================================

export interface ContentListItem {
  container: string;
  path: string;
  size: number;
  last_modified?: string;
  content_type?: string;
}

export interface ContentListResponse {
  items: ContentListItem[];
  truncated: boolean;
}

export interface UploadedContentItem {
  id: { source_type: string; container: string; path: string; filename: string };
  size: number;
}

export interface ContentUploadResponse {
  items: UploadedContentItem[];
}

// ============================================================================
// Vault Types
// ============================================================================

export interface Vault {
  id: string;
  name: string;
  description?: string;
  pipeline_id: string;
  pipeline_name?: string;
  save_execution_output?: boolean;
  tags: string[];
  enabled?: boolean;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateVaultRequest {
  name: string;
  description?: string;
  pipeline_id: string;
  save_execution_output?: boolean;
  tags?: string[];
  enabled?: boolean;
}

export interface UpdateVaultRequest {
  name?: string;
  description?: string;
  tags?: string[];
  save_execution_output?: boolean;
  enabled?: boolean;
}

export interface VaultContentUploadResponse {
  vault_id: string;
  uploaded: { container: string; path: string; size: number }[];
  failed: { filename: string; error: string; status?: number }[];
}

export interface VaultExecution {
  id: string;
  pipeline_id: string;
  pipeline_name: string;
  vault_id: string;
  status: "pending" | "running" | "completed" | "failed" | "skipped";
  status_message?: string;
  /** How often an identical record (for example a skipped crawl) was seen, and when last */
  occurrences?: number;
  last_checked_at?: string;
  task_id: string;
  source_worker_id?: string;
  processing_worker_id?: string;
  created_by?: string;
  error?: string;
  executor_outputs?: Record<string, unknown>;
  events?: Record<string, unknown>[];
  started_at?: string;
  completed_at?: string;
  content?: Record<string, unknown>[] | null;
  number_of_items?: number;
  created_at: string;
  updated_at: string;
}

export interface VaultCrawlCheckpoint {
  id: string;
  pipeline_id: string;
  vault_id: string;
  executor_id: string;
  checkpoint_timestamp: string;
  worker_id: string;
}

// ============================================================================
// Template Types (for local component use)
// ============================================================================

export interface PipelineTemplate {
  id: string;
  name: string;
  description: string;
  category: "extraction" | "analysis" | "knowledge" | "compliance" | "automation";
  steps: number;
  estimatedTime: string;
  nodes: TemplateNode[];
  edges: TemplateEdge[];
  useCases: string[];
  features: string[];
  yaml: string;
  /** Services the template needs beyond a default deployment (empty when it runs as-is). */
  requires?: string[];
}

export interface TemplateNode {
  id: string;
  type: string;
  position: { x: number; y: number };
  data: {
    label: string;
    executor: {
      id: string;
      type: string;
      name: string;
      color?: string;
      category?: string;
    };
    config: ExecutorNodeConfig;
    selectedPipelineId?: string;
    selectedPipelineName?: string;
  };
}

export interface TemplateEdge {
  id: string;
  source: string;
  target: string;
  type?: string;
  animated?: boolean;
}

// ============================================================================
// Pipeline Canvas (React Flow) Types
// ============================================================================

/** Configuration of a canvas node as edited in the executor configuration dialog. */
export interface ExecutorNodeConfig {
  name?: string;
  description?: string;
  settings?: ExecutorSettings;
  selectedPipelineId?: string;
  selectedPipelineName?: string;
  /** Executor keys other than id/name/type/position/description/settings, preserved on round trips. */
  extra?: Record<string, unknown>;
}

export type PipelineNodeData = {
  label: string;
  executor: ExecutorWithUI;
  config?: ExecutorNodeConfig;
  selectedPipelineId?: string;
  selectedPipelineName?: string;
  availablePipelines?: Pipeline[];
};

export type PipelineNode = Node<PipelineNodeData>;
