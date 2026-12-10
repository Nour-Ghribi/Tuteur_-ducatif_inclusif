import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError, SESSION_EXPIRED_EVENT, api, type Role, type User } from "../api/client";

export type AuthState =
  | { status: "loading" }
  | { status: "anonymous" }
  | { status: "authenticated"; user: User };

interface AuthApi {
  state: AuthState;
  login(email: string, password: string): Promise<void>;
  register(input: {
    email: string;
    password: string;
    display_name: string;
    role: Role;
    invitation_token?: string;
  }): Promise<void>;
  logout(): Promise<void>;
  /** Called when the server says the session is gone (401): back to the login screen. */
  sessionExpired(): void;
}

const AuthContext = createContext<AuthApi | null>(null);

export function useAuth(): AuthApi {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth outside AuthProvider");
  return value;
}

/** The signed-in user; only for components rendered once authenticated. */
export function useUser(): User {
  const { state } = useAuth();
  if (state.status !== "authenticated") throw new Error("useUser while not authenticated");
  return state.user;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({ status: "loading" });

  // The session cookie is httpOnly: the only way to know whether we are signed in is to ask.
  useEffect(() => {
    let cancelled = false;
    api
      .me()
      .then((user) => !cancelled && setState({ status: "authenticated", user }))
      .catch(() => !cancelled && setState({ status: "anonymous" }));
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    setState({ status: "authenticated", user: await api.login(email, password) });
  }, []);

  const register = useCallback<AuthApi["register"]>(async (input) => {
    setState({ status: "authenticated", user: await api.register(input) });
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
    } finally {
      setState({ status: "anonymous" });
    }
  }, []);

  const sessionExpired = useCallback(() => setState({ status: "anonymous" }), []);

  useEffect(() => {
    window.addEventListener(SESSION_EXPIRED_EVENT, sessionExpired);
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, sessionExpired);
  }, [sessionExpired]);

  const value = useMemo(
    () => ({ state, login, register, logout, sessionExpired }),
    [state, login, register, logout, sessionExpired],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
