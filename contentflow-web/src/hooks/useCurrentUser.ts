import { useQuery } from "@tanstack/react-query";

import { apiClient } from "@/lib/api/apiClient";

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
}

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

  return { ...query, user: query.data, hasRole };
}
