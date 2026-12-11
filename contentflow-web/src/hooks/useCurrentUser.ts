import { useQuery } from "@tanstack/react-query";

import { apiClient } from "@/lib/api/apiClient";
import type { Pipeline } from "@/types/components";

export type ContentFlowRole =
  | "ContentFlow.Reader"
  | "ContentFlow.Operator"
  | "ContentFlow.Author"
  | "ContentFlow.Approver"
  | "ContentFlow.Admin";

export interface CurrentUser {
  object_id: string;
  display_name?: string;
  roles: ContentFlowRole[];
  is_application: boolean;
  features: {
    vaults: boolean;
    pipeline_authoring: boolean;
    pipeline_approval_required: boolean;
    self_approval_allowed: boolean;
  };
  /** Request limits of the deployment (absent on older APIs) */
  limits?: {
    upload_max_file_bytes: number;
    upload_max_files: number;
    execution_max_content_items: number;
  };
}

/**
 * The author of a pipeline's current revision, as the API determines it for separation of duties.
 */
export const revisionAuthor = (pipeline?: Pick<Pipeline, "updated_by" | "created_by"> | null): string | null =>
  pipeline?.updated_by || pipeline?.created_by || null;

/** The signed-in caller as seen by the API (identity, app roles, deployment features). */
export function useCurrentUser() {
  const query = useQuery({
    queryKey: ["current-user"],
    queryFn: () => apiClient.get<CurrentUser>("/auth/me"),
    staleTime: 5 * 60 * 1000,
    retry: 1,
  });

  const hasRole = (...roles: ContentFlowRole[]): boolean => {
    const userRoles = query.data?.roles ?? [];
    return userRoles.includes("ContentFlow.Admin") || roles.some((role) => userRoles.includes(role));
  };

  /** True when the API would reject this user's approval of the pipeline's current revision. */
  const isBlockedBySeparationOfDuties = (pipeline?: Pick<Pipeline, "updated_by" | "created_by"> | null): boolean => {
    if (!query.data || query.data.features.self_approval_allowed) return false;
    const author = revisionAuthor(pipeline);
    return !!author && author === query.data.object_id;
  };

  return { ...query, user: query.data, hasRole, isBlockedBySeparationOfDuties };
}
