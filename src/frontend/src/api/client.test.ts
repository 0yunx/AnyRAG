import { describe, expect, it, vi } from "vitest"
import { api } from "./client"

describe("api client", () => {
  it("returns validated RAG data and request id", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            status: "answered",
            answer: "Grounded",
            sources: [],
          }),
          {
            status: 200,
            headers: {
              "Content-Type": "application/json",
              "X-Request-ID": "req-1",
            },
          },
        ),
      ))

    const result = await api.ask("rag", "Question", 5, "entity")

    expect(result.data.answer).toBe("Grounded")
    expect(result.requestId).toBe("req-1")
    expect(fetch).toHaveBeenCalledWith(
      "/api/rag/ask",
      expect.objectContaining({
        body: JSON.stringify({
          question: "Question",
          similarity_top_k: 5,
          retrieval_mode: "entity",
        }),
      }),
    )
  })

  it("maps the standard error envelope", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            error: { code: "rag_unavailable", message: "Service unavailable." },
          }),
          { status: 503, headers: { "Content-Type": "application/json" } },
        ),
      ))

    await expect(api.ask("rag", "Question", 5)).rejects.toMatchObject({
      code: "rag_unavailable",
      status: 503,
    })
  })

  it("decodes document chunk provenance metadata", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            summary: {
              document_id: "doc-1",
              file_name: "guide.md",
              status: "indexed",
              chunk_count: 1,
              updated_at: null,
              content_hash: "hash",
              error_code: null,
            },
            chunks: [
              {
                chunk_id: "chunk-1",
                chunk_index: 0,
                text: "# Guide\nText",
                token_count: 4,
                heading_path: ["Guide"],
                start_offset: 0,
                end_offset: 12,
                chunking_policy_version: "markdown-clean-bge-v2:test",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ))

    const result = await api.document("doc-1")

    expect(result.data.chunks[0].heading_path).toEqual(["Guide"])
    expect(result.data.chunks[0].end_offset).toBe(12)
  })

  it("sends admin tokens only in reranker management requests", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            status: "not_installed",
            repository: "BAAI/bge-reranker-v2-m3",
            revision: "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",
            progress: 0,
            error_code: null,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ))

    await api.localReranker.status("secret")

    expect(fetch).toHaveBeenCalledWith(
      "/api/admin/reranker",
      expect.objectContaining({ headers: { "X-Admin-Token": "secret" } }),
    )
  })

  it("validates reindex progress and keeps authorization in headers", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            job_id: "job-1",
            state: "PENDING",
            total: 1,
            pending: 1,
            running: 0,
            succeeded: 0,
            failed: 0,
            progress: 0,
            created_at: "2026-07-19T00:00:00+00:00",
            updated_at: "2026-07-19T00:00:00+00:00",
            finished_at: null,
            items: [],
          }),
          { status: 202, headers: { "Content-Type": "application/json" } },
        ),
      ))

    await api.operations.reindex("secret", ["doc-1"])

    expect(fetch).toHaveBeenCalledWith(
      "/api/admin/reindex",
      expect.objectContaining({
        headers: {
          "Content-Type": "application/json",
          "X-Admin-Token": "secret",
        },
        body: JSON.stringify({ document_ids: ["doc-1"] }),
      }),
    )
  })

  it("returns an unready health report carried by HTTP 503", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            status: "unready",
            ready: false,
            checked_at: "2026-07-19T00:00:00+00:00",
            failures: ["sqlite:dependency_unavailable"],
            checks: {
              sqlite: {
                status: "unavailable",
                required: true,
                latency_ms: 1,
                error_code: "dependency_unavailable",
                message: "Dependency check failed.",
                last_success: null,
              },
            },
          }),
          { status: 503, headers: { "Content-Type": "application/json" } },
        ),
      ))

    const result = await api.operations.health("secret")

    expect(result.data.ready).toBe(false)
    expect(result.data.checks.sqlite.required).toBe(true)
  })
})
