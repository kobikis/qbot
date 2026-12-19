/**
 * Calls qbot's API. A non-2xx answer throws an ApiError with the server's `detail`. A 401 also
 * tells the app (the SIGNED_OUT event), which goes back to the sign-in screen.
 */

export const SIGNED_OUT = "qbot-signed-out";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function detailOf(body: unknown, fallback: string): string {
  if (typeof body === "object" && body !== null && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
  }
  return fallback;
}

export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const response = await fetch(path, {
    method: init.method ?? (init.body === undefined ? "GET" : "POST"),
    headers: init.body === undefined ? undefined : { "Content-Type": "application/json" },
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
    credentials: "same-origin",
  });
  const text = await response.text();
  let body: unknown = undefined;
  try {
    body = text === "" ? undefined : JSON.parse(text);
  } catch {
    body = undefined;
  }
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith("/api/auth/")) window.dispatchEvent(new Event(SIGNED_OUT));
    throw new ApiError(response.status, detailOf(body, `qbot answered ${response.status}.`));
  }
  return body as T;
}

/** What went wrong, in words for a toast or an alert. */
export function problem(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "qbot didn't answer. Is it running?";
}
