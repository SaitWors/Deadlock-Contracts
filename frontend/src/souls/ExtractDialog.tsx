import { lazy, Suspense, useRef, useState } from "react"
import { useReducedMotion } from "../Appearance"
import { ApiError, request, useResource } from "../community/api"
import { useLanguage } from "../i18n"
import type { Card } from "../archive/types"
import SoulDialog from "./SoulDialog"
import {
  SOULS,
  soulError,
  type Copies,
  type ExtractionCopy,
  type ExtractPreview,
  type ExtractReceipt,
  type Selection,
} from "./types"
import icon from "./souls.png"

const SoulShatter = lazy(() => import("./SoulShatter"))

function CopyPicker({
  card,
  choose,
  selected,
  allowRare,
}: {
  card: Card
  choose: (copy: string) => void
  selected: string
  allowRare: boolean
}) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const [offset, setOffset] = useState(0)
  const copies = useResource<Copies>(`${SOULS}/copies/${card.id}?offset=${offset}`)
  const available = copies.data?.items.filter((item) => allowRare || !item.rare) || []
  function label(copy: ExtractionCopy) {
    return `${copy.rank} · ${new Date(copy.issued_at).toLocaleString(locale)} · +${copy.amount}`
  }
  return (
    <>
      <label>
        {ru ? "Выбор экземпляра" : "Choose a copy"}
        <select
          value={selected}
          onChange={(event) => choose(event.target.value)}
          disabled={copies.loading}
        >
          <option value="">{ru ? "Выбрать по количеству" : "Select by quantity"}</option>
          {available.map((copy) => (
            <option key={copy.id} value={copy.id}>
              {label(copy)}
            </option>
          ))}
        </select>
      </label>
      {copies.error && <p role="alert">{soulError(new Error(copies.error), ru)}</p>}
      {(offset > 0 || (copies.data?.total ?? 0) > 25) && (
        <div className="archive-actions">
          <button
            type="button"
            disabled={offset === 0 || copies.loading}
            onClick={() => {
              choose("")
              setOffset(offset - 25)
            }}
          >
            {ru ? "Назад" : "Previous"}
          </button>
          <button
            type="button"
            disabled={offset + 25 >= (copies.data?.total ?? 0)}
            onClick={() => {
              choose("")
              setOffset(offset + 25)
            }}
          >
            {ru ? "Далее" : "Next"}
          </button>
        </div>
      )}
    </>
  )
}

