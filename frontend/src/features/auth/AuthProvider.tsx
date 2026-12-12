"use client";

import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useI18n } from "@/i18n";
import {
  ApiError,
  authenticationRequiredEvent,
  userFacingApiError,
} from "@/lib/api/client";
import {
  getAccount,
  loginAccount,
  logoutAccount,
  registerAccount,
  type Account,
  type Registration,
} from "./api";

type AuthContextValue = {
  account: Account | null;
  isLoading: boolean;
  sessionError: string | null;
  login: (identifier: string, password: string) => Promise<void>;
  register: (registration: Registration) => Promise<void>;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const [account, setAccount] = useState<Account | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [sessionError, setSessionError] = useState<string | null>(null);

  useEffect(() => {
    function invalidateSession() {
      queryClient.clear();
      setAccount(null);
    }
    window.addEventListener(authenticationRequiredEvent, invalidateSession);
    return () => window.removeEventListener(authenticationRequiredEvent, invalidateSession);
  }, [queryClient]);

  useEffect(() => {
    void getAccount()
      .then(setAccount)
      .catch((error: unknown) => {
        setAccount(null);
        if (!(error instanceof ApiError && error.status === 401)) {
          setSessionError(userFacingApiError(error, t("auth.serviceUnavailable"), locale));
        }
      })
      .finally(() => setIsLoading(false));
  }, [locale, t]);

  const value = useMemo<AuthContextValue>(
    () => ({
      account,
      isLoading,
      sessionError,
      async login(identifier, password) {
        setSessionError(null);
        const nextAccount = await loginAccount(identifier, password);
        queryClient.clear();
        setAccount(nextAccount);
      },
      async register(registration) {
        setSessionError(null);
        const nextAccount = await registerAccount(registration);
        queryClient.clear();
        setAccount(nextAccount);
      },
      logout: logoutAccount,
    }),
    [account, isLoading, queryClient, sessionError],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
