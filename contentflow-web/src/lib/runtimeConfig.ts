/**
 * Runtime configuration. Containers generate /config.js at start-up from environment variables so
 * one image can be promoted across environments; local development falls back to Vite env vars.
 */
type RuntimeConfigSource = Partial<Record<
  "apiBaseUrl" | "authEnabled" | "tenantId" | "clientId" | "apiScope" | "authorityHost",
  string
>>;

declare global {
  interface Window {
    __CONTENTFLOW_CONFIG__?: RuntimeConfigSource;
  }
}

const runtime: RuntimeConfigSource =
  (typeof window !== "undefined" && window.__CONTENTFLOW_CONFIG__) || {};

const pick = (key: keyof RuntimeConfigSource, envValue: string | undefined, fallback = ""): string => {
  const value = runtime[key];
  return value && value.trim() !== "" ? value.trim() : envValue?.trim() || fallback;
};

export interface RuntimeConfig {
  apiBaseUrl: string;
  authEnabled: boolean;
  tenantId: string;
  clientId: string;
  apiScope: string;
  authority: string;
}

const authorityHost = pick("authorityHost", import.meta.env.VITE_ENTRA_AUTHORITY_HOST, "https://login.microsoftonline.com");
const tenantId = pick("tenantId", import.meta.env.VITE_ENTRA_TENANT_ID);

export const runtimeConfig: RuntimeConfig = {
  apiBaseUrl: pick("apiBaseUrl", import.meta.env.VITE_API_BASE_URL, "http://localhost:8090/api/"),
  // Authentication is on unless explicitly disabled for local development.
  authEnabled: pick("authEnabled", import.meta.env.VITE_AUTH_ENABLED, "true").toLowerCase() !== "false",
  tenantId,
  clientId: pick("clientId", import.meta.env.VITE_ENTRA_CLIENT_ID),
  apiScope: pick("apiScope", import.meta.env.VITE_ENTRA_API_SCOPE),
  authority: `${authorityHost.replace(/\/$/, "")}/${tenantId}`,
};

export const isAuthConfigured = (): boolean =>
  !runtimeConfig.authEnabled || Boolean(runtimeConfig.tenantId && runtimeConfig.clientId && runtimeConfig.apiScope);
