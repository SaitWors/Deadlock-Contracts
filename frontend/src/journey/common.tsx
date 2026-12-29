import { createContext, useContext, type ReactNode } from "react"
import Icon from "../icons/Icon"
import { useLanguage } from "../i18n"
import Medal from "./Medal"
import type { Changes, Item, Section, Summary } from "./types"

export const JourneyContext = createContext<{
  data: Summary
  open: (item: Item) => void
  go: (section: Section, heroId?: number) => void
  profile: () => void
  save: (changes: Changes) => Promise<boolean>
  busy: boolean
  error: string
} | null>(null)

export function useJourney() {
  const { language: lang, locale } = useLanguage()
  const context = useContext(JourneyContext)
  if (!context) throw new Error("Missing Journey provider")
  return { ...context, lang, locale, ru: lang === "ru" }
}

export const categories: Record<string, [string, string]> = {
  contracts: ["Контракты", "Contracts"],
  collection: ["Коллекция", "Collection"],
  activity: ["Развитие", "Activity"],
  gameplay: ["Матчи", "Matches"],
  community: ["Сообщество", "Community"],
  secret: ["Секретные", "Secrets"],
  legendary: ["Легендарные", "Legends"],
  mastery: ["Мастерство", "Mastery"],
  seasonal: ["События", "Events"],
  bureau: ["Бюро", "Bureau"],
}
export const rarities: Record<string, [string, string]> = {
  common: ["Обычное", "Common"],
  uncommon: ["Необычное", "Uncommon"],
  rare: ["Редкое", "Rare"],
  epic: ["Эпическое", "Epic"],
  legendary: ["Легендарное", "Legendary"],
  mythic: ["Мифическое", "Mythic"],
}
export const rewards: Record<string, [string, string]> = {
  medal: ["Медаль", "Medal"],
  title: ["Титул", "Title"],
  frame: ["Рамка", "Frame"],
  background: ["Фон", "Background"],
}

export function Header({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <header className="journey-heading">
      <h2>{children}</h2>
      {action}
    </header>
  )
}
export function Jump({ to, children }: { to: Section; children: ReactNode }) {
  const { go } = useJourney()
  return (
    <button className="journey-link" onClick={() => go(to)}>
      {children}
      <Icon name="chevron-right" size={16} />
    </button>
  )
}
export function DateLabel({ at }: { at: string }) {
  const { locale } = useJourney()
  return (
    <time dateTime={at}>
      {new Date(at).toLocaleDateString(locale, {
        day: "numeric",
        month: "short",
        year: "numeric",
        timeZone: "UTC",
      })}
    </time>
  )
}
export function Meter({ label, value, max }: { label: string; value: number; max: number }) {
  return (
    <progress
      className="journey-meter"
      aria-label={label}
      max={Math.max(max, 1)}
      value={Math.max(value, 0)}
    />
  )
}
export function Portrait({ id }: { id: number }) {
  return (
    <img
      className="journey-portrait"
      src={`/static/assets/heroes/${id}.webp`}
      alt=""
      loading="lazy"
      width={52}
      height={52}
    />
  )
}
export function ItemLine({ item, compact = false }: { item: Item; compact?: boolean }) {
  const { lang, ru, locale, data, open } = useJourney()
  const hidden = item.secret && !item.earned
  const locked = !item.earned
  const label = item.title[lang]
  const capped = hidden || item.archived || !item.enabled
  const remaining = Math.max(0, item.target - item.current)
  return (
    <button className="journey-item" data-locked={locked} onClick={() => open(item)}>
      <Medal item={item} />
      <span>
        <small>
          {hidden ? (ru ? "Секретное" : "Secret") : rarities[item.rarity]?.[ru ? 0 : 1]}
          {data.favorites.includes(item.id) && <Icon name="star" size={14} />}
        </small>
        <strong>{label}</strong>
        {!compact && !hidden && <span>{item.description[lang]}</span>}
        {!capped && locked && <Meter label={label} value={item.current} max={item.target} />}
        <span>
          {item.earned_at ? (
            <>
              <Icon name="check" size={14} /> <DateLabel at={item.earned_at} />
            </>
          ) : item.archived ? (
            ru ? (
              "В архиве"
            ) : (
              "Archived"
            )
          ) : !item.enabled ? (
            ru ? (
              "Недоступно"
            ) : (
              "Unavailable"
            )
          ) : hidden ? (
            ru ? (
              "Под печатью"
            ) : (
              "Sealed"
            )
          ) : (
            <>
              {item.current.toLocaleString(locale)} / {item.target.toLocaleString(locale)}
              {remaining > 0 &&
                item.current > 0 &&
                ` · ${ru ? "Осталось" : "Left"} ${remaining.toLocaleString(locale)}`}
            </>
          )}
        </span>
      </span>
    </button>
  )
}
