import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Outlet, Route, Routes } from "react-router"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ApiDocsPage } from "./ApiDocsPage"

function renderPage(theme: "light" | "dark" = "light") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <Routes>
          <Route element={<Outlet context={{ theme }} />}>
            <Route index element={<ApiDocsPage />} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(
          JSON.stringify({
            openapi: "3.1.0",
            info: { title: "AnyRAG", version: "0.1.0" },
          }),
          {
            status: 200,
            headers: { "Content-Type": "application/json" },
          },
        ),
      ),
    ),
  )
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe("API documentation workspace", () => {
  it("uses a full-height themed iframe and removes loading feedback after load", async () => {
    renderPage()

    const frame = await screen.findByTitle("FastAPI API 文档")
    expect(frame).toHaveAttribute("src", "/docs?theme=light")
    expect(screen.getByRole("status")).toHaveTextContent(
      "正在加载 FastAPI 文档",
    )

    fireEvent.load(frame)

    expect(screen.queryByRole("status")).not.toBeInTheDocument()
  })

  it("handles a load event fired while the iframe is attached", async () => {
    const observer = new MutationObserver(() => {
      const frame = document.querySelector<HTMLIFrameElement>(
        'iframe[title="FastAPI API 文档"]',
      )
      if (frame) {
        observer.disconnect()
        frame.dispatchEvent(new Event("load"))
      }
    })
    observer.observe(document.body, { childList: true, subtree: true })

    try {
      renderPage()

      expect(await screen.findByTitle("FastAPI API 文档")).toBeVisible()
      await waitFor(() =>
        expect(screen.queryByRole("status")).not.toBeInTheDocument(),
      )
    } finally {
      observer.disconnect()
    }
  })

  it("applies the selected theme inside the same-origin Swagger document", async () => {
    renderPage("dark")

    const frame =
      await screen.findByTitle<HTMLIFrameElement>("FastAPI API 文档")
    const swaggerDocument = document.implementation.createHTMLDocument(
      "FastAPI - Swagger UI",
    )
    Object.defineProperty(frame, "contentDocument", {
      configurable: true,
      value: swaggerDocument,
    })
    fireEvent.load(frame)

    expect(
      swaggerDocument.documentElement.getAttribute("data-anyrag-docs-theme"),
    ).toBe("dark")
    expect(
      swaggerDocument.getElementById("anyrag-docs-theme")?.textContent,
    ).toContain('data-anyrag-docs-theme="dark"')
  })

  it("recovers from an iframe error through retry or a new-window fallback", async () => {
    renderPage("dark")
    const user = userEvent.setup()
    const firstFrame = await screen.findByTitle("FastAPI API 文档")

    fireEvent.error(firstFrame)

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "API 文档无法加载",
    )
    expect(
      screen.getByRole("link", { name: "在新窗口打开 API 文档" }),
    ).toHaveAttribute("href", "/docs")
    expect(screen.queryByTitle("FastAPI API 文档")).not.toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "重试 API 文档" }))

    const secondFrame = await screen.findByTitle("FastAPI API 文档")
    expect(secondFrame).not.toBe(firstFrame)
    expect(secondFrame).toHaveAttribute("src", "/docs?theme=dark")
  })

  it("shows recovery controls when the OpenAPI preflight is unavailable", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValue(
        new Response(
          JSON.stringify({
            openapi: "3.1.0",
            info: { title: "AnyRAG", version: "0.1.0" },
          }),
          {
            status: 200,
            headers: { "Content-Type": "application/json" },
          },
        ),
      )
    vi.stubGlobal("fetch", fetchMock)
    const user = userEvent.setup()

    renderPage()

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "API 文档无法加载",
    )
    expect(screen.queryByTitle("FastAPI API 文档")).not.toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      "/openapi.json",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )

    await user.click(screen.getByRole("button", { name: "重试 API 文档" }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
    expect(await screen.findByTitle("FastAPI API 文档")).toBeVisible()
  })

  it("shows recovery controls when the docs route is unavailable", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            openapi: "3.1.0",
            info: { title: "AnyRAG", version: "0.1.0" },
          }),
          {
            status: 200,
            headers: { "Content-Type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(new Response(null, { status: 404 }))
    vi.stubGlobal("fetch", fetchMock)

    renderPage()

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "API 文档无法加载",
    )
    expect(screen.queryByTitle("FastAPI API 文档")).not.toBeInTheDocument()
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "/docs",
      expect.objectContaining({
        method: "HEAD",
        signal: expect.any(AbortSignal),
      }),
    )
  })
})