export default function ExtractDialog({
  card,
  maxCount,
  exclusions,
  csrf,
  onDone,
  close,
}: {
  card: Card | null
  maxCount: number
  exclusions: string[]
  csrf: string
  onDone: () => void
  close: () => void
}) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const reduced = useReducedMotion()
  const [rare, setRare] = useState(false)
  const [copy, setCopy] = useState("")
  const [quantity, setQuantity] = useState("")
  const [preview, setPreview] = useState<{
    result: ExtractPreview
    input: Selection
    key: string
  } | null>(null)
  const [receipt, setReceipt] = useState<ExtractReceipt | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const inFlight = useRef(false)
  const available = Math.min(maxCount, 1000)
  const ready = async () => {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(true)
    setError("")
    try {
      if (preview) {
        const result = await request<ExtractReceipt>(`${SOULS}/extract`, csrf, {
          method: "POST",
          body: JSON.stringify({
            ...preview.input,
            request_key: preview.key,
            quote: preview.result.quote,
          }),
          signal: AbortSignal.timeout(15000),
        })
        setReceipt(result)
        onDone()
      } else {
        const input: Selection = card
          ? copy
            ? { item_id: copy, include_rare: rare }
            : {
                design_id: card.id,
                quantity: quantity ? Number(quantity) : undefined,
                include_rare: rare,
              }
          : { include_rare: rare, exclude_design_ids: exclusions }
        const result = await request<ExtractPreview>(`${SOULS}/extract/preview`, csrf, {
          method: "POST",
          body: JSON.stringify(input),
          signal: AbortSignal.timeout(15000),
        })
        setPreview({ result, input, key: crypto.randomUUID() })
      }
    } catch (reason) {
      setError(soulError(reason, ru))
      if (reason instanceof ApiError && reason.status === 409) setPreview(null)
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }
  const closeLabel = ru ? "Закрыть" : "Close"
  const result = preview?.result
  const final = receipt && (
    <div role="status">
      <p className="souls-balance">
        <img src={icon} width="14" height="25" alt="" />
        <strong>+{receipt.delta.toLocaleString(locale)}</strong> {ru ? "душ" : "Souls"}
      </p>
      <p>
        {ru ? "Баланс" : "Balance"} · {receipt.balance_after.toLocaleString(locale)}
      </p>
    </div>
  )
  return (
    <SoulDialog
      title={
        receipt
          ? ru
            ? "Души извлечены"
            : "Souls extracted"
          : ru
            ? "Извлечение душ"
            : "Soul extraction"
      }
      closeLabel={closeLabel}
      close={close}
    >
      {receipt ? (
        reduced ? (
          final
        ) : (
          <Suspense fallback={final}>
            <SoulShatter receipt={receipt} before={result?.balance ?? receipt.balance_after} />
          </Suspense>
        )
      ) : (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            void ready()
          }}
        >
          {card && <strong>{card.title}</strong>}
          {error && <p role="alert">{error}</p>}
          {result ? (
            <div className="souls-options">
              <div>
                {ru ? "Экземпляров" : "Copies"} · <b>{result.count}</b> /{" "}
                {ru ? "дизайнов" : "designs"} · <b>{result.design_count}</b>
              </div>
              <div className="souls-balance">
                <img src={icon} width="14" height="25" alt="" />
                <strong>+{result.amount.toLocaleString(locale)}</strong> {ru ? "душ" : "Souls"}
              </div>
              <div>
                {ru ? "Баланс" : "Balance"} · {result.balance.toLocaleString(locale)} →{" "}
                {result.balance_after.toLocaleString(locale)}
              </div>
              {result.remaining > 0 && (
                <small>
                  {ru ? "Осталось на следующую операцию" : "Remaining for the next operation"} ·{" "}
                  {result.remaining.toLocaleString(locale)}
                </small>
              )}
              {result.debt_after > 0 && (
                <div>
                  {ru ? "Остаток долга" : "Remaining debt"} ·{" "}
                  {result.debt_after.toLocaleString(locale)}
                </div>
              )}
              {result.rare.length > 0 && (
                <ul>
                  {result.rare.map((item, index) => (
                    <li key={index}>
                      {item.rank} · {item.title} ×{item.count}
                    </li>
                  ))}
                </ul>
              )}
              <small>
                {ru
                  ? "Извлечение необратимо. По одному экземпляру каждого дизайна останется в коллекции."
                  : "Extraction is permanent. At least one copy of each design will stay in your collection."}
              </small>
            </div>
          ) : (
            <>
              <label className="archive-check">
                <input
                  type="checkbox"
                  checked={rare}
                  disabled={busy}
                  onChange={(event) => {
                    setRare(event.target.checked)
                    setCopy("")
                  }}
                />
                {ru ? "Разрешить переработку S, SS и SSS" : "Include S, SS and SSS"}
              </label>
              {card ? (
                <>
                  <CopyPicker card={card} choose={setCopy} selected={copy} allowRare={rare} />
                  {!copy && (
                    <label>
                      {ru ? "Количество (пусто — все лишние)" : "Quantity (blank for all extras)"}
                      <input
                        type="number"
                        min={1}
                        max={available}
                        placeholder={ru ? "Все лишние" : "All extras"}
                        value={quantity}
                        onChange={(event) => setQuantity(event.target.value)}
                      />
                    </label>
                  )}
                </>
              ) : (
                <span>
                  {ru ? "Все подходящие дубликаты" : "All eligible duplicates"}
                  {exclusions.length
                    ? ` · ${ru ? "исключено дизайнов" : "designs excluded"} ${exclusions.length}`
                    : ""}
                </span>
              )}
            </>
          )}
          <div className="archive-actions">
            <button type="submit" disabled={busy}>
              {busy
                ? ru
                  ? "Ожидаем ответ…"
                  : "Waiting…"
                : result
                  ? ru
                    ? "Подтвердить извлечение"
                    : "Confirm extraction"
                  : ru
                    ? "Рассчитать извлечение"
                    : "Preview extraction"}
            </button>
            {result && (
              <button type="button" disabled={busy} onClick={() => setPreview(null)}>
                {ru ? "Изменить выбор" : "Edit selection"}
              </button>
            )}
          </div>
        </form>
      )}
    </SoulDialog>
  )
}
