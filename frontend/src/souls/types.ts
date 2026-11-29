import type { Card, Rank, Receipt } from "../archive/types"

export const SOULS = "/api/archive/souls"
export const SOULS_ADMIN = "/api/owner/archive/souls"

export type Wallet = {
  balance: number
  debt: number
  policy_version: string
  case_reward: number
  reward_today: boolean
  envelope_available?: boolean
  features: { extraction: boolean; envelopes: boolean; rewards: boolean }
}

export type LedgerEntry = {
  id: string
  kind: string
  delta: number
  balance_after: number
  created_at: string
  policy_version: string
  source_id: string
  data: { ranks?: Record<string, number>; reason?: string }
  user_id?: string
}
export type LedgerPage = { items: LedgerEntry[]; has_more: boolean }
export type CollectionSouls = {
  total: number
  owned: number
  published_owned: number
  duplicates: number
  extractable: number
  potential: number
  extraction_enabled: boolean
  ranks: Record<string, { owned: number; total: number }>
  designs: Record<string, { count: number; amount: number; common: number; common_amount: number }>
}
export type Selection = {
  design_id?: string
  item_id?: string
  quantity?: number
  include_rare: boolean
  exclude_design_ids?: string[]
}
export type ExtractPreview = {
  quote: string
  count: number
  design_count: number
  remaining: number
  amount: number
  balance: number
  balance_after: number
  debt_after: number
  rare: { title: string; rank: Rank; count: number }[]
}
export type ExtractionCopy = {
  id: string
  rank: Rank
  rare: boolean
  issued_at: string
  amount: number
}
export type Copies = { items: ExtractionCopy[]; total: number; limit: number; common_limit: number }
export type ExtractReceipt = Receipt & {
  count: number
  designs: { card: Card; rank: Rank }[]
  ranks: Record<string, number>
}
export type Envelope = {
  price: number
  policy_revision: number
  pack_version: string | null
  claim_day: string
  next_reset_at: string
  available: boolean
  balance: number
  reason: string | null
  operation_id: string | null
  request_key: string | null
}
export type EnvelopeRequest = {
  request_key: string
  expected_price: number
  policy_revision: number
  pack_version: string
  claim_day: string
}

const errors: Record<string, [string, string]> = {
  SOUL_EXTRACTION_DISABLED: [
    "Извлечение временно закрыто.",
    "Extraction is temporarily unavailable.",
  ],
  SOUL_NO_DUPLICATES: ["Нет подходящих дубликатов.", "There are no eligible duplicates."],
  SOUL_COPIES_CHANGED: [
    "Состав коллекции изменился. Проверь выбор.",
    "Your collection changed. Review your selection.",
  ],
  SOUL_PREVIEW_CHANGED: [
    "Расчёт устарел. Рассчитай извлечение ещё раз.",
    "This quote expired. Request a new preview.",
  ],
  SOUL_BALANCE_LIMIT: ["Достигнут предел баланса.", "Your wallet has reached its balance limit."],
  SOUL_POLICY_CHANGED: [
    "Правила изменились. Обнови данные.",
    "The policy changed. Refresh the page data.",
  ],
  SOUL_DAILY_REQUIRED: ["Сначала получи бесплатный конверт.", "Claim the free envelope first."],
  SOUL_DAILY_LIMIT: [
    "Дополнительный конверт на сегодня уже получен.",
    "You already have today's extra envelope.",
  ],
  SOUL_ENVELOPE_DISABLED: ["Покупка временно закрыта.", "Purchases are temporarily unavailable."],
  SOUL_INSUFFICIENT_BALANCE: ["Не хватает душ.", "You need more Souls."],
  SOUL_PACK_CHANGED: [
    "Состав конверта изменился. Обнови статус.",
    "The envelope changed. Refresh its status.",
  ],
  SOUL_POOL_UNAVAILABLE: [
    "Карточки для конверта сейчас недоступны.",
    "The envelope's drawings are currently unavailable.",
  ],
  SOUL_OFFER_EXPIRED: [
    "Наступили новые сутки UTC. Обнови статус.",
    "A new UTC day started. Refresh the offer.",
  ],
  SOUL_REWARD_ALREADY_CORRECTED: [
    "Награда уже скорректирована.",
    "The reward was already corrected.",
  ],
}

export function soulError(reason: unknown, ru: boolean) {
  const message = (reason as Error).message
  return errors[message]?.[ru ? 0 : 1] || message
}

export function entryLabel(kind: string, ru: boolean) {
  switch (kind) {
    case "EXTRACTION":
      return ru ? "Извлечение душ" : "Soul extraction"
    case "ENVELOPE":
      return ru ? "Дополнительный конверт" : "Extra envelope"
    case "CASE_REWARD":
      return ru ? "Первое успешное дело суток" : "First successful case of the day"
    case "CASE_CORRECTION":
      return ru ? "Корректировка награды за дело" : "Case reward correction"
    default:
      return kind
  }
}
