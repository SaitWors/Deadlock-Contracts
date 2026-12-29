import { useEffect, useRef, useState } from "react"
import { useResource } from "../community/api"
import Icon from "../icons/Icon"
import Medal from "./Medal"
import {
  Header,
  ItemLine,
  DateLabel,
  Meter,
  categories,
  rarities,
  rewards,
  useJourney,
} from "./common"
import type { Item, Page, Wardrobe } from "./types"

const sources: Record<string, [string, string]> = {
  contract: ["Подтверждённые контракты", "Verified contracts"],
  contracts: ["Подтверждённые контракты", "Verified contracts"],
  bureau: ["Операции бюро", "Bureau operations"],
  matches: ["Проверенные матчи", "Verified matches"],
  archive: ["Архив карточек", "Card archive"],
  profile: ["Профиль", "Profile"],
  xp: ["Опыт", "Experience"],
  winter: ["Зимний ритуал", "Winter Ritual"],
}

export function Inspector({ item, close }: { item: Item; close: () => void }) {
  const { data, save, busy, error, ru, lang, locale } = useJourney()
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    const prior = document.activeElement
    dialog.showModal()
    return () => {
      dialog.close()
      if (prior instanceof HTMLElement) prior.focus({ preventScroll: true })
    }
  }, [])
  const hidden = item.secret && !item.earned
  const favorite = data.favorites.includes(item.id)
  const featured = data.showcase.includes(item.id)
  const toggle = (list: string[]) =>
    list.includes(item.id) ? list.filter((id) => id !== item.id) : [...list, item.id]
  return (
    <dialog
      ref={ref}
      aria-labelledby="journey-title"
      onCancel={(event) => {
        event.preventDefault()
        close()
      }}
      className="journey-dialog"
    >
      <div className="journey-sheet">
        <button className="journey-close" aria-label={ru ? "Закрыть" : "Close"} onClick={close}>
          <Icon name="x" />
        </button>
        <Medal item={item} />
        <div className="journey-label">
          {categories[item.category]?.[ru ? 0 : 1]}
          {!hidden && " · " + rarities[item.rarity]?.[ru ? 0 : 1]}
        </div>
        <h2 id="journey-title">{item.title[lang]}</h2>
        <p>{item.description[lang]}</p>
        {!hidden && (
          <>
            <Meter label={item.title[lang]} value={item.current} max={item.target} />
            <div className="journey-pair">
              <strong>
                {item.current.toLocaleString(locale)} / {item.target.toLocaleString(locale)}
              </strong>
              {item.earned_at ? (
                <DateLabel at={item.earned_at} />
              ) : item.archived ? (
                ru ? (
                  "В архиве"
                ) : (
                  "Archived"
                )
              ) : item.enabled ? (
                ru ? (
                  "В процессе"
                ) : (
                  "In progress"
                )
              ) : ru ? (
                "Недоступно"
              ) : (
                "Unavailable"
              )}
            </div>
            <p>
              {sources[item.source]?.[ru ? 0 : 1] ?? item.source}
              {item.season && " · " + item.season}
            </p>
            {item.percent != null && (
              <p>
                {ru
                  ? "Среди игроков с пересчитанными за 30 дней контрактами"
                  : "Among players with contracts recalculated in the last 30 days"}{" "}
                · {item.percent.toLocaleString(locale)}%
              </p>
            )}
            <p>
              {item.rewards.length
                ? item.rewards.map((r) => rewards[r]?.[ru ? 0 : 1]).join(" · ")
                : ru
                  ? "Награды недоступны"
                  : "Rewards unavailable"}
            </p>
            <div className="journey-actions">
              <button
                className="journey-btn"
                disabled={busy || (!favorite && data.favorites.length >= 12)}
                aria-pressed={favorite}
                onClick={() => save({ favorites: toggle(data.favorites) })}
              >
                <Icon name="star" size={16} />
                {favorite
                  ? ru
                    ? "Из избранного"
                    : "Remove favorite"
                  : ru
                    ? "В избранное"
                    : "Add favorite"}{" "}
                · {data.favorites.length}/12
              </button>
              {item.earned && (item.rewards.includes("medal") || featured) && (
                <button
                  className="journey-btn"
                  disabled={busy || (!featured && data.showcase.length >= 3)}
                  aria-pressed={featured}
                  onClick={() => save({ showcase: toggle(data.showcase) })}
                >
                  {featured
                    ? ru
                      ? "Убрать с витрины"
                      : "Remove from showcase"
                    : ru
                      ? "На витрину"
                      : "Showcase"}{" "}
                  · {data.showcase.length}/3
                </button>
              )}
              {item.earned &&
                (["title", "frame", "background"] as Wardrobe[])
                  .filter((key) => item.rewards.includes(key))
                  .map((key) => {
                    const active = data.equipped[key]?.id === item.id
                    return (
                      <button
                        key={key}
                        className="journey-btn"
                        disabled={busy}
                        aria-pressed={active}
                        onClick={() => save({ [key + "_id"]: active ? null : item.id })}
                      >
                        {rewards[key][ru ? 0 : 1]} ·{" "}
                        {active ? (ru ? "Снять" : "Unequip") : ru ? "Надеть" : "Equip"}
                      </button>
                    )
                  })}
            </div>
            {item.earned && (
              <p className="journey-note">
                {data.publish && data.profile_visible
                  ? ru
                    ? "Выбранные награды видны в профиле."
                    : "Equipped rewards are visible on your profile."
                  : ru
                    ? "Видимость витрины настраивается в «Наградах»."
                    : "Manage showcase visibility in Rewards."}
              </p>
            )}
            {error && <p role="alert">{error}</p>}
          </>
        )}
      </div>
    </dialog>
  )
}

