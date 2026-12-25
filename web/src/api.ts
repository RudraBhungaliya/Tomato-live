export const API_URL = (import.meta.env.VITE_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly body: unknown,
  ) {
    super(message);
  }
}

type ErrorBody = {
  code: string;
  message: string;
  details?: { fields?: { field: string; message: string }[] };
};

/** Validation errors name the fields; "Request validation failed" alone helps nobody. */
function describeError(error?: ErrorBody): string | undefined {
  const fields = error?.details?.fields;
  if (!fields?.length) return error?.message;
  return fields.map((f) => `${f.field.replace(/^body\./, "")}: ${f.message}`).join(". ");
}

export async function api<T>(
  path: string,
  options: { token?: string; method?: string; body?: unknown; idempotencyKey?: string } = {},
): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.token) headers.Authorization = `Bearer ${options.token}`;
  if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(API_URL + path, {
      method: options.method ?? (options.body === undefined ? "GET" : "POST"),
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch {
    throw new ApiError(0, "UNREACHABLE", "Cannot reach the server. Check your connection", null);
  }
  const payload = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const error = payload?.error;
    throw new ApiError(
      response.status,
      error?.code ?? "HTTP_ERROR",
      describeError(error) ?? `The server answered ${response.status}`,
      payload,
    );
  }
  return payload as T;
}

export const post = <T>(path: string, token?: string, body?: unknown) =>
  api<T>(path, { token, body, method: "POST" });

export const message = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong";
