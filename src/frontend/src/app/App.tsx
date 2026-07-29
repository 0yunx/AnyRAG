import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import {
  Activity,
  BookOpen,
  Database,
  LogOut,
  Moon,
  Search,
  ShieldCheck,
  Sun,
  TerminalSquare,
  UserRound,
  UserRoundCog,
  Wrench,
} from "lucide-react"
import { useEffect, useRef, useState } from "react"
import {
  BrowserRouter,
  NavLink,
  Navigate,
  Outlet,
  useLocation,
  useNavigate,
  useRoutes,
} from "react-router"
import { ApiDocsPage } from "../features/api-docs/ApiDocsPage"
import { LoginPage } from "../features/auth/LoginPage"
import { DocumentPage } from "../features/documents/DocumentPage"
import { OperationsPage } from "../features/operations/OperationsPage"
import { RerankerPage } from "../features/reranker/RerankerPage"
import { RetrievalPage } from "../features/retrieval/RetrievalPage"
import { TracePage } from "../features/traces/TracePage"
import { api } from "../api/client"
import {
  clearStoredSession,
  onUnauthorized,
  readStoredSession,
  storeSession,
} from "../api/auth"
import type { AuthSession } from "../api/schemas"

export type AppTheme = "light" | "dark"

const normalNav = [
  { to: "/documents", label: "文档", icon: Database },
  { to: "/retrieval", label: "检索", icon: Search },
  { to: "/api", label: "API", icon: BookOpen },
] as const

const adminNav = [
  { to: "/admin/traces", label: "调用记录", icon: Activity },
  { to: "/admin/reranker", label: "本地排序器", icon: ShieldCheck },
  { to: "/admin/operations", label: "运行维护", icon: Wrench },
] as const

const normalPaths = new Set<string>(normalNav.map(({ to }) => to))

function readInitialTheme(): AppTheme {
  const saved = window.localStorage.getItem("anyrag-theme")
  if (saved === "dark" || saved === "light") return saved
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light"
}

type AppShellProps = {
  session: AuthSession
  authConfigured: boolean
  onLogout: () => void
}

function AppShell({ session, authConfigured, onLogout }: AppShellProps) {
  const location = useLocation()
  const navigate = useNavigate()
  const [theme, setTheme] = useState<AppTheme>(readInitialTheme)
  const lastNormalPath = useRef("/documents")
  const isAdmin = location.pathname.startsWith("/admin")
  const currentNav = isAdmin ? adminNav : normalNav

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    window.localStorage.setItem("anyrag-theme", theme)
  }, [theme])

  useEffect(() => {
    if (normalPaths.has(location.pathname)) {
      lastNormalPath.current = location.pathname
    }
  }, [location.pathname])

  function toggleAdministratorWorkspace() {
    if (isAdmin) {
      navigate(lastNormalPath.current)
      return
    }
    if (normalPaths.has(location.pathname)) {
      lastNormalPath.current = location.pathname
    }
    navigate("/admin/traces")
  }

  return (
    <div className="app-frame">
      <header className="site-header">
        <NavLink
          to="/documents"
          className="site-brand"
          aria-label="AnyRAG 工作区"
        >
          <TerminalSquare aria-hidden="true" />
          <strong>AnyRAG</strong>
        </NavLink>
        <nav
          className="top-nav"
          aria-label={isAdmin ? "管理员工作区" : "主工作区"}
        >
          {currentNav.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              className={({ isActive }) =>
                isActive ? "top-nav-link active" : "top-nav-link"
              }
            >
              <Icon aria-hidden="true" />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="header-tools">
          <span className="user-identity" title={session.username}>
            <UserRound aria-hidden="true" />
            <span>{session.username}</span>
          </span>
          <button
            type="button"
            className="icon-button"
            aria-label={theme === "dark" ? "切换浅色主题" : "切换深色主题"}
            title={theme === "dark" ? "切换浅色主题" : "切换深色主题"}
            onClick={() =>
              setTheme((current) => (current === "dark" ? "light" : "dark"))
            }
          >
            {theme === "dark" ? (
              <Sun aria-hidden="true" />
            ) : (
              <Moon aria-hidden="true" />
            )}
          </button>
          {authConfigured ? (
            <button
              type="button"
              className="icon-button"
              aria-label="退出登录"
              title="退出登录"
              onClick={onLogout}
            >
              <LogOut aria-hidden="true" />
            </button>
          ) : null}
          <button
            type="button"
            className={`admin-toggle ${isAdmin ? "active" : ""}`}
            aria-label={isAdmin ? "返回普通工作区" : "进入管理员工作区"}
            aria-pressed={isAdmin}
            onClick={toggleAdministratorWorkspace}
          >
            <UserRoundCog aria-hidden="true" />
            <span>{isAdmin ? "返回" : "管理员"}</span>
          </button>
        </div>
      </header>
      <main className="workspace">
        <Outlet context={{ theme }} />
      </main>
    </div>
  )
}

