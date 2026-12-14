// Small helpers for calling the backend (in development Vite forwards /api and /health).

export class ApiError extends Error {}

async function handle<T>(response: Response): Promise<T> {
  const body = (await response.json().catch(() => ({}))) as Record<string, unknown>;
  if (!response.ok) {
    throw new ApiError(String(body.detail ?? `HTTP ${response.status}`));
  }
  return body as T;
}

export async function getJson<T>(url: string): Promise<T> {
  try {
    return await handle<T>(await fetch(url));
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw new ApiError("API not reachable: is scripts\\run_api.ps1 running?");
  }
}

export async function postJson<T>(url: string): Promise<T> {
  try {
    return await handle<T>(await fetch(url, { method: "POST" }));
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw new ApiError("API not reachable: is scripts\\run_api.ps1 running?");
  }
}

export function formatDateTime(value: string | null): string {
  return value ? new Date(value).toLocaleString("en-IN") : "—";
}

export function formatNumber(value: string | number | null): string {
  if (value === null || value === undefined) return "—";
  return Number(value).toLocaleString("en-IN", { maximumFractionDigits: 4 });
}
