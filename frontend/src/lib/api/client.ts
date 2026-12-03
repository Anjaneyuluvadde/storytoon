import { buildApiMediaUrl, getApiBaseUrl } from "../config";
import type { paths } from "./schema";
import type {
  BackgroundResponse,
  CharacterResponse,
  ErrorEnvelope,
  GenerateProjectRequest,
  LoginRequest,
  LogoutResponse,
  MusicResponse,
  ProjectCreate,
  ProjectListResponse,
  ProjectResponse,
  ProjectScenesUpdate,
  ProjectStatusResponse,
  ProjectUpdate,
  RegisterRequest,
  RenderProjectRequest,
  RenderStatusResponse,
  SfxResponse,
  TimelineResponse,
  UserResponse,
} from "./types";

const STATE_CHANGING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

const FRIENDLY_ERROR_MESSAGES: Readonly<Record<string, string>> = {
  invalid_credentials: "Incorrect email or password. Please try again.",
  email_already_registered: "An account with this email already exists.",
  rate_limited: "Too many attempts. Please wait a moment before trying again.",
  csrf_header_required: "Security header check failed. Please refresh and try again.",
  unauthenticated: "Your session has expired. Please sign in again.",
  unauthorized: "Your session has expired. Please sign in again.",
  not_found: "The requested resource could not be found.",
  service_unavailable: "A required backend service is currently unavailable.",
  upstream_error: "An external AI or speech provider failed. Please retry shortly.",
  network_error: "Cannot reach the StoryToon server. Check your connection and try again.",
};

export type FetchLike = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly rawMessage: string;
  readonly retryAfterSec?: number;

  constructor(params: {
    status: number;
    code: string;
    message: string;
    rawMessage?: string;
    retryAfterSec?: number;
  }) {
    super(params.message);
    this.name = "ApiError";
    this.status = params.status;
    this.code = params.code;
    this.rawMessage = params.rawMessage ?? params.message;
    this.retryAfterSec = params.retryAfterSec;
  }
}

export function mapErrorToFriendlyMessage(code: string, serverMessage: string): string {
  if (
    code === "validation_error" ||
    code === "conflict" ||
    code === "bad_request" ||
    code === "forbidden"
  ) {
    return serverMessage || "Request could not be completed.";
  }
  return (
    FRIENDLY_ERROR_MESSAGES[code] ?? (serverMessage || "Something went wrong. Please try again.")
  );
}

export interface ClientRuntimeConfig {
  fetchFn?: FetchLike;
  baseUrl?: string;
  onUnauthorized?: () => void;
}

function defaultUnauthorizedRedirect(): void {
  if (typeof window === "undefined") {
    return;
  }
  const path = `${window.location.pathname}${window.location.search}`;
  if (window.location.pathname === "/login" || window.location.pathname === "/register") {
    return;
  }
  const target = new URL("/login", window.location.origin);
  target.searchParams.set("next", path || "/");
  window.location.replace(target.toString());
}

let runtimeConfig: ClientRuntimeConfig = {};

export function configureApiClient(nextConfig: ClientRuntimeConfig): void {
  runtimeConfig = { ...nextConfig };
}

function resolveFetch(): FetchLike {
  if (runtimeConfig.fetchFn) {
    return runtimeConfig.fetchFn;
  }
  return globalThis.fetch.bind(globalThis);
}

function parseErrorEnvelope(payload: unknown): ErrorEnvelope | null {
  if (typeof payload !== "object" || payload === null) {
    return null;
  }
  const record = payload as Record<string, unknown>;
  const inner = record.error;
  if (typeof inner !== "object" || inner === null) {
    return null;
  }
  const errObj = inner as Record<string, unknown>;
  if (typeof errObj.code === "string" && typeof errObj.message === "string") {
    return { error: { code: errObj.code, message: errObj.message } };
  }
  return null;
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  formData?: FormData;
  signal?: AbortSignal;
  skipAuthRedirect?: boolean;
}

