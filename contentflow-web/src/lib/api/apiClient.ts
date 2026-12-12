/// <reference types="vite/client" />
import { getAccessToken } from "@/lib/auth/msal";
import { runtimeConfig } from "@/lib/runtimeConfig";

/**
 * API Client Configuration
 */
export interface ApiConfig {
  baseURL: string;
  timeout?: number;
  headers?: Record<string, string>;
}

/**
 * API Error Response
 */
export interface ApiError {
  message: string;
  status?: number;
  detail?: unknown;
  /** Seconds to wait before retrying (from Retry-After on 429/503 responses) */
  retryAfterSeconds?: number;
}

/** Parse a Retry-After header (seconds or HTTP date) into seconds. */
const parseRetryAfter = (value: string | null): number | undefined => {
  if (!value) return undefined;
  const seconds = Number(value);
  if (Number.isFinite(seconds)) return Math.max(0, seconds);
  const date = Date.parse(value);
  return Number.isNaN(date) ? undefined : Math.max(0, Math.ceil((date - Date.now()) / 1000));
};

/** Build the error for a failed response, with a readable message for rate limiting. */
const toApiError = (status: number, statusText: string, body: unknown, retryAfter: string | null): ApiError => {
  const retryAfterSeconds = parseRetryAfter(retryAfter);
  let message = formatErrorDetail(body, statusText || `HTTP ${status}`);
  if (status === 429) {
    message = `Too many requests. ${retryAfterSeconds !== undefined ? `Try again in ${retryAfterSeconds} s.` : "Try again shortly."}`;
  }
  return { message, status, detail: body, retryAfterSeconds };
};

/** True when the error is a rate-limit (429) response. */
export const isRateLimited = (error: unknown): error is ApiError =>
  typeof error === "object" && error !== null && (error as ApiError).status === 429;

type QueryParams = Record<string, string | number | boolean | undefined | null | Array<string | number>>;

/**
 * Request options for fetch
 */
interface RequestOptions extends Omit<RequestInit, "body"> {
  params?: QueryParams;
  responseType?: "json" | "blob" | "text";
  body?: unknown;
  /** Per-request timeout in milliseconds (defaults to the client timeout). */
  timeout?: number;
}

/** Upload progress callback (bytes sent, total bytes). */
export type UploadProgressHandler = (loaded: number, total: number) => void;

const UPLOAD_TIMEOUT_MS = 30 * 60 * 1000;

/**
 * Default API configuration
 */
const defaultConfig: ApiConfig = {
  baseURL: runtimeConfig.apiBaseUrl,
  timeout: 30000,
  headers: {
    "Content-Type": "application/json",
  },
};

/**
 * Turn a FastAPI error body (`{"detail": "..."}` or a 422 validation list) into a readable message.
 */
export const formatErrorDetail = (body: unknown, fallback: string): string => {
  if (!body || typeof body !== "object") return fallback;
  const { detail, message } = body as { detail?: unknown; message?: unknown };
  if (typeof message === "string" && message) return message;
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail)) {
    const parts = detail.map((item) => {
      if (item && typeof item === "object") {
        const { loc, msg } = item as { loc?: unknown; msg?: unknown };
        const where = Array.isArray(loc) ? loc.filter((p) => p !== "body").join(".") : "";
        return where ? `${where}: ${String(msg ?? "")}` : String(msg ?? "");
      }
      return String(item);
    });
    return parts.filter(Boolean).join("; ") || fallback;
  }
  return fallback;
};

/**
 * API Client class using native fetch
 */
class ApiClient {
  private config: ApiConfig;

  constructor(config: ApiConfig) {
    this.config = config;
  }

  /**
   * Build full URL with base URL and path
   */
  private buildUrl(path: string, params?: QueryParams): string {
    const url = new URL(path.startsWith("/") ? path.slice(1) : path, this.config.baseURL);

    if (params) {
      Object.entries(params).forEach(([key, value]) => {
        if (value !== undefined && value !== null && value !== "") {
          if (Array.isArray(value)) {
            value.forEach((v) => url.searchParams.append(key, String(v)));
          } else {
            url.searchParams.append(key, String(value));
          }
        }
      });
    }

    return url.toString();
  }

  /**
   * Get default headers including the Microsoft Entra access token
   */
  private async getHeaders(customHeaders?: HeadersInit): Promise<Record<string, string>> {
    const headers: Record<string, string> = {
      ...this.config.headers,
    };

    if (customHeaders) {
      if (customHeaders instanceof Headers) {
        customHeaders.forEach((value, key) => {
          headers[key] = value;
        });
      } else if (Array.isArray(customHeaders)) {
        customHeaders.forEach(([key, value]) => {
          headers[key] = value;
        });
      } else {
        Object.assign(headers, customHeaders);
      }
    }

    // Bearer token from MSAL's token cache (never persisted by the application itself)
    const token = await getAccessToken();
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    return headers;
  }

