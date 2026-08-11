import { z } from "zod"

export const authSessionSchema = z.object({
  token: z.string().min(1),
  username: z.string().min(1),
  role: z.enum(["user", "guest"]),
})

export const authConfigSchema = z.object({
  auth_configured: z.boolean(),
  auth_mode: z.enum(["enabled", "disabled"]),
  access_token: z.string().nullable().optional(),
  token_type: z.literal("bearer").nullable().optional(),
  username: z.string().nullable().optional(),
  role: z.literal("guest").nullable().optional(),
})

export const loginResponseSchema = z.object({
  access_token: z.string().min(1),
  token_type: z.literal("bearer"),
  auth_mode: z.enum(["enabled", "disabled"]),
  username: z.string().min(1),
  role: z.enum(["user", "guest"]),
})

export const sourceSchema = z.object({
  document_id: z.string(),
  chunk_id: z.string(),
  source_path: z.string(),
  score: z.number().nullable(),
  excerpt: z.string(),
  retrieval_paths: z.array(z.string()).default([]),
  matched_logical_ids: z.array(z.string()).default([]),
  route_scores: z.record(z.string(), z.number()).default({}),
})

export const retrievalModeSchema = z.enum([
  "direct",
  "entity",
  "relation",
  "mix",
])

export const retrievalDiagnosticSchema = z.object({
  requested_mode: retrievalModeSchema,
  effective_routes: z.array(z.string()),
  degraded: z.boolean(),
  reasons: z.array(z.string()),
})

export const rerankerDiagnosticSchema = z.object({
  status: z.enum(["remote", "local", "unavailable", "not_requested"]),
  degraded: z.boolean(),
  reason: z.string().nullable(),
})

export const ragResponseSchema = z.object({
  status: z.enum(["answered", "no_match"]),
  answer: z.string(),
  sources: z.array(sourceSchema),
  degraded: z.boolean().default(false),
  retrieval: retrievalDiagnosticSchema.nullish(),
  reranker: rerankerDiagnosticSchema.nullish(),
  session_id: z.string().nullable().optional(),
  turn_id: z.string().nullable().optional(),
})

export const vectorRecallSchema = z.object({
  route: z.enum(["direct", "entity", "relation"]),
  record_kind: z.enum(["chunk", "entity", "relation"]),
  record_id: z.string(),
  rank: z.number().int().positive(),
  score: z.number(),
  source_chunk_ids: z.array(z.string()),
  method: z.enum(["dense", "sparse"]).default("dense"),
  rrf_contribution: z.number().nullable().default(null),
})

export const sourceSpanSchema = z.object({
  relative_locator: z.string(),
  page_number: z.number().int().positive().nullable(),
  row_number: z.number().int().positive().nullable(),
  start_offset: z.number().int().nonnegative().nullable(),
  end_offset: z.number().int().nonnegative().nullable(),
  offset_basis: z.enum(["raw_character", "parsed_character"]),
})

export const retrievalCandidateSchema = z.object({
  document_id: z.string(),
  chunk_id: z.string(),
  source_path: z.string(),
  start_offset: z.number().int().nonnegative(),
  end_offset: z.number().int().nonnegative(),
  excerpt: z.string(),
  pre_rerank_rank: z.number().int().positive(),
  post_rerank_rank: z.number().int().positive().nullable(),
  rank_change: z.number().int().nullable(),
  duplicate_occurrences: z.number().int().positive(),
  retrieval_paths: z.array(z.string()),
  route_scores: z.record(z.string(), z.number()),
  included_in_context: z.boolean(),
  exclusion_reason: z
    .enum(["rerank_not_selected", "context_budget"])
    .nullable(),
  spans: z.array(sourceSpanSchema).default([]),
})

