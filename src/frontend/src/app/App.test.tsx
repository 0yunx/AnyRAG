import { render, screen } from "@testing-library/react"
import { axe } from "jest-axe"
import { describe, expect, it } from "vitest"
import { App } from "./App"

describe("application shell", () => {
  it("renders the query workspace without accessibility violations", async () => {
    window.history.replaceState({}, "", "/query")
    const { container } = render(<App />)

    expect(
      screen.getByRole("heading", { name: "查询调试" }),
    ).toBeInTheDocument()
    expect((await axe(container)).violations).toEqual([])
  })
})