export async function apiRequest<TResponse>(
  path: keyof paths | string,
  options: RequestOptions = {},
): Promise<TResponse> {
  const method = options.method ?? "GET";
  const base = runtimeConfig.baseUrl ?? getApiBaseUrl();
  const url = `${base}${path}`;

  const headers = new Headers();
  if (STATE_CHANGING_METHODS.has(method)) {
    headers.set("X-Requested-With", "XMLHttpRequest");
  }

  let bodyInit: BodyInit | undefined;
  if (options.formData !== undefined) {
    bodyInit = options.formData;
  } else if (options.body !== undefined) {
    headers.set("Content-Type", "application/json");
    bodyInit = JSON.stringify(options.body);
  }

  let response: Response;
  try {
    response = await resolveFetch()(url, {
      method,
      headers,
      body: bodyInit,
      credentials: "include",
      signal: options.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError({
      status: 0,
      code: "network_error",
      message: FRIENDLY_ERROR_MESSAGES.network_error ?? "Network error.",
      rawMessage: err instanceof Error ? err.message : String(err),
    });
  }

  if (!response.ok) {
    let parsedJson: unknown = null;
    try {
      parsedJson = await response.json();
    } catch {
      parsedJson = null;
    }

    const envelope = parseErrorEnvelope(parsedJson);
    const code = envelope?.error.code ?? `http_${response.status}`;
    const rawMessage = envelope?.error.message ?? (response.statusText || "Request failed.");
    const retryAfterRaw = response.headers.get("Retry-After");
    const retryAfterSec =
      retryAfterRaw && /^\d+$/.test(retryAfterRaw.trim())
        ? Number(retryAfterRaw.trim())
        : undefined;

    if (response.status === 401 && !options.skipAuthRedirect) {
      const handler = runtimeConfig.onUnauthorized ?? defaultUnauthorizedRedirect;
      handler();
    }

    throw new ApiError({
      status: response.status,
      code,
      rawMessage,
      message: mapErrorToFriendlyMessage(code, rawMessage),
      retryAfterSec,
    });
  }

  if (response.status === 204) {
    return undefined as TResponse;
  }
  return (await response.json()) as TResponse;
}

export const apiClient = {
  auth: {
    me: (options?: { skipAuthRedirect?: boolean }): Promise<UserResponse> =>
      apiRequest<UserResponse>("/auth/me", {
        method: "GET",
        skipAuthRedirect: options?.skipAuthRedirect,
      }),
    register: (payload: RegisterRequest): Promise<UserResponse> =>
      apiRequest<UserResponse>("/auth/register", {
        method: "POST",
        body: payload,
        skipAuthRedirect: true,
      }),
    login: (payload: LoginRequest): Promise<UserResponse> =>
      apiRequest<UserResponse>("/auth/login", {
        method: "POST",
        body: payload,
        skipAuthRedirect: true,
      }),
    logout: (): Promise<LogoutResponse> =>
      apiRequest<LogoutResponse>("/auth/logout", {
        method: "POST",
        skipAuthRedirect: true,
      }),
  },

  assets: {
    listCharacters: (): Promise<CharacterResponse[]> =>
      apiRequest<CharacterResponse[]>("/characters"),
    listBackgrounds: (): Promise<BackgroundResponse[]> =>
      apiRequest<BackgroundResponse[]>("/backgrounds"),
    listMusic: (): Promise<MusicResponse[]> => apiRequest<MusicResponse[]>("/music"),
    listSfx: (): Promise<SfxResponse[]> => apiRequest<SfxResponse[]>("/sfx"),
    uploadCharacter: (formData: FormData): Promise<CharacterResponse> =>
      apiRequest<CharacterResponse>("/characters/upload", {
        method: "POST",
        formData,
      }),
    uploadBackground: (formData: FormData): Promise<BackgroundResponse> =>
      apiRequest<BackgroundResponse>("/backgrounds/upload", {
        method: "POST",
        formData,
      }),
  },

  projects: {
    list: (params: { limit?: number; offset?: number } = {}): Promise<ProjectListResponse> => {
      const search = new URLSearchParams();
      if (params.limit !== undefined) {
        search.set("limit", String(params.limit));
      }
      if (params.offset !== undefined) {
        search.set("offset", String(params.offset));
      }
      const suffix = search.toString() ? `?${search.toString()}` : "";
      return apiRequest<ProjectListResponse>(`/projects${suffix}`);
    },
    get: (projectId: string): Promise<ProjectResponse> =>
      apiRequest<ProjectResponse>(`/projects/${encodeURIComponent(projectId)}`),
    create: (payload: ProjectCreate): Promise<ProjectResponse> =>
      apiRequest<ProjectResponse>("/projects", { method: "POST", body: payload }),
    update: (projectId: string, payload: ProjectUpdate): Promise<ProjectResponse> =>
      apiRequest<ProjectResponse>(`/projects/${encodeURIComponent(projectId)}`, {
        method: "PATCH",
        body: payload,
      }),
    delete: (projectId: string): Promise<void> =>
      apiRequest<void>(`/projects/${encodeURIComponent(projectId)}`, { method: "DELETE" }),
    analyze: (projectId: string): Promise<ProjectResponse> =>
      apiRequest<ProjectResponse>(`/projects/${encodeURIComponent(projectId)}/analyze`, {
        method: "POST",
      }),
    saveScenes: (projectId: string, payload: ProjectScenesUpdate): Promise<ProjectResponse> =>
      apiRequest<ProjectResponse>(`/projects/${encodeURIComponent(projectId)}/scenes`, {
        method: "PUT",
        body: payload,
      }),
    voice: (projectId: string, allowNeedsReview = false): Promise<ProjectResponse> =>
      apiRequest<ProjectResponse>(`/projects/${encodeURIComponent(projectId)}/voice`, {
        method: "POST",
        body: { allow_needs_review: allowNeedsReview },
      }),
    buildTimeline: (projectId: string): Promise<TimelineResponse> =>
      apiRequest<TimelineResponse>(`/projects/${encodeURIComponent(projectId)}/timeline`, {
        method: "POST",
      }),
    getTimeline: (projectId: string): Promise<TimelineResponse> =>
      apiRequest<TimelineResponse>(`/projects/${encodeURIComponent(projectId)}/timeline`),
    render: (projectId: string, payload?: RenderProjectRequest): Promise<RenderStatusResponse> =>
      apiRequest<RenderStatusResponse>(`/projects/${encodeURIComponent(projectId)}/render`, {
        method: "POST",
        body: payload ?? {},
      }),
    generate: (
      projectId: string,
      payload?: GenerateProjectRequest,
    ): Promise<ProjectStatusResponse> =>
      apiRequest<ProjectStatusResponse>(`/projects/${encodeURIComponent(projectId)}/generate`, {
        method: "POST",
        body: payload ?? {},
      }),
    cancelJob: (projectId: string): Promise<ProjectStatusResponse> =>
      apiRequest<ProjectStatusResponse>(`/projects/${encodeURIComponent(projectId)}/cancel`, {
        method: "POST",
      }),
    getStatus: (projectId: string): Promise<ProjectStatusResponse> =>
      apiRequest<ProjectStatusResponse>(`/projects/${encodeURIComponent(projectId)}/status`),
  },

  mediaUrl: buildApiMediaUrl,
};
