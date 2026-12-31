import type { ProfileDesign } from "./types"
import { locations, standard } from "./profile-design"

export type Standing = {
  rank: number
  slug: string
  display_name: string
  avatar_url: string | null
  score: number
  level: number
  contracts_completed: number
  verified_xp: number
  appearance?: ProfileDesign
  cover_url?: string | null
  title?: { ru: string; en: string } | null
  headline?: string
  badges?: string[]
}
export type Scope = "all_time" | "today" | "rare" | "mastery"
export type Place = {
  row: Standing | null
  reason: "PRIVATE_PROFILE" | "NO_SCORE" | null
  above?: Standing | null
  below?: Standing | null
  to_pass?: number | null
  milestone?: { rank: number; score: number; to_pass: number } | null
  best_observed?: { rank: number; observed_at: string } | null
}
export type Board = {
  rows: Standing[]
  leaders?: Standing[]
  total: number
  generated_at: string
  reset_at: string | null
  me?: Place
}

export function cover(row: Standing) {
  const type = row.appearance?.cover ?? standard.cover
  if (type === "plain") return
  if (type === "upload" || type === "card") return row.cover_url ?? undefined
  return "/static/assets/city/" + locations[type]
}
export function inscription(row: Standing, ru: boolean) {
  return (
    row.title?.[ru ? "ru" : "en"] ||
    row.headline ||
    (row.badges?.includes("STREAMER") ? (ru ? "Стример" : "Streamer") : undefined)
  )
}
export function boardCopy(ru: boolean, scope: Scope, locale: string) {
  const names = {
    all_time: ru ? "Всё время" : "All time",
    today: ru ? "Сегодня" : "Today",
    rare: ru ? "Редкие дела" : "Rare cases",
    mastery: ru ? "Мастерство" : "Mastery",
  }
  const rules = {
    all_time: ru
      ? "Учитывается XP за подтверждённые контракты. Общий опыт в профиле может отличаться."
      : "Verified contract XP only. Total experience in a profile may differ.",
    today: ru
      ? "Учитывается XP за подтверждённые контракты с 00:00 UTC."
      : "Verified contract XP since 00:00 UTC.",
    rare: ru
      ? "Редкое дело даёт 1 очко, эпическое — 2."
      : "Rare case: 1 point. Epic case: 2 points.",
    mastery: ru
      ? "Сложный контракт даёт 1 очко, экстремальный — 2."
      : "Hard contract: 1 point. Extreme contract: 2 points.",
  }
  const xp = scope === "today" || scope === "all_time"
  const unit = xp ? "XP" : ru ? "очк." : "pts"
  const label = xp
    ? scope === "today"
      ? ru
        ? "XP сегодня"
        : "XP today"
      : ru
        ? "XP рейтинга"
        : "Leaderboard XP"
    : ru
      ? "Очки"
      : "Points"
  return {
    names,
    rule: rules[scope],
    label,
    ru,
    locale,
    scope,
    number: (n: number) => n.toLocaleString(locale),
    score: (n: number) => n.toLocaleString(locale) + " " + unit,
  }
}
export type BoardCopy = ReturnType<typeof boardCopy>
