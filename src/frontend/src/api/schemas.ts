import { z } from "zod"

export const sourceSchema = z.object({
  document_id: z.string(),
  chunk_id: z.string(),
  source_path: z.string(),
  score: z.number().nullable(),
  excerpt: z.string(),
})

export const ragResponseSchema = z.object({
  status: z.enum(["answered", "no_match"]),
  answer: z.string(),
  sources: z.array(sourceSchema),
})

export const documentSummarySchema = z.object({
  document_id: z.string(),
  file_name: z.string(),
  status: z.string(),
  chunk_count: z.number(),
  updated_at: z.string().nullable(),
  content_hash: z.string().nullable(),
  error_code: z.string().nullable(),
})

export const documentDetailSchema = z.object({
  summary: documentSummarySchema,
  chunks: z.array(
    z.object({
      chunk_id: z.string(),
      chunk_index: z.number(),
      text: z.string(),
    }),
  ),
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

export type RagResponse = z.infer<typeof ragResponseSchema>
export type DocumentSummary = z.infer<typeof documentSummarySchema>
export type DocumentDetail = z.infer<typeof documentDetailSchema>
export type TraceSummary = z.infer<typeof traceSummarySchema>
export type TraceDetail = z.infer<typeof traceDetailSchema>
