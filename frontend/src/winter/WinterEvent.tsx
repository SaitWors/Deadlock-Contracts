import { useEffect, useState } from "react"
import { HugeiconsIcon } from "@hugeicons/react"
import { GiftIcon, SnowflakeIcon } from "@hugeicons/core-free-icons"
import { request, useResource } from "../community/api"
import { localizeServerText, useLanguage } from "../i18n"
import { useWinter, type WinterEvent as EventData } from "./WinterProvider"
import Tree from "./tree"
import "./winter-event.css"

const stages = [
  ["Первые украшения", "First ornaments"],
  ["Стеклянные игрушки", "Glass ornaments"],
  ["Гирлянда", "Tree lights"],
  ["Подарки под ёлкой", "Gifts under the tree"],
  ["Золотой подарок", "Gilded gift"],
  ["Праздничные огни", "Festive lights"],
  ["Звезда", "The star"],
]

function Countdown({ until, offset }: { until: string; offset: number }) {
  const { language, locale } = useLanguage()
  const [now, setNow] = useState(Date.now)
  const end = Date.parse(until)
  useEffect(() => {
    const update = () => setNow(Date.now())
    update()
    const timer = window.setInterval(update, 1000)
    return () => window.clearInterval(timer)
  }, [until, offset])
  const s = Math.max(0, Math.ceil((end - now - offset) / 1000))
  const days = Math.floor(s / 86400)
  const clock = [Math.floor(s / 3600) % 24, Math.floor(s / 60) % 60, s % 60]
    .map((part) => String(part).padStart(2, "0"))
    .join(":")
  return (
    <time
      dateTime={until}
      title={new Date(end).toLocaleString(locale)}
      aria-label={new Date(end).toLocaleString(locale)}
    >
      {days > 0 && `${days}${language === "ru" ? " д " : "d "}`}
      {clock}
    </time>
  )
}

