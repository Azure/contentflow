import { useCallback, useRef, useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Upload, FileText, X, CheckCircle, AlertCircle, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { uploadVaultContent } from "@/lib/api/vaultsApi";
import { getErrorMessage, isRateLimited } from "@/lib/api/apiClient";
import { useCurrentUser } from "@/hooks/useCurrentUser";

interface UploadContentDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  vaultId: string;
  vaultName: string;
  onUploadComplete?: () => void;
}

interface UploadFile {
  id: string;
  file: File;
  status: "pending" | "uploading" | "success" | "error";
  progress: number;
  error?: string;
  /** Where the file was stored (container/path) */
  location?: string;
}

const formatFileSize = (bytes: number) => {
  if (bytes === 0) return "0 Bytes";
  const k = 1024;
  const sizes = ["Bytes", "KB", "MB", "GB"];
  const i = Math.min(Math.floor(Math.log(bytes) / Math.log(k)), sizes.length - 1);
  return Math.round((bytes / Math.pow(k, i)) * 100) / 100 + " " + sizes[i];
};

let fileCounter = 0;

const MAX_RATE_LIMIT_RETRIES = 3;
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Uploads documents into the source location of the vault's input executor (the container and
 * prefix of its Azure Blob Input Discovery step). The next crawl picks them up.
 */
