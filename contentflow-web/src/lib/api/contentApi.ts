import { apiClient, type UploadProgressHandler } from "./apiClient";
import type { ContentListResponse, ContentUploadResponse } from "@/types/components";

/**
 * Content API: documents in the deployment's execution content container, used as `inputs.content`.
 */

/**
 * List documents under a prefix (ContentFlow.Reader or ContentFlow.Operator).
 */
export const listContent = async (prefix?: string, limit = 200): Promise<ContentListResponse> => {
  return apiClient.get<ContentListResponse>("/content/", { params: { prefix, limit } });
};

/**
 * Upload documents for an execution (ContentFlow.Operator). Each returned item's `id` can be used
 * directly in `inputs.content`.
 */
export const uploadContent = async (
  files: File[],
  onProgress?: UploadProgressHandler,
  signal?: AbortSignal
): Promise<ContentUploadResponse> => {
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file, file.name));
  return apiClient.upload<ContentUploadResponse>("/content/uploads", formData, onProgress, signal);
};
