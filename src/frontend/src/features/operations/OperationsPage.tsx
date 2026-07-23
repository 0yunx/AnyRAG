import { useMutation, useQuery } from "@tanstack/react-query"
import {
  Activity,
  DatabaseZap,
  LoaderCircle,
  RefreshCw,
  ShieldCheck,
} from "lucide-react"
import { useMemo, useState } from "react"
import { api } from "../../api/client"

const jobStateLabels: Record<string, string> = {
  PENDING: "等待执行",
  RUNNING: "执行中",
  COMPLETED: "已完成",
  PARTIAL_FAILED: "部分失败",
}

export function OperationsPage() {
  const [adminToken, setAdminToken] = useState("")
  const [authorized, setAuthorized] = useState(false)
  const [authorizationAttempt, setAuthorizationAttempt] = useState(0)
  const [documentInput, setDocumentInput] = useState("")
  const [jobId, setJobId] = useState<string | null>(null)
  const [maintenanceResult, setMaintenanceResult] = useState<string | null>(
    null,
  )
  const documentIds = useMemo(
    () =>
      Array.from(
        new Set(
          documentInput
            .split(/[\s,]+/)
            .map((value) => value.trim())
            .filter(Boolean),
        ),
      ),
    [documentInput],
  )
  const health = useQuery({
    queryKey: ["operations-health", authorizationAttempt],
    queryFn: () => api.operations.health(adminToken),
    enabled: authorized,
    refetchInterval: 15_000,
  })
  const job = useQuery({
    queryKey: ["reindex-job", jobId, authorizationAttempt],
    queryFn: () => api.operations.reindexStatus(adminToken, jobId ?? ""),
    enabled: authorized && jobId !== null,
    refetchInterval: (query) =>
      ["PENDING", "RUNNING"].includes(query.state.data?.data.state ?? "")
        ? 1_000
        : false,
  })
  const reindex = useMutation({
    mutationFn: () => api.operations.reindex(adminToken, documentIds),
    onSuccess: (result) => setJobId(result.data.job_id),
  })
  const rebuild = useMutation({
    mutationFn: () => api.operations.rebuild(adminToken),
    onSuccess: (result) => setJobId(result.data.job_id),
  })
  const recovery = useMutation({
    mutationFn: () => api.operations.recovery(adminToken),
    onSuccess: (result) =>
      setMaintenanceResult(
        `恢复扫描完成：处理 ${result.data.recovered} 个 generation。`,
      ),
  })
  const gc = useMutation({
    mutationFn: () => api.operations.gc(adminToken),
    onSuccess: (result) =>
      setMaintenanceResult(
        `GC 完成：删除 ${result.data.deleted}，失败 ${result.data.failed}，跳过 ${result.data.skipped}。`,
      ),
  })
  const operationError =
    health.error ||
    job.error ||
    reindex.error ||
    rebuild.error ||
    recovery.error ||
    gc.error
  const report = authorized ? health.data?.data : undefined
  const currentJob = authorized ? job.data?.data : undefined
  const busy = reindex.isPending || rebuild.isPending

  return (
    <section
      aria-label="运行维护"
      className="admin-workspace-panel operations-page"
    >
      <header className="admin-panel-toolbar">
        <div>
          <Activity aria-hidden="true" />
          <h1>运行维护</h1>
          <span>依赖状态、恢复、回收与可恢复重建任务</span>
        </div>
      </header>

      <div className="admin-panel-scroll">
        {operationError ? (
          <div className="notice error" role="alert">
            {operationError.message}
          </div>
        ) : null}
        {maintenanceResult ? (
          <div className="notice success" role="status">
            {maintenanceResult}
          </div>
        ) : null}

        <div className="operations-grid">
          <section
            className="operations-panel health-panel"
            aria-labelledby="health-title"
          >
            <div className="panel-heading">
              <div>
                <span className="eyebrow">Readiness</span>
                <h2 id="health-title">依赖状态</h2>
              </div>
              <span className={`health-badge ${report?.status ?? "locked"}`}>
                {report?.status ?? "待授权"}
              </span>
            </div>
            <div className="admin-token-field">
              <label htmlFor="operations-admin-token">管理员令牌</label>
              <input
                id="operations-admin-token"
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
                disabled={!adminToken || health.isFetching}
                onClick={() => {
                  setAuthorized(true)
                  setAuthorizationAttempt((value) => value + 1)
                }}
              >
                <ShieldCheck aria-hidden="true" /> 验证
              </button>
            </div>
            {health.isFetching && !report ? (
              <div className="empty compact">
                <LoaderCircle className="spin" aria-hidden="true" />{" "}
                正在检查依赖
              </div>
            ) : report ? (
              <div className="dependency-list">
                {Object.entries(report.checks).map(([name, check]) => (
                  <div key={name} className="dependency-row">
                    <span className={`dependency-dot ${check.status}`} />
                    <div>
                      <code>{name}</code>
                      <small>{check.required ? "核心依赖" : "增强依赖"}</small>
                    </div>
                    <span>{check.error_code ?? `${check.latency_ms} ms`}</span>
                  </div>
                ))}
              </div>
            ) : (
              <div className="empty compact">
                输入管理员令牌后读取详细状态。
              </div>
            )}
          </section>

          <section
            className="operations-panel"
            aria-labelledby="maintenance-title"
          >
            <div className="panel-heading">
              <div>
                <span className="eyebrow">Maintenance</span>
                <h2 id="maintenance-title">恢复与回收</h2>
              </div>
              <Activity aria-hidden="true" />
            </div>
            <p className="panel-copy">
              手动扫描中断 generation，或执行带数据库租约的派生向量回收。
            </p>
            <div className="maintenance-actions">
              <button
                type="button"
                className="secondary"
                disabled={!authorized || recovery.isPending}
                onClick={() => recovery.mutate()}
              >
                <RefreshCw aria-hidden="true" /> 运行恢复
              </button>
              <button
                type="button"
                className="secondary"
                disabled={!authorized || gc.isPending}
                onClick={() => gc.mutate()}
              >
                <DatabaseZap aria-hidden="true" /> 运行 GC
              </button>
            </div>
          </section>

          <section
            className="operations-panel reindex-panel"
            aria-labelledby="reindex-title"
          >
            <div className="panel-heading">
              <div>
                <span className="eyebrow">Resumable jobs</span>
                <h2 id="reindex-title">文档重建</h2>
              </div>
              <RefreshCw aria-hidden="true" />
            </div>
            <label className="document-id-field" htmlFor="reindex-document-ids">
              文档逻辑 ID（换行或逗号分隔）
              <textarea
                id="reindex-document-ids"
                value={documentInput}
                onChange={(event) => setDocumentInput(event.target.value)}
                placeholder="doc-id-1&#10;doc-id-2"
              />
            </label>
            <div className="maintenance-actions">
              <button
                type="button"
                className="primary"
                disabled={!authorized || documentIds.length === 0 || busy}
                onClick={() => reindex.mutate()}
              >
                {reindex.isPending ? (
                  <LoaderCircle className="spin" aria-hidden="true" />
                ) : (
                  <RefreshCw aria-hidden="true" />
                )}
                重建所选文档
              </button>
              <button
                type="button"
                className="secondary"
                disabled={!authorized || busy}
                onClick={() => rebuild.mutate()}
              >
                全量重建
              </button>
            </div>

            {currentJob ? (
              <div className="job-progress" aria-live="polite">
                <div className="job-summary">
                  <div>
                    <code>{currentJob.job_id}</code>
                    <strong>
                      {jobStateLabels[currentJob.state] ?? currentJob.state}
                    </strong>
                  </div>
                  <span>{currentJob.progress}%</span>
                </div>
                <div
                  className="progress-track"
                  aria-label={`重建进度 ${currentJob.progress}%`}
                >
                  <div style={{ width: `${currentJob.progress}%` }} />
                </div>
                <div className="job-counts">
                  <span>成功 {currentJob.succeeded}</span>
                  <span>执行中 {currentJob.running}</span>
                  <span>失败 {currentJob.failed}</span>
                  <span>等待 {currentJob.pending}</span>
                </div>
                <div className="job-items">
                  {currentJob.items.map((item) => (
                    <div key={item.document_id}>
                      <code>{item.document_id}</code>
                      <span>{item.state}</span>
                      <small>
                        {item.error_code ?? "ok"} · retry {item.retry_count}
                      </small>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
          </section>
        </div>
      </div>
    </section>
  )
}
