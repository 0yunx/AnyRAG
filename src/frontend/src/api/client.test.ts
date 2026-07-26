import { describe, expect, it, vi } from "vitest"
import { api } from "./client"

describe("api client", () => {
  it.each([
    ["notes.md", "text/markdown"],
    ["report.pdf", "application/pdf"],
    ["rows.csv", "text/csv"],
  ])("uploads %s with its canonical media type", async (name, mediaType) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            document_id: "doc-1",
            file_name: name,
            status: "not_indexed",
            chunk_count: 0,
            updated_at: null,
            content_hash: null,
            error_code: null,
            media_type: mediaType,
            has_warnings: false,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ))

    await api.upload(new File(["content"], name))

    expect(fetch).toHaveBeenCalledWith(
      "/api/documents",
      expect.objectContaining({
        headers: expect.objectContaining({ "Content-Type": mediaType }),
      }),
    )
  })

  it("rejects unknown file types before issuing a request", () => {
    const fetchMock = vi.fn()
    vi.stubGlobal("fetch", fetchMock)

    expect(() => api.upload(new File(["content"], "notes.txt"))).toThrow(
      "仅支持 Markdown、PDF 和 CSV 文档。",
    )
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("validates the OpenAPI document used by the docs preflight", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            openapi: "3.1.0",
            info: { title: "AnyRAG", version: "0.1.0" },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ))

    const result = await api.openApi()

    expect(result.data.openapi).toBe("3.1.0")
    expect(fetch).toHaveBeenCalledWith("/openapi.json", undefined)
  })

  it("preflights the FastAPI documentation route without downloading it", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(null, { status: 200 })),
    )

    const result = await api.docsAvailable()

    expect(result.data).toBe(true)
    expect(fetch).toHaveBeenCalledWith("/docs", { method: "HEAD" })
  })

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

  it("sends and validates retrieval analysis requests", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            status: "matched",
            similarity_top_k: 3,
            candidate_top_k: 10,
            vector_recall: [],
            candidates: [
              {
                document_id: "doc-pdf",
                chunk_id: "chunk-pdf",
                source_path: "guide.pdf",
                start_offset: 0,
                end_offset: 20,
                excerpt: "PDF provenance",
                pre_rerank_rank: 1,
                post_rerank_rank: 1,
                rank_change: 0,
                duplicate_occurrences: 1,
                retrieval_paths: ["direct"],
                route_scores: { direct: 0.9 },
                included_in_context: true,
                exclusion_reason: null,
                spans: [
                  {
                    relative_locator: "guide.pdf",
                    page_number: 2,
                    row_number: null,
                    start_offset: 0,
                    end_offset: 20,
                    offset_basis: "parsed_character",
                  },
                ],
              },
            ],
            degraded: false,
            retrieval: {
              requested_mode: "mix",
              effective_routes: ["direct", "entity", "relation"],
              degraded: false,
              reasons: [],
            },
            reranker: {
              status: "remote",
              degraded: false,
              reason: null,
            },
            budget: {
              server_max_input_tokens: 8192,
              requested_max_input_tokens: 4096,
              reserved_answer_tokens: 1024,
              available_prompt_tokens: 3072,
              used_input_tokens: 640,
            },
            configuration: {
              embedding_model: "bge-m3",
              chunking_policy_version: "markdown-v2",
              reranker_model: "bge-reranker-v2-m3",
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ))

    const result = await api.retrieve(
      "How does indexing work?",
      3,
      "mix",
      10,
      4096,
    )

    expect(result.data.budget.used_input_tokens).toBe(640)
    expect(result.data.candidates[0]?.spans[0]?.page_number).toBe(2)
    expect(fetch).toHaveBeenCalledWith(
      "/api/rag/retrieve",
      expect.objectContaining({
        body: JSON.stringify({
          question: "How does indexing work?",
          similarity_top_k: 3,
          retrieval_mode: "mix",
          candidate_top_k: 10,
          max_input_tokens: 4096,
        }),
      }),
    )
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
