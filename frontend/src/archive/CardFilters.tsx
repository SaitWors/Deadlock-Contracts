import { useState } from "react"
import { useLanguage } from "../i18n"
import type { Meta } from "./types"

const initial = { hero: "", rank: "", search: "", winter: false }

export function useCardFilters() {
  const [values, setValues] = useState(initial)
  const [query, setQuery] = useState("")
  const [offset, setOffset] = useState(0)
  function apply(change: Partial<typeof initial>) {
    setValues((current) => ({ ...current, ...change }))
    setOffset(0)
  }
  function reset() {
    apply(initial)
    setQuery("")
  }
  return { ...values, query, setQuery, offset, setOffset, apply, reset }
}

export default function CardFilters({
  meta,
  filters,
  mode,
  disabled = false,
}: {
  meta: Meta
  filters: ReturnType<typeof useCardFilters>
  mode: "collection" | "catalog" | "studio"
  disabled?: boolean
}) {
  const ru = useLanguage().language === "ru"
  const { hero, rank, query, setQuery, winter, apply } = filters
  const owned = mode === "collection"
  const subjects = owned ? meta.heroes : [...meta.heroes, ...(meta.bases || [])]
  return (
    <>
      <form
        className="archive-filters"
        onSubmit={(event) => {
          event.preventDefault()
          apply({ search: query })
        }}
      >
        <label>
          {ru ? "Герой" : "Hero"}
          <select
            value={hero}
            disabled={disabled}
            onChange={(event) => apply({ hero: event.target.value })}
          >
            <option value="">{ru ? "Все герои" : "All heroes"}</option>
            {subjects.map((item) => (
              <option key={item.key} value={item.key}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          {ru ? "Ранг" : "Rank"}
          <select
            value={rank}
            disabled={disabled}
            onChange={(event) => apply({ rank: event.target.value })}
          >
            <option value="">{ru ? "Все ранги" : "All ranks"}</option>
            {meta.ranks.map((item) => (
              <option key={item}>{item}</option>
            ))}
          </select>
        </label>
        <label>
          {owned ? (ru ? "Название" : "Title") : ru ? "Название или автор" : "Title or artist"}
          <input
            value={query}
            disabled={disabled}
            maxLength={80}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <button type="submit" disabled={disabled}>
          {ru ? "Найти" : "Search"}
        </button>
      </form>
      {mode !== "studio" && (
        <label className="archive-check">
          <input
            type="checkbox"
            checked={winter}
            onChange={(event) => apply({ winter: event.target.checked })}
          />
          {ru ? "Только Winter 2026" : "Winter 2026 only"}
        </label>
      )}
    </>
  )
}
