import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, refreshSession, setAccessToken } from "./api.js";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);

  // After a page reload the access token is gone; the refresh cookie restores the session.
  useEffect(() => {
    refreshSession()
      .then((session) => setUser(session ? session.user : null))
      .finally(() => setReady(true));
  }, []);

  const signIn = useCallback(async (identifier, password) => {
    const data = await api("/api/auth/login", { method: "POST", body: { identifier, password }, auth: false });
    setAccessToken(data.access_token);
    setUser(data.user);
    return data.user;
  }, []);

  const register = useCallback(async (form) => {
    const data = await api("/api/auth/register", { method: "POST", body: form, auth: false });
    setAccessToken(data.access_token);
    setUser(data.user);
    return data;
  }, []);

  const signOut = useCallback(async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } finally {
      setAccessToken(null);
      setUser(null);
    }
  }, []);

  const value = useMemo(() => ({ user, ready, signIn, register, signOut }), [user, ready, signIn, register, signOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  return useContext(AuthContext);
}
