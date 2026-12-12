import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  CheckCircle2,
  XCircle,
  Clock,
  Loader2,
  AlertCircle,
  ChevronRight,
  Activity,
  FileOutput,
  Repeat,
  Download,
  Ban,
  FileJson,
} from "lucide-react";
import { toast } from "sonner";
import type {
  ExecutionResult,
  ExecutionStatus,
  ExecutorStatus,
  PipelineExecution,
  PipelineExecutionEvent,
} from "@/types/components";
import {
  cancelExecution,
  getExecutionResult,
  getExecutionStatus,
  streamExecutionEvents,
  type ExecutionEventStream,
} from "@/lib/api/pipelinesApi";
import { getErrorMessage, isRateLimited, type ApiError } from "@/lib/api/apiClient";
import { useCurrentUser } from "@/hooks/useCurrentUser";

interface PipelineExecutionStatusProps {
  executionId: string;
  onClose: () => void;
}

type AnyStatus = ExecutionStatus | ExecutorStatus;

const statusIcons: Record<AnyStatus, ReactNode> = {
  pending: <Clock className="w-4 h-4 text-gray-400" />,
  running: <Loader2 className="w-4 h-4 text-blue-500 animate-spin" />,
  completed: <CheckCircle2 className="w-4 h-4 text-green-500" />,
  failed: <XCircle className="w-4 h-4 text-red-500" />,
  skipped: <AlertCircle className="w-4 h-4 text-yellow-500" />,
  cancelled: <XCircle className="w-4 h-4 text-orange-500" />,
};

const statusColors: Record<AnyStatus, string> = {
  pending: "bg-gray-100 text-gray-800",
  running: "bg-blue-100 text-blue-800",
  completed: "bg-green-100 text-green-800",
  failed: "bg-red-100 text-red-800",
  skipped: "bg-yellow-100 text-yellow-800",
  cancelled: "bg-orange-100 text-orange-800",
};

const TERMINAL: ExecutionStatus[] = ["completed", "failed", "cancelled"];
const isTerminal = (status: ExecutionStatus) => TERMINAL.includes(status);
const POLL_INTERVAL_MS = 5000;
const RESULT_PREVIEW_CHARS = 200_000;

const EXECUTOR_EVENT_STATUS: Record<string, ExecutorStatus> = {
  executor_invoked: "running",
  executor_completed: "completed",
  executor_failed: "failed",
};

/** Events that only occur while a runner works on the execution. */
const RUNNING_EVENTS = new Set([
  "execution_started",
  "execution_recovered",
  "superstep_started",
  "superstep_completed",
  "executor_invoked",
  "executor_completed",
  "executor_failed",
  "output",
  "status",
]);

/**
 * Overall status implied by a streamed event. Terminal statuses come only from the execution
 * record, which the dialog reloads when the stream ends.
 */
const statusAfterEvent = (current: ExecutionStatus, event: PipelineExecutionEvent): ExecutionStatus => {
  if (isTerminal(current)) return current;
  if (event.event_type === "execution_released") return "pending";
  if (RUNNING_EVENTS.has(event.event_type)) return "running";
  return current;
};

/** Merge a polled record into local state without moving the status backwards. */
const mergeStatus = (local: ExecutionStatus, polled: ExecutionStatus): ExecutionStatus => {
  if (isTerminal(polled)) return polled;
  if (isTerminal(local)) return local;
  return polled === "running" || local === "running" ? "running" : polled;
};

const isTruncatedPayload = (value: unknown): value is { truncated: true; size_bytes?: number; note?: string } =>
  typeof value === "object" && value !== null && (value as { truncated?: unknown }).truncated === true;

const formatBytes = (bytes?: number) => {
  if (bytes === undefined) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
};

const toJson = (value: unknown) => {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
};

const downloadJson = (text: string, fileName: string) => {
  const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = fileName;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
};

interface ParsedError {
  error_type?: string;
  type?: string;
  message?: string;
  traceback?: string;
  stack?: string;
}

const parseError = (error: unknown): ParsedError | string => {
  if (typeof error === "string") {
    try {
      const parsed: unknown = JSON.parse(error);
      return typeof parsed === "object" && parsed !== null ? (parsed as ParsedError) : error;
    } catch {
      return error;
    }
  }
  return typeof error === "object" && error !== null ? (error as ParsedError) : String(error);
};

