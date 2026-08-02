import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  FileSpreadsheet,
  FileText,
  FileType2,
  RefreshCw,
  Trash2,
  TriangleAlert,
  Upload,
  X,
} from "lucide-react"
import { ChangeEvent, useEffect, useMemo, useRef, useState } from "react"
import { api } from "../../api/client"
import type { DocumentDetail, DocumentSummary } from "../../api/schemas"

type DocumentFilter = "all" | "indexed" | "unindexed" | "failed"

const filterLabels: Record<DocumentFilter, string> = {
  all: "全部",
  indexed: "已索引",
  unindexed: "未索引",
  failed: "失败",
}

const mediaTypeLabels: Record<DocumentSummary["media_type"], string> = {
  "text/markdown": "MD",
  "text/plain": "TXT",
  "application/pdf": "PDF",
  "text/csv": "CSV",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "XLSX",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
    "DOCX",
}

function DocumentTypeIcon({
  mediaType,
}: {
  mediaType: DocumentSummary["media_type"]
}) {
  if (mediaType === "text/csv") return <FileSpreadsheet aria-hidden="true" />
  if (mediaType === "application/pdf") return <FileType2 aria-hidden="true" />
  return <FileText aria-hidden="true" />
}

function chunkLocation(chunk: DocumentDetail["chunks"][number]) {
  const pages = chunk.spans.flatMap((span) =>
    span.page_number === null ? [] : [span.page_number],
  )
  const rows = chunk.spans.flatMap((span) =>
    span.row_number === null ? [] : [span.row_number],
  )
  if (pages.length) return `页 ${[...new Set(pages)].join(", ")}`
  if (rows.length) return `行 ${[...new Set(rows)].join(", ")}`
  return null
}

function documentCategory(
  document: DocumentSummary,
): Exclude<DocumentFilter, "all"> {
  if (document.error_code || document.status === "failed") return "failed"
  if (document.status === "indexed") return "indexed"
  return "unindexed"
}

function documentStatusLabel(document: DocumentSummary) {
  const category = documentCategory(document)
  if (category === "failed") return "失败"
  if (category === "indexed") return "已索引"
  if (document.status === "indexing") return "索引中"
  return "未索引"
}

type DocumentDetailDialogProps = {
  detail: DocumentDetail | undefined
  error: Error | null
  isLoading: boolean
  onClose: () => void
  onRetry: () => void
}

function DocumentDetailDialog({
  detail,
  error,
  isLoading,
  onClose,
  onRetry,
}: DocumentDetailDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const closeButtonRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    const previouslyFocused = document.activeElement
    dialog.showModal()
    closeButtonRef.current?.focus()
    return () => {
      if (dialog.open) dialog.close()
      if (previouslyFocused instanceof HTMLElement) previouslyFocused.focus()
    }
  }, [])

  return (
    <dialog
      ref={dialogRef}
      aria-label="文档详情"
      className="document-dialog"
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <header className="document-dialog-header">
        <div>
          <span>文档详情</span>
          <strong>{detail?.summary.file_name ?? "正在读取文档"}</strong>
        </div>
        <button
          ref={closeButtonRef}
          aria-label="关闭文档详情"
          className="document-dialog-close"
          type="button"
          onClick={onClose}
        >
          <X aria-hidden="true" />
        </button>
      </header>

      <div className="document-dialog-body">
        {isLoading ? (
          <div className="document-state" role="status">
            <RefreshCw aria-hidden="true" className="spin" />
            <strong>正在加载文档详情</strong>
          </div>
        ) : error ? (
          <div className="document-state" role="alert">
            <strong>{error.message}</strong>
            <button className="secondary" type="button" onClick={onRetry}>
              重试
            </button>
          </div>
        ) : detail ? (
          <>
            <div className="document-detail-meta">
              <span>
                {mediaTypeLabels[detail.summary.media_type]} ·{" "}
                {detail.summary.chunk_count} 个切片
              </span>
              <code>
                {detail.summary.content_hash?.slice(0, 12) ?? "not indexed"}
              </code>
            </div>
            {detail.diagnostics.length ? (
              <section aria-label="解析警告" className="document-diagnostics">
                {detail.diagnostics.map((diagnostic, index) => (
                  <div
                    key={`${diagnostic.code}-${diagnostic.page_number ?? diagnostic.row_number ?? index}`}
                  >
                    <TriangleAlert aria-hidden="true" />
                    <strong>{diagnostic.code}</strong>
                    <span>
                      {diagnostic.page_number
                        ? `第 ${diagnostic.page_number} 页`
                        : diagnostic.row_number
                          ? `第 ${diagnostic.row_number} 行`
                          : diagnostic.relative_locator}
                    </span>
                  </div>
                ))}
              </section>
            ) : null}
            {detail.chunks.length ? (
              <div className="document-chunk-list">
                {detail.chunks.map((chunk) => (
                  <article key={chunk.chunk_id}>
                    <div>
                      <strong>Chunk {chunk.chunk_index + 1}</strong>
                      <code>{chunk.chunk_id.slice(-14)}</code>
                    </div>
                    {chunkLocation(chunk) ? (
                      <span className="document-chunk-location">
                        {chunkLocation(chunk)}
                      </span>
                    ) : null}
                    <pre>{chunk.text}</pre>
                  </article>
                ))}
              </div>
            ) : (
              <div className="document-state">
                <FileText aria-hidden="true" />
                <strong>当前文档还没有切片</strong>
                <span>完成索引后可在这里检查真实切片。</span>
              </div>
            )}
          </>
        ) : null}
      </div>
    </dialog>
  )
}

