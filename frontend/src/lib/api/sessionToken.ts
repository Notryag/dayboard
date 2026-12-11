const storageKey = "dayboard-session-token";

export function sessionAuthorization(): string | null {
  if (typeof window === "undefined") return null;
  const token = window.localStorage.getItem(storageKey);
  return token ? `Bearer ${token}` : null;
}

export function setSessionToken(token: string | null) {
  if (token === null) window.localStorage.removeItem(storageKey);
  else window.localStorage.setItem(storageKey, token);
}
