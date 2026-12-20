// Small helpers for calling the backend (in development Vite forwards /api and /health).
// Every call says who is signed in: with Microsoft sign-in (AUTH_MODE=entra) an access token
// ("Authorization: Bearer", from auth.ts); locally the demo user chosen in the dropdown
// (X-User-Email).

export class ApiError extends Error {}

const USER_KEY = "sp.userEmail";
const UNREACHABLE = "API not reachable: is scripts\\run_api.ps1 running?";

export function getUserEmail(): string | null {
  try {
    return window.localStorage.getItem(USER_KEY);
  } catch {
    return null;
  }
}

export function setUserEmail(email: string): void {
  try {
    window.localStorage.setItem(USER_KEY, email);
  } catch {
    // storage blocked: the choice lasts until the page reloads
  }
  memoryUser = email;
}

let memoryUser: string | null = getUserEmail();
let tokenProvider: (() => Promise<string | null>) | null = null;

// Called by auth.ts once Microsoft sign-in is done.
export function setTokenProvider(provider: () => Promise<string | null>): void {
  tokenProvider = provider;
}

async function headers(json: boolean): Promise<Record<string, string>> {
  const result: Record<string, string> = {};
  if (tokenProvider) {
    let token: string | null = null;
    try {
      token = await tokenProvider();
    } catch {
      throw new ApiError("Your sign-in has expired: signing you in again…");
    }
    if (token) result["Authorization"] = `Bearer ${token}`;
  } else if (memoryUser) {
    result["X-User-Email"] = memoryUser;
  }
  if (json) result["Content-Type"] = "application/json";
  return result;
}

async function handle<T>(response: Response): Promise<T> {
  const body = (await response.json().catch(() => ({}))) as Record<string, unknown>;
  if (!response.ok) {
    const detail = body.detail;
    throw new ApiError(typeof detail === "string" ? detail : `HTTP ${response.status}: ${JSON.stringify(detail ?? "")}`);
  }
  return body as T;
}

async function call<T>(url: string, init: RequestInit, json = false): Promise<T> {
  const h = await headers(json);
  let response: Response;
  try {
    response = await fetch(url, { ...init, headers: h });
  } catch {
    throw new ApiError(UNREACHABLE);
  }
  return handle<T>(response);
}

export function getJson<T>(url: string): Promise<T> {
  return call<T>(url, {});
}

export function postJson<T>(url: string, body?: unknown): Promise<T> {
  return call<T>(
    url,
    { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) },
    body !== undefined,
  );
}

export function putJson<T>(url: string, body: unknown): Promise<T> {
  return call<T>(url, { method: "PUT", body: JSON.stringify(body) }, true);
}

export function postForm<T>(url: string, form: FormData): Promise<T> {
  // No Content-Type here: the browser sets the multipart boundary itself.
  return call<T>(url, { method: "POST", body: form });
}

export function deleteJson<T>(url: string): Promise<T> {
  return call<T>(url, { method: "DELETE" });
}

export async function getBlob(url: string): Promise<Blob> {
  const h = await headers(false);
  let response: Response;
  try {
    response = await fetch(url, { headers: h });
  } catch {
    throw new ApiError(UNREACHABLE);
  }
  if (!response.ok) throw new ApiError(`HTTP ${response.status}`);
  return response.blob();
}

export function formatMoney(value: string | number | null): string {
  if (value === null || value === undefined || value === "") return "—";
  return Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function formatDate(value: string | null): string {
  return value ? new Date(value + "T00:00:00").toLocaleDateString("en-IN") : "—";
}

export function formatDateTime(value: string | null): string {
  return value ? new Date(value).toLocaleString("en-IN") : "—";
}

export function formatNumber(value: string | number | null): string {
  if (value === null || value === undefined) return "—";
  return Number(value).toLocaleString("en-IN", { maximumFractionDigits: 4 });
}

export interface Me {
  email: string;
  display_name: string;
  roles: string[];
  company: string;
}

export function hasRole(me: Me | null, ...roles: string[]): boolean {
  if (!me) return false;
  return me.roles.includes("admin") || roles.some((r) => me.roles.includes(r));
}

// Files from the API need the user header: fetch, then open the blob in a new tab.
export function openFile(url: string): void {
  getBlob(url)
    .then((blob) => window.open(URL.createObjectURL(blob), "_blank"))
    .catch(() => window.alert("Couldn't open the file"));
}