export function DocumentPage() {
  const client = useQueryClient()
  const [selected, setSelected] = useState<string | null>(null)
  const [filter, setFilter] = useState<DocumentFilter>("all")
  // Uploaded documents are ingested asynchronously by the backend; poll until
  // every uploaded id reaches a terminal state (indexed/failed).
  const pendingIds = useRef<Set<string>>(new Set())
  const documents = useQuery({
    queryKey: ["documents"],
    queryFn: api.documents,
    refetchInterval: (query) => {
      const data = query.state.data?.data
      if (!data || pendingIds.current.size === 0) return false
      return data.some(
        (document) =>
          pendingIds.current.has(document.document_id) &&
          document.status !== "indexed" &&
          document.status !== "failed",
      )
        ? 3000
        : false
    },
  })
  const detail = useQuery({
    queryKey: ["document", selected],
    queryFn: () => api.document(selected!),
    enabled: Boolean(selected),
  })
  const refresh = () => client.invalidateQueries({ queryKey: ["documents"] })
  const upload = useMutation({
    mutationFn: api.upload,
    onSuccess: (result) => {
      pendingIds.current.add(result.data.document_id)
      return refresh()
    },
  })
  const index = useMutation({ mutationFn: api.index, onSuccess: refresh })
  const remove = useMutation({
    mutationFn: (documentId: string) => api.delete(documentId),
    onSuccess: (_, documentId) => {
      setSelected((current) => (current === documentId ? null : current))
      client.removeQueries({ queryKey: ["document", documentId], exact: true })
      return refresh()
    },
  })

  const allDocuments = useMemo(
    () => documents.data?.data ?? [],
    [documents.data],
  )
  const counts = useMemo(
    () =>
      allDocuments.reduce<Record<DocumentFilter, number>>(
        (current, document) => {
          current.all += 1
          current[documentCategory(document)] += 1
          return current
        },
        { all: 0, indexed: 0, unindexed: 0, failed: 0 },
      ),
    [allDocuments],
  )
  const visibleDocuments = useMemo(
    () =>
      filter === "all"
        ? allDocuments
        : allDocuments.filter(
            (document) => documentCategory(document) === filter,
          ),
    [allDocuments, filter],
  )
  const mutationError = upload.error || index.error || remove.error

  function chooseFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    if (file) upload.mutate(file)
    event.target.value = ""
  }

  return (
    <section aria-label="文档管理" className="document-workspace">
      <header className="document-toolbar">
        <div className="document-toolbar-title">
          <FileText aria-hidden="true" />
          <div>
            <h1>文档管理</h1>
            <span>Markdown、TXT、PDF、CSV、XLSX、DOCX 与索引状态</span>
          </div>
        </div>
        <div className="document-toolbar-actions">
          <button
            aria-label="刷新文档"
            className="secondary compact-action"
            disabled={documents.isFetching}
            type="button"
            onClick={() => void documents.refetch()}
          >
            <RefreshCw
              aria-hidden="true"
              className={documents.isFetching ? "spin" : undefined}
            />
            <span>刷新</span>
          </button>
          <label className="primary compact-action file-button">
            <Upload aria-hidden="true" />
            上传文档
            <input
              id="document-upload"
              name="document"
              type="file"
              accept=".md,.txt,.pdf,.csv,.xlsx,.docx,text/markdown,text/plain,application/pdf,text/csv"
              onChange={chooseFile}
            />
          </label>
        </div>
      </header>

      {mutationError ? (
        <div className="document-inline-notice" role="alert">
          {mutationError.message}
        </div>
      ) : null}

      <div className="document-card">
        <div className="document-card-header">
          <div
            aria-label="文档状态筛选"
            className="document-filters"
            role="group"
          >
            {(Object.keys(filterLabels) as DocumentFilter[]).map((value) => (
              <button
                key={value}
                aria-label={`${filterLabels[value]} ${counts[value]}`}
                aria-pressed={filter === value}
                type="button"
                onClick={() => setFilter(value)}
              >
                {filterLabels[value]}
                <span>{counts[value]}</span>
              </button>
            ))}
          </div>
          <span className="document-list-summary">
            显示 {visibleDocuments.length} / {allDocuments.length}
          </span>
        </div>

        <div className="document-table-scroll">
          {documents.isLoading ? (
            <div className="document-state" role="status">
              <RefreshCw aria-hidden="true" className="spin" />
              <strong>正在加载文档</strong>
            </div>
          ) : documents.error ? (
            <div className="document-state" role="alert">
              <strong>{documents.error.message}</strong>
              <button
                className="secondary"
                type="button"
                onClick={() => void documents.refetch()}
              >
                重试
              </button>
            </div>
          ) : !allDocuments.length ? (
            <div className="document-state">
              <FileText aria-hidden="true" />
              <strong>还没有文档</strong>
              <span>上传一个文件开始建立索引。</span>
            </div>
          ) : !visibleDocuments.length ? (
            <div className="document-state">
              <FileText aria-hidden="true" />
              <strong>当前筛选没有文档</strong>
              <span>切换其他状态查看文档。</span>
            </div>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>文档</th>
                  <th>状态</th>
                  <th>切片</th>
                  <th>更新时间</th>
                  <th style={{ position: "sticky", right: 0 }}>
                    <span className="sr-only">操作</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {visibleDocuments.map((document) => {
                  const isDeleting =
                    remove.isPending &&
                    remove.variables === document.document_id
                  const isIndexing =
                    index.isPending && index.variables === document.document_id
                  const category = documentCategory(document)

                  return (
                    <tr key={document.document_id}>
                      <td>
                        <button
                          aria-label={`查看 ${document.file_name} 详情${
                            document.has_warnings ? "，存在解析警告" : ""
                          }`}
                          className="text-button document-name"
                          type="button"
                          onClick={() => setSelected(document.document_id)}
                        >
                          <DocumentTypeIcon mediaType={document.media_type} />
                          <span>{document.file_name}</span>
                          <small className="document-type">
                            {mediaTypeLabels[document.media_type]}
                          </small>
                          {document.has_warnings ? (
                            <TriangleAlert
                              aria-hidden="true"
                              className="document-warning"
                            />
                          ) : null}
                        </button>
                      </td>
                      <td>
                        <span className={`status ${category}`}>
                          {documentStatusLabel(document)}
                        </span>
                      </td>
                      <td>{document.chunk_count}</td>
                      <td>
                        {document.updated_at
                          ? new Date(document.updated_at).toLocaleString()
                          : "尚未索引"}
                      </td>
                      <td
                        className="row-actions"
                        style={{ position: "sticky", right: 0 }}
                      >
                        <button
                          aria-label={`索引 ${document.file_name}`}
                          aria-busy={isIndexing}
                          disabled={isIndexing || isDeleting}
                          type="button"
                          onClick={() => index.mutate(document.document_id)}
                        >
                          <RefreshCw
                            aria-hidden="true"
                            className={isIndexing ? "spin" : undefined}
                          />
                        </button>
                        <button
                          aria-label={`删除 ${document.file_name}`}
                          aria-busy={isDeleting}
                          className="danger-action"
                          disabled={isDeleting}
                          type="button"
                          onClick={() =>
                            window.confirm(
                              `删除 ${document.file_name}？此操作会同时清理索引。`,
                            ) && remove.mutate(document.document_id)
                          }
                        >
                          <Trash2 aria-hidden="true" />
                          <span>{isDeleting ? "删除中" : "删除"}</span>
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {selected ? (
        <DocumentDetailDialog
          detail={detail.data?.data}
          error={detail.error}
          isLoading={detail.isLoading}
          onClose={() => setSelected(null)}
          onRetry={() => void detail.refetch()}
        />
      ) : null}
    </section>
  )
}
