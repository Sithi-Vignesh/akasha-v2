import { authClient } from "./auth";

export async function getToken(): Promise<string> {
  const { data, error } = await authClient.getSession();
  if (error) {
    throw new Error(error.message || "Failed to fetch session");
  }
  const token = data?.session?.token;
  if (!token) {
    throw new Error("No active session token");
  }
  return token;
}

export async function apiFetch(
  path: string,
  init: RequestInit = {},
): Promise<Response> {
  const token = await getToken();
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${token}`);

  return fetch(`/api${path}`, {
    ...init,
    headers,
  });
}
