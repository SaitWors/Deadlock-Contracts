import { useEffect, useId, useRef, useState, type CSSProperties } from "react"
import { HugeiconsIcon } from "@hugeicons/react"
import { GiftIcon, SnowflakeIcon } from "@hugeicons/core-free-icons"
import { request, useResource } from "../community/api"
import { localizeServerText, useLanguage } from "../i18n"
import { useWinter, type WinterEvent as EventData } from "./WinterProvider"
import Icon from "../icons/Icon"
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

function PackContents() {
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
  if (pack.loading) return <p role="status">{ru ? "Загрузка состава…" : "Loading contents…"}</p>
  if (!data)
    return <p role="status">{ru ? "Состав пака недоступен." : "Pack contents unavailable."}</p>
  const format = new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 4 })
  return (
    <div>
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

// Each entry describes one quadratic section of the garland and the space
// for the beads between two stops. Only the API determines the thresholds.
const track = [
  [1, 20, 13, 7, 24, 14, [0.27, 0.58]],
  [24, 14, 40, 26, 54, 14, [0.3, 0.5, 0.7]],
  [54, 14, 71, 0, 85, 16, [0.3, 0.5, 0.7]],
  [85, 16, 111, 50, 66, 51, [0.18, 0.38, 0.61, 0.76, 0.87]],
  [66, 51, 45, 52, 27, 45, [0.24, 0.41, 0.58, 0.75]],
  [27, 45, -15, 64, 22, 82, [0.14, 0.28, 0.46, 0.69, 0.84]],
  [22, 82, 50, 87, 87, 80, [0.17, 0.304, 0.437, 0.57, 0.7, 0.84]],
] as const
const colors = ["#bc231e", "#116bb3", "#147962", "#af252d", "#c28321", "#167985", "#df982b"]
const emblems = [
  <Icon name="bell" />,
  <Icon name="gem" />,
  <Icon name="moon" />,
  <HugeiconsIcon icon={GiftIcon} aria-hidden="true" />,
  <Icon name="crown" />,
  <HugeiconsIcon icon={SnowflakeIcon} aria-hidden="true" />,
  <Icon name="star" />,
]

function OrnamentTrail({
  event,
  selected,
  pick,
}: {
  event: EventData
  selected: number
  pick: (stage: number) => void
}) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  return (
    <div className="winter-trail">
      {event.stages.map(({ stage, target, reward, claimed, claimable }, i) => {
        const [x, y, a, b, u, v, beads] = track[i]
        const start = event.stages[i - 1]?.target ?? 0
        const share = Math.min(1, Math.max(0, (event.total - start) / (target - start)))
        const title = stages[i][ru ? 0 : 1] + " · " + target.toLocaleString(locale)
        const info = claimed
          ? ru
            ? "Получен"
            : "Claimed"
          : claimable
            ? ru
              ? "Награда доступна"
              : "Reward available"
            : reward
              ? ru
                ? "Сезонный пак"
                : "Seasonal pack"
              : ""
        function position(t: number) {
          const k = 1 - t
          return [k * k * x + 2 * k * t * a + t * t * u, k * k * y + 2 * k * t * b + t * t * v]
        }
        const [endX, endY] = position(share)
        return (
          <div key={stage}>
            <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
              <path d={`M${x} ${y} Q${a} ${b} ${u} ${v}`} stroke="#8ba6b18c" />
              <path
                d={`M${x} ${y} Q${x + (a - x) * share} ${y + (b - y) * share} ${endX} ${endY}`}
                stroke="#ffda91"
              />
            </svg>
            {beads.map((t, n) => {
              const [left, top] = position(t)
              const lit = share >= t
              return (
                <i
                  className="winter-ball"
                  aria-hidden="true"
                  key={t}
                  style={
                    {
                      left: left + "%",
                      top: top + "%",
                      "--glass": lit ? colors[(i + n) % colors.length] : undefined,
                    } as CSSProperties
                  }
                />
              )
            })}
            <button
              type="button"
              className="winter-stop"
              aria-label={(ru ? "Посмотреть этап " : "View milestone ") + title + " " + info}
              title={title + " " + info}
              aria-pressed={selected === stage}
              data-ready={claimable}
              data-reached={share === 1}
              style={
                {
                  left: u + "%",
                  top: v + "%",
                  "--glass": share === 1 ? colors[i] : undefined,
                } as CSSProperties
              }
              onClick={() => pick(stage)}
            >
              <span className="winter-ball">{claimed ? <Icon name="check" /> : emblems[i]}</span>
              <b>{target.toLocaleString(locale)}</b>
            </button>
          </div>
        )
      })}
      <small>{ru ? "Старт" : "Start"}</small>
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
  const [selected, setSelected] = useState<number | null>(null)
  const [viewPack, setViewPack] = useState(false)
  const poolId = useId()
  const pool = useRef<HTMLElement>(null)
  const toggle = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (viewPack) {
      pool.current?.focus({ preventScroll: true })
      pool.current?.scrollIntoView?.({ block: "start" })
    }
  }, [viewPack])
  const hidePack = () => {
    setViewPack(false)
    toggle.current?.focus()
  }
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
      setSelected((old) => (old === value ? null : old))
      setReceived((old) => [...old, value])
      refresh()
    } catch (reason) {
      setError((reason as Error).message)
      refresh()
    } finally {
      setPending(null)
    }
  }

  const milestones = event.stages.map((m) =>
    received.includes(m.stage) ? { ...m, claimed: true, claimable: false } : m,
  )
  const ready = milestones.find((m) => m.claimable && csrf)
  const current =
    milestones.find((m) => m.stage === selected) ??
    ready ??
    next ??
    milestones[milestones.length - 1]
  const label = stages[current.stage - 1][ru ? 0 : 1]
  return (
    <section className="winter-event" aria-labelledby="winter-ritual-title">
      <div className="winter-event-heading">
        <div>
          <p className="winter-eyebrow">
            <HugeiconsIcon icon={SnowflakeIcon} size={16} aria-hidden="true" />
            {ru ? "Ёлка сообщества" : "Community tree"}
          </p>
          <h2 id="winter-ritual-title">
            Winter Ritual <span>2026</span>
          </h2>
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
      <Tree stage={stage} />
      <div className="winter-event-body">
        <p>
          {ru
            ? "Каждый подтверждённый контракт добавляет одно очко к общей ёлке."
            : "Every verified contract adds one point to the community tree."}
        </p>
        {event.state === "paused" && (
          <p role="status">{ru ? "Начисление очков приостановлено." : "Scoring is paused."}</p>
        )}
        <div className="winter-stats">
          <div
            role="progressbar"
            aria-label={ru ? "Общий прогресс" : "Community progress"}
            aria-valuemin={0}
            aria-valuemax={goal}
            aria-valuenow={Math.min(event.total, goal)}
          >
            {ru ? "Общий прогресс" : "Community progress"}{" "}
            <b>
              {number.format(event.total)} <small>/ {number.format(goal)}</small>
            </b>
          </div>
          <div>
            {ru ? "Участники" : "Participants"} <b>{number.format(event.participants)}</b>
          </div>
          {event.personal !== null && (
            <div>
              {ru ? "Твой вклад" : "Your contribution"} <b>{number.format(event.personal)}</b>
            </div>
          )}
        </div>
        <OrnamentTrail
          event={{ ...event, stages: milestones }}
          selected={current.stage}
          pick={setSelected}
        />
        <div className="winter-detail" aria-live="polite">
          <div>
            <strong>{label}</strong>
            <span>
              {current.claimed
                ? ru
                  ? "Пак получен"
                  : "Pack claimed"
                : current.target > event.total
                  ? claimPeriod
                    ? ru
                      ? "Этап не достигнут"
                      : "Milestone missed"
                    : (ru ? "Осталось очков" : "Points left") +
                      " · " +
                      number.format(current.target - event.total)
                  : ru
                    ? "Этап пройден"
                    : "Milestone reached"}
            </span>
          </div>
          {current.claimable && csrf ? (
            <button
              type="button"
              className="btn-primary"
              aria-label={(ru ? "Забрать пак · " : "Claim pack · ") + label}
              disabled={pending !== null}
              onClick={() => void claim(current.stage)}
            >
              {pending === current.stage
                ? ru
                  ? "Получаем…"
                  : "Claiming…"
                : ru
                  ? "Забрать пак"
                  : "Claim pack"}
            </button>
          ) : (
            current.reward &&
            !current.claimed && (
              <span className="winter-eyebrow">
                <HugeiconsIcon icon={GiftIcon} size={18} aria-hidden="true" />
                {ru ? "Сезонный пак" : "Seasonal pack"}
              </span>
            )
          )}
        </div>
        {error && <p role="alert">{localizeServerText(error, language)}</p>}
        {received.length > 0 && (
          <p role="status">
            {ru ? "Пак добавлен в подарки коллекции." : "Pack added to collection gifts."}
          </p>
        )}
        <div className="winter-event-actions">
          {event.pack_title && (
            <>
              <span>
                {event.pack_title} · {ru ? "Личный вклад от" : "Minimum contribution"}{" "}
                {number.format(event.minimum_contribution)}
              </span>
              <button
                ref={toggle}
                type="button"
                className="btn-ghost"
                aria-expanded={viewPack}
                aria-controls={poolId}
                onClick={() => setViewPack(!viewPack)}
              >
                {viewPack
                  ? ru
                    ? "Скрыть состав пака"
                    : "Hide pack contents"
                  : ru
                    ? "Состав пака и шансы"
                    : "Pack contents & odds"}
                <Icon name={viewPack ? "chevron-down" : "chevron-right"} size={16} />
              </button>
            </>
          )}
          {onCollection && milestones.some(({ claimed }) => claimed) && (
            <button className="btn-ghost" type="button" onClick={onCollection}>
              {ru ? "Мои подарки" : "My gifts"}
            </button>
          )}
        </div>
      </div>
      {event.pack_title && (
        <section
          ref={pool}
          id={poolId}
          className="winter-pool"
          aria-label={event.pack_title}
          tabIndex={-1}
          hidden={!viewPack}
          onKeyDown={(event) => {
            if (event.key === "Escape") hidePack()
          }}
        >
          {viewPack && (
            <>
              <PackContents />
              <button type="button" className="btn-ghost" onClick={hidePack}>
                {ru ? "Свернуть" : "Collapse"}
              </button>
            </>
          )}
        </section>
      )}
    </section>
  )
}
