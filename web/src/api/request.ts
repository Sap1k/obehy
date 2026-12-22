import type { Problem } from "./generated";

/** An answer that is not 2xx, with the API's problem+json when it sent one. */
export class ApiError extends Error {
  readonly status: number;
  readonly problem: Problem | null;

  constructor(status: number, problem: Problem | null) {
    super(problem?.detail ?? problem?.title ?? `HTTP ${status}`);
    this.status = status;
    this.problem = problem;
  }
}

/** Every generated API function asks through this: the answer's data, or an ApiError. A network
 * failure rejects as the fetch's TypeError. Same origin: nginx in production, Vite's proxy in
 * development. Every answer is revalidated (`no-cache`): the API's own headers decide freshness,
 * and a copy a cache in front once marked as fresh for hours (Cloudflare's Browser TTL did, for
 * realtime answers) is never drawn unchecked. Static answers come back as 304 by their ETag. */
export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { cache: "no-cache", ...init });
  if (response.ok) return (await response.json()) as T;
  const problem = (await response.json().catch(() => null)) as Problem | null;
  throw new ApiError(response.status, problem);
}