  /**
   * Handle fetch with timeout
   */
  private async fetchWithTimeout(url: string, options: RequestInit, timeout?: number): Promise<Response> {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), timeout ?? this.config.timeout);

    try {
      const response = await fetch(url, {
        ...options,
        signal: controller.signal,
      });
      clearTimeout(timeoutId);
      return response;
    } catch (error) {
      clearTimeout(timeoutId);
      if ((error as Error).name === "AbortError") {
        throw new Error("Request timeout", { cause: error });
      }
      throw error;
    }
  }

  /**
   * Handle response and errors
   */
  private async handleResponse<T>(response: Response, responseType: "json" | "blob" | "text" = "json"): Promise<T> {
    if (!response.ok) {
      let errorData: unknown;
      try {
        errorData = await response.json();
      } catch {
        errorData = { message: response.statusText };
      }

      throw toApiError(response.status, response.statusText, errorData, response.headers.get("Retry-After"));
    }

    if (responseType === "blob") {
      return (await response.blob()) as T;
    } else if (responseType === "text") {
      return (await response.text()) as T;
    }
    return (await response.json()) as T;
  }

  /**
   * Perform request
   */
  private async request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
    const { params, responseType = "json", headers: customHeaders, body, timeout, ...fetchOptions } = options;

    const url = this.buildUrl(path, params);
    const headers = await this.getHeaders(customHeaders);

    // Don't set Content-Type for FormData (browser will set it with boundary)
    if (body instanceof FormData) {
      delete headers["Content-Type"];
    }

    try {
      const response = await this.fetchWithTimeout(url, {
        method,
        headers,
        body: body instanceof FormData ? body : body !== undefined ? JSON.stringify(body) : undefined,
        ...fetchOptions,
      }, timeout);

      return await this.handleResponse<T>(response, responseType);
    } catch (error) {
      if ((error as ApiError).status !== undefined) {
        throw error; // Already an ApiError
      }

      const apiError: ApiError = {
        message: (error as Error).message || "No response from server. Please check your connection.",
        detail: error,
      };

      throw apiError;
    }
  }

  /**
   * Open a streaming GET request (e.g. Server-Sent Events) with authentication headers.
   */
  async stream(path: string, signal: AbortSignal): Promise<Response> {
    const headers = await this.getHeaders({ Accept: "text/event-stream" });
    delete headers["Content-Type"];
    const response = await fetch(this.buildUrl(path), { method: "GET", headers, signal, cache: "no-store" });
    if (!response.ok) {
      await this.handleResponse(response);
    }
    return response;
  }

  /**
   * Multipart upload with progress reporting. fetch() cannot report upload progress, so this uses
   * XMLHttpRequest with the same bearer token and error handling as the other requests.
   */
  async upload<T>(path: string, formData: FormData, onProgress?: UploadProgressHandler, signal?: AbortSignal): Promise<T> {
    const headers = await this.getHeaders();
    delete headers["Content-Type"];
    const url = this.buildUrl(path);

    return new Promise<T>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", url);
      xhr.timeout = UPLOAD_TIMEOUT_MS;
      Object.entries(headers).forEach(([key, value]) => xhr.setRequestHeader(key, value));
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) onProgress?.(event.loaded, event.total);
      };
      xhr.onload = () => {
        let body: unknown;
        try {
          body = xhr.responseText ? JSON.parse(xhr.responseText) : null;
        } catch {
          body = { message: xhr.statusText };
        }
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(body as T);
        } else {
          reject(toApiError(xhr.status, xhr.statusText, body, xhr.getResponseHeader("Retry-After")));
        }
      };
      xhr.onerror = () => reject({ message: "Upload failed. Please check your connection." } satisfies ApiError);
      xhr.ontimeout = () => reject({ message: "Upload timed out" } satisfies ApiError);
      xhr.onabort = () => reject({ message: "Upload cancelled" } satisfies ApiError);
      signal?.addEventListener("abort", () => xhr.abort());
      xhr.send(formData);
    });
  }

  /**
   * Get current API client configuration
   */
  getConfig(): ApiConfig {
    return this.config;
  }

  async get<T>(path: string, options?: RequestOptions): Promise<T> {
    return this.request<T>("GET", path, options);
  }

  async post<T>(path: string, data?: unknown, options?: RequestOptions): Promise<T> {
    return this.request<T>("POST", path, { ...options, body: data });
  }

  async put<T>(path: string, data?: unknown, options?: RequestOptions): Promise<T> {
    return this.request<T>("PUT", path, { ...options, body: data });
  }

  async patch<T>(path: string, data?: unknown, options?: RequestOptions): Promise<T> {
    return this.request<T>("PATCH", path, { ...options, body: data });
  }

  async delete<T>(path: string, options?: RequestOptions): Promise<T> {
    return this.request<T>("DELETE", path, options);
  }
}

/**
 * Create API client with configuration
 */
export const createApiClient = (config?: Partial<ApiConfig>): ApiClient => {
  const mergedConfig = { ...defaultConfig, ...config };
  return new ApiClient(mergedConfig);
};

/**
 * Default API client instance
 */
export const apiClient = createApiClient();

/**
 * Helper to read the message of an error thrown by the API client (or any other error).
 */
export const getErrorMessage = (error: unknown, fallback = "An unexpected error occurred"): string => {
  if (typeof error === "object" && error !== null && "message" in error) {
    const message = (error as { message?: unknown }).message;
    if (typeof message === "string" && message) return message;
  }
  return fallback;
};
