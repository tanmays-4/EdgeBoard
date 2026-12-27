/**
 * Browser identity for the paper wallet.
 *
 * Each browser keeps one random id (crypto.randomUUID) in localStorage and sends it as
 * X-EdgeBoard-User, so every visitor gets their own P500 paper wallet. It is not a login:
 * clearing site data starts a new wallet. The optional admin token (Status page) lives in
 * sessionStorage only, so it is forgotten when the tab closes.
 */
const USER_KEY = "edgeboard-user";
const ADMIN_KEY = "edgeboard-admin-token";

/** A UUID v4; falls back to getRandomValues where randomUUID is unavailable (plain-http hosts). */
export function newId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

export function userId(): string | null {
  if (typeof window === "undefined") return null;
  try {
    let id = localStorage.getItem(USER_KEY);
    if (!id) {
      id = newId();
      localStorage.setItem(USER_KEY, id);
    }
    return id;
  } catch {
    return null; // storage blocked: the shared default wallet is used
  }
}

export function adminToken(): string | null {
  if (typeof window === "undefined") return null;
  try { return sessionStorage.getItem(ADMIN_KEY); } catch { return null; }
}

export function setAdminToken(token: string | null): void {
  try {
    if (token) sessionStorage.setItem(ADMIN_KEY, token);
    else sessionStorage.removeItem(ADMIN_KEY);
  } catch { /* storage blocked */ }
}

/** Headers for every API call. */
export function identityHeaders(): Record<string, string> {
  const h: Record<string, string> = {};
  const u = userId();
  if (u) h["X-EdgeBoard-User"] = u;
  const t = adminToken();
  if (t) h["X-Admin-Token"] = t;
  return h;
}
