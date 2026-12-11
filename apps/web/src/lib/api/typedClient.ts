import createClient, { type Middleware } from "openapi-fetch";
import type { paths } from "./schema";
import { apiBaseUrl, apiErrorFromResponse } from "./client";
import { sessionAuthorization } from "./sessionToken";

const sessionMiddleware: Middleware = {
  onRequest({ request, schemaPath }) {
    if (schemaPath === "/api/auth/login" || schemaPath === "/api/auth/register") return;
    const authorization = sessionAuthorization();
    if (authorization) request.headers.set("Authorization", authorization);
  },
  async onResponse({ request, response }) {
    if (!response.ok) throw await apiErrorFromResponse(response, request.headers.get("authorization"));
    return response;
  },
};

export const apiClient = createClient<paths>({
  baseUrl: apiBaseUrl(),
  credentials: "omit",
});

apiClient.use(sessionMiddleware);

export function requireApiData<T>(data: T | undefined): T {
  if (data === undefined) throw new Error("API returned no response body");
  return data;
}
