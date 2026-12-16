// Thin fetch wrapper. Same-origin only: the session cookie travels automatically and every
// state-changing request carries the CSRF header the API requires.

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown) {
    super(describe(status, detail));
  }
}

function describe(status: number, detail: unknown): string {
  if (status === 403) return "Not found or access denied.";
  if (status === 401) return "Your session has ended. Please sign in again.";
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object") {
    const d = detail as Record<string, unknown>;
    if (typeof d.code === "string") return `${d.code}${d.status ? ` (document is ${d.status})` : ""}`;
    if (Array.isArray(detail)) return detail.map((x) => (x as { msg?: string }).msg ?? "").join("; ");
  }
  return `Request failed (${status})`;
}

let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (method !== "GET") headers.set("x-practicedesk-csrf", "1");
  if (init.body && !(init.body instanceof FormData) && !headers.has("content-type"))
    headers.set("content-type", "application/json");
  const res = await fetch(path, { ...init, method, headers, credentials: "same-origin" });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith("/api/auth/login")) onUnauthorized();
    throw new ApiError(res.status, body?.detail ?? body);
  }
  return body as T;
}

export const post = <T,>(path: string, data?: unknown) =>
  api<T>(path, { method: "POST", body: data instanceof FormData ? data : JSON.stringify(data ?? {}) });

export const clientBase = (clientId: string) => `/api/clients/${clientId}`;
export const docBase = (clientId: string, docId: string) => `${clientBase(clientId)}/documents/${docId}`;
