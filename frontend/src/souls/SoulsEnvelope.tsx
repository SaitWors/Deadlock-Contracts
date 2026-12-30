import { useEffect, useRef, useState } from "react"
import { ApiError, request, useResource } from "../community/api"
import { useLanguage } from "../i18n"
import PackReveal from "../archive/PackReveal"
import type { FavoriteControls } from "../archive/favorites"
import type { Receipt } from "../archive/types"
import SoulDialog from "./SoulDialog"
import { SOULS, soulError, type Envelope, type EnvelopeRequest } from "./types"
import icon from "./souls.png"

export default function SoulsEnvelope({
  accountKey,
  csrf,
  favorites,
  revision,
  onOpened,
  onDuplicates,
}: {
  accountKey: string
  csrf: string
  favorites: FavoriteControls
  revision: number
  onOpened: () => void
  onDuplicates: () => void
}) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const offer = useResource<Envelope>(`${SOULS}/envelope?refresh=${revision}`)
  const storageName = `dc-souls-envelope:${accountKey}`
  const [pending, setPending] = useState<EnvelopeRequest | null>(() => {
    try {
      return JSON.parse(localStorage.getItem(storageName) || "null")
    } catch {
      return null
    }
  })
  const [receipt, setReceipt] = useState<Receipt | null>(null)
  const [confirmation, setConfirmation] = useState<Envelope | null>(null)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const inFlight = useRef(false)
  const status = typeof offer.data?.claim_day === "string" ? offer.data : null

  const save = (value: EnvelopeRequest | null) => {
    setPending(value)
    try {
      if (value) localStorage.setItem(storageName, JSON.stringify(value))
      else localStorage.removeItem(storageName)
    } catch {
      /* The server keeps the purchase receipt. */
    }
  }
  useEffect(() => {
    if (!status?.next_reset_at) return
    const timer = setTimeout(
      offer.reload,
      Math.max(1000, Date.parse(status.next_reset_at) - Date.now() + 200),
    )
    return () => clearTimeout(timer)
  }, [status?.next_reset_at])
  useEffect(() => {
    window.addEventListener("focus", offer.reload)
    return () => window.removeEventListener("focus", offer.reload)
  }, [])
  const recover = async (key: string) => {
    const result = await request<{ operation: Receipt | null }>(
      `/api/archive/requests/${key}`,
      "",
      {
        signal: AbortSignal.timeout(15000),
      },
    )
    if (result.operation?.kind === "SOULS_PACK") {
      setReceipt(result.operation)
      onOpened()
      return true
    }
    return false
  }
  const run = async (payload: EnvelopeRequest | null, recoveryKey?: string) => {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(true)
    setError("")
    try {
      if (recoveryKey && (await recover(recoveryKey))) return
      if (!payload) return
      save(payload)
      const result = await request<Receipt>(`${SOULS}/envelope`, csrf, {
        method: "POST",
        body: JSON.stringify(payload),
        signal: AbortSignal.timeout(15000),
      })
      setReceipt(result)
      onOpened()
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409 && payload) save(null)
      setError(soulError(reason, ru))
    } finally {
      offer.reload()
      setBusy(false)
      inFlight.current = false
    }
  }
  const statusCopy =
    status?.reason === "DAILY_REQUIRED"
      ? ru
        ? `Сначала получи бесплатный конверт. Ещё один можно взять за ${status.price.toLocaleString(locale)} душ.`
        : `Claim the free envelope first. Get one more for ${status.price.toLocaleString(locale)} Souls.`
      : status?.reason === "INSUFFICIENT"
        ? ru
          ? "Недостаточно душ."
          : "You need more Souls."
        : status?.reason === "POOL_UNAVAILABLE"
          ? ru
            ? "Карточки для конверта временно недоступны."
            : "The envelope's cards are temporarily unavailable."
          : status?.reason === "CLAIMED"
            ? ru
              ? "Конверт на сегодня получен."
              : "You have today's extra envelope."
            : ru
              ? "Один дополнительный конверт в сутки UTC."
              : "One extra envelope per UTC day."

  if (!pending && !receipt && !error && (!status || status.reason === "DISABLED")) return null
  return (
    <section className="archive-panel souls-envelope">
      <h3>{ru ? "Дополнительный конверт" : "Extra envelope"}</h3>
      <p>{statusCopy}</p>
      {error && <p role="alert">{error}</p>}
      <div className="archive-actions">
        {status?.available && !receipt && (
          <button
            data-next-pack=""
            className="archive-primary souls-balance"
            disabled={busy}
            onClick={() => setConfirmation(status)}
          >
            <img src={icon} alt="" width="14" height="25" />
            {ru ? "Получить за" : "Claim for"} {status.price.toLocaleString(locale)}{" "}
            {ru ? "душ" : "Souls"}
          </button>
        )}
        {!receipt && (status?.request_key || pending) && (
          <button
            disabled={busy}
            onClick={() =>
              void run(
                status?.request_key ? null : pending,
                status?.request_key ?? pending?.request_key,
              )
            }
          >
            {busy
              ? ru
                ? "Проверяем…"
                : "Checking…"
              : ru
                ? "Восстановить открытие"
                : "Recover opening"}
          </button>
        )}
      </div>
      {receipt && (
        <div>
          <PackReveal key={receipt.id} receipt={receipt} favorites={favorites} />
          {receipt.items.some((item) => item.duplicate) && (
            <button onClick={onDuplicates}>{ru ? "К дубликатам" : "View duplicates"}</button>
          )}
          {status?.available && receipt.created_at.slice(0, 10) !== status.claim_day && (
            <button onClick={() => setReceipt(null)}>
              {ru ? "К сегодняшнему конверту" : "View today's offer"}
            </button>
          )}
        </div>
      )}
      {confirmation && (
        <SoulDialog
          title={ru ? "Получить дополнительный конверт?" : "Claim an extra envelope?"}
          closeLabel={ru ? "Закрыть" : "Close"}
          close={() => setConfirmation(null)}
        >
          <p>
            {ru ? "К списанию" : "Cost"} · {confirmation.price.toLocaleString(locale)}{" "}
            {ru ? "душ" : "Souls"}
          </p>
          <p>
            {ru ? "Баланс после покупки" : "Balance after purchase"} ·{" "}
            {(confirmation.balance - confirmation.price).toLocaleString(locale)}
          </p>
          <div className="archive-actions">
            <button
              className="archive-primary"
              onClick={() => {
                if (!confirmation.pack_version) return
                setConfirmation(null)
                void run({
                  request_key: crypto.randomUUID(),
                  expected_price: confirmation.price,
                  policy_revision: confirmation.policy_revision,
                  pack_version: confirmation.pack_version,
                  claim_day: confirmation.claim_day,
                })
              }}
            >
              {ru ? "Подтвердить покупку" : "Confirm purchase"}
            </button>
          </div>
        </SoulDialog>
      )}
    </section>
  )
}