const ErrorDetails = ({ error, large = false }: { error: unknown; large?: boolean }) => {
  const parsed = parseError(error);
  const box = `w-full ${large ? "p-3 text-sm" : "p-2 text-xs"} bg-white border border-red-300 rounded font-mono text-red-700`;
  if (typeof parsed === "string") {
    return <div className={`${box} whitespace-pre-wrap`}>{parsed}</div>;
  }
  const errorType = parsed.error_type || parsed.type;
  const trace = parsed.traceback || parsed.stack;
  return (
    <div className="space-y-2 w-full">
      {errorType && (
        <div>
          <label className="block text-xs font-semibold text-red-900 mb-1">Error Type</label>
          <div className={box}>{errorType}</div>
        </div>
      )}
      {parsed.message && (
        <div>
          <label className="block text-xs font-semibold text-red-900 mb-1">Message</label>
          <div className={`${box} whitespace-pre-wrap`}>{parsed.message}</div>
        </div>
      )}
      {trace && (
        <details>
          <summary className="cursor-pointer text-xs text-red-700 hover:text-red-900 mb-1">View stack trace</summary>
          <textarea
            className={`w-full ${large ? "h-[300px]" : "h-[200px]"} p-2 text-xs font-mono border border-red-300 rounded resize-none bg-white text-red-600`}
            disabled
            value={trace}
          />
        </details>
      )}
      {!errorType && !parsed.message && !trace && (
        <div className={`${box} whitespace-pre-wrap max-h-[150px] overflow-auto`}>{toJson(parsed)}</div>
      )}
    </div>
  );
};

