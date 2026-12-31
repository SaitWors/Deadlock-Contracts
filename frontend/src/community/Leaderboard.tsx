import { useId, useRef, useState, type CSSProperties } from "react"
import { useLanguage } from "../i18n"
import type { PublicCopy } from "../PublicContent"
import Icon from "../icons/Icon"
import { useResource } from "./api"
import {
  boardCopy,
  cover,
  inscription,
  type Board,
  type BoardCopy,
  type Scope,
  type Standing,
} from "./hall"
import { MyPlace, Comparison } from "./HallRivals"
import PortraitFrame from "./PortraitFrame"
import "./nightshift-community.css"
import "./leaderboard-clarity.css"

const pageSize = 25
const profile = (player: Standing) => "/u/" + encodeURIComponent(player.slug)
type Actions = { copy: BoardCopy; mine?: Standing | null; compare: (other: Standing) => void }

function Compare({
  row,
  actions: {
    copy: { ru },
    mine,
    compare,
  },
}: {
  row: Standing
  actions: Actions
}) {
  if (!mine || row.slug === mine.slug) return null
  const label = (ru ? "Сравнить с " : "Compare with ") + row.display_name
  return (
    <button
      className="hall-compare"
      type="button"
      aria-label={label}
      title={label}
      onClick={() => compare(row)}
    >
      <Icon name="swords" size={18} />
    </button>
  )
}

function Honours({ rows, actions }: { rows: Standing[]; actions: Actions }) {
  const {
    copy: { ru, score, number },
    mine,
  } = actions
  return (
    <ol
      className="hall-honours"
      data-count={rows.length}
      aria-label={ru ? "Лидеры зачёта" : "Leaders"}
    >
      {rows.map((row) => {
        const art = cover(row)
        const title = inscription(row, ru)
        const style = row.appearance
        return (
          <li
            key={row.slug}
            data-place={row.rank}
            style={{ "--folio-accent": style?.accent, "--hall-ink": style?.ink } as CSSProperties}
          >
            {art && (
              <img
                key={art}
                className="hall-scenery"
                alt=""
                src={art}
                style={{
                  objectPosition: "50% " + (style?.position ?? 46) + "%",
                  opacity: 1 - (style?.shade ?? 8) / 100,
                }}
                onError={(e) => {
                  e.currentTarget.hidden = true
                }}
              />
            )}
            <a className="hall-dossier" href={profile(row)}>
              <span className="hall-rank">
                {row.rank === 1 && <Icon name="crown" size={20} />}
                <span className="sr-only">{ru ? "Место " : "Rank "}</span>
                {String(row.rank).padStart(2, "0")}
              </span>
              <PortraitFrame name={row.display_name} src={row.avatar_url} appearance={style} />
              <span className="hall-signature">
                <span className="hall-level">
                  {ru ? "Ур." : "Lv."} {row.level}
                  {mine?.slug === row.slug && (ru ? " · ВЫ" : " · YOU")}
                </span>
                <bdi title={row.display_name}>{row.display_name}</bdi>
                {title && (
                  <span className="hall-title" title={title}>
                    {title}
                  </span>
                )}
              </span>
              <span className="hall-tally">
                <strong>{score(row.score)}</strong>
                <span>
                  {ru ? "Контракты" : "Contracts"} · {number(row.contracts_completed)}
                </span>
              </span>
            </a>
            <Compare row={row} actions={actions} />
          </li>
        )
      })}
    </ol>
  )
}

