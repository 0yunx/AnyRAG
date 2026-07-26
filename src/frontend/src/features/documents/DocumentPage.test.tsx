import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import {
  afterAll,
  afterEach,
  beforeAll,
  describe,
  expect,
  it,
  vi,
} from "vitest"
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
  media_type: "text/markdown" as const,
  has_warnings: false,
}

const nativeShowModal = HTMLDialogElement.prototype.showModal
const nativeClose = HTMLDialogElement.prototype.close

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function showModal() {
    this.setAttribute("open", "")
  }
  HTMLDialogElement.prototype.close = function close() {
    this.removeAttribute("open")
    this.dispatchEvent(new Event("close"))
  }
})

afterAll(() => {
  if (nativeShowModal) HTMLDialogElement.prototype.showModal = nativeShowModal
  else Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal")
  if (nativeClose) HTMLDialogElement.prototype.close = nativeClose
  else Reflect.deleteProperty(HTMLDialogElement.prototype, "close")
})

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

describe("document workspace", () => {
  it("keeps loading feedback inside the document panel", () => {
    vi.spyOn(api, "documents").mockReturnValue(new Promise(() => undefined))

    renderPage()

    const workspace = screen.getByRole("region", { name: "文档管理" })
    expect(within(workspace).getByRole("status")).toHaveTextContent(
      "正在加载文档",
    )
  })

  it("shows list errors inside the document panel", async () => {
    vi.spyOn(api, "documents").mockRejectedValue(
      new ApiError("文档列表暂时不可用。", "documents_unavailable", 503),
    )

    renderPage()

    const workspace = screen.getByRole("region", { name: "文档管理" })
    expect(await within(workspace).findByRole("alert")).toHaveTextContent(
      "文档列表暂时不可用。",
    )
  })

  it("shows the empty state and zero-valued filters", async () => {
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [],
      requestId: "request-1",
    })

    renderPage()

    const workspace = screen.getByRole("region", { name: "文档管理" })
    expect(await within(workspace).findByText("还没有文档")).toBeVisible()
    expect(
      within(workspace).getByRole("button", { name: "全部 0" }),
    ).toHaveAttribute("aria-pressed", "true")
    expect(
      within(workspace).getByRole("button", { name: "已索引 0" }),
    ).toBeVisible()
    expect(
      within(workspace).getByRole("button", { name: "未索引 0" }),
    ).toBeVisible()
    expect(
      within(workspace).getByRole("button", { name: "失败 0" }),
    ).toBeVisible()
  })

  it("filters decoded documents without requesting another list", async () => {
    const documents = vi.spyOn(api, "documents").mockResolvedValue({
      data: [
        document,
        {
          ...document,
          document_id: "doc-2",
          file_name: "draft.md",
          status: "uploaded",
          chunk_count: 0,
          content_hash: null,
        },
        {
          ...document,
          document_id: "doc-3",
          file_name: "broken.md",
          status: "failed",
          chunk_count: 0,
          content_hash: null,
          error_code: "parse_failed",
        },
      ],
      requestId: "request-1",
    })
    const user = userEvent.setup()

    renderPage()

    await screen.findByRole("button", { name: "全部 3" })
    await user.click(screen.getByRole("button", { name: "失败 1" }))

    expect(
      screen.getByRole("button", { name: "查看 broken.md 详情" }),
    ).toBeVisible()
    expect(
      screen.queryByRole("button", { name: "查看 guide.md 详情" }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole("button", { name: "查看 draft.md 详情" }),
    ).not.toBeInTheDocument()
    expect(documents).toHaveBeenCalledTimes(1)
  })

  it("uses one full-height document panel and opens details on demand", async () => {
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [document],
      requestId: "request-1",
    })
    vi.spyOn(api, "document").mockResolvedValue({
      data: {
        summary: document,
        chunks: [
          {
            chunk_id: "chunk-1",
            chunk_index: 0,
            text: "A decoded document chunk.",
            token_count: 5,
            heading_path: ["Guide"],
            start_offset: 0,
            end_offset: 25,
            chunking_policy_version: "markdown-v2",
            spans: [],
          },
        ],
        diagnostics: [],
      },
      requestId: "request-2",
    })
    const user = userEvent.setup()
    renderPage()

    expect(
      await screen.findByRole("region", { name: "文档管理" }),
    ).toBeVisible()
    expect(
      await screen.findByRole("button", { name: "全部 1" }),
    ).toHaveAttribute("aria-pressed", "true")
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "查看 guide.md 详情" }))

    const dialog = await screen.findByRole("dialog", { name: "文档详情" })
    expect(dialog.tagName).toBe("DIALOG")
    expect(dialog).toHaveAttribute("open")
    expect(screen.getByText("Chunk 1")).toBeVisible()
    expect(screen.getByText("A decoded document chunk.")).toBeVisible()

    fireEvent(dialog, new Event("cancel", { bubbles: true, cancelable: true }))
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
    expect(
      screen.getByRole("button", { name: "查看 guide.md 详情" }),
    ).toHaveFocus()
  })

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

  it("keeps row actions pinned to the visible edge of the scrolling table", async () => {
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [document],
      requestId: "request-1",
    })

    renderPage()

    const deleteButton = await screen.findByRole("button", {
      name: "删除 guide.md",
    })
    const actionCell = deleteButton.closest("td")

    expect(actionCell).not.toBeNull()
    expect(actionCell).toHaveClass("row-actions")
    expect(actionCell).toHaveStyle({ position: "sticky", right: "0px" })
  })

  it("clears deleted detail and keeps a failed document visible", async () => {
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [document],
      requestId: "request-1",
    })
    vi.spyOn(api, "document").mockResolvedValue({
      data: { summary: document, chunks: [], diagnostics: [] },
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
    await user.click(
      await screen.findByRole("button", { name: "查看 guide.md 详情" }),
    )
    await screen.findByRole("dialog", { name: "文档详情" })
    const deleteButton = screen.getByRole("button", { name: "删除 guide.md" })

    await user.click(deleteButton)
    expect(await screen.findByRole("alert")).toHaveTextContent("删除未能完成。")
    expect(
      screen.getByRole("button", { name: "查看 guide.md 详情" }),
    ).toBeInTheDocument()

    await user.click(deleteButton)
    await waitFor(() =>
      expect(queryClient.getQueryData(["document", "doc-1"])).toBeUndefined(),
    )
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
  })

  it("shows file type and active parse warnings before chunks", async () => {
    const pdfDocument = {
      ...document,
      file_name: "report.pdf",
      media_type: "application/pdf" as const,
      has_warnings: true,
    }
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [pdfDocument],
      requestId: "request-1",
    })
    vi.spyOn(api, "document").mockResolvedValue({
      data: {
        summary: pdfDocument,
        chunks: [
          {
            chunk_id: "pdf-chunk-1",
            chunk_index: 0,
            text: "Extracted PDF text.",
            token_count: 4,
            heading_path: [],
            start_offset: 0,
            end_offset: 19,
            chunking_policy_version: "document-block-v1:test",
            spans: [
              {
                relative_locator: "report.pdf",
                page_number: 1,
                row_number: null,
                start_offset: 0,
                end_offset: 19,
                offset_basis: "parsed_character" as const,
              },
            ],
          },
        ],
        diagnostics: [
          {
            code: "OCR_SKIPPED_PAGE",
            severity: "warning" as const,
            relative_locator: "report.pdf",
            page_number: 2,
            row_number: null,
          },
        ],
      },
      requestId: "request-2",
    })
    const user = userEvent.setup()
    renderPage()

    const detailButton = await screen.findByRole("button", {
      name: "查看 report.pdf 详情，存在解析警告",
    })
    expect(within(detailButton).getByText("PDF")).toBeVisible()
    expect(detailButton.querySelector(".document-warning")).toBeVisible()
    await user.click(detailButton)

    const warnings = await screen.findByRole("region", { name: "解析警告" })
    expect(within(warnings).getByText("OCR_SKIPPED_PAGE")).toBeVisible()
    expect(within(warnings).getByText("第 2 页")).toBeVisible()
    expect(screen.getByText("页 1")).toBeVisible()
  })
})
