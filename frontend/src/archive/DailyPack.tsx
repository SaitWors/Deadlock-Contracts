import { useCallback, useEffect, useRef, useState } from "react"
import { useReducedMotion } from "../Appearance"
import PackSleeve, { restSleeve, tiltSleeve } from "./PackSleeve"
import { bookmarkKey, bookmarks, sleeve } from "./opening"
import { ApiError, request } from "../community/api"
import { useLanguage } from "../i18n"
import PackReveal from "./PackReveal"
import type { FavoriteControls } from "./favorites"
import type { Pack, Receipt } from "./types"
import { savedDay, savedKey, saveKey } from "./daily-pack-storage"

type DailyStatus = {
  claim_day?: string
  available: boolean
  next_reset_at: string
  claimed_at: string | null
  operation_id: string | null
  pack: Pack | null
}
function countdown(reset: string, clock: number) {
  const seconds = Math.max(0, Math.ceil((Date.parse(reset) - clock) / 1000))
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map((n) => String(n).padStart(2, "0"))
    .join(":")
}

const REQUEST_DEADLINE_MS = 15_000
function isDeadlineError(reason: unknown): reason is Error {
  return reason instanceof Error && reason.name === "TimeoutError"
}
async function dailyRequest<T>(
  url: string,
  csrf: string,
  init: RequestInit,
  controller: AbortController,
  timeoutMessage: string,
): Promise<T> {
  const timeout = new Error(timeoutMessage)
  timeout.name = "TimeoutError"
  let onAbort = () => {}
  const aborted = new Promise<never>((_, reject) => {
    onAbort = () => reject(controller.signal.reason || new Error("Request cancelled"))
    controller.signal.addEventListener("abort", onAbort, { once: true })
  })
  const timer = window.setTimeout(() => controller.abort(timeout), REQUEST_DEADLINE_MS)
  try {
    return await Promise.race([
      request<T>(url, csrf, { ...init, signal: controller.signal }),
      aborted,
    ])
  } finally {
    window.clearTimeout(timer)
    controller.signal.removeEventListener("abort", onAbort)
  }
}