export const ragRetrieveResponseSchema = z.object({
  status: z.enum(["matched", "no_match"]),
  similarity_top_k: z.number().int().positive(),
  candidate_top_k: z.number().int().positive(),
  vector_recall: z.array(vectorRecallSchema),
  candidates: z.array(retrievalCandidateSchema),
  degraded: z.boolean(),
  retrieval: retrievalDiagnosticSchema,
  reranker: rerankerDiagnosticSchema,
  budget: z.object({
    server_max_input_tokens: z.number().int().positive(),
    requested_max_input_tokens: z.number().int().positive(),
    reserved_answer_tokens: z.number().int().nonnegative(),
    available_prompt_tokens: z.number().int().positive(),
    used_input_tokens: z.number().int().nonnegative(),
  }),
  configuration: z.object({
    embedding_model: z.string(),
    chunking_policy_version: z.string(),
    reranker_model: z.string().nullable(),
    embedding_backend: z.string().default("openai_compatible"),
    vector_profile: z.string().default("v1"),
    vector_profile_identity: z.string().default("legacy-v1"),
    embedding_revision: z.string().nullable().default(null),
    sparse_enabled: z.boolean().default(false),
    rrf_k: z.number().int().positive().default(60),
    rrf_dense_weight: z.number().positive().default(1),
    rrf_sparse_weight: z.number().positive().default(1),
  }),
})

export const openApiDocumentSchema = z.object({
  openapi: z.string(),
  info: z.object({
    title: z.string(),
    version: z.string(),
  }),
})

export const documentSummarySchema = z.object({
  document_id: z.string(),
  file_name: z.string(),
  status: z.string(),
  chunk_count: z.number(),
  updated_at: z.string().nullable(),
  content_hash: z.string().nullable(),
  error_code: z.string().nullable(),
  media_type: z
    .enum([
      "text/markdown",
      "text/plain",
      "application/pdf",
      "text/csv",
      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ])
    .default("text/markdown"),
  has_warnings: z.boolean().default(false),
})

export const parseDiagnosticSchema = z.object({
  code: z.string(),
  severity: z.enum(["warning"]),
  relative_locator: z.string(),
  page_number: z.number().int().positive().nullable(),
  row_number: z.number().int().positive().nullable(),
})

export const documentDetailSchema = z.object({
  summary: documentSummarySchema,
  chunks: z.array(
    z.object({
      chunk_id: z.string(),
      chunk_index: z.number(),
      text: z.string(),
      token_count: z.number(),
      heading_path: z.array(z.string()),
      start_offset: z.number(),
      end_offset: z.number(),
      chunking_policy_version: z.string(),
      spans: z.array(sourceSpanSchema).default([]),
    }),
  ),
  diagnostics: z.array(parseDiagnosticSchema).default([]),
})

export const traceSummarySchema = z.object({
  trace_id: z.string(),
  route: z.string().nullable(),
  outcome: z.string(),
  started_at: z.string(),
  duration_ms: z.number().nullable(),
  model: z.string(),
  error_category: z.string().nullable(),
})

export const traceDetailSchema = z.object({
  trace_id: z.string(),
  route: z.string().nullable(),
  outcome: z.string(),
  started_at: z.string(),
  duration_ms: z.number().nullable(),
  model: z.string(),
  question: z.string().nullable(),
  answer: z.string().nullable(),
  sources: z.array(sourceSchema.partial({ excerpt: true })),
  stages: z.array(z.object({ name: z.string(), duration_ms: z.number() })),
  error_category: z.string().nullable(),
})

export const localRerankerStatusSchema = z.object({
  status: z.enum([
    "disabled",
    "not_installed",
    "installing",
    "ready",
    "failed",
    "cancelled",
  ]),
  repository: z.string(),
  revision: z.string(),
  progress: z.number().int().min(0).max(100),
  error_code: z.string().nullable(),
})

export const dependencyHealthSchema = z.object({
  status: z.enum(["ok", "unavailable"]),
  required: z.boolean(),
  latency_ms: z.number().int().nonnegative(),
  error_code: z.string().nullable(),
  message: z.string().nullable().optional(),
  last_success: z.string().nullable().optional(),
})

