import { z } from "zod"
import {
  documentDetailSchema,
  documentSummarySchema,
  openApiDocumentSchema,
  ragRetrieveResponseSchema,
  ragResponseSchema,
  traceDetailSchema,
  traceSummarySchema,
  localRerankerStatusSchema,
  healthReportSchema,
  reindexJobSchema,
  vectorProfileMigrationSchema,
  authConfigSchema,
  loginResponseSchema,
  conversationDetailSchema,
  conversationSummarySchema,
} from "./schemas"
import type { RetrievalMode } from "./schemas"
import {
  clearStoredSession,
  readStoredSession,
  replaceStoredToken,
} from "./auth"

const errorSchema = z.object({
  error: z.object({ code: z.string(), message: z.string() }),
})

const uploadMediaTypes: Record<string, string> = {
  md: "text/markdown",
  txt: "text/plain",
  pdf: "application/pdf",
  csv: "text/csv",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly code: string,
    readonly status: number,
  ) {
    super(message)
  }
}

function isCurrentSession(session: ReturnType<typeof readStoredSession>) {
  return readStoredSession()?.token === session?.token
}

async function isAuthenticationFailure(response: Response) {
  if (response.status !== 401) return false
  const parsed = errorSchema.safeParse(
    await response
      .clone()
      .json()
      .catch(() => null),
  )
  return parsed.success && parsed.data.error.code === "auth_unauthorized"
}

async function fetchApi(
  path: string,
  init?: RequestInit,
  { ignoreUnauthorized = false } = {},
) {
  const session = readStoredSession()
  let requestInit = init
  if (session) {
    const headers = new Headers(init?.headers)
    headers.set("Authorization", `Bearer ${session.token}`)
    requestInit = { ...init, headers }
  }
  const response = await fetch(path, requestInit)
  const renewedToken = response.headers.get("X-New-Token")
  if (renewedToken && session && isCurrentSession(session)) {
    replaceStoredToken(renewedToken)
  }
  if (
    !ignoreUnauthorized &&
    isCurrentSession(session) &&
    (await isAuthenticationFailure(response))
  ) {
    clearStoredSession({ notify: true })
  }
  return response
}

async function request<T>(
  path: string,
  schema: z.ZodType<T>,
  init?: RequestInit,
  options?: { ignoreUnauthorized?: boolean },
) {
  const response = await fetchApi(path, init, options)
  if (!response.ok) {
    const parsed = errorSchema.safeParse(
      await response.json().catch(() => null),
    )
    throw new ApiError(
      parsed.success ? parsed.data.error.message : "请求未能完成。",
      parsed.success ? parsed.data.error.code : "unknown_error",
      response.status,
    )
  }
  const data = schema.parse(await response.json())
  return { data, requestId: response.headers.get("X-Request-ID") }
}

async function requestAvailability(path: string, signal?: AbortSignal) {
  const init: RequestInit = { method: "HEAD" }
  if (signal) init.signal = signal
  const response = await fetchApi(path, init)
  if (!response.ok) {
    const parsed = errorSchema.safeParse(
      await response.json().catch(() => null),
    )
    throw new ApiError(
      parsed.success ? parsed.data.error.message : "请求未能完成。",
      parsed.success ? parsed.data.error.code : "unknown_error",
      response.status,
    )
  }
  return { data: true, requestId: response.headers.get("X-Request-ID") }
}

async function requestHealth(adminToken: string) {
  const response = await fetchApi("/health/detail", {
    headers: { "X-Admin-Token": adminToken },
  })
  const payload: unknown = await response.json().catch(() => null)
  const report = healthReportSchema.safeParse(payload)
  if (report.success && (response.ok || response.status === 503)) {
    return {
      data: report.data,
      requestId: response.headers.get("X-Request-ID"),
    }
  }
  const parsed = errorSchema.safeParse(payload)
  throw new ApiError(
    parsed.success ? parsed.data.error.message : "请求未能完成。",
    parsed.success ? parsed.data.error.code : "unknown_error",
    response.status,
  )
}