function AppRoutes({ session, authConfigured, onLogout }: AppShellProps) {
  return useRoutes([
    {
      path: "/",
      element: (
        <AppShell
          session={session}
          authConfigured={authConfigured}
          onLogout={onLogout}
        />
      ),
      children: [
        { index: true, element: <Navigate to="/documents" replace /> },
        { path: "documents", element: <DocumentPage /> },
        { path: "retrieval", element: <RetrievalPage /> },
        { path: "api", element: <ApiDocsPage /> },
        { path: "query", element: <Navigate to="/retrieval" replace /> },
        { path: "api-docs", element: <Navigate to="/api" replace /> },
        { path: "admin", element: <Navigate to="/admin/traces" replace /> },
        { path: "admin/traces", element: <TracePage /> },
        { path: "admin/reranker", element: <RerankerPage /> },
        { path: "admin/operations", element: <OperationsPage /> },
        { path: "*", element: <Navigate to="/documents" replace /> },
      ],
    },
  ])
}

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 5_000, retry: 1 } },
})

export function App() {
  const [session, setSession] = useState<AuthSession | null>(null)
  const [authConfigured, setAuthConfigured] = useState(false)
  const [authReady, setAuthReady] = useState(false)
  const [authError, setAuthError] = useState<string | null>(null)
  const [bootstrapAttempt, setBootstrapAttempt] = useState(0)

  useEffect(() => {
    let active = true
    async function bootstrapAuth() {
      try {
        const { data } = await api.auth.config()
        if (!active) return
        setAuthConfigured(data.auth_configured)
        if (data.auth_configured) {
          const stored = readStoredSession()
          if (stored?.role === "user") setSession(stored)
          else {
            clearStoredSession()
            setSession(null)
          }
        } else if (data.access_token && data.username && data.role) {
          const guest = {
            token: data.access_token,
            username: data.username,
            role: data.role,
          }
          storeSession(guest)
          setSession(guest)
        } else {
          throw new Error("Guest authentication response is incomplete.")
        }
        setAuthReady(true)
      } catch {
        if (!active) return
        setAuthError("无法读取登录配置。")
        setAuthReady(true)
      }
    }
    void bootstrapAuth()
    return () => {
      active = false
    }
  }, [bootstrapAttempt])

  useEffect(
    () =>
      onUnauthorized(() => {
        queryClient.clear()
        setSession(null)
      }),
    [],
  )

  function authenticated(nextSession: AuthSession) {
    queryClient.clear()
    storeSession(nextSession)
    setSession(nextSession)
  }

  function logout() {
    clearStoredSession()
    queryClient.clear()
    setSession(null)
  }

  let content
  if (!authReady) {
    content = (
      <main className="auth-status-screen" aria-busy="true">
        <TerminalSquare aria-hidden="true" />
        <span>AnyRAG</span>
      </main>
    )
  } else if (authError) {
    content = (
      <main className="auth-status-screen">
        <strong>{authError}</strong>
        <button
          type="button"
          onClick={() => {
            setAuthReady(false)
            setAuthError(null)
            setBootstrapAttempt((value) => value + 1)
          }}
        >
          重试
        </button>
      </main>
    )
  } else if (authConfigured && !session) {
    content = <LoginPage onAuthenticated={authenticated} />
  } else if (session) {
    content = (
      <BrowserRouter>
        <AppRoutes
          key={`${session.username}:${session.role}`}
          session={session}
          authConfigured={authConfigured}
          onLogout={logout}
        />
      </BrowserRouter>
    )
  }

  return (
    <QueryClientProvider client={queryClient}>{content}</QueryClientProvider>
  )
}
