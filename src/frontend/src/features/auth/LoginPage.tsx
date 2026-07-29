import { LoaderCircle, LockKeyhole, LogIn, TerminalSquare } from "lucide-react"
import { type FormEvent, useState } from "react"
import { ApiError, api } from "../../api/client"
import type { AuthSession } from "../../api/schemas"

type LoginPageProps = {
  onAuthenticated: (session: AuthSession) => void
}

export function LoginPage({ onAuthenticated }: LoginPageProps) {
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)
    setPending(true)
    try {
      const { data } = await api.auth.login(username, password)
      onAuthenticated({
        token: data.access_token,
        username: data.username,
        role: data.role,
      })
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "登录服务暂时不可用，请稍后重试。",
      )
    } finally {
      setPending(false)
    }
  }

  return (
    <main className="login-screen">
      <section className="login-panel" aria-labelledby="login-title">
        <div className="login-index-spine" aria-hidden="true">
          <span />
          <span />
          <span />
        </div>
        <header className="login-brand">
          <span className="login-brand-mark" aria-hidden="true">
            <TerminalSquare />
          </span>
          <div>
            <strong>AnyRAG</strong>
            <span>Workspace console</span>
          </div>
        </header>

        <div className="login-heading">
          <LockKeyhole aria-hidden="true" />
          <div>
            <h1 id="login-title">登录工作区</h1>
            <p>使用已配置的账号继续。</p>
          </div>
        </div>

        <form className="login-form" onSubmit={submit}>
          <label>
            <span>账号</span>
            <input
              name="username"
              autoComplete="username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              disabled={pending}
              required
              autoFocus
            />
          </label>
          <label>
            <span>密码</span>
            <input
              name="password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              disabled={pending}
              required
            />
          </label>
          {error ? (
            <div className="login-error" role="alert">
              {error}
            </div>
          ) : null}
          <button className="login-submit" type="submit" disabled={pending}>
            {pending ? (
              <LoaderCircle className="spin" aria-hidden="true" />
            ) : (
              <LogIn aria-hidden="true" />
            )}
            <span>{pending ? "登录中" : "登录"}</span>
          </button>
        </form>
      </section>
    </main>
  )
}