export const api = {
  auth: {
    config: () =>
      request("/auth/config", authConfigSchema, undefined, {
        ignoreUnauthorized: true,
      }),
    login: (username: string, password: string) =>
      request(
        "/login",
        loginResponseSchema,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username, password }),
        },
        { ignoreUnauthorized: true },
      ),
  },
  openApi: (signal?: AbortSignal) =>
    request(
      "/openapi.json",
      openApiDocumentSchema,
      signal ? { signal } : undefined,
    ),
  docsAvailable: (signal?: AbortSignal) => requestAvailability("/docs", signal),
  ask(
    mode: "rag" | "agent",
    question: string,
    similarityTopK: number,
    retrievalMode: RetrievalMode = "mix",
    sessionId?: string,
  ) {
    const body: Record<string, unknown> = {
      question,
      similarity_top_k: similarityTopK,
      retrieval_mode: retrievalMode,
    }
    if (sessionId) body.session_id = sessionId
    return request(
      `/api/${mode === "rag" ? "rag/ask" : "agent/chat"}`,
      ragResponseSchema,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
    )
  },
  createConversation(title = "New conversation") {
    return request("/api/conversations", conversationDetailSchema, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    })
  },
  conversations(limit = 20) {
    return request(
      `/api/conversations?limit=${limit}`,
      z.array(conversationSummarySchema),
    )
  },
  conversation(id: string) {
    return request(`/api/conversations/${encodeURIComponent(id)}`, conversationDetailSchema)
  },
  async deleteConversation(id: string) {
    const response = await fetchApi(`/api/conversations/${encodeURIComponent(id)}`, {
      method: "DELETE",
    })
    if (!response.ok)
      throw new ApiError("删除未能完成。", "delete_failed", response.status)
  },
  retrieve(
    question: string,
    similarityTopK: number,
    retrievalMode: RetrievalMode,
    candidateTopK: number,
    maxInputTokens: number,
  ) {
    return request("/api/rag/retrieve", ragRetrieveResponseSchema, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        similarity_top_k: similarityTopK,
        retrieval_mode: retrievalMode,
        candidate_top_k: candidateTopK,
        max_input_tokens: maxInputTokens,
      }),
    })
  },
  documents: () => request("/api/documents", z.array(documentSummarySchema)),
  document: (id: string) =>
    request(`/api/documents/${id}`, documentDetailSchema),
  upload(file: File) {
    const extension = file.name.split(".").pop()?.toLowerCase() ?? ""
    const mediaType = uploadMediaTypes[extension]
    if (!mediaType) {
      throw new ApiError(
        "仅支持 Markdown、TXT、PDF、CSV、XLSX 和 DOCX 文档。",
        "unsupported_document_type",
        422,
      )
    }
    return request("/api/documents", documentSummarySchema, {
      method: "POST",
      headers: {
        "Content-Type": mediaType,
        "X-File-Name": encodeURIComponent(file.name),
      },
      body: file,
    })
  },
  index: (id: string) =>
    request(
      `/api/documents/${id}/index`,
      z.object({ status: z.string(), chunk_count: z.number() }),
      { method: "POST" },
    ),
  async delete(id: string) {
    const response = await fetchApi(`/api/documents/${id}`, {
      method: "DELETE",
    })
    if (!response.ok)
      throw new ApiError("删除未能完成。", "delete_failed", response.status)
  },
  traces: () => request("/api/traces", z.array(traceSummarySchema)),
  trace: (id: string) => request(`/api/traces/${id}`, traceDetailSchema),
  localReranker: {
    status: (adminToken: string) =>
      request("/api/admin/reranker", localRerankerStatusSchema, {
        headers: { "X-Admin-Token": adminToken },
      }),
    install: (adminToken: string, confirm: boolean) =>
      request("/api/admin/reranker/install", localRerankerStatusSchema, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Admin-Token": adminToken,
        },
        body: JSON.stringify({ confirm }),
      }),
    cancel: (adminToken: string) =>
      request("/api/admin/reranker/cancel", localRerankerStatusSchema, {
        method: "POST",
        headers: { "X-Admin-Token": adminToken },
      }),
  },
  operations: {
    health: requestHealth,
    recovery: (adminToken: string) =>
      request(
        "/api/admin/recovery",
        z.object({ recovered: z.number().int().nonnegative() }),
        {
          method: "POST",
          headers: { "X-Admin-Token": adminToken },
        },
      ),
    gc: (adminToken: string) =>
      request(
        "/api/admin/gc",
        z.object({
          claimed: z.number().int().nonnegative(),
          deleted: z.number().int().nonnegative(),
          failed: z.number().int().nonnegative(),
          skipped: z.number().int().nonnegative(),
          leader: z.boolean(),
        }),
        {
          method: "POST",
          headers: { "X-Admin-Token": adminToken },
        },
      ),
    reindex: (adminToken: string, documentIds: string[]) =>
      request("/api/admin/reindex", reindexJobSchema, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Admin-Token": adminToken,
        },
        body: JSON.stringify({ document_ids: documentIds }),
      }),
    rebuild: (adminToken: string) =>
      request("/api/admin/rebuild", reindexJobSchema, {
        method: "POST",
        headers: { "X-Admin-Token": adminToken },
      }),
    reindexStatus: (adminToken: string, jobId: string) =>
      request(
        `/api/admin/reindex/${encodeURIComponent(jobId)}`,
        reindexJobSchema,
        {
          headers: { "X-Admin-Token": adminToken },
        },
      ),
    vectorProfileStatus: (adminToken: string) =>
      request("/api/admin/vector-profile", vectorProfileMigrationSchema, {
        headers: { "X-Admin-Token": adminToken },
      }),
    startVectorProfile: (adminToken: string) =>
      request("/api/admin/vector-profile/start", vectorProfileMigrationSchema, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Admin-Token": adminToken,
        },
        body: JSON.stringify({ confirm: true }),
      }),
    commitVectorProfile: (adminToken: string) =>
      request(
        "/api/admin/vector-profile/commit",
        vectorProfileMigrationSchema,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Admin-Token": adminToken,
          },
          body: JSON.stringify({
            confirm: true,
            evaluation_acknowledged: true,
          }),
        },
      ),
    rollbackVectorProfile: (adminToken: string) =>
      request(
        "/api/admin/vector-profile/rollback",
        vectorProfileMigrationSchema,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Admin-Token": adminToken,
          },
          body: JSON.stringify({ confirm: true }),
        },
      ),
  },
}
