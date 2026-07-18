import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { FileText, RefreshCw, Trash2, Upload } from "lucide-react"
import { ChangeEvent, useState } from "react"
import { api } from "../../api/client"

export function DocumentPage() {
  const client = useQueryClient()
  const [selected, setSelected] = useState<string | null>(null)
  const documents = useQuery({
    queryKey: ["documents"],
    queryFn: api.documents,
  })
  const detail = useQuery({
    queryKey: ["document", selected],
    queryFn: () => api.document(selected!),
    enabled: Boolean(selected),
  })
  const refresh = () => client.invalidateQueries({ queryKey: ["documents"] })
  const upload = useMutation({ mutationFn: api.upload, onSuccess: refresh })
  const index = useMutation({ mutationFn: api.index, onSuccess: refresh })
  const remove = useMutation({
    mutationFn: (documentId: string) => api.delete(documentId),
    onSuccess: (_, documentId) => {
      setSelected((current) => (current === documentId ? null : current))
      client.removeQueries({ queryKey: ["document", documentId], exact: true })
      return refresh()
    },
  })

  function chooseFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    if (file) upload.mutate(file)
    event.target.value = ""
  }

  return (
    <section className="page">
      <header className="page-header">
        <div>
          <p className="eyebrow">Source library</p>
          <h1>文档管理</h1>
          <p>管理固定目录中的 UTF-8 Markdown 文档及其索引状态。</p>
        </div>
        <label className="primary file-button">
          <Upload />
          上传 Markdown
          <input
            id="markdown-upload"
            name="document"
            type="file"
            accept=".md,text/markdown"
            onChange={chooseFile}
          />
        </label>
      </header>
      {upload.error || index.error || remove.error ? (
        <div className="notice error" role="alert">
          {(upload.error || index.error || remove.error)?.message}
        </div>
      ) : null}
      <div className="split-view">
        <div className="table-panel">
          <table>
            <thead>
              <tr>
                <th>文档</th>
                <th>状态</th>
                <th>切片</th>
                <th>更新时间</th>
                <th>
                  <span className="sr-only">操作</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {documents.data?.data.map((document) => {
                const isDeleting =
                  remove.isPending && remove.variables === document.document_id
                return (
                  <tr
                    key={document.document_id}
                    className={
                      selected === document.document_id ? "selected-row" : ""
                    }
                  >
                    <td>
                      <button
                        className="text-button document-name"
                        onClick={() => setSelected(document.document_id)}
                      >
                        <FileText />
                        {document.file_name}
                      </button>
                    </td>
                    <td>
                      <span className={`status ${document.status}`}>
                        {document.status}
                      </span>
                    </td>
                    <td>{document.chunk_count}</td>
                    <td>
                      {document.updated_at
                        ? new Date(document.updated_at).toLocaleString()
                        : "尚未索引"}
                    </td>
                    <td className="row-actions">
                      <button
                        type="button"
                        title="索引文档"
                        onClick={() => index.mutate(document.document_id)}
                      >
                        <RefreshCw aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        aria-label={`删除 ${document.file_name}`}
                        aria-busy={isDeleting}
                        className="danger-action"
                        disabled={isDeleting}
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
          {!documents.isLoading && !documents.data?.data.length ? (
            <div className="empty-state compact">
              <FileText />
              <strong>还没有 Markdown 文档</strong>
              <span>上传一个文件开始建立索引。</span>
            </div>
          ) : null}
        </div>
        <aside className="detail-panel">
          {detail.data ? (
            <>
              <div className="detail-heading">
                <div>
                  <span>文档检查器</span>
                  <strong>{detail.data.data.summary.file_name}</strong>
                </div>
                <code>
                  {detail.data.data.summary.content_hash?.slice(0, 12) ??
                    "not indexed"}
                </code>
              </div>
              <div className="chunk-list">
                {detail.data.data.chunks.map((chunk) => (
                  <article key={chunk.chunk_id}>
                    <div>
                      <strong>Chunk {chunk.chunk_index + 1}</strong>
                      <code>{chunk.chunk_id.slice(-14)}</code>
                    </div>
                    <pre>{chunk.text}</pre>
                  </article>
                ))}
              </div>
            </>
          ) : (
            <div className="empty-state compact">
              <FileText />
              <strong>选择一份文档</strong>
              <span>查看按当前策略生成的真实切片。</span>
            </div>
          )}
        </aside>
      </div>
    </section>
  )
}
