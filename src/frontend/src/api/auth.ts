import { authSessionSchema } from "./schemas"
import type { AuthSession } from "./schemas"

const SESSION_KEY = "anyrag-auth-session"
const UNAUTHORIZED_EVENT = "anyrag:unauthorized"

export function readStoredSession(): AuthSession | null {
  try {
    const raw = window.localStorage.getItem(SESSION_KEY)
    if (!raw) return null
    const parsed = authSessionSchema.safeParse(JSON.parse(raw))
    if (parsed.success) return parsed.data
  } catch {
    // Invalid browser state is treated as signed out.
  }
  window.localStorage.removeItem(SESSION_KEY)
  return null
}

export function storeSession(session: AuthSession): void {
  window.localStorage.setItem(SESSION_KEY, JSON.stringify(session))
}

export function replaceStoredToken(token: string): void {
  const session = readStoredSession()
  if (session) storeSession({ ...session, token })
}

export function clearStoredSession({ notify = false } = {}): void {
  window.localStorage.removeItem(SESSION_KEY)
  if (notify) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
}

export function onUnauthorized(callback: () => void): () => void {
  window.addEventListener(UNAUTHORIZED_EVENT, callback)
  return () => window.removeEventListener(UNAUTHORIZED_EVENT, callback)
}
