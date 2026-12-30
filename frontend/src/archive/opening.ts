import { createContext } from "react"
import type { Pack, Receipt } from "./types"

export const PackRoom = createContext<{ account: string; collection: () => void } | null>(null)

// The skin only selects presentation. Entitlements and draws always come from the receipt.
export function sleeve(kind?: Pack["kind"]) {
  switch (kind) {
    case "SPECIAL_FOLDER":
      return "brass"
    case "WINTER_RITUAL":
      return "winter"
    default:
      return "night"
  }
}

type Bookmark = { id: string; seen: string[]; opened: boolean; total: number }
export const bookmarkKey = (account: string) => "dc-openings:" + account
export function bookmarks(account: string): Bookmark[] {
  try {
    const data = JSON.parse(localStorage.getItem(bookmarkKey(account)) || "[]")
    if (Array.isArray(data))
      return data.filter(
        (entry) =>
          entry &&
          typeof entry.id === "string" &&
          Array.isArray(entry.seen) &&
          entry.seen.every((id: unknown) => typeof id === "string") &&
          Number.isInteger(entry.total) &&
          entry.total > 0,
      )
  } catch {
    // No browser storage required to read a server receipt.
  }
  return []
}

// A bookmark can only reveal existing items. Never persist artwork or a claim payload here.
export function remember(account: string, receipt: Receipt, seen: string[], opened: boolean) {
  if (!account || !receipt.items.length) return
  const list = bookmarks(account)
  const previous = list.find((entry) => entry.id === receipt.id)
  const known = new Set([...seen, ...(previous?.seen ?? [])])
  const entry = {
    id: receipt.id,
    total: receipt.items.length,
    opened: opened || !!previous?.opened,
    seen: receipt.items.map((item) => item.id).filter((id) => known.has(id)),
  }
  try {
    localStorage.setItem(
      bookmarkKey(account),
      JSON.stringify([entry, ...list.filter((item) => item.id !== entry.id)].slice(0, 20)),
    )
  } catch {
    // Current tab can still finish opening without persistence.
  }
}
