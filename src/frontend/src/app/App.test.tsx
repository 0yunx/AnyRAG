import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { axe } from "jest-axe"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { api } from "../api/client"
import { App } from "./App"

beforeEach(() => {
  vi.spyOn(api.auth, "config").mockResolvedValue({
    data: {
      auth_configured: false,
      auth_mode: "disabled",
      access_token: "guest-token",
      token_type: "bearer",
      username: "guest",
      role: "guest",
    },
    requestId: "auth-request",
  })
})

afterEach(() => {
  cleanup()
  window.localStorage.clear()
  delete document.documentElement.dataset.theme
  vi.restoreAllMocks()
})

describe("application shell", () => {
  it("logs in, shows the account, and returns to login on logout", async () => {
    vi.mocked(api.auth.config).mockResolvedValue({
      data: { auth_configured: true, auth_mode: "enabled" },
      requestId: "auth-request",
    })
    vi.spyOn(api.auth, "login").mockResolvedValue({
      data: {
        access_token: "user-token",
        token_type: "bearer",
        auth_mode: "enabled",
        username: "user1",
        role: "user",
      },
      requestId: "login-request",
    })
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [],
      requestId: "documents-request",
    })
    const user = userEvent.setup()
    render(<App />)

    await user.type(await screen.findByLabelText("账号"), "user1")
    await user.type(screen.getByLabelText("密码"), "user123")
    await user.click(screen.getByRole("button", { name: "登录" }))

    expect(await screen.findByTitle("user1")).toBeVisible()
    expect(window.localStorage.getItem("anyrag-auth-session")).toContain(
      "user-token",
    )

    await user.click(screen.getByRole("button", { name: "退出登录" }))

    expect(
      await screen.findByRole("heading", { name: "登录工作区" }),
    ).toBeVisible()
    expect(window.localStorage.getItem("anyrag-auth-session")).toBeNull()
  })

  it("renders only the approved normal workspace tabs", async () => {
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [],
      requestId: "request-1",
    })
    window.history.replaceState({}, "", "/documents")
    const { container } = render(<App />)

    await screen.findByRole("navigation", { name: "主工作区" })
    expect(container.querySelector("header.site-header")).not.toBeNull()
    expect(screen.getByRole("navigation", { name: "主工作区" })).toBeVisible()
    expect(screen.getByRole("link", { name: "文档" })).toBeVisible()
    expect(screen.getByRole("link", { name: "检索" })).toBeVisible()
    expect(screen.getByRole("link", { name: "API" })).toBeVisible()
    expect(screen.queryByText("知识图谱")).not.toBeInTheDocument()
    expect(
      screen.queryByRole("link", { name: "调用记录" }),
    ).not.toBeInTheDocument()
    expect(
      screen.getByRole("button", { name: "进入管理员工作区" }),
    ).toBeVisible()
    expect((await axe(container)).violations).toEqual([])
  })

  it("switches the centered tabs to the administrator workspace and returns", async () => {
    vi.spyOn(api, "traces").mockResolvedValue({
      data: [],
      requestId: "request-1",
    })
    window.history.replaceState({}, "", "/retrieval")
    const user = userEvent.setup()
    render(<App />)

    await user.click(
      await screen.findByRole("button", { name: "进入管理员工作区" }),
    )

    expect(
      screen.getByRole("navigation", { name: "管理员工作区" }),
    ).toBeVisible()
    expect(screen.getByRole("link", { name: "调用记录" })).toBeVisible()
    expect(screen.getByRole("link", { name: "本地排序器" })).toBeVisible()
    expect(screen.getByRole("link", { name: "运行维护" })).toBeVisible()
    expect(
      screen.getByRole("button", { name: "返回普通工作区" }),
    ).toHaveAttribute("aria-pressed", "true")

    await user.click(screen.getByRole("button", { name: "返回普通工作区" }))
    expect(screen.getByRole("navigation", { name: "主工作区" })).toBeVisible()
    expect(window.location.pathname).toBe("/retrieval")
  })

  it("redirects the legacy query route into the retrieval workspace", async () => {
    window.history.replaceState({}, "", "/query")
    render(<App />)

    expect(
      await screen.findByRole("navigation", { name: "主工作区" }),
    ).toBeVisible()
    await waitFor(() => expect(window.location.pathname).toBe("/retrieval"))
  })

  it("keeps one browser history listener across rerenders", async () => {
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [],
      requestId: "request-1",
    })
    window.history.replaceState({}, "", "/documents")
    const addEventListener = vi.spyOn(window, "addEventListener")
    const { rerender } = render(<App />)
    const popstateListenerCount = () =>
      addEventListener.mock.calls.filter(([type]) => type === "popstate").length

    await screen.findByRole("navigation", { name: "主工作区" })
    expect(popstateListenerCount()).toBe(1)
    rerender(<App />)

    expect(popstateListenerCount()).toBe(1)
  })

  it("persists the selected theme and forwards it to API docs", async () => {
    window.history.replaceState({}, "", "/documents")
    vi.spyOn(api, "documents").mockResolvedValue({
      data: [],
      requestId: "request-1",
    })
    vi.spyOn(api, "openApi").mockResolvedValue({
      data: {
        openapi: "3.1.0",
        info: { title: "AnyRAG", version: "0.1.0" },
      },
      requestId: "request-2",
    })
    vi.spyOn(api, "docsAvailable").mockResolvedValue({
      data: true,
      requestId: "request-3",
    })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole("link", { name: "API" }))

    const frame = await screen.findByTitle("FastAPI API 文档")
    expect(frame).toHaveAttribute("src", "/docs?theme=light")

    await user.click(screen.getByRole("button", { name: "切换深色主题" }))

    expect(document.documentElement.dataset.theme).toBe("dark")
    expect(window.localStorage.getItem("anyrag-theme")).toBe("dark")
    expect(frame).toHaveAttribute("src", "/docs?theme=dark")
  })
})
