import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  CheckCircle2,
  Download,
  LoaderCircle,
  ShieldCheck,
  Square,
} from "lucide-react"
import { useState } from "react"
import { api } from "../../api/client"

const statusLabels = {
  disabled: "安装已关闭",
  not_installed: "尚未安装",
  installing: "正在安装",
  ready: "已验证并就绪",
  failed: "安装失败",
  cancelled: "安装已取消",
} as const

export function RerankerPage() {
  const queryClient = useQueryClient()
  const [confirmed, setConfirmed] = useState(false)
  const [adminToken, setAdminToken] = useState("")
  const [authorized, setAuthorized] = useState(false)
  const [authorizationAttempt, setAuthorizationAttempt] = useState(0)
  const status = useQuery({
    queryKey: ["local-reranker", authorizationAttempt],
    queryFn: () => api.localReranker.status(adminToken),
    enabled: authorized,
    refetchInterval: (query) =>
      query.state.data?.data.status === "installing" ? 1_000 : false,
  })
  const install = useMutation({
    mutationFn: () => api.localReranker.install(adminToken, confirmed),
    onSuccess: () => {
      setConfirmed(false)
      return queryClient.invalidateQueries({ queryKey: ["local-reranker"] })
    },
  })
  const cancel = useMutation({
    mutationFn: () => api.localReranker.cancel(adminToken),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ["local-reranker"] }),
  })
  const model = authorized ? status.data?.data : undefined
  const statusError = authorized ? status.error : null
  const busy = install.isPending || cancel.isPending

  return (
    <section
      aria-label="本地排序器"
      className="admin-workspace-panel reranker-workspace"
    >
      <header className="admin-panel-toolbar">
        <div>
          <ShieldCheck aria-hidden="true" />
          <h1>本地排序器</h1>
          <span>安装并校验锁定版本的 BAAI reranker</span>
        </div>
      </header>
      <div className="admin-panel-scroll">
        {statusError || install.error || cancel.error ? (
          <div className="notice error" role="alert">
            {(statusError || install.error || cancel.error)?.message}
          </div>
        ) : null}
        <div className="model-panel">
          <div className="admin-token-field">
            <label htmlFor="reranker-admin-token">管理员令牌</label>
            <input
              id="reranker-admin-token"
              type="password"
              value={adminToken}
              autoComplete="off"
              onChange={(event) => {
                setAdminToken(event.target.value)
                setAuthorized(false)
              }}
            />
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setAuthorized(true)
                setAuthorizationAttempt((attempt) => attempt + 1)
              }}
              disabled={!adminToken || status.isFetching}
            >
              验证
            </button>
          </div>
          <div className="model-heading">
            <div>
              <span className="eyebrow">Allowlist</span>
              <h2>{model?.repository ?? "BAAI/bge-reranker-v2-m3"}</h2>
            </div>
            <span className={`status ${model?.status ?? "not_installed"}`}>
              {statusLabels[model?.status ?? "not_installed"]}
            </span>
          </div>
          <dl className="model-meta">
            <div>
              <dt>固定 revision</dt>
              <dd>{model?.revision ?? "加载中"}</dd>
            </div>
            <div>
              <dt>完整性</dt>
              <dd>
                {model?.status === "ready"
                  ? "manifest + SHA-256"
                  : "安装后校验"}
              </dd>
            </div>
          </dl>
          {model?.status === "installing" ? (
            <div
              className="model-progress"
              aria-label={`安装进度 ${model.progress}%`}
            >
              <div style={{ width: `${model.progress}%` }} />
              <span>{model.progress}%</span>
            </div>
          ) : null}
          {model?.error_code ? (
            <div className="notice warning" role="status">
              安装状态：{model.error_code}
            </div>
          ) : null}
          <label className="consent-row">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
              disabled={
                busy ||
                model?.status === "installing" ||
                model?.status === "ready" ||
                model?.status === "disabled"
              }
            />
            <span>
              我确认由管理员启动一次受控下载，并接受固定 revision
              与本地磁盘占用。
            </span>
          </label>
          <div className="model-actions">
            {model?.status === "installing" ? (
              <button
                type="button"
                className="secondary"
                onClick={() => cancel.mutate()}
                disabled={cancel.isPending}
              >
                <Square aria-hidden="true" />
                取消安装
              </button>
            ) : (
              <button
                type="button"
                className="primary"
                onClick={() => install.mutate()}
                disabled={
                  !adminToken ||
                  !confirmed ||
                  busy ||
                  model?.status === "ready" ||
                  model?.status === "disabled"
                }
              >
                {install.isPending ? (
                  <LoaderCircle className="spin" aria-hidden="true" />
                ) : (
                  <Download aria-hidden="true" />
                )}
                安装并校验
              </button>
            )}
            {model?.status === "ready" ? (
              <CheckCircle2 className="ready-icon" aria-label="已就绪" />
            ) : (
              <ShieldCheck aria-hidden="true" />
            )}
          </div>
        </div>
      </div>
    </section>
  )
}
