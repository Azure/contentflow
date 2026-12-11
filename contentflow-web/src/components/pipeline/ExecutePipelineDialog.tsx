import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { load } from "js-yaml";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AlertCircle, FileText, FolderSearch, Info, Loader2, Play, RefreshCw, Upload, X } from "lucide-react";
import { toast } from "sonner";
import { getErrorMessage, type ApiError } from "@/lib/api/apiClient";
import { listContent, uploadContent } from "@/lib/api/contentApi";
import { executePipeline } from "@/lib/api/pipelinesApi";
import { useCurrentUser } from "@/hooks/useCurrentUser";
import type {
  ContentItemInput,
  ContentListItem,
  ExecutionInputs,
  ExecutionParameterValue,
  Pipeline,
} from "@/types/components";

interface ExecutePipelineDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  pipeline: Pipeline;
  approvalRequired: boolean;
  hasUnsavedChanges: boolean;
  onExecuted: (executionId: string) => void;
}

type ParameterType = "text" | "number" | "boolean";

interface SelectedDocument {
  key: string;
  item: ContentItemInput;
  size?: number;
  uploaded?: boolean;
}

const PARAMETER_PATTERN = /\$\{inputs\.([A-Za-z_][A-Za-z0-9_]{0,63})\}/g;

/** Parameters the pipeline declares, from the API (contract) or, for older APIs, from the YAML that runs. */
const getDeclaredParameters = (pipeline: Pipeline, approvalRequired: boolean): string[] => {
  if (Array.isArray(pipeline.declared_parameters)) return pipeline.declared_parameters;
  const source = (approvalRequired ? pipeline.approved_yaml : pipeline.yaml) ?? "";
  return [...new Set([...source.matchAll(PARAMETER_PATTERN)].map((m) => m[1]))].sort();
};

/** Start executors that find their own content and don't process documents passed to the execution. */
const SELF_DISCOVERING_EXECUTORS: Record<string, string> = {
  azure_blob_input_discovery: "Azure Blob Input Discovery",
  web_scraper: "Web Scraper",
};

type YamlRecord = Record<string, unknown>;
const isRecord = (value: unknown): value is YamlRecord => typeof value === "object" && value !== null && !Array.isArray(value);

/** Names of self-discovering executors the pipeline starts with (from the YAML that runs). */
const getSelfDiscoveringStart = (pipeline: Pipeline, approvalRequired: boolean): string[] => {
  try {
    const doc = load((approvalRequired ? pipeline.approved_yaml : pipeline.yaml) ?? "");
    if (!isRecord(doc)) return [];
    const list = Array.isArray(doc.pipelines) ? (doc.pipelines as unknown[]).filter(isRecord) : [];
    const definition = list.length
      ? list.find((p) => p.name === pipeline.name) ?? list[0]
      : isRecord(doc.pipeline)
        ? doc.pipeline
        : doc;
    const executors = Array.isArray(definition.executors) ? (definition.executors as unknown[]).filter(isRecord) : [];
    const targets = new Set<string>();
    let starts: YamlRecord[];
    if (Array.isArray(definition.edges)) {
      (definition.edges as unknown[]).filter(isRecord).forEach((edge) => {
        const to = Array.isArray(edge.to) ? edge.to : [edge.to];
        to.forEach((t: unknown) => {
          if (typeof t === "string") targets.add(t);
          else if (isRecord(t) && typeof t.target === "string") targets.add(t.target);
        });
      });
      starts = executors.filter((e) => !targets.has(String(e.id)));
    } else {
      const first = Array.isArray(definition.execution_sequence) ? definition.execution_sequence[0] : executors[0]?.id;
      starts = executors.filter((e) => e.id === first);
    }
    return starts
      .map((e) => SELF_DISCOVERING_EXECUTORS[String(e.type)])
      .filter((name): name is string => Boolean(name));
  } catch {
    return [];
  }
};

