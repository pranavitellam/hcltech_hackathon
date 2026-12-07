// Fetch wrapper. The access token lives only in memory; the refresh token is an
// httpOnly cookie the browser sends to /api/auth/* on its own. A 401 triggers one
// refresh and one retry; concurrent callers share the same refresh.

let accessToken = null;
let refreshing = null;

export function setAccessToken(token) {
  accessToken = token;
}

// For requests api() cannot carry (a FormData upload sets its own Content-Type).
// Call refreshSession() first if the token may have expired.
export function authHeaders() {
  return accessToken ? { Authorization: `Bearer ${accessToken}` } : {};
}

export class ApiError extends Error {
  constructor(status, body) {
    super(body?.detail || "Something went wrong. Please try again.");
    this.status = status;
    this.code = body?.code;
    this.fieldErrors = Object.fromEntries((body?.errors || []).filter((e) => e.field).map((e) => [e.field, e.message]));
  }
}

// `extra` carries one-off request headers (e.g. Idempotency-Key on a payment).
function send(path, { method = "GET", body, auth = true, headers: extra } = {}) {
  const headers = { Accept: "application/json", ...(extra || {}) };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (auth && accessToken) headers.Authorization = `Bearer ${accessToken}`;
  return fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
  });
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Returns the token response, or null when there is no valid session.
export function refreshSession() {
  if (!refreshing) {
    refreshing = (async () => {
      for (let attempt = 0; attempt < 3; attempt += 1) {
        const res = await send("/api/auth/refresh", { method: "POST", auth: false });
        if (res.status === 409) {
          await wait(400); // another tab is rotating the cookie; retry with the new one
          continue;
        }
        if (!res.ok) {
          accessToken = null;
          return null;
        }
        const data = await res.json();
        accessToken = data.access_token;
        return data;
      }
      return null;
    })().finally(() => {
      refreshing = null;
    });
  }
  return refreshing;
}

export async function api(path, options = {}) {
  let res = await send(path, options);
  if (res.status === 401 && options.auth !== false) {
    const session = await refreshSession();
    if (session) res = await send(path, options);
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, data);
  return data;
}
