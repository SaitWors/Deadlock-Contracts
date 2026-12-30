import { useEffect, useState } from "react"
import { useLanguage } from "../i18n"

// Only an SSH destination can vary. Never interpolate a node ID or a server-provided URL.
function isDestination(value: string) {
  return (
    value.length <= 253 &&
    /^(?:\w[\w.-]{0,31}@)?[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9][a-z0-9_-]*)*$/i.test(value)
  )
}

export default function RelayPortal() {
  const { language } = useLanguage()
  const ru = language === "ru"
  const [host, setHost] = useState("mcg-server")
  const [ready, setReady] = useState(false)
  const [copied, setCopied] = useState<boolean>()
  const [id] = useState(() =>
    Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) =>
      n.toString(16).padStart(2, "0"),
    ).join(""),
  )
  const command = isDestination(host)
    ? `ssh -t -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=yes -L 127.0.0.1:17461:/tmp/contract-relay-portal-${id}/session.sock ${host} "python3 -I -B ~/.local/share/contract-relay/portal.py ${id}"`
    : ""

  useEffect(() => {
    if (!ready) return
    const timer = window.setTimeout(() => setReady(false), 300000)
    return () => window.clearTimeout(timer)
  }, [ready])

  async function copyCommand() {
    try {
      await navigator.clipboard.writeText(command)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }

  return (
    <ol className="dc-relay-portal">
      <li>
        <label>
          {ru ? "SSH-адрес MCG" : "MCG SSH destination"}
          <input
            value={host}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            aria-invalid={!command}
            onPaste={(event) => {
              if (!isDestination(event.clipboardData.getData("text"))) {
                event.preventDefault()
                setHost("")
                setReady(false)
                setCopied(undefined)
              }
            }}
            onChange={(event) => {
              const value = event.target.value
              setHost(value.length > 253 || /[%|=]/.test(value) ? "" : value)
              setReady(false)
              setCopied(undefined)
            }}
          />
        </label>
        {!command && (
          <p role="alert">
            {ru ? "Укажите псевдоним SSH или user@host." : "Use an SSH alias or user@host."}
          </p>
        )}
      </li>
      {command && (
        <>
          <li>
            {ru
              ? "Запустите команду на этом компьютере. Пароль sudo вводите только в терминале SSH."
              : "Run this command on this computer. Enter your sudo password only in the SSH terminal."}
            <code>{command}</code>
            <button type="button" className="dc-ghost" onClick={copyCommand}>
              {ru ? "Скопировать команду" : "Copy command"}
            </button>
            <span role="status">
              {copied === true && (ru ? "Скопировано" : "Copied")}
              {copied === false &&
                (ru ? "Выделите команду вручную" : "Select the command manually")}
            </span>
          </li>
          <li>
            <label>
              <input
                type="checkbox"
                checked={ready}
                onChange={(event) => setReady(event.target.checked)}
              />
              {ru ? "В терминале появилось READY" : "The terminal shows READY"}
            </label>
            {ready && (
              <>
                <a
                  className="dc-primary"
                  href={ru ? "http://127.0.0.1:17461/" : "http://127.0.0.1:17461/en"}
                  target="_blank"
                  rel="noreferrer noopener"
                >
                  {ru ? "Открыть локальную форму" : "Open local form"}
                </a>
                <p>
                  {ru
                    ? "Сверьте 6 цифр формы с кодом в терминале. Только при совпадении вставьте значение steamLoginSecure в скрытое поле формы. У вас 5 минут и одна попытка. После отправки подтвердите замену в терминале командой YES."
                    : "Compare the 6 digits on the form with the terminal code. Only if they match, paste the steamLoginSecure value into the masked field on the form. You have 5 minutes and one attempt. After submitting, type YES in the terminal to confirm."}
                </p>
              </>
            )}
          </li>
          <li>
            {ru
              ? "Нажмите «Обновить данные» вверху. Проверьте подтверждение дружбы Steam и отдельно статус планировщика."
              : "Click “Refresh data” above. Check Steam friendship confirmation and the scheduler status separately."}
          </li>
        </>
      )}
    </ol>
  )
}
