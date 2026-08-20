/**
 * Typed client for the session API.
 *
 * The only place the frontend talks to the backend. Every failure becomes an
 * `ApiError` with a message safe to show a patient -- the backend already
 * sanitises its own responses, and this adds the network-level cases it cannot
 * know about.
 */

import type { SessionResponse } from "./types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  readonly kind: "not_found" | "offline" | "server" | "invalid";

  constructor(kind: ApiError["kind"], message: string) {
    super(message);
    this.kind = kind;
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
  } catch {
    throw new ApiError(
      "offline",
      "Could not reach the service. Check that the backend is running.",
    );
  }

  if (response.status === 404) {
    throw new ApiError("not_found", "This session is no longer available.");
  }
  if (response.status === 422) {
    throw new ApiError("invalid", "That message could not be read. Please try again.");
  }
  if (!response.ok) {
    throw new ApiError("server", "Something went wrong on our side. Please try again.");
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export function createSession(): Promise<{ session_id: string }> {
  return request("/api/sessions", { method: "POST" });
}

export function sendMessage(
  sessionId: string,
  message: string,
  developer = false,
): Promise<SessionResponse> {
  return request(
    `/api/sessions/${sessionId}/messages?developer=${developer}`,
    { method: "POST", body: JSON.stringify({ message }) },
  );
}

export function getSession(
  sessionId: string,
  developer = false,
): Promise<SessionResponse> {
  return request(`/api/sessions/${sessionId}?developer=${developer}`);
}
