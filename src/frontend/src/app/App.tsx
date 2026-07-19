import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import {
  Activity,
  Database,
  Search,
  ShieldCheck,
  TerminalSquare,
  Wrench,
} from "lucide-react"
import {
  NavLink,
  Navigate,
  Outlet,
  RouterProvider,
  createBrowserRouter,
} from "react-router"
import { DocumentPage } from "../features/documents/DocumentPage"
import { QueryPage } from "../features/query/QueryPage"
import { TracePage } from "../features/traces/TracePage"
import { RerankerPage } from "../features/reranker/RerankerPage"
import { OperationsPage } from "../features/operations/OperationsPage"

const nav = [
  { to: "/query", label: "查询调试", icon: Search },
  { to: "/documents", label: "文档管理", icon: Database },
  { to: "/traces", label: "调用记录", icon: Activity },
  { to: "/reranker", label: "本地排序器", icon: ShieldCheck },
  { to: "/operations", label: "运行维护", icon: Wrench },
]

function Shell() {
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <TerminalSquare aria-hidden="true" />
          <div>
            <strong>AnyRAG Lab</strong>
            <span>Local inspection console</span>
          </div>
        </div>
        <nav aria-label="主导航">
          {nav.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              className={({ isActive }) =>
                isActive ? "nav-link active" : "nav-link"
              }
            >
              <Icon aria-hidden="true" /> <span>{label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="local-badge">
          <span className="status-dot" />
          仅限本机研发
        </div>
      </aside>
      <main className="workspace">
        <Outlet />
      </main>
    </div>
  )
}

const router = createBrowserRouter([
  {
    path: "/",
    element: <Shell />,
    children: [
      { index: true, element: <Navigate to="/query" replace /> },
      { path: "query", element: <QueryPage /> },
      { path: "documents", element: <DocumentPage /> },
      { path: "traces", element: <TracePage /> },
      { path: "reranker", element: <RerankerPage /> },
      { path: "operations", element: <OperationsPage /> },
    ],
  },
])

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 5_000, retry: 1 } },
})

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  )
}