export function PipelineExecutionStatus({ executionId, onClose }: PipelineExecutionStatusProps) {
  const [execution, setExecution] = useState<PipelineExecution | null>(null);
  const [selectedExecutor, setSelectedExecutor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState("executors");
  const [result, setResult] = useState<{ text: string; parsed: ExecutionResult } | null>(null);
  const [resultState, setResultState] = useState<"idle" | "loading" | "missing" | "error">("idle");
  const [resultError, setResultError] = useState<string | null>(null);
  const [isCancelling, setIsCancelling] = useState(false);
  const streamRef = useRef<ExecutionEventStream | null>(null);
  const { user, hasRole } = useCurrentUser();

  const applyRecord = useCallback((record: PipelineExecution) => {
    setExecution((prev) => {
      if (!prev || isTerminal(record.status)) return record;
      // Keep streamed events and executor outputs; take the authoritative status from the record
      return {
        ...prev,
        ...record,
        status: mergeStatus(prev.status, record.status),
        events: (prev.events?.length ?? 0) >= (record.events?.length ?? 0) ? prev.events : record.events,
        executor_outputs: { ...record.executor_outputs, ...prev.executor_outputs },
      };
    });
  }, []);

  useEffect(() => {
    let cancelled = false;
    let pollTimer: ReturnType<typeof setInterval> | null = null;
    // After a 429 the poll waits for Retry-After instead of retrying every interval
    let pausedUntil = 0;

    const stopPolling = () => {
      if (pollTimer) clearInterval(pollTimer);
      pollTimer = null;
    };

    const refresh = async (force = false) => {
      if (!force && Date.now() < pausedUntil) return;
      try {
        const record = await getExecutionStatus(executionId);
        if (cancelled) return;
        applyRecord(record);
        if (isTerminal(record.status)) {
          stopPolling();
          streamRef.current?.close();
          streamRef.current = null;
        }
      } catch (refreshError) {
        if (isRateLimited(refreshError)) {
          pausedUntil = Date.now() + Math.max(refreshError.retryAfterSeconds ?? 30, POLL_INTERVAL_MS / 1000) * 1000;
        }
        console.error("Failed to refresh execution status:", refreshError);
      }
    };

    const init = async () => {
      try {
        const data = await getExecutionStatus(executionId);
        if (cancelled) return;
        setExecution(data);
        setLoading(false);
        if (isTerminal(data.status)) return;

        // The stream replays the events already in the record before new ones
        let toSkip = data.events?.length ?? 0;
        streamRef.current = streamExecutionEvents(
          executionId,
          (event) => {
            if (toSkip > 0) {
              toSkip -= 1;
              return;
            }
            setExecution((prev) => {
              if (!prev) return prev;
              const executorOutputs = { ...prev.executor_outputs };
              const executorStatus = EXECUTOR_EVENT_STATUS[event.event_type];
              if (event.executor_id && executorStatus) {
                executorOutputs[event.executor_id] = {
                  executor_id: event.executor_id,
                  timestamp: event.timestamp,
                  status: executorStatus,
                  data: event.data,
                  error: event.error,
                };
              }
              return {
                ...prev,
                status: statusAfterEvent(prev.status, event),
                executor_outputs: executorOutputs,
                events: [...(prev.events || []), event],
              };
            });
          },
          (streamError) => console.error("Execution event stream error:", streamError),
          () => {
            // The server closes the stream at a terminal state; load the final record (result included)
            streamRef.current = null;
            void refresh(true);
          }
        );

        // The record stays authoritative (the stream can be buffered or interrupted by proxies)
        pollTimer = setInterval(() => void refresh(), POLL_INTERVAL_MS);
      } catch (err) {
        if (cancelled) return;
        setError(getErrorMessage(err, "Failed to fetch execution status"));
        setLoading(false);
      }
    };

    void init();

    return () => {
      cancelled = true;
      stopPolling();
      streamRef.current?.close();
      streamRef.current = null;
    };
  }, [executionId, applyRecord]);

  const loadResult = useCallback(async () => {
    setResultState("loading");
    setResultError(null);
    try {
      const data = await getExecutionResult(executionId);
      setResult({ text: toJson(data), parsed: data });
      setResultState("idle");
    } catch (err) {
      if ((err as ApiError)?.status === 404) {
        setResultState("missing");
      } else {
        setResultState("error");
        setResultError(getErrorMessage(err, "Failed to load the result"));
      }
    }
  }, [executionId]);

  const handleCancel = async () => {
    setIsCancelling(true);
    try {
      await cancelExecution(executionId);
      toast.success("Cancellation requested");
      const record = await getExecutionStatus(executionId);
      applyRecord(record);
    } catch (err) {
      toast.error(`Failed to cancel execution. ${getErrorMessage(err, "")}`);
    } finally {
      setIsCancelling(false);
    }
  };

  if (loading) {
    return (
      <Dialog open onOpenChange={onClose}>
        <DialogContent className="max-w-4xl max-h-[80vh]">
          <DialogHeader>
            <DialogTitle>Loading Execution Status...</DialogTitle>
          </DialogHeader>
          <div className="flex items-center justify-center p-8">
            <Loader2 className="w-8 h-8 animate-spin text-blue-500" />
          </div>
        </DialogContent>
      </Dialog>
    );
  }

  if (error || !execution) {
    return (
      <Dialog open onOpenChange={onClose}>
        <DialogContent className="max-w-4xl max-h-[80vh]">
          <DialogHeader>
            <DialogTitle>Error</DialogTitle>
          </DialogHeader>
          <div className="text-red-500 p-4">{error || "Failed to load execution status"}</div>
          <div className="flex justify-end">
            <Button onClick={onClose}>Close</Button>
          </div>
        </DialogContent>
      </Dialog>
    );
  }

  const executorOutputs = Object.values(execution.executor_outputs || {});
  const selectedOutput = selectedExecutor ? execution.executor_outputs?.[selectedExecutor] : null;
  const events = execution.events || [];
  const outputs = execution.outputs;
  const canCancel =
    !isTerminal(execution.status) &&
    !execution.cancel_requested &&
    (hasRole("ContentFlow.Admin") || (hasRole("ContentFlow.Operator") && execution.created_by === user?.object_id));

  const getEventIcon = (eventType: string) => {
    if (eventType.includes("completed")) return <CheckCircle2 className="w-4 h-4 text-green-500" />;
    if (eventType.includes("invoked") || eventType.includes("started")) return <Activity className="w-4 h-4 text-blue-500" />;
    if (eventType.includes("output")) return <FileOutput className="w-4 h-4 text-blue-500" />;
    if (eventType === "error" || eventType.includes("failed")) return <XCircle className="w-4 h-4 text-red-500" />;
    return <AlertCircle className="w-4 h-4 text-gray-500" />;
  };

  const openResultTab = () => {
    setSelectedExecutor(null);
    setActiveTab("result");
    if (!result && resultState === "idle") void loadResult();
  };

  return (
    <>
      <Dialog open onOpenChange={onClose}>
        <DialogContent className="max-w-4xl max-h-[85vh] overflow-y-auto [&>*]:min-w-0">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-3">
              <span>Pipeline Execution: {execution.pipeline_name}</span>
              <Badge className={statusColors[execution.status]} data-testid="execution-status">
                {execution.status.toUpperCase()}
              </Badge>
              {execution.cancel_requested && !isTerminal(execution.status) && (
                <Badge variant="outline">Cancelling…</Badge>
              )}
            </DialogTitle>
            <DialogDescription>
              Execution ID: {execution.id}
              {execution.pipeline_revision && <span className="ml-4">Revision: {execution.pipeline_revision}</span>}
              {execution.started_at && (
                <span className="ml-4">Started: {new Date(execution.started_at).toLocaleString()}</span>
              )}
              {execution.duration_seconds !== undefined && execution.duration_seconds !== null && (
                <span className="ml-4">Duration: {execution.duration_seconds.toFixed(2)}s</span>
              )}
            </DialogDescription>
          </DialogHeader>

          <div className="flex flex-col gap-4">
            {execution.error && (
              <div className="bg-red-50 border border-red-200 rounded-lg p-4">
                <div className="flex items-start gap-2">
                  <XCircle className="w-5 h-5 text-red-500 mt-0.5" />
                  <div className="min-w-0">
                    <h4 className="font-semibold text-red-900">Error</h4>
                    <p className="text-sm text-red-700 whitespace-pre-wrap break-words">
                      {execution.error.length > 500 ? `${execution.error.slice(0, 500)}…` : execution.error}
                    </p>
                  </div>
                </div>
              </div>
            )}

            <Tabs
              value={activeTab}
              onValueChange={(value) => (value === "result" ? openResultTab() : setActiveTab(value))}
              className="w-full"
            >
              <TabsList className="grid w-full grid-cols-3">
                <TabsTrigger value="executors">Executor Status ({executorOutputs.length})</TabsTrigger>
                <TabsTrigger value="events">
                  Events ({execution.event_count && execution.event_count > events.length ? `${events.length} of ${execution.event_count}` : events.length})
                </TabsTrigger>
                <TabsTrigger value="result">Result</TabsTrigger>
              </TabsList>

              {/* Executor Status Tab */}
              <TabsContent value="executors" className="mt-4">
                <ScrollArea className="h-[400px] border rounded-lg">
                  <div className="p-4 space-y-2">
                    {executorOutputs.length === 0 ? (
                      <p className="text-sm text-gray-500 text-center py-8">No executor outputs yet</p>
                    ) : (
                      executorOutputs.map((output) => {
                        const data = output.data as { item_progress?: { total: number; completed: number; failed: number; in_progress: number } } | undefined;
                        const itemProgress = data && typeof data === "object" ? data.item_progress : undefined;
                        const isForEachContent = output.executor_id.includes("for_each_content") || !!itemProgress;

                        return (
                          <button
                            key={output.executor_id}
                            onClick={() => setSelectedExecutor(output.executor_id)}
                            className="w-full flex items-center justify-between p-3 rounded-lg border hover:bg-gray-50 transition-colors text-left"
                          >
                            <div className="flex items-center gap-3 flex-1">
                              {isForEachContent ? <Repeat className="w-4 h-4 text-amber-500" /> : statusIcons[output.status]}
                              <div className="flex-1">
                                <div className="font-medium text-sm">{output.executor_id}</div>
                                <div className="text-xs text-gray-500">
                                  {output.timestamp ? new Date(output.timestamp).toLocaleTimeString() : ""}
                                  {isTruncatedPayload(output.data) && (
                                    <span className="ml-2 text-amber-700">output truncated, see Result</span>
                                  )}
                                </div>
                                {isForEachContent && itemProgress && itemProgress.total > 0 && (
                                  <div className="mt-1.5 space-y-1">
                                    <div className="flex items-center gap-2 text-xs">
                                      <span className="text-gray-600">
                                        {itemProgress.completed + itemProgress.failed}/{itemProgress.total} items
                                      </span>
                                      {itemProgress.failed > 0 && <span className="text-red-500">({itemProgress.failed} failed)</span>}
                                      {itemProgress.in_progress > 0 && (
                                        <span className="text-blue-500">({itemProgress.in_progress} in progress)</span>
                                      )}
                                    </div>
                                    <div className="w-full h-1.5 bg-gray-200 rounded-full overflow-hidden">
                                      <div className="h-full flex">
                                        <div className="bg-green-500 h-full transition-all" style={{ width: `${(itemProgress.completed / itemProgress.total) * 100}%` }} />
                                        <div className="bg-red-500 h-full transition-all" style={{ width: `${(itemProgress.failed / itemProgress.total) * 100}%` }} />
                                        <div className="bg-blue-500 h-full transition-all animate-pulse" style={{ width: `${(itemProgress.in_progress / itemProgress.total) * 100}%` }} />
                                      </div>
                                    </div>
                                  </div>
                                )}
                              </div>
                              <Badge className={`${statusColors[output.status]} text-xs`}>{output.status}</Badge>
                            </div>
                            <ChevronRight className="w-4 h-4 text-gray-400" />
                          </button>
                        );
                      })
                    )}
                  </div>
                </ScrollArea>
              </TabsContent>

              {/* Events Tab */}
              <TabsContent value="events" className="mt-4">
                <ScrollArea className="h-[400px] border rounded-lg">
                  <div className="p-4 space-y-2">
                    {execution.events_truncated && (
                      <p className="text-xs text-amber-700">
                        The execution record keeps a limited number of events; later events are not shown.
                      </p>
                    )}
                    {events.length === 0 ? (
                      <p className="text-sm text-gray-500 text-center py-8">No events yet</p>
                    ) : (
                      events.map((event, index) => (
                        <div key={`${event.timestamp}-${index}`} className="p-3 rounded-lg border bg-white overflow-hidden">
                          <div className="flex items-start gap-3 min-w-0">
                            {getEventIcon(event.event_type)}
                            <div className="flex-1 min-w-0">
                              <div className="flex items-center gap-2 mb-1">
                                <span className="font-medium text-sm">{event.event_type}</span>
                                {event.executor_id && (
                                  <Badge variant="outline" className="text-xs">{event.executor_id}</Badge>
                                )}
                              </div>
                              <div className="text-xs text-gray-500 mb-2">{new Date(event.timestamp).toLocaleString()}</div>
                              {event.error !== undefined && event.error !== null && event.error !== "" && (
                                <div className="bg-red-50 border border-red-200 rounded p-3 mb-2 w-full">
                                  <div className="flex items-start gap-2 mb-2">
                                    <XCircle className="w-4 h-4 text-red-500 mt-0.5" />
                                    <h5 className="font-semibold text-xs text-red-900">Error Details</h5>
                                  </div>
                                  <ErrorDetails error={event.error} />
                                </div>
                              )}
                              {event.data !== undefined && event.data !== null && (
                                <details className="text-xs overflow-hidden">
                                  <summary className="cursor-pointer text-blue-600 hover:text-blue-800">View data</summary>
                                  <textarea
                                    className="mt-2 p-2 bg-gray-50 rounded text-xs font-mono w-full resize-none border"
                                    rows={10}
                                    disabled
                                    value={toJson(event.data)}
                                  />
                                </details>
                              )}
                            </div>
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </ScrollArea>
              </TabsContent>

              {/* Result Tab */}
              <TabsContent value="result" className="mt-4 space-y-4" data-testid="result-tab">
                <div className="border rounded-lg p-4 space-y-2">
                  <h4 className="text-sm font-semibold">Outputs</h4>
                  {!outputs ? (
                    <p className="text-sm text-muted-foreground">
                      {isTerminal(execution.status)
                        ? "This execution recorded no outputs."
                        : "Outputs are available when the execution completes."}
                    </p>
                  ) : (
                    <>
                      <p className="text-sm">
                        Content items: <span className="font-semibold">{outputs.content_count ?? "n/a"}</span>
                        {outputs.content_truncated && (
                          <span className="ml-2 text-amber-700">
                            (too large to keep in the execution record, load the result artifact below)
                          </span>
                        )}
                      </p>
                      {Array.isArray(outputs.content) && (
                        <details>
                          <summary className="cursor-pointer text-xs text-blue-600 hover:text-blue-800">View outputs</summary>
                          <pre className="mt-2 max-h-[240px] overflow-auto p-2 bg-gray-50 border rounded text-xs font-mono">
                            {toJson(outputs)}
                          </pre>
                        </details>
                      )}
                    </>
                  )}
                </div>

                <div className="border rounded-lg p-4 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <h4 className="text-sm font-semibold flex items-center gap-2">
                        <FileJson className="w-4 h-4" /> Result artifact
                      </h4>
                      {execution.result_artifact ? (
                        <p className="text-xs text-muted-foreground font-mono break-all">
                          {execution.result_artifact.container}/{execution.result_artifact.blob_path} ·{" "}
                          {formatBytes(execution.result_artifact.size_bytes)} · sha256 {execution.result_artifact.sha256.slice(0, 12)}…
                        </p>
                      ) : (
                        <p className="text-xs text-muted-foreground">
                          The complete result (every content item with all fields) is stored when an execution completes.
                        </p>
                      )}
                    </div>
                    <div className="flex gap-2 shrink-0">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => void loadResult()}
                        disabled={resultState === "loading"}
                        className="gap-2"
                      >
                        {resultState === "loading" && <Loader2 className="w-4 h-4 animate-spin" />}
                        {result ? "Reload" : "Load result"}
                      </Button>
                      <Button
                        size="sm"
                        className="gap-2"
                        disabled={!result}
                        onClick={() => result && downloadJson(result.text, `${execution.id}-result.json`)}
                      >
                        <Download className="w-4 h-4" /> Download
                      </Button>
                    </div>
                  </div>
                  {resultState === "missing" && (
                    <p className="text-sm text-muted-foreground" data-testid="result-missing">
                      No result artifact is stored for this execution
                      {isTerminal(execution.status) ? "." : " yet. It is written when the execution completes."}
                    </p>
                  )}
                  {resultState === "error" && <p className="text-sm text-red-600">{resultError}</p>}
                  {result && (
                    <>
                      <p className="text-xs text-muted-foreground">
                        {Array.isArray(result.parsed.content) ? `${result.parsed.content.length} content item(s)` : ""}
                        {result.text.length > RESULT_PREVIEW_CHARS &&
                          ` · showing the first ${Math.round(RESULT_PREVIEW_CHARS / 1000)} KB, download for the full result`}
                      </p>
                      <pre
                        className="max-h-[320px] overflow-auto p-3 bg-gray-50 border rounded text-xs font-mono"
                        data-testid="result-json"
                      >
                        {result.text.length > RESULT_PREVIEW_CHARS ? `${result.text.slice(0, RESULT_PREVIEW_CHARS)}\n…` : result.text}
                      </pre>
                    </>
                  )}
                </div>
              </TabsContent>
            </Tabs>

            <div className="flex justify-end gap-2">
              {canCancel && (
                <Button variant="destructive" onClick={() => void handleCancel()} disabled={isCancelling} className="gap-2">
                  {isCancelling ? <Loader2 className="w-4 h-4 animate-spin" /> : <Ban className="w-4 h-4" />}
                  Cancel execution
                </Button>
              )}
              <Button variant="outline" onClick={onClose}>
                Close
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {/* Executor Output Dialog */}
      {selectedOutput && (
        <Dialog open onOpenChange={() => setSelectedExecutor(null)}>
          <DialogContent className="max-w-2xl max-h-[80vh] overflow-y-auto [&>*]:min-w-0">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-3">
                <span>{selectedOutput.executor_id}</span>
                <Badge className={statusColors[selectedOutput.status]}>{selectedOutput.status.toUpperCase()}</Badge>
              </DialogTitle>
              <DialogDescription>
                Timestamp: {selectedOutput.timestamp ? new Date(selectedOutput.timestamp).toLocaleString() : "n/a"}
                {selectedOutput.duration_ms !== undefined && selectedOutput.duration_ms !== null && (
                  <span className="ml-4">Duration: {selectedOutput.duration_ms.toFixed(2)}ms</span>
                )}
              </DialogDescription>
            </DialogHeader>

            <div className="space-y-4">
              {selectedOutput.error !== undefined && selectedOutput.error !== null && selectedOutput.error !== "" && (
                <div className="bg-red-50 border border-red-200 rounded-lg p-4 w-full">
                  <div className="flex items-start gap-2 mb-3">
                    <XCircle className="w-5 h-5 text-red-500 mt-0.5" />
                    <h4 className="font-semibold text-red-900">Error Details</h4>
                  </div>
                  <ErrorDetails error={selectedOutput.error} large />
                </div>
              )}

              {isTruncatedPayload(selectedOutput.data) && (
                <div className="bg-amber-50 border border-amber-200 rounded-lg p-3 text-sm text-amber-900 flex items-center justify-between gap-2">
                  <span>
                    This output ({formatBytes(selectedOutput.data.size_bytes)}) is too large for the execution record.
                    The full content is in the result artifact.
                  </span>
                  <Button size="sm" variant="outline" onClick={openResultTab}>
                    Open Result
                  </Button>
                </div>
              )}

              <div className="overflow-hidden w-full">
                <h4 className="text-sm font-semibold mb-2">Output Data</h4>
                <textarea
                  className="w-full h-[400px] p-4 text-xs font-mono border rounded-lg resize-none bg-white"
                  disabled
                  value={selectedOutput.data !== undefined && selectedOutput.data !== null ? toJson(selectedOutput.data) : "No output data available"}
                />
              </div>

              <div className="flex justify-end">
                <Button onClick={() => setSelectedExecutor(null)}>Close</Button>
              </div>
            </div>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}
