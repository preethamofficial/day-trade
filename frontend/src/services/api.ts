import type {
  AuditResponse,
  BrokerAccount,
  BrokersResponse,
  ConfigAuditItem,
  ConfigPayload,
  DailyReport,
  DashboardData,
  EngineActionResponse,
  EngineStatus,
  Execution,
  MonitorResponse,
  Order,
  PlanEstimate,
  PortfolioResponse,
  Proposal,
  ReportListItem,
  ScanResponse,
  TradingSession,
  User,
} from "./types";

export class ApiError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;

  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

let csrfMemory: string | null = null;
let unauthorizedHandler: (() => void) | null = null;

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const parts = document.cookie.split(";");
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(name + "=")) {
      return decodeURIComponent(trimmed.slice(name.length + 1));
    }
  }
  return null;
}

export function setCsrfToken(token: string | null): void {
  csrfMemory = token;
}

export function currentCsrfToken(): string | null {
  return csrfMemory || readCookie("trader_csrf");
}

export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = (options.method || "GET").toUpperCase();
  const headers: Record<string, string> = { Accept: "application/json" };
  const init: RequestInit = { method, credentials: "same-origin", headers, signal: options.signal };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  if (method !== "GET" && method !== "HEAD") {
    const token = currentCsrfToken();
    if (token) headers["X-CSRF-Token"] = token;
  }
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiError(0, "NETWORK_ERROR", "The server could not be reached. Check that the backend is running.");
  }
  let data: unknown = null;
  const text = await response.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!response.ok) {
    const errBody = (data as { error?: { code?: string; message?: string; details?: Record<string, unknown> } } | null)?.error;
    const err = new ApiError(
      response.status,
      errBody?.code || "REQUEST_FAILED",
      errBody?.message || "The request failed with status " + response.status + ".",
      errBody?.details || {},
    );
    if (response.status === 401 && !path.startsWith("/api/auth/login") && !path.startsWith("/api/auth/register")) {
      if (unauthorizedHandler) unauthorizedHandler();
    }
    throw err;
  }
  return data as T;
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "Something went wrong.";
}

export function errorCode(error: unknown): string {
  return error instanceof ApiError ? error.code : "UNKNOWN";
}

export const api = {
  auth: {
    me: () => request<{ user: User; csrf_token: string }>("/api/auth/me"),
    login: (email: string, password: string) =>
      request<{ user: User; csrf_token: string }>("/api/auth/login", { method: "POST", body: { email, password } }),
    register: (email: string, name: string, password: string) =>
      request<{ user: User; csrf_token: string }>("/api/auth/register", {
        method: "POST",
        body: { email, name, password },
      }),
    logout: () => request<{ ok: boolean }>("/api/auth/logout", { method: "POST" }),
    updateProfile: (name: string) =>
      request<{ user: User }>("/api/auth/profile", { method: "PATCH", body: { name } }),
  },
  brokers: {
    list: () => request<BrokersResponse>("/api/brokers"),
    connectGroww: (access_token: string) =>
      request<{ broker: string; connection: Record<string, unknown>; message: string }>("/api/brokers/groww/connect", {
        method: "POST",
        body: { access_token },
      }),
    angelAuthorize: () =>
      request<{ authorize_url: string; state: string; expires_in_seconds: number; note: string }>(
        "/api/brokers/angel-one/authorize",
      ),
    disconnect: (broker: string) =>
      request<{ broker: string; status: string; remote_revoked: boolean; note: string }>(
        "/api/brokers/" + encodeURIComponent(broker) + "/disconnect",
        { method: "POST" },
      ),
    refresh: (broker: string) =>
      request<{ broker: string; connection: Record<string, unknown>; message: string }>(
        "/api/brokers/" + encodeURIComponent(broker) + "/refresh",
        { method: "POST" },
      ),
    account: (broker: string) =>
      request<BrokerAccount>("/api/brokers/" + encodeURIComponent(broker) + "/account"),
  },
  config: {
    get: () => request<ConfigPayload>("/api/config"),
    update: (body: Record<string, unknown>) => request<ConfigPayload>("/api/config", { method: "PUT", body }),
    audit: () => request<{ items: ConfigAuditItem[] }>("/api/config/audit"),
  },
  plan: {
    estimate: (body: Record<string, unknown>) =>
      request<PlanEstimate>("/api/plan/estimate", { method: "POST", body }),
  },
  trading: {
    dashboard: () => request<DashboardData>("/api/dashboard"),
    portfolio: () => request<PortfolioResponse>("/api/portfolio"),
    scan: () => request<ScanResponse>("/api/engine/scan", { method: "POST" }),
    pause: () => request<{ paused: boolean; engine: EngineStatus }>("/api/engine/pause", { method: "POST" }),
    resume: () => request<{ paused: boolean; engine: EngineStatus }>("/api/engine/resume", { method: "POST" }),
    stopAutomation: () =>
      request<{ stopped_sessions: number; active_session: null; engine: EngineStatus }>("/api/engine/stop", {
        method: "POST",
      }),
    emergencyStop: () =>
      request<EngineActionResponse & { engine: EngineStatus }>("/api/engine/emergency-stop", { method: "POST" }),
    resetEmergencyStop: (confirm: string) =>
      request<EngineActionResponse & { engine: EngineStatus }>("/api/engine/reset-emergency-stop", {
        method: "POST",
        body: { confirm },
      }),
    monitor: () => request<MonitorResponse>("/api/engine/monitor", { method: "POST" }),
    tick: () => request<Record<string, unknown>>("/api/engine/tick", { method: "POST" }),
    engineStatus: () => request<EngineStatus>("/api/engine/status"),
    sessions: () => request<{ sessions: TradingSession[]; note: string }>("/api/sessions"),
    authorizeSession: (body: Record<string, unknown>) =>
      request<{ session: TradingSession; engine: EngineStatus }>("/api/sessions/authorize", {
        method: "POST",
        body,
      }),
    revokeSession: (id: number) =>
      request<{ session: TradingSession; engine: EngineStatus }>(
        "/api/sessions/" + id + "/revoke",
        { method: "POST" },
      ),
    proposals: (status?: string) =>
      request<{ proposals: Proposal[] }>("/api/proposals" + (status ? "?status=" + encodeURIComponent(status) : "")),
    approveProposal: (id: number) =>
      request<{ proposal: Proposal; order: Order }>("/api/proposals/" + id + "/approve", { method: "POST" }),
    rejectProposal: (id: number) =>
      request<{ proposal: Proposal }>("/api/proposals/" + id + "/reject", { method: "POST", body: {} }),
    orders: () => request<{ orders: Order[] }>("/api/orders"),
    executions: () => request<{ executions: Execution[] }>("/api/executions"),
  },
  reports: {
    list: () => request<{ reports: ReportListItem[] }>("/api/reports"),
    generate: (date?: string) =>
      request<{ report: DailyReport }>("/api/reports/generate", {
        method: "POST",
        body: date ? { date } : {},
      }),
    get: (date: string) => request<{ report: DailyReport }>("/api/reports/" + encodeURIComponent(date)),
  },
  audit: {
    get: () => request<AuditResponse>("/api/audit"),
  },
};