export const healthReportSchema = z.object({
  status: z.enum(["healthy", "degraded", "unready"]),
  ready: z.boolean(),
  checked_at: z.string(),
  failures: z.array(z.string()),
  checks: z.record(z.string(), dependencyHealthSchema),
})

export const reindexItemSchema = z.object({
  document_id: z.string(),
  state: z.string(),
  retry_count: z.number().int().nonnegative(),
  error_code: z.string().nullable(),
  updated_at: z.string(),
})

export const reindexJobSchema = z.object({
  job_id: z.string(),
  state: z.string(),
  total: z.number().int().nonnegative(),
  pending: z.number().int().nonnegative(),
  running: z.number().int().nonnegative(),
  succeeded: z.number().int().nonnegative(),
  failed: z.number().int().nonnegative(),
  progress: z.number().int().min(0).max(100),
  created_at: z.string(),
  updated_at: z.string(),
  finished_at: z.string().nullable(),
  items: z.array(reindexItemSchema),
})

export const vectorProfileCountsSchema = z.object({
  chunk: z.number().int().nonnegative(),
  entity: z.number().int().nonnegative(),
  relation: z.number().int().nonnegative(),
})

export const vectorProfileMigrationSchema = z.object({
  target_profile: z.string().min(1),
  migration_id: z.string().nullable(),
  state: z.string(),
  reindex_job_id: z.string().nullable(),
  from_profile: z.string().nullable(),
  to_profile: z.string().nullable(),
  expected_counts: vectorProfileCountsSchema,
  actual_counts: vectorProfileCountsSchema,
  evaluation_acknowledged: z.boolean(),
  ready_to_commit: z.boolean(),
  rollback_available: z.boolean(),
  failure_code: z.string().nullable(),
  reindex: reindexJobSchema.nullable(),
})


export const conversationTurnSchema = z.object({
  turn_id: z.string(),
  turn_no: z.number().int().positive(),
  question: z.string(),
  mode: z.string(),
  retrieval_mode: z.string(),
  top_k: z.number().int().positive(),
  status: z.string(),
  answer: z.string(),
  sources_json: z.string(),
  error: z.string().nullable(),
  request_id: z.string().nullable(),
  created_at: z.string(),
})

export const conversationDetailSchema = z.object({
  session_id: z.string(),
  workspace_id: z.string(),
  title: z.string(),
  created_at: z.string(),
  updated_at: z.string(),
  turns: z.array(conversationTurnSchema).default([]),
})

export const conversationSummarySchema = z.object({
  session_id: z.string(),
  workspace_id: z.string(),
  title: z.string(),
  turn_count: z.number().int().nonnegative(),
  last_question: z.string().nullable(),
  created_at: z.string(),
  updated_at: z.string(),
})

export type RagResponse = z.infer<typeof ragResponseSchema>
export type RagRetrieveResponse = z.infer<typeof ragRetrieveResponseSchema>
export type RetrievalMode = z.infer<typeof retrievalModeSchema>
export type DocumentSummary = z.infer<typeof documentSummarySchema>
export type DocumentDetail = z.infer<typeof documentDetailSchema>
export type TraceSummary = z.infer<typeof traceSummarySchema>
export type TraceDetail = z.infer<typeof traceDetailSchema>
export type LocalRerankerStatus = z.infer<typeof localRerankerStatusSchema>
export type HealthReport = z.infer<typeof healthReportSchema>
export type ReindexJob = z.infer<typeof reindexJobSchema>
export type VectorProfileMigration = z.infer<typeof vectorProfileMigrationSchema>
export type AuthSession = z.infer<typeof authSessionSchema>
export type AuthConfig = z.infer<typeof authConfigSchema>
export type ConversationTurn = z.infer<typeof conversationTurnSchema>
export type ConversationDetail = z.infer<typeof conversationDetailSchema>
export type ConversationSummary = z.infer<typeof conversationSummarySchema>