export const UploadContentDialog = ({
  open,
  onOpenChange,
  vaultId,
  vaultName,
  onUploadComplete,
}: UploadContentDialogProps) => {
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const { user } = useCurrentUser();
  const maxFileBytes = user?.limits?.upload_max_file_bytes;

  const addFiles = useCallback(
    (newFiles: File[]) => {
      setFiles((prev) => [
        ...prev,
        ...newFiles.map((file): UploadFile => {
          const id = `upload-${++fileCounter}`;
          if (maxFileBytes !== undefined && file.size > maxFileBytes) {
            return { id, file, status: "error", progress: 0, error: `Larger than the ${formatFileSize(maxFileBytes)} upload limit` };
          }
          return { id, file, status: "pending", progress: 0 };
        }),
      ]);
    },
    [maxFileBytes]
  );

  const update = (id: string, patch: Partial<UploadFile>) =>
    setFiles((prev) => prev.map((f) => (f.id === id ? { ...f, ...patch } : f)));

  const handleUpload = async () => {
    const pending = files.filter(
      (f) => (f.status === "pending" || f.status === "error") && (maxFileBytes === undefined || f.file.size <= maxFileBytes)
    );
    if (pending.length === 0) {
      toast.error("No files to upload");
      return;
    }

    setIsUploading(true);
    let succeeded = 0;
    let failed = 0;
    // One request per file keeps progress and per-file errors exact
    for (const item of pending) {
      update(item.id, { status: "uploading", progress: 0, error: undefined });
      try {
        const upload = () =>
          uploadVaultContent(vaultId, [item.file], (loaded, total) =>
            update(item.id, { progress: total > 0 ? Math.round((loaded / total) * 100) : 0 })
          );
        let response;
        for (let attempt = 0; ; attempt++) {
          try {
            response = await upload();
            break;
          } catch (error) {
            // Rate limited: wait as instructed by Retry-After, then try the same file again
            if (!isRateLimited(error) || attempt >= MAX_RATE_LIMIT_RETRIES) throw error;
            const waitSeconds = Math.min(error.retryAfterSeconds ?? 10, 60);
            update(item.id, { progress: 0, error: `Rate limited, retrying in ${waitSeconds} s` });
            await sleep(waitSeconds * 1000);
            update(item.id, { error: undefined });
          }
        }
        if (response.uploaded.length > 0) {
          const stored = response.uploaded[0];
          update(item.id, { status: "success", progress: 100, location: `${stored.container}/${stored.path}` });
          succeeded += 1;
        } else {
          update(item.id, { status: "error", error: response.failed[0]?.error || "Upload failed" });
          failed += 1;
        }
      } catch (error) {
        update(item.id, { status: "error", error: getErrorMessage(error, "Upload failed") });
        failed += 1;
      }
    }
    setIsUploading(false);

    if (succeeded > 0) {
      toast.success(`Uploaded ${succeeded} file(s). The vault's next crawl processes them.`);
      onUploadComplete?.();
    }
    if (failed > 0) {
      toast.error(`${failed} file(s) failed to upload`);
    }
  };

  const handleOpenChange = (next: boolean) => {
    if (isUploading) return;
    if (!next) setFiles([]);
    onOpenChange(next);
  };

  const pendingCount = files.filter((f) => f.status === "pending" || f.status === "error").length;

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="max-w-3xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Upload Content to {vaultName}</DialogTitle>
          <DialogDescription>
            Files are stored in the source location of the vault's input step (its storage container and prefix).
            The vault processes them on its next crawl. Existing files with the same name are not overwritten.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-2">
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={(e) => {
              e.preventDefault();
              setIsDragging(false);
            }}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragging(false);
              addFiles(Array.from(e.dataTransfer.files));
            }}
            className={`border-2 border-dashed rounded-lg p-8 text-center transition-colors ${
              isDragging ? "border-primary bg-primary/10" : "border-border hover:border-primary/50"
            }`}
          >
            <Upload className="w-12 h-12 mx-auto mb-4 text-muted-foreground" />
            <p className="text-lg font-medium mb-2">Drag and drop files here, or click to browse</p>
            <p className="text-sm text-muted-foreground mb-4">
              Upload the file types the vault's pipeline discovers (for example PDF, DOCX, PPTX, XLSX).
            </p>
            <Button variant="outline" onClick={() => inputRef.current?.click()} disabled={isUploading}>
              Browse Files
            </Button>
            <input
              ref={inputRef}
              type="file"
              multiple
              data-testid="vault-upload-input"
              onChange={(e) => {
                addFiles(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
              className="hidden"
            />
          </div>

          {files.length > 0 && (
            <div className="space-y-2 max-h-64 overflow-y-auto" data-testid="vault-upload-files">
              <h4 className="font-medium text-sm">Files ({files.length})</h4>
              {files.map((file) => (
                <div key={file.id} className="flex items-center gap-3 p-3 bg-muted rounded-lg">
                  <FileText className="w-5 h-5 text-muted-foreground shrink-0" />
                  <div className="flex-1 min-w-0">
                    <p className="text-sm font-medium truncate">{file.file.name}</p>
                    <p className="text-xs text-muted-foreground truncate">
                      {formatFileSize(file.file.size)}
                      {file.location && <span className="ml-2 font-mono">→ {file.location}</span>}
                    </p>
                    {file.status === "uploading" && (
                      <div className="w-full bg-secondary rounded-full h-1.5 mt-1">
                        <div className="bg-primary h-1.5 rounded-full transition-all" style={{ width: `${file.progress}%` }} />
                      </div>
                    )}
                    {file.status === "error" && file.error && (
                      <p className="text-xs text-destructive mt-1">{file.error}</p>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    {file.status === "uploading" && <Loader2 className="w-5 h-5 animate-spin text-muted-foreground" />}
                    {file.status === "success" && <CheckCircle className="w-5 h-5 text-green-500" aria-label="Uploaded" />}
                    {file.status === "error" && <AlertCircle className="w-5 h-5 text-destructive" aria-label="Failed" />}
                    {(file.status === "pending" || file.status === "error") && !isUploading && (
                      <Button
                        size="icon"
                        variant="ghost"
                        aria-label={`Remove ${file.file.name}`}
                        onClick={() => setFiles((prev) => prev.filter((f) => f.id !== file.id))}
                      >
                        <X className="w-4 h-4" />
                      </Button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => handleOpenChange(false)} disabled={isUploading}>
            Close
          </Button>
          <Button onClick={() => void handleUpload()} disabled={pendingCount === 0 || isUploading} className="gap-2">
            {isUploading && <Loader2 className="w-4 h-4 animate-spin" />}
            Upload {pendingCount} File(s)
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