function PackContents({ title }: { title: string }) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const pack = useResource<{ event: EventData | null }>("/api/public/winter?details=true")
  const data = pack.data?.event?.pack
  if (pack.error) {
    return (
      <p role="alert">
        {localizeServerText(pack.error, language)}{" "}
        <button type="button" className="btn-ghost" onClick={pack.reload}>
          {ru ? "Повторить" : "Retry"}
        </button>
      </p>
    )
  }
  if (!data) return <p role="status">{ru ? "Загрузка состава…" : "Loading contents…"}</p>
  const format = new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 4 })
  return (
    <div className="winter-pool" aria-label={title}>
      {data.description && <p>{data.description}</p>}
      <p>
        {ru ? "Карт в подарке" : "Cards per gift"} <strong>{data.draws}</strong>.{" "}
        {data.duplicate_protection
          ? ru
            ? "Базовые шансы за один розыгрыш. Защита от дублей предпочитает новые карты выпавшего ранга."
            : "Base odds per draw. Duplicate protection favors new cards of the selected rank."
          : ru
            ? "Шанс каждой карточки за один розыгрыш."
            : "Each card’s chance per draw."}
      </p>
      <ul>
        {data.entries.map((entry) => (
          <li key={entry.id}>
            <span>
              <b>{entry.rank}</b> {entry.title}
            </span>
            <span>{format.format(entry.percent / 100)}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

export default function WinterEvent({
  csrf,
  onCollection,
}: {
  csrf?: string
  onCollection?: () => void
}) {
  const { event, clockOffset, refresh } = useWinter()
  const { language, locale } = useLanguage()
  const [viewPack, setViewPack] = useState(false)
  const [pending, setPending] = useState<number | null>(null)
  const [received, setReceived] = useState<number[]>([])
  const [error, setError] = useState("")
  if (!event) return null

  const ru = language === "ru"
  const number = new Intl.NumberFormat(locale)
  const stage = event.stages.filter(({ target }) => event.total >= target).length
  const goal = event.stages[event.stages.length - 1]?.target ?? 1
  const next = event.stages.find(({ target }) => event.total < target)
  const upcoming = event.state === "upcoming"
  const claimPeriod = event.state === "claims"
  const until = upcoming ? event.starts_at : claimPeriod ? event.claims_end_at : event.ends_at
  const claim = async (value: number) => {
    if (!csrf || pending !== null) return
    setPending(value)
    setError("")
    try {
      await request(`/api/winter/rewards/${value}/claim`, csrf, { method: "POST" })
      setReceived((old) => [...old, value])
      refresh()
    } catch (reason) {
      setError((reason as Error).message)
      refresh()
    } finally {
      setPending(null)
    }
  }

  return (
    <section className="winter-event" aria-labelledby="winter-ritual-title">
      <div className="winter-event-art">
        <Tree stage={stage} />
      </div>
      <div className="winter-event-body">
        <div className="winter-event-heading">
          <div>
            <p className="winter-eyebrow">
              <HugeiconsIcon icon={SnowflakeIcon} size={16} aria-hidden="true" />
              {ru ? "Ёлка сообщества" : "Community tree"}
            </p>
            <h2 id="winter-ritual-title">Winter Ritual 2026</h2>
          </div>
          <div className="winter-event-timer">
            <span>
              {upcoming
                ? ru
                  ? "До начала"
                  : "Starts in"
                : claimPeriod
                  ? ru
                    ? "Награды доступны"
                    : "Claim rewards for"
                  : ru
                    ? "До конца события"
                    : "Event ends in"}
            </span>
            <Countdown until={until} offset={clockOffset} />
          </div>
        </div>
        <p>
          {ru
            ? "Каждый подтверждённый контракт добавляет одно очко к общей ёлке."
            : "Every verified contract adds one point to the community tree."}
        </p>
        {event.state === "paused" && (
          <p role="status">{ru ? "Начисление очков приостановлено." : "Scoring is paused."}</p>
        )}
        <div className="winter-event-progress">
          <label htmlFor="winter-progress">
            {ru ? "Общий прогресс" : "Community progress"}{" "}
            <strong>
              {number.format(event.total)} / {number.format(goal)}
            </strong>
          </label>
          <progress id="winter-progress" value={Math.min(event.total, goal)} max={goal} />
          <div className="winter-event-counts">
            <span>
              {ru ? "Участники" : "Participants"} <b>{number.format(event.participants)}</b>
            </span>
            {event.personal !== null && (
              <span>
                {ru ? "Твой вклад" : "Your contribution"} <b>{number.format(event.personal)}</b>
              </span>
            )}
          </div>
        </div>
        {next && !claimPeriod && (
          <p className="winter-next">
            {ru ? "Следующий этап" : "Next milestone"} <b>{stages[next.stage - 1][ru ? 0 : 1]}</b> ·{" "}
            {number.format(next.target)}
          </p>
        )}
        {event.pack_title && (
          <p className="winter-next">
            <HugeiconsIcon icon={GiftIcon} size={18} aria-hidden="true" /> {event.pack_title} ·{" "}
            {ru ? "Личный вклад от" : "Minimum contribution"}{" "}
            {number.format(event.minimum_contribution)}
          </p>
        )}
        <ol className="winter-milestones">
          {event.stages.map((milestone) => {
            const earned = milestone.claimed || received.includes(milestone.stage)
            const reached = event.total >= milestone.target
            return (
              <li key={milestone.stage} data-reached={reached}>
                <span className="winter-target">{number.format(milestone.target)}</span>
                <span>{stages[milestone.stage - 1][ru ? 0 : 1]}</span>
                {earned ? (
                  <span className="winter-reward">{ru ? "Получен" : "Claimed"}</span>
                ) : milestone.claimable && csrf ? (
                  <button
                    className="btn-primary"
                    type="button"
                    disabled={pending !== null}
                    onClick={() => void claim(milestone.stage)}
                  >
                    {pending === milestone.stage
                      ? ru
                        ? "Получаем…"
                        : "Claiming…"
                      : ru
                        ? "Забрать пак"
                        : "Claim pack"}
                  </button>
                ) : (
                  milestone.reward && (
                    <span className="winter-reward">{ru ? "Сезонный пак" : "Seasonal pack"}</span>
                  )
                )}
              </li>
            )
          })}
        </ol>
        {error && <p role="alert">{localizeServerText(error, language)}</p>}
        {received.length > 0 && (
          <p role="status">
            {ru ? "Пак добавлен в подарки коллекции." : "Pack added to collection gifts."}
          </p>
        )}
        <div className="winter-event-actions">
          {event.pack_title && (
            <button
              className="btn-ghost"
              type="button"
              aria-expanded={viewPack}
              onClick={() => setViewPack((previous) => !previous)}
            >
              {ru ? "Состав пака и шансы" : "Pack contents & odds"}
            </button>
          )}
          {onCollection && (received.length > 0 || event.stages.some(({ claimed }) => claimed)) && (
            <button className="btn-ghost" type="button" onClick={onCollection}>
              {ru ? "Мои подарки" : "My gifts"}
            </button>
          )}
        </div>
        {viewPack && event.pack_title && <PackContents title={event.pack_title} />}
      </div>
    </section>
  )
}
