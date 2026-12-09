// src/lib/api.ts
// Backend access for the feedback app. It has no login, so this replaces
// cdss-scheduling's AuthContext (same errorMessage helper, no token).

export const API = process.env.NEXT_PUBLIC_API_BASE_URL;

export function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  return fetch(`${API}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init.headers || {}) },
  });
}

// FastAPI puts errors in `detail`: a string from HTTPException, or a list of
// field errors on a 422. A 500 may not be JSON at all.
export async function errorMessage(res: Response, fallback: string): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((d: { loc?: string[]; msg: string }) => `${(d.loc || []).slice(-1)[0] ?? "field"}: ${d.msg}`)
        .join("; ");
    }
  } catch {
    // not JSON
  }
  return `${fallback} (HTTP ${res.status})`;
}

export interface FeedbackResult {
  assistant_response: string;
  is_severe: "true" | "false" | "not_assessed";
  feedback_type: string;
  urgent: boolean;
  saved?: boolean;
}

const SEVERITY_LABEL = { true: "Severe", false: "Not severe", not_assessed: "Not assessed (flagged for review)" };

// Testing phase: the triage result is shown under each reply
export function feedbackReply(data: FeedbackResult): string {
  // A redirect (not feedback about care) wasn't triaged or stored
  if (data.saved === false) return data.assistant_response;
  const label = data.urgent ? "EMERGENCY" : SEVERITY_LABEL[data.is_severe] ?? data.is_severe;
  return `${data.assistant_response}\n\n_Triage: ${label} · ${data.feedback_type}_`;
}

// One per page load, like the in-memory transcript: everything said in this
// chat reaches the doctor as one case
export const CHAT_SESSION_ID = crypto.randomUUID();
