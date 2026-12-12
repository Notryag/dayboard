import { clearSession } from "@/lib/api/client";
import { apiClient, requireApiData } from "@/lib/api/typedClient";
import { setSessionToken } from "@/lib/api/sessionToken";
import type { Account, Login, Registration } from "@/lib/api/types";

export type { Account, Registration } from "@/lib/api/types";

export async function getAccount(): Promise<Account> {
  const { data } = await apiClient.GET("/api/auth/me");
  return requireApiData(data);
}

export async function registerAccount(body: Registration): Promise<Account> {
  const { data } = await apiClient.POST("/api/auth/register", { body });
  const { access_token, ...account } = requireApiData(data);
  setSessionToken(access_token);
  return account;
}

export async function loginAccount(identifier: string, password: string): Promise<Account> {
  const body = { identifier, password } satisfies Login;
  const { data } = await apiClient.POST("/api/auth/login", { body });
  const { access_token, ...account } = requireApiData(data);
  setSessionToken(access_token);
  return account;
}

export async function logoutAccount(): Promise<void> {
  await apiClient.POST("/api/auth/logout");
  clearSession();
}