const newIdempotencyKey = (): string =>
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now().toString(16)}-${Math.random().toString(16).slice(2)}-${Math.random().toString(16).slice(2)}`;

const formatSize = (bytes?: number): string => {
  if (bytes === undefined || bytes === null) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

const documentKey = (container: string | undefined, path: string) => `${container ?? ""}/${path}`;

export const ExecutePipelineDialog = ({
  open,
  onOpenChange,
  pipeline,
  approvalRequired,
  hasUnsavedChanges,
  onExecuted,
}: ExecutePipelineDialogProps) => {
  const declaredParameters = useMemo(
    () => getDeclaredParameters(pipeline, approvalRequired),
    [pipeline, approvalRequired]
  );

  const selfDiscoveringStart = useMemo(
    () => getSelfDiscoveringStart(pipeline, approvalRequired),
    [pipeline, approvalRequired]
  );

  const [selected, setSelected] = useState<SelectedDocument[]>([]);
  const [parameters, setParameters] = useState<Record<string, string>>({});
  const [parameterTypes, setParameterTypes] = useState<Record<string, ParameterType>>({});
  const [prefix, setPrefix] = useState("");
  const [browseItems, setBrowseItems] = useState<ContentListItem[]>([]);
  const [browseTruncated, setBrowseTruncated] = useState(false);
  const [browseLoading, setBrowseLoading] = useState(false);
  const [browseError, setBrowseError] = useState<string | null>(null);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { user } = useCurrentUser();
  const limits = user?.limits;
  // Reused only to retry the identical request after a network failure
  const retryKeyRef = useRef<{ key: string; fingerprint: string } | null>(null);

  const reset = useCallback(() => {
    setSelected([]);
    setParameters({});
    setParameterTypes({});
    setBrowseItems([]);
    setBrowseTruncated(false);
    setBrowseError(null);
    setUploadProgress(null);
    setUploadError(null);
    setSubmitError(null);
    retryKeyRef.current = null;
  }, []);

  const browse = useCallback(async (browsePrefix: string) => {
    setBrowseLoading(true);
    setBrowseError(null);
    try {
      const result = await listContent(browsePrefix.trim() || undefined, 200);
      setBrowseItems(result.items);
      setBrowseTruncated(result.truncated);
    } catch (error) {
      setBrowseItems([]);
      setBrowseError(getErrorMessage(error, "Failed to list documents"));
    } finally {
      setBrowseLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      reset();
      void browse("");
    }
  }, [open, reset, browse]);

  const isSelected = (container: string | undefined, path: string) =>
    selected.some((doc) => doc.key === documentKey(container, path));

  const toggleBrowseItem = (item: ContentListItem, checked: boolean) => {
    const key = documentKey(item.container, item.path);
    setSelected((prev) =>
      checked
        ? prev.some((doc) => doc.key === key)
          ? prev
          : [
              ...prev,
              {
                key,
                size: item.size,
                item: {
                  id: {
                    source_type: "azure_blob",
                    container: item.container,
                    path: item.path,
                    filename: item.path.split("/").pop() || item.path,
                  },
                },
              },
            ]
        : prev.filter((doc) => doc.key !== key)
    );
  };

  const removeSelected = (key: string) => setSelected((prev) => prev.filter((doc) => doc.key !== key));

  const handleUpload = async (files: File[]) => {
    if (files.length === 0) return;
    setUploadError(null);
    // The API rejects the whole request when any file breaks a limit, so check first
    if (limits) {
      if (files.length > limits.upload_max_files) {
        setUploadError(`Upload at most ${limits.upload_max_files} files at a time.`);
        return;
      }
      const tooLarge = files.filter((file) => file.size > limits.upload_max_file_bytes);
      if (tooLarge.length > 0) {
        setUploadError(
          `Larger than the ${formatSize(limits.upload_max_file_bytes)} upload limit: ${tooLarge.map((f) => f.name).join(", ")}`
        );
        if (fileInputRef.current) fileInputRef.current.value = "";
        return;
      }
    }
    setUploadProgress(0);
    try {
      const response = await uploadContent(files, (loaded, total) =>
        setUploadProgress(total > 0 ? Math.round((loaded / total) * 100) : 0)
      );
      setSelected((prev) => {
        const next = [...prev];
        response.items.forEach(({ id, size }) => {
          const key = documentKey(id.container, id.path);
          if (!next.some((doc) => doc.key === key)) {
            next.push({ key, size, uploaded: true, item: { id: { ...id } } });
          }
        });
        return next;
      });
      toast.success(`Uploaded ${response.items.length} document${response.items.length === 1 ? "" : "s"}`);
    } catch (error) {
      setUploadError(getErrorMessage(error, "Upload failed"));
    } finally {
      setUploadProgress(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const parameterValue = (name: string): ExecutionParameterValue | undefined => {
    const raw = parameters[name] ?? "";
    const type = parameterTypes[name] ?? "text";
    if (type === "boolean") return raw === "true";
    if (raw.trim() === "") return undefined;
    if (type === "number") {
      const value = Number(raw);
      return Number.isFinite(value) ? value : undefined;
    }
    return raw;
  };

  const missingParameters = declaredParameters.filter((name) => parameterValue(name) === undefined);
  const tooManyDocuments = !!limits && selected.length > limits.execution_max_content_items;
  const invalidNumbers = declaredParameters.filter(
    (name) => parameterTypes[name] === "number" && (parameters[name] ?? "").trim() !== "" && parameterValue(name) === undefined
  );

  const handleExecute = async () => {
    setSubmitError(null);
    const inputs: ExecutionInputs = {};
    if (selected.length > 0) inputs.content = selected.map((doc) => doc.item);
    if (declaredParameters.length > 0) {
      inputs.parameters = Object.fromEntries(
        declaredParameters.map((name) => [name, parameterValue(name) as ExecutionParameterValue])
      );
    }

    const fingerprint = JSON.stringify(inputs);
    const key =
      retryKeyRef.current && retryKeyRef.current.fingerprint === fingerprint
        ? retryKeyRef.current.key
        : newIdempotencyKey();

    setIsSubmitting(true);
    try {
      const result = await executePipeline(pipeline.id, inputs, key);
      retryKeyRef.current = null;
      toast.success(
        result.idempotent_replay ? "This execution was already accepted" : "Pipeline execution started"
      );
      onExecuted(result.execution_id);
      onOpenChange(false);
    } catch (error) {
      const status = (error as ApiError)?.status;
      // Retrying after a lost response must not start a second execution
      retryKeyRef.current = status === undefined || status >= 500 ? { key, fingerprint } : null;
      setSubmitError(getErrorMessage(error, "Failed to execute pipeline"));
    } finally {
      setIsSubmitting(false);
    }
  };

  const runsRevision = approvalRequired ? pipeline.approved_revision : pipeline.revision;

  return (
    <Dialog open={open} onOpenChange={(next) => !isSubmitting && onOpenChange(next)}>
      <DialogContent className="max-w-3xl max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Play className="w-5 h-5" />
            Execute {pipeline.name}
          </DialogTitle>
          <DialogDescription>
            {runsRevision
              ? `Runs revision ${runsRevision}${approvalRequired ? " (the approved revision)" : ""}.`
              : "Runs the saved pipeline definition."}{" "}
            Choose the documents to process and fill in the pipeline's parameters.
          </DialogDescription>
        </DialogHeader>

        {hasUnsavedChanges && (
          <Alert className="border-yellow-500 text-yellow-800">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription>
              You have unsaved changes. They are not part of this execution.
            </AlertDescription>
          </Alert>
        )}

        <section className="space-y-3">
          <div>
            <h4 className="text-sm font-semibold">Documents</h4>
            <p className="text-xs text-muted-foreground">
              Optional. Leave empty when the pipeline discovers its own content (for example with Azure Blob Input
              Discovery).
            </p>
          </div>

          {selfDiscoveringStart.length > 0 && (
            <Alert data-testid="self-discovering-notice">
              <Info className="h-4 w-4" />
              <AlertDescription>
                This pipeline starts with {selfDiscoveringStart.join(" and ")}, which finds its own content from its
                settings. Documents selected here are not processed by that step. Execute without documents, or start
                the pipeline with Azure Blob Content Retriever to process chosen documents.
              </AlertDescription>
            </Alert>
          )}

          <Tabs defaultValue="browse">
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="browse" className="gap-2">
                <FolderSearch className="w-4 h-4" /> Browse
              </TabsTrigger>
              <TabsTrigger value="upload" className="gap-2">
                <Upload className="w-4 h-4" /> Upload
              </TabsTrigger>
            </TabsList>

            <TabsContent value="browse" className="space-y-2">
              <form
                className="flex gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  void browse(prefix);
                }}
              >
                <Input
                  aria-label="Path prefix"
                  placeholder="Path prefix, for example invoices/2026/"
                  value={prefix}
                  onChange={(e) => setPrefix(e.target.value)}
                />
                <Button type="submit" variant="outline" className="gap-2" disabled={browseLoading}>
                  {browseLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
                  List
                </Button>
              </form>
              {browseError ? (
                <Alert variant="destructive">
                  <AlertCircle className="h-4 w-4" />
                  <AlertDescription>{browseError}</AlertDescription>
                </Alert>
              ) : (
                <ScrollArea className="h-48 border rounded-md">
                  <div className="p-2 space-y-1" data-testid="content-browser">
                    {browseLoading ? (
                      <div className="flex justify-center py-6">
                        <Loader2 className="w-5 h-5 animate-spin text-muted-foreground" />
                      </div>
                    ) : browseItems.length === 0 ? (
                      <p className="text-xs text-muted-foreground text-center py-6">No documents found</p>
                    ) : (
                      browseItems.map((item) => {
                        const id = `doc-${item.container}-${item.path}`;
                        return (
                          <label
                            key={id}
                            htmlFor={id}
                            className="flex items-center gap-2 px-2 py-1 rounded hover:bg-accent cursor-pointer"
                          >
                            <Checkbox
                              id={id}
                              checked={isSelected(item.container, item.path)}
                              onCheckedChange={(checked) => toggleBrowseItem(item, checked === true)}
                            />
                            <FileText className="w-4 h-4 text-muted-foreground shrink-0" />
                            <span className="text-xs font-mono truncate flex-1" title={`${item.container}/${item.path}`}>
                              {item.path}
                            </span>
                            <span className="text-xs text-muted-foreground shrink-0">{formatSize(item.size)}</span>
                            {item.last_modified && (
                              <span className="text-xs text-muted-foreground shrink-0 hidden md:inline">
                                {new Date(item.last_modified).toLocaleString()}
                              </span>
                            )}
                          </label>
                        );
                      })
                    )}
                  </div>
                </ScrollArea>
              )}
              {browseTruncated && (
                <p className="text-xs text-muted-foreground">
                  Showing the first {browseItems.length} documents. Narrow the prefix to see more.
                </p>
              )}
            </TabsContent>

            <TabsContent value="upload" className="space-y-2">
              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDragging(true);
                }}
                onDragLeave={() => setIsDragging(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setIsDragging(false);
                  void handleUpload(Array.from(e.dataTransfer.files));
                }}
                className={`border-2 border-dashed rounded-lg p-6 text-center transition-colors ${
                  isDragging ? "border-primary bg-primary/10" : "border-border"
                }`}
              >
                <Upload className="w-8 h-8 mx-auto mb-2 text-muted-foreground" />
                <p className="text-sm mb-2">Drop files here, or</p>
                <Button
                  type="button"
                  variant="outline"
                  disabled={uploadProgress !== null}
                  onClick={() => fileInputRef.current?.click()}
                >
                  Choose files
                </Button>
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  className="hidden"
                  data-testid="execute-upload-input"
                  onChange={(e) => void handleUpload(Array.from(e.target.files ?? []))}
                />
                <p className="text-xs text-muted-foreground mt-2">
                  Uploaded documents are stored for this execution and selected automatically.
                  {limits &&
                    ` Up to ${limits.upload_max_files} files per upload, ${formatSize(limits.upload_max_file_bytes)} each.`}
                </p>
              </div>
              {uploadProgress !== null && (
                <div className="space-y-1">
                  <Progress value={uploadProgress} />
                  <p className="text-xs text-muted-foreground">Uploading… {uploadProgress}%</p>
                </div>
              )}
              {uploadError && (
                <Alert variant="destructive">
                  <AlertCircle className="h-4 w-4" />
                  <AlertDescription>{uploadError}</AlertDescription>
                </Alert>
              )}
            </TabsContent>
          </Tabs>

          <div>
            <h5 className="text-xs font-semibold mb-1">
              Selected ({selected.length}
              {limits ? ` of at most ${limits.execution_max_content_items}` : ""})
            </h5>
            {tooManyDocuments && (
              <p className="text-xs text-red-500 mb-1">
                An execution accepts at most {limits?.execution_max_content_items} documents. Remove some.
              </p>
            )}
            {selected.length === 0 ? (
              <p className="text-xs text-muted-foreground">No documents selected.</p>
            ) : (
              <ul className="space-y-1" data-testid="selected-documents">
                {selected.map((doc) => (
                  <li key={doc.key} className="flex items-center gap-2 text-xs bg-muted rounded px-2 py-1">
                    <FileText className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
                    <span className="font-mono truncate flex-1" title={doc.key}>
                      {doc.item.id.path}
                    </span>
                    {doc.uploaded && <span className="text-muted-foreground">uploaded</span>}
                    <span className="text-muted-foreground">{formatSize(doc.size)}</span>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-5 w-5"
                      aria-label={`Remove ${doc.item.id.path}`}
                      onClick={() => removeSelected(doc.key)}
                    >
                      <X className="w-3 h-3" />
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        <section className="space-y-3 border-t pt-4">
          <div>
            <h4 className="text-sm font-semibold">Parameters</h4>
            <p className="text-xs text-muted-foreground">
              {declaredParameters.length === 0
                ? "This pipeline declares no ${inputs.<name>} parameters."
                : "Values for the ${inputs.<name>} placeholders in the pipeline. All are required."}
            </p>
          </div>
          {declaredParameters.map((name) => {
            const type = parameterTypes[name] ?? "text";
            return (
              <div key={name} className="grid grid-cols-[1fr_8rem] gap-2 items-end">
                <div className="space-y-1">
                  <Label htmlFor={`param-${name}`} className="text-xs font-mono">
                    {name}
                    <span className="text-red-500 ml-1">*</span>
                  </Label>
                  {type === "boolean" ? (
                    <Select
                      value={parameters[name] === "true" ? "true" : "false"}
                      onValueChange={(value) => setParameters((prev) => ({ ...prev, [name]: value }))}
                    >
                      <SelectTrigger id={`param-${name}`} className="h-8 text-sm">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="true">true</SelectItem>
                        <SelectItem value="false">false</SelectItem>
                      </SelectContent>
                    </Select>
                  ) : (
                    <Input
                      id={`param-${name}`}
                      className="h-8 text-sm"
                      inputMode={type === "number" ? "decimal" : undefined}
                      value={parameters[name] ?? ""}
                      onChange={(e) => setParameters((prev) => ({ ...prev, [name]: e.target.value }))}
                    />
                  )}
                </div>
                <Select
                  value={type}
                  onValueChange={(value) => {
                    setParameterTypes((prev) => ({ ...prev, [name]: value as ParameterType }));
                    if (value === "boolean") setParameters((prev) => ({ ...prev, [name]: prev[name] === "true" ? "true" : "false" }));
                  }}
                >
                  <SelectTrigger aria-label={`Type of ${name}`} className="h-8 text-sm">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="text">Text</SelectItem>
                    <SelectItem value="number">Number</SelectItem>
                    <SelectItem value="boolean">Boolean</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            );
          })}
          {invalidNumbers.length > 0 && (
            <p className="text-xs text-red-500">Not a number: {invalidNumbers.join(", ")}</p>
          )}
        </section>

        {submitError && (
          <Alert variant="destructive" data-testid="execute-error">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription className="whitespace-pre-wrap">{submitError}</AlertDescription>
          </Alert>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={isSubmitting}>
            Cancel
          </Button>
          <Button
            onClick={() => void handleExecute()}
            disabled={isSubmitting || uploadProgress !== null || missingParameters.length > 0 || tooManyDocuments}
            title={missingParameters.length > 0 ? `Missing parameters: ${missingParameters.join(", ")}` : undefined}
            className="gap-2"
          >
            {isSubmitting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
            Execute
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
