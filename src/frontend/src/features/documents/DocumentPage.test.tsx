import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it, vi } from "vitest"
import { ApiError, api } from "../../api/client"
import { DocumentPage } from "./DocumentPage"

const document = {
  document_id: "doc-1",
  file_name: "guide.md",
  status: "indexed",
  chunk_count: 2,
  updated_at: null,
  content_hash: "hash",
  error_code: null,
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  })
  render(
    <QueryClientProvider client={queryClient}>
      <DocumentPage />
    </QueryClientProvider>,
  )
  return queryClient
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe("document deletion", () => {
  it("requires confirmation and prevents duplicate deletion while pending", async () => {
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [document],
      requestId: "request-1",
    })
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false)
    let finishDelete: (() => void) | undefined
    const deletion = new Promise<void>((resolve) => {
      finishDelete = resolve
    })
    const remove = vi.spyOn(api, "delete").mockReturnValue(deletion)
    const user = userEvent.setup()
    renderPage()
    const deleteButton = await screen.findByRole("button", {
      name: "删除 guide.md",
    })

    await user.click(deleteButton)
    expect(remove).not.toHaveBeenCalled()

    confirm.mockReturnValue(true)
    await user.click(deleteButton)

    expect(remove).toHaveBeenCalledTimes(1)
    expect(remove).toHaveBeenCalledWith("doc-1")
    expect(deleteButton).toBeDisabled()
    expect(deleteButton).toHaveTextContent("删除中")
    await user.click(deleteButton)
    expect(remove).toHaveBeenCalledTimes(1)

    finishDelete?.()
    await waitFor(() => expect(deleteButton).not.toBeDisabled())
  })

  it("clears deleted detail and keeps a failed document visible", async () => {
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [document],
      requestId: "request-1",
    })
    vi.spyOn(api, "document").mockResolvedValue({
      data: { summary: document, chunks: [] },
      requestId: "request-2",
    })
    vi.spyOn(api, "delete")
      .mockRejectedValueOnce(
        new ApiError("删除未能完成。", "delete_failed", 503),
      )
      .mockResolvedValueOnce()
    vi.spyOn(window, "confirm").mockReturnValue(true)
    const user = userEvent.setup()
    const queryClient = renderPage()
    await user.click(await screen.findByRole("button", { name: "guide.md" }))
    await screen.findByText("文档检查器")
    const deleteButton = screen.getByRole("button", { name: "删除 guide.md" })

    await user.click(deleteButton)
    expect(await screen.findByRole("alert")).toHaveTextContent("删除未能完成。")
    expect(screen.getByRole("button", { name: "guide.md" })).toBeInTheDocument()

    await user.click(deleteButton)
    await waitFor(() =>
      expect(queryClient.getQueryData(["document", "doc-1"])).toBeUndefined(),
    )
    expect(screen.getByText("选择一份文档")).toBeInTheDocument()
  })
})
