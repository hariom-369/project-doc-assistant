const API_BASE = (import.meta.env.VITE_API_BASE || "").replace(/\/+$/, "");

export const apiUrl = (path) => `${API_BASE}/api${path}`;

export const token = () => localStorage.getItem("token");

export function clearAuth() {
  localStorage.removeItem("token");
  localStorage.removeItem("user");
}

export function getStoredUser() {
  try {
    const raw = localStorage.getItem("user");
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function setAuth(accessToken, user) {
  localStorage.setItem("token", accessToken);
  localStorage.setItem("user", JSON.stringify(user));
}

export async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  const t = token();
  if (t) {
    headers.Authorization = `Bearer ${t}`;
  }
  const res = await fetch(apiUrl(path), { ...opts, headers });
  if (res.status === 401 && !path.startsWith("/auth/login")) {
    clearAuth();
    window.location.href = "/login";
    throw new Error("Session expired");
  }
  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    throw new Error(errBody.detail || res.statusText || "Request failed");
  }
  return res.json();
}

export async function streamChat(payload, handlers = {}) {
  const t = token();
  const res = await fetch(apiUrl("/chat/stream"), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${t}`,
    },
    body: JSON.stringify(payload),
  });

  if (res.status === 401) {
    clearAuth();
    window.location.href = "/login";
    throw new Error("Session expired");
  }
  if (!res.ok || !res.body) {
    const errBody = await res.json().catch(() => ({}));
    throw new Error(errBody.detail || res.statusText || "Stream failed");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const parts = buffer.split("\n\n");
    buffer = parts.pop() || "";

    for (const part of parts) {
      if (!part.trim()) continue;
      let eventName = "message";
      const dataLines = [];
      for (const line of part.split("\n")) {
        if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }
      if (!dataLines.length) continue;
      let parsed = {};
      try {
        parsed = JSON.parse(dataLines.join("\n"));
      } catch {
        continue;
      }
      if (eventName === "sources" && handlers.onSources) handlers.onSources(parsed);
      else if (eventName === "token" && handlers.onToken) handlers.onToken(parsed);
      else if (eventName === "final" && handlers.onFinal) handlers.onFinal(parsed);
      else if (eventName === "error" && handlers.onError) handlers.onError(parsed);
      else if (eventName === "done" && handlers.onDone) handlers.onDone(parsed);
    }
  }
}
