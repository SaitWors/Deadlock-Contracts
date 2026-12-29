export type Text = Record<"ru" | "en", string>
export type Item = {
  id: string
  title: Text
  description: Text
  category: string
  series: string
  source: string
  rarity: string
  icon: string
  hero_id: number | null
  current: number
  target: number
  earned: boolean
  earned_at: string | null
  secret: boolean
  archived: boolean
  enabled: boolean
  version: number
  season: string | null
  rewards: string[]
  percent: number | null
}
export type Page = { items: Item[]; total: number; page: number; limit: number }
export type Goal = { metric: string; target: number; current: number; complete: boolean }
export type Hero = {
  hero_id: number
  name: Text
  level: number
  points: number
  next_points: number | null
  contracts: number
  hard: number
  cards: number
  card_total: number
  missing_card: string | null
  wins: number
  matches: number
  best_assists: number | null
  history: { at: string; mode: string; title: string }[]
}
export type Stat = { contracts: number; xp: number; cards: number }
export type Span = "week" | "month" | "year"
export type Best = { id: string; title: Text; value: number; caption?: Text; at: string }
export type Wardrobe = "title" | "frame" | "background"
export type Settings = {
  favorites: string[]
  showcase: string[]
  title_id: string | null
  frame_id: string | null
  background_id: string | null
  publish: boolean
}
export type Changes = Partial<Settings & { goals: Pick<Goal, "metric" | "target">[] }>
export type Summary = Settings & {
  status: "ready" | "pending" | "unavailable" | "untracked"
  updated_at: string | null
  earned: number
  total: number
  nearest: Item[]
  latest: Item[]
  rarest: Item | null
  track: Item[]
  goals: Goal[]
  completed_goals: number
  showcase_items: Item[]
  favorite_items: Item[]
  equipped: Record<Wardrobe, Item | null>
  metrics: Record<string, number>
  profile_public: boolean
  profile_visible: boolean
  heroes: Hero[]
  periods: Record<Span, { current: Stat; previous: Stat }>
  records: Best[]
  record_history: Best[]
  calendar: (Stat & { date: string })[]
  levels: { level: number; at: string }[]
  progression: { level: number; total_xp: number; progress_pct: number; xp_to_next: number }
  pending: boolean
  verified_matches: number
}
export type Section =
  | "overview"
  | "path"
  | "catalog"
  | "mastery"
  | "goals"
  | "records"
  | "history"
  | "rewards"
  | "analysis"
