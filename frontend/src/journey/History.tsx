import { useEffect, useState } from "react"
import { DateLabel, Header, Jump, useJourney } from "./common"
import type { Best, Span, Stat } from "./types"
import { Catalog } from "./Catalog"

const spans: Record<Span, string[]> = {
  week: ["Неделя", "Week"],
  month: ["Месяц", "Month"],
  year: ["Год", "Year"],
}
const measures: Record<keyof Stat, string[]> = {
  contracts: ["Контракты", "Contracts"],
  xp: ["XP", "XP"],
  cards: ["Новые карточки", "New cards"],
}

async function downloadCard(title: string, values: Stat, ru: boolean, locale: string, at: string) {
  const canvas = document.createElement("canvas")
  canvas.width = 1200
  canvas.height = 630
  const ctx = canvas.getContext("2d")
  if (!ctx) throw new Error()
  const art = new Image()
  art.src = "/static/assets/city/eclipse.webp"
  await art.decode()
  ctx.drawImage(art, -390, -50, 1740, 580)
  const fade = ctx.createLinearGradient(0, 0, 0, 460)
  fade.addColorStop(0, "#101a1690")
  fade.addColorStop(0.4, "#101a160d")
  fade.addColorStop(1, "#101a16")
  ctx.fillStyle = fade
  ctx.fillRect(0, 0, 1200, 630)
  ctx.strokeStyle = "#bca570"
  ctx.strokeRect(26, 26, 1148, 578)
  ctx.fillStyle = "#f1d59a"
  ctx.font = 'bold 32px "Valve Oracle",serif'
  ctx.fillText("DEADLOCK CONTRACTS", 62, 90)
  ctx.fillStyle = "#fff6e2"
  ctx.font = 'bold 78px "Valve Oracle",serif'
  ctx.fillText(title, 62, 325, 1020)
  ctx.fillStyle = "#e1cf9d"
  ctx.font = "500 24px Inter,sans-serif"
  ctx.fillText(
    new Date(at).toLocaleDateString(locale, {
      day: "numeric",
      month: "long",
      year: "numeric",
      timeZone: "UTC",
    }) + " · UTC",
    64,
    370,
  )
  Object.entries(measures).forEach(([key, labels], i) => {
    const x = 64 + 365 * i
    ctx.fillStyle = "#fff6e2"
    ctx.font = "bold 64px Inter,sans-serif"
    ctx.fillText(values[key as keyof Stat].toLocaleString(locale), x, 492, 308)
    ctx.fillStyle = "#c1d9bf"
    ctx.font = "26px Inter,sans-serif"
    ctx.fillText(labels[ru ? 0 : 1], x, 540)
  })
  const link = document.createElement("a")
  link.download = "deadlock-contracts.png"
  link.href = canvas.toDataURL("image/png")
  link.click()
}

export function Digest({ preview = false }: { preview?: boolean }) {
  const { data, ru, locale } = useJourney()
  const [span, setSpan] = useState<Span>("week")
  const [saving, setSaving] = useState(false)
  const [failed, setFailed] = useState(false)
  const period = data.periods?.[span]
  const title =
    (ru ? "Итоги за " : "This ") +
    (ru ? { week: "неделю", month: "месяц", year: "год" }[span] : span)
  const exportCard = async () => {
    setSaving(true)
    setFailed(false)
    try {
      await downloadCard(title, period.current, ru, locale, data.updated_at!)
    } catch {
      setFailed(true)
    } finally {
      setSaving(false)
    }
  }
  return (
    <div>
      <Header action={preview ? <Jump to="history">{ru ? "История" : "History"}</Jump> : null}>
        {title}
      </Header>
      {!preview && (
        <div className="journey-actions">
          {(Object.keys(spans) as Span[]).map((s) => (
            <button
              key={s}
              className="journey-btn"
              aria-pressed={s === span}
              onClick={() => setSpan(s)}
            >
              {spans[s][ru ? 0 : 1]}
            </button>
          ))}
        </div>
      )}
      {period ? (
        <>
          <dl className="journey-stats">
            {(Object.keys(measures) as (keyof Stat)[]).map((key) => {
              const value = period.current[key],
                delta = value - period.previous[key]
              return (
                <div key={key}>
                  <dt>{measures[key][ru ? 0 : 1]}</dt>
                  <dd>
                    {value.toLocaleString(locale)}{" "}
                    <small>
                      {delta > 0 ? "+" : ""}
                      {delta.toLocaleString(locale)}
                    </small>
                  </dd>
                </div>
              )
            })}
          </dl>
          <p className="journey-note">
            {ru ? "Разница с прошлым периодом · UTC" : "Compared to the previous period · UTC"}
          </p>
          {!preview && data.updated_at && (
            <>
              <div className="journey-actions">
                <button className="journey-btn" onClick={exportCard} disabled={saving}>
                  {ru ? "Скачать итоги в PNG" : "Save recap as PNG"}
                </button>
                <small>
                  {ru
                    ? "Без имени и аватара. Ничего не публикуется."
                    : "No name or avatar. Nothing is posted."}
                </small>
              </div>
              {failed && (
                <p role="alert">
                  {ru
                    ? "Не удалось сохранить карточку. Попробуйте ещё раз."
                    : "Could not save your recap. Try again."}
                </p>
              )}
            </>
          )}
        </>
      ) : (
        <p>{ru ? "Пока нет данных за этот период." : "No data for this period yet."}</p>
      )}
    </div>
  )
}

