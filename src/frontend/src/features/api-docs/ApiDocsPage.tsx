import { useQuery } from "@tanstack/react-query"
import { BookOpen, ExternalLink, RefreshCw, TriangleAlert } from "lucide-react"
import { useEffect, useLayoutEffect, useRef, useState } from "react"
import type { SyntheticEvent } from "react"
import { useOutletContext } from "react-router"
import { api } from "../../api/client"
import type { AppTheme } from "../../app/App"

const docsThemeStyleId = "anyrag-docs-theme"
const docsThemeStyles = `
html[data-anyrag-docs-theme="dark"] {
  color-scheme: dark;
  background: #0f1115;
}

html[data-anyrag-docs-theme="dark"] body,
html[data-anyrag-docs-theme="dark"] .swagger-ui,
html[data-anyrag-docs-theme="dark"] .swagger-ui .scheme-container,
html[data-anyrag-docs-theme="dark"] .swagger-ui section.models,
html[data-anyrag-docs-theme="dark"] .swagger-ui .model-box,
html[data-anyrag-docs-theme="dark"] .swagger-ui .dialog-ux .modal-ux,
html[data-anyrag-docs-theme="dark"] .swagger-ui .auth-container {
  background: #0f1115;
  color: #e5e7eb;
}

html[data-anyrag-docs-theme="dark"] .swagger-ui .info .title,
html[data-anyrag-docs-theme="dark"] .swagger-ui .info p,
html[data-anyrag-docs-theme="dark"] .swagger-ui .opblock-tag,
html[data-anyrag-docs-theme="dark"] .swagger-ui .opblock-summary-description,
html[data-anyrag-docs-theme="dark"] .swagger-ui .model-title,
html[data-anyrag-docs-theme="dark"] .swagger-ui .parameter__name,
html[data-anyrag-docs-theme="dark"] .swagger-ui .parameter__type,
html[data-anyrag-docs-theme="dark"] .swagger-ui .response-col_status,
html[data-anyrag-docs-theme="dark"] .swagger-ui .response-col_description,
html[data-anyrag-docs-theme="dark"] .swagger-ui .markdown,
html[data-anyrag-docs-theme="dark"] .swagger-ui table thead tr th,
html[data-anyrag-docs-theme="dark"] .swagger-ui table tbody tr td,
html[data-anyrag-docs-theme="dark"] .swagger-ui label {
  color: #e5e7eb;
}

html[data-anyrag-docs-theme="dark"] .swagger-ui input,
html[data-anyrag-docs-theme="dark"] .swagger-ui textarea,
html[data-anyrag-docs-theme="dark"] .swagger-ui select,
html[data-anyrag-docs-theme="dark"] .swagger-ui .highlight-code,
html[data-anyrag-docs-theme="dark"] .swagger-ui .highlight-code pre,
html[data-anyrag-docs-theme="dark"] .swagger-ui .microlight,
html[data-anyrag-docs-theme="dark"] .swagger-ui .model-example pre {
  border-color: #334155;
  background: #020617;
  color: #e2e8f0;
}

html[data-anyrag-docs-theme="dark"] .swagger-ui section.models,
html[data-anyrag-docs-theme="dark"] .swagger-ui .model-container,
html[data-anyrag-docs-theme="dark"] .swagger-ui .model-box,
html[data-anyrag-docs-theme="dark"] .swagger-ui .scheme-container {
  border-color: #334155;
  background: #111827;
  box-shadow: none;
}

html[data-anyrag-docs-theme="dark"] .swagger-ui svg {
  fill: #cbd5e1;
}
`

function applyDocsTheme(frame: HTMLIFrameElement, theme: AppTheme) {
  const frameDocument = frame.contentDocument
  const root = frameDocument?.documentElement
  const head = frameDocument?.head
  if (!frameDocument || !root || !head) return

  root.setAttribute("data-anyrag-docs-theme", theme)
  let style = frameDocument.getElementById(docsThemeStyleId)
  if (!style) {
    style = frameDocument.createElement("style")
    style.id = docsThemeStyleId
    head.append(style)
  }
  style.textContent = docsThemeStyles
}

export function ApiDocsPage() {
  const { theme } = useOutletContext<{ theme: AppTheme }>()
  const [retryKey, setRetryKey] = useState(0)
  const attemptKey = `${theme}:${retryKey}`
  const [frameState, setFrameState] = useState<{
    key: string
    status: "loading" | "loaded" | "failed"
  }>({ key: attemptKey, status: "loading" })
  const frameRef = useRef<HTMLIFrameElement>(null)
  const availability = useQuery({
    queryKey: ["openapi-document", retryKey],
    queryFn: async ({ signal }) => {
      const openApi = await api.openApi(signal)
      await api.docsAvailable(signal)
      return openApi
    },
    retry: false,
  })
  const docsUrl = `/docs?theme=${theme}`
  const status = frameState.key === attemptKey ? frameState.status : "loading"
  const loading = availability.isLoading || status === "loading"
  const failed = availability.isError || status === "failed"

  useEffect(() => {
    const frame = frameRef.current
    if (!frame || !availability.data) return
    applyDocsTheme(frame, theme)
  }, [availability.data, theme])

  useLayoutEffect(() => {
    const frame = frameRef.current
    if (!frame || !availability.data) return
    const handleError = () => {
      setFrameState({ key: attemptKey, status: "failed" })
    }
    frame.addEventListener("error", handleError)
    return () => frame.removeEventListener("error", handleError)
  }, [attemptKey, availability.data])

  function handleFrameLoad(event: SyntheticEvent<HTMLIFrameElement>) {
    const frame = event.currentTarget
    applyDocsTheme(frame, theme)
    setFrameState({ key: attemptKey, status: "loaded" })
  }

  function handleFrameError() {
    setFrameState({ key: attemptKey, status: "failed" })
  }

  function retry() {
    setRetryKey((current) => current + 1)
  }

  return (
    <section aria-label="API 文档" className="api-workspace">
      <div className="api-docs-frame">
        {failed ? (
          <div className="api-docs-error" role="alert">
            <TriangleAlert aria-hidden="true" />
            <strong>API 文档无法加载</strong>
            <span>确认后端正在运行，或在新窗口中直接打开文档。</span>
            <div>
              <button className="secondary" type="button" onClick={retry}>
                <RefreshCw aria-hidden="true" />
                重试 API 文档
              </button>
              <a
                className="secondary"
                href="/docs"
                target="_blank"
                rel="noreferrer"
              >
                <ExternalLink aria-hidden="true" />
                在新窗口打开 API 文档
              </a>
            </div>
          </div>
        ) : availability.data ? (
          <>
            {loading ? (
              <div className="api-docs-loading" role="status">
                <BookOpen aria-hidden="true" />
                <span>正在加载 FastAPI 文档…</span>
              </div>
            ) : null}
            <iframe
              ref={frameRef}
              key={retryKey}
              title="FastAPI API 文档"
              onError={handleFrameError}
              onLoad={handleFrameLoad}
              src={docsUrl}
            />
          </>
        ) : (
          <div className="api-docs-loading" role="status">
            <BookOpen aria-hidden="true" />
            <span>正在加载 FastAPI 文档…</span>
          </div>
        )}
      </div>
    </section>
  )
}
