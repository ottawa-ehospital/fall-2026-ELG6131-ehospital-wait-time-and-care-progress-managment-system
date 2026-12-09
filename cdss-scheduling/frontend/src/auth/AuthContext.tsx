// src/auth/AuthContext.tsx
"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  ReactNode,
} from "react";

interface User {
  emailid: string;
  fname: string;
  lname?: string;
  role: "doctor" | "patient";
  token: string; // access_token, valid 8 hours, no refresh
}

export type SignupData = Record<string, string>;

interface AuthContextValue {
  user: User | null;
  // Shown on the login form: "session expired", "awaiting verification"
  notice: string;
  login(emailid: string, password: string): Promise<void>;
  signup(data: SignupData, role: "doctor" | "patient"): Promise<void>;
  logout(): void;
  // Calls the backend with the token; a 401 logs out with a notice
  authFetch(path: string, init?: RequestInit): Promise<Response>;
}

export const API = process.env.NEXT_PUBLIC_API_BASE_URL;

// Session storage, not local storage: the login and the chat session end
// when the tab closes, so the next person on a shared computer doesn't open
// the page already signed in as the previous patient.
const USER_KEY = "user";
const SESSION_KEY = "session_id";

export function getSessionId(): string {
  let id = sessionStorage.getItem(SESSION_KEY);
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem(SESSION_KEY, id);
  }
  return id;
}

function tokenExpired(token: string): boolean {
  try {
    const payload = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    return typeof payload.exp !== "number" || payload.exp * 1000 <= Date.now();
  } catch {
    return true;
  }
}

// FastAPI puts errors in `detail`: a string from HTTPException, or a list of
// field errors on a 422. A 500 may not be JSON at all.
export async function errorMessage(res: Response, fallback: string): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((d: { loc?: string[]; msg: string }) =>
          `${(d.loc || []).slice(-1)[0] ?? "field"}: ${d.msg.replace(/^Value error, /, "")}`)
        .join("; ");
    }
  } catch {
    // not JSON
  }
  return `${fallback} (HTTP ${res.status})`;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [notice, setNotice] = useState("");

  // Restore the user, dropping an expired token instead of failing every request
  useEffect(() => {
    const saved = sessionStorage.getItem(USER_KEY);
    if (!saved) return;
    try {
      const parsed: User = JSON.parse(saved);
      if (parsed.token && !tokenExpired(parsed.token)) setUser(parsed);
      else sessionStorage.removeItem(USER_KEY);
    } catch {
      sessionStorage.removeItem(USER_KEY);
    }
  }, []);

  useEffect(() => {
    if (user) sessionStorage.setItem(USER_KEY, JSON.stringify(user));
    else sessionStorage.removeItem(USER_KEY);
  }, [user]);

  // Every logout path clears the chat session. Only the Logout button used
  // to, so after a 401 the next person to log in inherited the session id.
  const endSession = useCallback((message = "") => {
    sessionStorage.removeItem(SESSION_KEY);
    setUser(null);
    setNotice(message);
  }, []);

  const logout = useCallback(() => {
    if (user && !tokenExpired(user.token)) {
      // Best effort: deletes this session's chat log on the server
      fetch(`${API}/logout`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${user.token}` },
        body: JSON.stringify({ session_id: sessionStorage.getItem(SESSION_KEY) }),
      }).catch(() => {});
    }
    endSession();
  }, [user, endSession]);

  const authFetch = useCallback(
    async (path: string, init: RequestInit = {}) => {
      const res = await fetch(`${API}${path}`, {
        ...init,
        headers: {
          "Content-Type": "application/json",
          ...(init.headers || {}),
          Authorization: `Bearer ${user?.token ?? ""}`,
        },
      });
      if (res.status === 401) endSession("Your session expired. Please log in again.");
      return res;
    },
    [user, endSession]
  );

  const login = async (emailid: string, password: string) => {
    const res = await fetch(`${API}/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ emailid, password }),
    });
    if (!res.ok) throw new Error(await errorMessage(res, "Login failed"));
    const { access_token, user: u } = await res.json();
    // A fresh chat session for every login
    sessionStorage.removeItem(SESSION_KEY);
    setNotice("");
    setUser({ emailid: u.emailid, fname: u.fname, lname: u.lname, role: u.role, token: access_token });
  };

  const signup = async (data: SignupData, role: "doctor" | "patient") => {
    const route = role === "patient" ? "/register/patient" : "/register/doctor";
    const res = await fetch(`${API}${route}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    if (!res.ok) throw new Error(await errorMessage(res, "Signup failed"));
    if (role === "doctor") {
      // Doctors can't log in until an administrator verifies their licence
      setNotice("Account created. A clinic administrator must verify your licence before you can log in.");
      return;
    }
    await login(data.emailid, data.password);
  };

  return (
    <AuthContext.Provider value={{ user, notice, login, signup, logout, authFetch }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