export function Calendar({ preview = false }: { preview?: boolean }) {
  const { data, ru, locale } = useJourney()
  const [offset, setOffset] = useState(0)
  const [focus, setFocus] = useState("")
  const items = new Map(data.calendar.map((entry) => [entry.date, entry]))
  const today = new Date()
  const last = Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate())
  const day = 86400000
  const days = Array.from({ length: 91 }, (_, i) =>
    new Date(last - (90 + offset - i) * day).toISOString().slice(0, 10),
  )
  const selected = days.includes(focus) ? focus : days.filter((d) => items.has(d)).pop()
  const cols = new Date(days[0]).getUTCDay()
  const short = (date: string) =>
    new Date(date).toLocaleDateString(locale, { day: "numeric", month: "short", timeZone: "UTC" })
  return (
    <div className="journey-calendar">
      <Header>{ru ? "Активность" : "Activity"}</Header>
      <div className="journey-pair">
        {!preview && (
          <button
            className="journey-link"
            disabled={offset >= 274}
            onClick={() => setOffset(Math.min(274, offset + 91))}
          >
            {ru ? "Раньше" : "Earlier"}
          </button>
        )}
        <span>
          {short(days[0])} — {short(days[90])} · UTC
        </span>
        {!preview && (
          <button
            className="journey-link"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - 91))}
          >
            {ru ? "Позже" : "Later"}
          </button>
        )}
      </div>
      <div className="journey-days">
        {Array.from({ length: (cols + 6) % 7 }, (_, i) => (
          <i key={i} />
        ))}
        {days.map((date) => {
          const entry = items.get(date)
          return entry ? (
            <button
              key={date}
              aria-label={short(date) + " · " + entry.xp + " XP"}
              aria-pressed={date === selected}
              onClick={() => setFocus(date)}
              onFocus={() => setFocus(date)}
              data-tier={Math.min(3, entry.contracts + entry.cards)}
            />
          ) : (
            <span key={date} />
          )
        })}
      </div>
      <div className="journey-note" role="status">
        {selected ? (
          <>
            <DateLabel at={selected} /> · {items.get(selected)?.xp} XP ·{" "}
            {ru ? "Контракты" : "Contracts"} {items.get(selected)?.contracts} ·{" "}
            {ru ? "Карточки" : "Cards"} {items.get(selected)?.cards}
          </>
        ) : ru ? (
          "Нет подтверждённых событий."
        ) : (
          "No verified events."
        )}
      </div>
    </div>
  )
}

function RecordList({ records }: { records: Best[] }) {
  const { lang, locale, ru } = useJourney()
  return records.length ? (
    records.map((item, index) => (
      <div key={item.id + index} className="journey-row">
        <span>{item.title[lang]}</span>
        <b>{item.caption?.[lang] ?? item.value.toLocaleString(locale)}</b>
        <DateLabel at={item.at} />
      </div>
    ))
  ) : (
    <p>
      {ru
        ? "Первые результаты появятся после подтверждения."
        : "Your first results will appear after verification."}
    </p>
  )
}

export function NewRecord({ accountId }: { accountId: string }) {
  const { data, ru, lang } = useJourney()
  const newest = data.records.slice().sort((a, b) => b.at.localeCompare(a.at))[0]
  const [record, setRecord] = useState<Best>()
  useEffect(() => {
    if (!newest || data.status !== "ready") return
    const key = "dc.journey.records." + accountId
    try {
      const previous = localStorage.getItem(key)
      if (previous && newest.at > previous) setRecord(newest)
      localStorage.setItem(key, newest.at)
    } catch {
      /* Storage is optional. */
    }
  }, [accountId, newest, data.status])
  return record ? (
    <p className="journey-notice" role="status">
      {ru ? "Новый рекорд" : "New personal best"} · {record.title[lang]} ·{" "}
      {record.caption?.[lang] ?? record.value}
    </p>
  ) : null
}

export function Records({ preview = false }: { preview?: boolean }) {
  const { ru, data } = useJourney()
  return (
    <div>
      <Header action={preview ? <Jump to="records">{ru ? "Все" : "View all"}</Jump> : null}>
        {ru ? "Личные рекорды" : "Personal bests"}
      </Header>
      <RecordList records={preview ? data.records.slice(0, 3) : data.records} />
      {!preview && (
        <>
          <Header>{ru ? "История рекордов" : "Record history"}</Header>
          <RecordList records={data.record_history} />
        </>
      )}
    </div>
  )
}

export function History() {
  const { ru, data } = useJourney()
  return (
    <>
      <div className="journey-panes">
        <Digest />
        <Calendar />
      </div>
      <Header>{ru ? "Полученные уровни" : "Level history"}</Header>
      {data.levels.length ? (
        <div className="journey-levels">
          {data.levels.map(({ level, at }) => (
            <span key={level}>
              <strong>
                {ru ? "Ур." : "Lv."} {level}
              </strong>{" "}
              · <DateLabel at={at} />
            </span>
          ))}
        </div>
      ) : (
        <p>{ru ? "Повышений уровня ещё нет." : "No level changes yet."}</p>
      )}
      <Catalog history />
    </>
  )
}
