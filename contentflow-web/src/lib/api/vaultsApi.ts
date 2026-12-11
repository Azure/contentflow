import { apiClient, type UploadProgressHandler } from "./apiClient";

import type {
  Vault,
  CreateVaultRequest,
  UpdateVaultRequest,
  VaultExecution,
  VaultCrawlCheckpoint,
  VaultContentUploadResponse,
} from "@/types/components";

/**
 * Vaults API. Collection routes use the canonical trailing-slash form.
 */

export const getVaults = async (): Promise<Vault[]> => {
  return apiClient.get<Vault[]>("/vaults/");
};

export const getVaultById = async (vaultId: string): Promise<Vault> => {
  return apiClient.get<Vault>(`/vaults/${encodeURIComponent(vaultId)}`);
};

export const createVault = async (vault: CreateVaultRequest): Promise<Vault> => {
  return apiClient.post<Vault>("/vaults/", vault);
};

export const updateVault = async (vaultId: string, updates: UpdateVaultRequest): Promise<Vault> => {
  return apiClient.put<Vault>(`/vaults/${encodeURIComponent(vaultId)}`, updates);
};

export const deleteVault = async (vaultId: string): Promise<void> => {
  await apiClient.delete(`/vaults/${encodeURIComponent(vaultId)}`);
};

/**
 * Upload documents into the source location of the vault's input executor
 * (ContentFlow.Author or ContentFlow.Operator). Per-file conflicts are reported in `failed`.
 */
export const uploadVaultContent = async (
  vaultId: string,
  files: File[],
  onProgress?: UploadProgressHandler,
  signal?: AbortSignal
): Promise<VaultContentUploadResponse> => {
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file, file.name));
  return apiClient.upload<VaultContentUploadResponse>(
    `/vaults/${encodeURIComponent(vaultId)}/content`,
    formData,
    onProgress,
    signal
  );
};

/**
 * Get vault executions for a specific vault
 */
export const getVaultExecutions = async (
  vaultId: string,
  dateRange?: { start_date?: string; end_date?: string }
): Promise<VaultExecution[]> => {
  return apiClient.get<VaultExecution[]>(`/vaults/executions/${encodeURIComponent(vaultId)}`, {
    params: { start_date: dateRange?.start_date, end_date: dateRange?.end_date },
  });
};

/**
 * Get vault crawl checkpoints for a specific vault
 */
export const getVaultCrawlCheckpoints = async (vaultId: string): Promise<VaultCrawlCheckpoint[]> => {
  return apiClient.get<VaultCrawlCheckpoint[]>(`/vaults/crawl-checkpoints/${encodeURIComponent(vaultId)}`);
};