export default function DailyPack({
  accountKey,
  csrf,
  favorites,
  onClaimed,
  onDuplicates,
}: {
  accountKey: string
  csrf: string
  favorites: FavoriteControls
  onClaimed: () => void
  onDuplicates?: () => void
}) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const [status, setStatus] = useState<DailyStatus | null>(null)
  const [receipt, setReceipt] = useState<Receipt | null>(null)
  const [pending, setPending] = useState(() => savedKey(accountKey))
  const pendingDay = useRef(savedDay(accountKey))
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")
  const [clock, setClock] = useState(Date.now())
  const trigger = useRef<HTMLDivElement>(null)
  const reduced = useReducedMotion()
  const [expired, setExpired] = useState(false)
  const [history, setHistory] = useState(() => bookmarks(accountKey))
  const currentAccount = useRef(accountKey)
  currentAccount.current = accountKey
  const claimFlight = useRef<AbortController | null>(null)
  const statusFlight = useRef<AbortController | null>(null)
  const onClaimedRef = useRef(onClaimed)
  onClaimedRef.current = onClaimed
  const reportError = useCallback(
    (reason: unknown) => {
      if (reason instanceof ApiError && [401, 403].includes(reason.status)) {
        setExpired(true)
        setReceipt(null)
        setStatus(null)
      }
      setError(
        reason instanceof TypeError ||
          !reason ||
          typeof reason !== "object" ||
          !("message" in reason)
          ? language === "ru"
            ? "Связь прервалась. Проверь подключение и повтори запрос."
            : "Connection interrupted. Check your connection and try again."
          : String(reason.message),
      )
    },
    [language],
  )
  const refresh = useCallback(async () => {
    statusFlight.current?.abort()
    const controller = new AbortController()
    statusFlight.current = controller
    setLoading(true)
    try {
      const result = await dailyRequest<DailyStatus>(
        "/api/archive/daily-pack?scope=REAL",
        "",
        {},
        controller,
        language === "ru"
          ? "Проверка доступности заняла слишком много времени. Повтори запрос."
          : "Availability request timed out. Retry the request.",
      )
      if (controller.signal.aborted || currentAccount.current !== accountKey) return
      setExpired(false)
      setStatus(result)
      setError("")
    } catch (reason) {
      if (
        (!controller.signal.aborted || isDeadlineError(reason)) &&
        currentAccount.current === accountKey
      ) {
        reportError(reason)
      }
    } finally {
      if (statusFlight.current === controller && currentAccount.current === accountKey)
        setLoading(false)
    }
  }, [accountKey, language, reportError])
  useEffect(() => {
    setStatus(null)
    setReceipt(null)
    pendingDay.current = savedDay(accountKey)
    setPending(savedKey(accountKey))
    setBusy(false)
    setError("")
    return () => {
      claimFlight.current?.abort()
      claimFlight.current = null
    }
  }, [accountKey])
  useEffect(() => {
    if (accountKey) void refresh()
    return () => {
      statusFlight.current?.abort()
      statusFlight.current = null
    }
  }, [accountKey, refresh])
  useEffect(() => {
    const timer = window.setInterval(() => setClock(Date.now()), 1000)
    const visible = () => {
      if (document.visibilityState === "visible" && accountKey) void refresh()
    }
    const sync = (event: StorageEvent) => {
      if (event.key !== bookmarkKey(accountKey)) return
      setHistory(bookmarks(accountKey))
      if (!claimFlight.current) visible()
    }
    window.addEventListener("storage", sync)
    window.addEventListener("focus", visible)
    document.addEventListener("visibilitychange", visible)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener("storage", sync)
      window.removeEventListener("focus", visible)
      document.removeEventListener("visibilitychange", visible)
    }
  }, [refresh, accountKey])
  useEffect(() => {
    if (!status?.next_reset_at) return
    const delay = Math.max(0, Date.parse(status.next_reset_at) - Date.now())
    // Avoid zero-delay loops if a cached response still reports the old day.
    const timer = window.setTimeout(
      () => void refresh(),
      Math.min(2147483647, Math.max(1000, delay + 100)),
    )
    return () => window.clearTimeout(timer)
  }, [status, refresh])
  const claim = async (operation?: string) => {
    if (!accountKey || claimFlight.current || (!operation && !pending && !status?.available)) return
    const controller = new AbortController()
    claimFlight.current = controller
    const key = pending || crypto.randomUUID()
    const claimDay = pending ? pendingDay.current : status?.claim_day
    if (!operation) {
      pendingDay.current = claimDay
      saveKey(accountKey, key, claimDay)
      setPending(key)
    }
    setBusy(true)
    setError("")
    try {
      if (operation) {
        const { operation: restored } = await dailyRequest<{ operation: Receipt }>(
          "/api/archive/openings/" + encodeURIComponent(operation),
          "",
          {},
          controller,
          ru ? "Не удалось загрузить конверт вовремя." : "Opening request timed out.",
        )
        if (controller.signal.aborted || currentAccount.current !== accountKey) return
        setReceipt(restored)
        return
      }
      const result = await dailyRequest<Receipt>(
        "/api/archive/daily-pack/claim",
        csrf,
        {
          method: "POST",
          body: JSON.stringify({ scope: "REAL", idempotency_key: key, claim_day: claimDay }),
        },
        controller,
        ru
          ? "Получение конверта заняло слишком много времени. Повтори сохранённый запрос."
          : "Your claim timed out. Retry the saved request.",
      )
      if (controller.signal.aborted || currentAccount.current !== accountKey) return
      saveKey(accountKey, "")
      setPending("")
      setReceipt(result)
      // If the follow-up GET fails, the pre-claim offer is no longer reliable.
      setStatus(null)
      onClaimedRef.current()
      void refresh()
    } catch (reason) {
      if (
        (!controller.signal.aborted || isDeadlineError(reason)) &&
        currentAccount.current === accountKey
      ) {
        if (!operation && reason instanceof ApiError && reason.status === 409) {
          saveKey(accountKey, "")
          setPending("")
          setStatus(null)
        }
        reportError(reason)
      }
    } finally {
      if (claimFlight.current === controller) {
        claimFlight.current = null
        if (currentAccount.current === accountKey) setBusy(false)
      }
    }
  }
  const today = status?.operation_id
  const received = !!status?.claimed_at
  const current = receipt && (!status || today === receipt.id) ? receipt : null
  const bookmark = history.find((entry) => entry.id === today)
  const available = !!status?.available
  const eligible = !expired && !!(available || pending || today)
  const disabled = busy || !accountKey || (!current && (loading || !eligible))
  const title =
    status?.pack?.title || current?.pack?.title || (ru ? "Ежедневный конверт" : "Daily pack")
  const count = status?.pack?.draws || current?.items.length
  const action = busy
    ? pending
      ? ru
        ? "Получаем…"
        : "Claiming…"
      : ru
        ? "Загрузка…"
        : "Loading…"
    : pending
      ? ru
        ? "Повторить получение"
        : "Retry claim"
      : bookmark && bookmark.seen.length < bookmark.total
        ? (ru ? "Продолжить" : "Continue") + " · " + bookmark.seen.length + "/" + bookmark.total
        : received
          ? ru
            ? "Показать сегодняшний конверт"
            : "Show today's pack"
          : ru
            ? "Получить ежедневный конверт"
            : "Claim daily pack"
  const activate = () => {
    if (current) trigger.current?.querySelector("button")?.click()
    else void claim((!pending && today) || undefined)
  }
  const reveal = receipt && (
    <div ref={trigger} className="ritual-daily-receipt">
      <PackReveal
        key={receipt.id}
        receipt={receipt}
        favorites={favorites}
        onDismiss={() => setHistory(bookmarks(accountKey))}
        onDuplicates={onDuplicates}
      />
    </div>
  )
  return (
    <>
      <section
        className="ritual-daily-pack"
        data-sleeve={sleeve(status?.pack?.kind ?? current?.pack?.kind)}
        aria-labelledby="daily-pack-title"
      >
        <div className="ritual-display">
          <button
            type="button"
            className="ritual-object"
            data-reduced={reduced}
            disabled={disabled}
            aria-label={title}
            onClick={activate}
            onPointerMove={reduced ? undefined : tiltSleeve}
            onPointerLeave={restSleeve}
            onPointerCancel={restSleeve}
            onPointerUp={restSleeve}
          >
            <span className="pack-wrapper-pose" aria-hidden="true">
              <PackSleeve />
            </span>
          </button>
        </div>
        <div className="ritual-pack-copy">
          <small>
            {ru ? "Ночная почта" : "Night post"}　✦　{ru ? "Выпуск дня" : "Daily edition"}
          </small>
          <h2 id="daily-pack-title">{title}</h2>
          {count ? (
            <div className="ritual-postmark">
              <b>
                {ru ? "Карточек" : "Cards"} · {count}
              </b>
              <span>
                {received || current
                  ? ru
                    ? "В коллекции"
                    : "Collected"
                  : available
                    ? ru
                      ? "Бесплатно"
                      : "Free"
                    : ru
                      ? "Ожидание"
                      : "On hold"}
              </span>
            </div>
          ) : null}
          {loading && !status && !receipt && (
            <p role="status">{ru ? "Проверяем доступность…" : "Checking availability…"}</p>
          )}
          {expired ? (
            <p role="alert">
              {ru
                ? "Сессия истекла. Войди снова, чтобы продолжить."
                : "Session expired. Sign in again to continue."}
            </p>
          ) : error ? (
            <p role="alert">{error}</p>
          ) : pending && !busy ? (
            <p>
              {ru
                ? "Запрос сохранён. Повтор вернёт тот же результат."
                : "Your claim is saved. Retrying returns the same result."}
            </p>
          ) : received || current ? (
            <p>
              {ru
                ? "Карточки уже в коллекции. Можно вернуться к открытию в любое время сегодня."
                : "Cards saved to your collection. Revisit this opening any time today."}
            </p>
          ) : (
            status && (
              <p>
                {available
                  ? ru
                    ? "Сорви печать и переворачивай карты в любом порядке. Все они останутся в коллекции."
                    : "Break the seal and turn the cards in any order. Keep every card in your collection."
                  : ru
                    ? "Конверт пока недоступен. Проверь позже."
                    : "Daily pack unavailable. Check again later."}
              </p>
            )
          )}
          <div className="ritual-claim">
            {reveal}
            {!current && eligible && (
              <button
                type="button"
                data-next-pack={available && !pending ? "" : undefined}
                className={received && !pending ? "ritual-resume" : "archive-primary"}
                disabled={disabled}
                onClick={activate}
              >
                {action}
              </button>
            )}
            {expired ? (
              <button onClick={() => window.location.reload()}>
                {ru ? "Обновить страницу" : "Reload page"}
              </button>
            ) : (
              ((!eligible && !current) || error) && (
                <button disabled={busy || loading || !accountKey} onClick={() => void refresh()}>
                  {ru ? "Обновить статус" : "Refresh status"}
                </button>
              )
            )}
          </div>
          {status && (received || available) && (
            <div className="ritual-pack-reset">
              {received ? (
                <>
                  <span>{ru ? "До следующего конверта" : "Next pack in"}</span>
                  <strong aria-label={ru ? "До следующего сброса" : "Time to next reset"}>
                    {countdown(status.next_reset_at, clock)}
                  </strong>
                </>
              ) : (
                <span>{ru ? "Забери до" : "Claim by"}</span>
              )}
              <time dateTime={status.next_reset_at}>
                {new Date(status.next_reset_at).toLocaleString(locale, {
                  day: "numeric",
                  month: "short",
                  hour: "2-digit",
                  minute: "2-digit",
                  timeZone: "UTC",
                  timeZoneName: "short",
                })}
              </time>
            </div>
          )}
        </div>
      </section>
      {!expired &&
        history
          .filter(
            (entry) =>
              entry.id !== today && entry.id !== receipt?.id && entry.seen.length < entry.total,
          )
          .map((entry) => (
            <button
              key={entry.id}
              className="ritual-resume"
              disabled={busy}
              onClick={() => void claim(entry.id)}
            >
              {ru ? "Продолжить открытие" : "Resume opening"} · {entry.seen.length}/{entry.total}
            </button>
          ))}
    </>
  )
}