export function WardrobePanel() {
  const { data, ru, lang, save, busy, profile, open } = useJourney()
  return (
    <>
      <Header
        action={
          <button className="journey-link" onClick={profile}>
            {ru ? "К профилю" : "View profile"}
            <Icon name="chevron-right" size={16} />
          </button>
        }
      >
        {ru ? "Витрина профиля" : "Profile showcase"} · {data.showcase.length}/3
      </Header>
      {data.showcase_items.length ? (
        <div className="journey-grid">
          {data.showcase_items.map((i) => (
            <ItemLine key={i.id} item={i} compact />
          ))}
        </div>
      ) : (
        <p>
          {ru
            ? "Откройте медаль и выберите «На витрину»."
            : "Open an earned medal and choose Showcase."}
        </p>
      )}
      <div className="journey-actions">
        {(["title", "frame", "background"] as Wardrobe[]).map((key) => {
          const item = data.equipped[key]
          return (
            <button
              key={key}
              className="journey-btn"
              disabled={!item}
              onClick={() => item && open(item)}
            >
              {rewards[key][ru ? 0 : 1]} · {item?.title[lang] ?? "—"}
            </button>
          )
        })}
      </div>
      <label className="journey-consent">
        <input
          type="checkbox"
          checked={data.publish}
          onChange={() => save({ publish: !data.publish })}
          disabled={busy}
        />
        {ru
          ? "Показывать витрину и выбранное оформление в моём публичном профиле"
          : "Show my showcase and equipped cosmetics on my public profile"}
      </label>
      {data.publish && (!data.profile_public || !data.profile_visible) && (
        <p>
          {ru
            ? "Проверьте видимость профиля и наград в его настройках."
            : "Check visibility for your profile and rewards in profile settings."}
        </p>
      )}
    </>
  )
}

function Results({
  url,
  series,
  page,
  move,
}: {
  url: string
  series: boolean
  page: number
  move: (page: number) => void
}) {
  const { lang, ru } = useJourney()
  const { data, loading, error, reload } = useResource<Page>(url)
  if (loading) return <p role="status">{ru ? "Загружаем достижения…" : "Loading achievements…"}</p>
  if (!data || error)
    return (
      <p role="alert">
        {ru ? "Не удалось открыть достижения." : "Could not load achievements."}{" "}
        <button className="journey-link" onClick={reload}>
          {ru ? "Повторить" : "Retry"}
        </button>
      </p>
    )
  if (!data.items.length)
    return (
      <p role="status">
        {ru
          ? "Здесь пока нет достижений. Попробуйте другие фильтры."
          : "No achievements here yet. Try another filter."}
      </p>
    )
  const groups = new Map<string, Item[]>()
  for (const item of data.items) {
    const key = series && !item.secret ? item.series + "-" + item.hero_id : item.id
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(item)
  }
  const pages = Math.ceil(data.total / data.limit)
  return (
    <>
      <div className="journey-pair">
        <p role="status">
          {ru ? "Найдено" : "Results"} · {data.total}
        </p>
        <small>
          {page} / {pages}
        </small>
      </div>
      <div className="journey-grid">
        {Array.from(groups.entries(), ([id, items]) => {
          if (items.length === 1) return <ItemLine item={items[0]} key={id} />
          const current = items.find((i) => !i.earned) || items[items.length - 1]
          return (
            <details className="journey-series" key={id}>
              <summary>
                <Medal item={current} />
                <span>
                  <small>
                    {ru ? "Серия" : "Series"} · {items.filter((i) => i.earned).length} /{" "}
                    {items.length} {ru ? "на странице" : "on this page"}
                  </small>
                  <strong>{current.title[lang]}</strong>
                  <span>{current.description[lang]}</span>
                  <Meter label={current.title[lang]} value={current.current} max={current.target} />
                  <span>
                    {current.current} / {current.target}
                  </span>
                </span>
                <Icon name="chevron-down" size={18} />
              </summary>
              {items.map((i) => (
                <ItemLine item={i} key={i.id} compact />
              ))}
            </details>
          )
        })}
      </div>
      {pages > 1 && (
        <div className="journey-actions journey-pages">
          <button className="journey-btn" disabled={page <= 1} onClick={() => move(page - 1)}>
            {ru ? "Назад" : "Back"}
          </button>
          <span>
            {page} / {pages}
          </span>
          <button className="journey-btn" disabled={page >= pages} onClick={() => move(page + 1)}>
            {ru ? "Далее" : "Next"}
          </button>
        </div>
      )}
    </>
  )
}