function Register({
  rows,
  actions,
  description,
}: {
  rows: Standing[]
  actions: Actions
  description: string
}) {
  const {
    copy: { ru, label, number },
    mine,
  } = actions
  return (
    <table className="leaderboard-table" aria-describedby={description}>
      <caption className="sr-only">
        {ru ? "Контракты за всё время" : "Eligible contracts, all-time"}
      </caption>
      <thead>
        <tr>
          <th scope="col">#</th>
          <th scope="col">{ru ? "Оперативник" : "Operative"}</th>
          <th className="hall-contracts" scope="col">
            {ru ? "Контракты" : "Contracts"}
          </th>
          <th scope="col">{label}</th>
          {mine && (
            <th scope="col">
              <span className="sr-only">{ru ? "Сравнение" : "Compare"}</span>
            </th>
          )}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => {
          const me = mine?.slug === row.slug
          const title = inscription(row, ru)
          return (
            <tr key={row.slug} className={me ? "is-me" : undefined}>
              <td>{String(row.rank).padStart(2, "0")}</td>
              <th scope="row">
                <a
                  href={profile(row)}
                  className="hall-player"
                  style={{ "--folio-accent": row.appearance?.accent } as CSSProperties}
                >
                  <PortraitFrame
                    lazy
                    name={row.display_name}
                    src={row.avatar_url}
                    appearance={row.appearance}
                  />
                  <span>
                    <bdi title={row.display_name}>{row.display_name}</bdi>
                    <small>
                      {ru ? "Ур." : "Lv."} {row.level}
                      {me && (ru ? " · ВЫ" : " · YOU")}
                      {title && " · " + title}
                    </small>
                  </span>
                </a>
              </th>
              <td className="hall-contracts">{number(row.contracts_completed)}</td>
              <td className="hall-score">{number(row.score)}</td>
              {mine && (
                <td>
                  {me ? (
                    <Icon name="user-round" size={16} />
                  ) : (
                    <Compare row={row} actions={actions} />
                  )}
                </td>
              )}
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}

type Props = { authenticated?: boolean; onProfile?: () => void; info?: PublicCopy | null }

export default function Leaderboard({ authenticated = false, onProfile, info }: Props) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const [scope, setScope] = useState<Scope>("all_time")
  const [offset, setOffset] = useState(0)
  const [opponent, setOpponent] = useState<Standing>()
  const top = useRef<HTMLHeadingElement>(null)
  const description = useId()
  const copy = boardCopy(ru, scope, locale)
  const { names, number } = copy
  const { data, loading, error, reload } = useResource<Board>(
    `/api/${authenticated ? "" : "public/"}leaderboard?scope=${scope}&limit=${pageSize}&offset=${offset}`,
  )
  const mine = data?.me?.row
  const actions = { copy, mine, compare: setOpponent }
  const reset = scope === "today" && data?.reset_at ? new Date(data.reset_at) : null
  const updated = data ? new Date(data.generated_at) : null
  const page = (start: number) => {
    setOffset(start)
    top.current?.focus({ preventScroll: true })
    top.current?.scrollIntoView?.({ block: "start" })
  }
  const leaders = data?.leaders ?? data?.rows.filter((row) => row.rank <= 3) ?? []
  const rest = data?.rows.filter((row) => row.rank > 3) ?? []
  return (
    <section className="community-page leaderboard-page" aria-busy={loading}>
      <header className="hall-heading">
        <h1 ref={top} tabIndex={-1}>
          {info?.heading || (ru ? "Зал славы Бюро" : "Bureau Hall of Fame")}
        </h1>
        <div
          className="community-tabs"
          role="group"
          aria-label={ru ? "Раздел рейтинга" : "Leaderboard scope"}
        >
          {(Object.keys(names) as Scope[]).map((id) => (
            <button
              type="button"
              key={id}
              aria-pressed={scope === id}
              onClick={() => {
                setScope(id)
                setOffset(0)
                setOpponent(undefined)
              }}
            >
              {names[id]}
            </button>
          ))}
        </div>
      </header>
      <div className="hall-byline">
        <p className="leaderboard-scoring" id={description}>
          {copy.rule}
          {reset && Number.isFinite(reset.getTime()) && (
            <>
              {" "}
              {ru ? "Новый день" : "Resets"} ·{" "}
              <time dateTime={data!.reset_at!}>
                {reset.toLocaleString(locale, {
                  day: "numeric",
                  month: "short",
                  hour: "2-digit",
                  minute: "2-digit",
                  timeZoneName: "short",
                })}
              </time>
            </>
          )}
        </p>
        {data && (
          <span>
            {ru ? "Участники" : "Players"} · {number(data.total)}
          </span>
        )}
      </div>
      {loading || error || !data ? (
        <div className="hall-empty" role={error ? "alert" : "status"}>
          <Icon name={error ? "triangle-alert" : "trophy"} size={32} />
          <h2>
            {error
              ? ru
                ? "Не удалось загрузить рейтинг"
                : "Could not load the standings"
              : ru
                ? "Загружаем рейтинг…"
                : "Loading the standings…"}
          </h2>
          {error && (
            <>
              <p>{error}</p>
              <button className="dc-ghost" onClick={reload}>
                {ru ? "Повторить" : "Try again"}
              </button>
            </>
          )}
        </div>
      ) : (
        <>
          {leaders.length > 0 ? (
            <Honours rows={leaders} actions={actions} />
          ) : (
            <div className="hall-empty" role="status">
              <Icon name="trophy" size={36} />
              <h2>
                {scope === "today"
                  ? ru
                    ? "Сегодня первое место свободно"
                    : "First place is open today"
                  : ru
                    ? "Первое место свободно"
                    : "First place is open"}
              </h2>
              <p>
                {ru
                  ? "Здесь появится первый результат игрока с открытой статистикой."
                  : "The first eligible result from a public profile will appear here."}
              </p>
            </div>
          )}
          {data.me && (
            <MyPlace
              me={data.me}
              onProfile={onProfile}
              total={data.total}
              copy={copy}
              generated={data.generated_at}
            />
          )}
          {mine && opponent && (
            <Comparison
              mine={mine}
              other={opponent}
              copy={copy}
              onClose={() => setOpponent(undefined)}
            />
          )}
          {rest.length > 0 && <Register rows={rest} actions={actions} description={description} />}
          {(offset > 0 || data.total > pageSize) && (
            <nav className="hall-pages" aria-label={ru ? "Страницы рейтинга" : "Standings pages"}>
              <button
                className="dc-ghost"
                disabled={!offset}
                onClick={() => page(Math.max(0, offset - pageSize))}
              >
                {ru ? "Назад" : "Previous"}
              </button>
              <span role="status">
                {data.rows.length
                  ? `${offset + 1}–${offset + data.rows.length} / ${data.total}`
                  : ru
                    ? "Список изменился"
                    : "Standings changed"}
              </span>
              {mine && Math.floor((mine.rank - 1) / pageSize) !== offset / pageSize && (
                <button
                  className="dc-ghost"
                  onClick={() => page(Math.floor((mine.rank - 1) / pageSize) * pageSize)}
                >
                  {ru ? "К моему месту" : "My page"}
                </button>
              )}
              <button
                className="dc-ghost"
                disabled={offset + pageSize >= data.total}
                onClick={() => page(offset + pageSize)}
              >
                {ru ? "Далее" : "Next"}
              </button>
            </nav>
          )}
          <div className="hall-notes">
            <details>
              <summary>{ru ? "Правила зачёта" : "Scoring rules"}</summary>
              {info ? (
                <>
                  <p>{info.intro}</p>
                  {info.sections.map((s) => (
                    <p key={s.heading}>{s.text}</p>
                  ))}
                </>
              ) : (
                <p>
                  {ru
                    ? "Нужны публичный профиль, открытая статистика и положительный результат. Контракты указаны за всё время. Ручные корректировки XP исключены."
                    : "A public profile, visible stats and a positive score are required. Contracts are counted over all time. Administrative XP adjustments are excluded."}
                </p>
              )}
              <p>
                {ru
                  ? "При равенстве сравниваются XP рейтинга за всё время, затем число контрактов. При полном совпадении порядок определяют имя и адрес профиля."
                  : "Ties use all-time verified XP, then completed contracts, then name and profile address."}
              </p>
              {authenticated && scope === "all_time" && (
                <p>
                  {ru
                    ? "Лучшее место берётся из ежечасных наблюдений за первой сотней."
                    : "Personal bests use hourly observations of the top 100."}
                </p>
              )}
            </details>
            <button type="button" onClick={reload}>
              <Icon name="repeat" size={16} />
              {ru ? "Обновить" : "Refresh"}{" "}
              {updated && Number.isFinite(updated.getTime()) && (
                <time dateTime={data.generated_at}>
                  {updated.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" })}
                </time>
              )}
            </button>
          </div>
        </>
      )}
    </section>
  )
}
