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
})