export function Catalog({
  heroId,
  reward = false,
  history = false,
}: {
  heroId?: number
  reward?: boolean
  history?: boolean
}) {
  const { ru, lang, data } = useJourney()
  const [page, setPage] = useState(1)
  const initial = {
    category: "",
    hero_id: heroId ? String(heroId) : "",
    status: history ? "earned" : reward ? "reward" : "",
    rarity: "",
    sort: history || reward ? "recent" : "series",
  }
  const [filters, setFilters] = useState(initial)
  const [q, setQ] = useState("")
  const [search, setSearch] = useState("")
  const top = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (search === q.trim()) return
    const timer = setTimeout(() => {
      setSearch(q.trim())
      setPage(1)
    }, 300)
    return () => clearTimeout(timer)
  }, [q, search])
  const params = new URLSearchParams({ page: String(page), limit: "24" })
  Object.entries({ ...filters, q: search }).forEach(([key, value]) => {
    if (value) params.set(key, value)
  })
  const choices = (map: Record<string, [string, string]>) =>
    Object.entries(map).map(([v, names]) => (
      <option key={v} value={v}>
        {names[ru ? 0 : 1]}
      </option>
    ))
  const choice = (key: keyof typeof filters, label: string, options: React.ReactNode) => (
    <select
      aria-label={label}
      value={filters[key]}
      onChange={(event) => {
        setFilters({ ...filters, [key]: event.target.value })
        setPage(1)
      }}
    >
      {key !== "sort" && <option value="">{label}</option>}
      {options}
    </select>
  )
  const url = "/api/journey/achievements?" + params.toString()
  return (
    <div ref={top} tabIndex={-1} className="journey-catalog">
      {(history || reward) && (
        <Header>
          {history
            ? ru
              ? "История достижений"
              : "Achievement history"
            : ru
              ? "Мои награды"
              : "My rewards"}
        </Header>
      )}
      {!history && (
        <div className="journey-filters">
          <input
            type="search"
            value={q}
            placeholder={ru ? "Поиск достижений" : "Find achievements"}
            aria-label={ru ? "Поиск достижений" : "Search achievements"}
            onChange={(e) => setQ(e.target.value)}
            maxLength={70}
          />
          {choice("category", ru ? "Все категории" : "All categories", choices(categories))}
          {choice(
            "hero_id",
            ru ? "Все герои" : "All heroes",
            data.heroes.map((h) => (
              <option value={h.hero_id} key={h.hero_id}>
                {h.name[lang]}
              </option>
            )),
          )}
          {choice("rarity", ru ? "Любая редкость" : "All rarities", choices(rarities))}
          {!reward &&
            choice(
              "status",
              ru ? "Все статусы" : "Any status",
              choices({
                earned: ["Получены", "Earned"],
                locked: ["Не получены", "Locked"],
                near: ["Почти готово", "Close"],
                favorite: ["Избранные", "Favorites"],
                secret: ["Секретные", "Secret"],
                archived: ["В архиве", "Archived"],
                unavailable: ["Недоступные", "Unavailable"],
              }),
            )}
          {choice(
            "sort",
            ru ? "Сортировка" : "Sort order",
            choices({
              series: ["По сериям", "By series"],
              near: ["Ближайшие", "Nearest"],
              recent: ["Недавние", "Recent"],
              rarity: ["По редкости", "By rarity"],
            }),
          )}
          <button
            className="journey-link"
            onClick={() => {
              setFilters({ ...initial, hero_id: "" })
              setQ("")
              setSearch("")
              setPage(1)
            }}
          >
            {ru ? "Сбросить" : "Reset"}
          </button>
        </div>
      )}
      <Results
        key={url + (filters.status === "favorite" ? data.favorites.join() : "")}
        url={url}
        page={page}
        series={filters.sort === "series"}
        move={(next) => {
          setPage(next)
          top.current?.focus()
          top.current?.scrollIntoView?.({ block: "start" })
        }}
      />
    </div>
  )
}
