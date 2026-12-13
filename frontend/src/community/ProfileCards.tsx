import { useState } from "react"
import { useLanguage } from "../i18n"
import Icon from "../icons/Icon"
import type { Card, Inventory } from "../archive/types"
import CardPreview from "../archive/CardPreview"
import { useResource } from "./api"
import { LoadState } from "./Shared"
import type { Profile } from "./types"
import { standard } from "./profile-design"

export default function ProfileCards({
  draft,
  change,
}: {
  draft: Profile
  change: (fields: Partial<Profile>) => void
}) {
  const ru = useLanguage().language === "ru"
  const [offset, setOffset] = useState(0)
  const [query, setQuery] = useState("")
  const [favorites, setFavorites] = useState(false)
  const [search, setSearch] = useState("")
  const inventory = useResource<Inventory>(
    `/api/archive/inventory?scope=REAL&offset=${offset}&q=${encodeURIComponent(query)}&favorites_only=${favorites}`,
  )
  const cards = draft.cards ?? []
  const design = draft.appearance ?? standard
  const remove = (card: Card) => change({ cards: cards.filter((other) => other.id !== card.id) })
  const find = () => {
    setQuery(search.trim())
    setOffset(0)
  }
  return (
    <>
      <h2>
        {ru ? "Витрина карточек" : "Card showcase"} · {cards.length}/3
      </h2>
      <label className="community-check">
        <input
          type="checkbox"
          checked={!!draft.show_cards}
          onChange={(event) => change({ show_cards: event.target.checked })}
        />
        {ru ? "Показывать карты гостям" : "Show cards to visitors"}
      </label>
      <small>
        {ru
          ? "Общая витрина с коллекцией. Первую карту можно поставить на обложку или аватар."
          : "Shared with your collection. Use the first card as your cover or avatar."}
      </small>
      <ol className="profile-module-order">
        {cards.map((card, i) => (
          <li key={card.id}>
            <span>
              {i + 1} · {card.title} / {card.rank}
            </span>
            <button
              type="button"
              disabled={!i}
              aria-label={`${ru ? "Поднять" : "Move up"} ${card.title}`}
              onClick={() => {
                const next = cards.slice()
                next.splice(i, 1)
                next.splice(i - 1, 0, card)
                change({ cards: next })
              }}
            >
              <Icon name="arrow-up" size={16} />
            </button>
            <button
              type="button"
              aria-label={`${ru ? "Убрать" : "Unpin"} ${card.title}`}
              onClick={() => remove(card)}
            >
              <Icon name="x" size={16} />
            </button>
          </li>
        ))}
      </ol>
      <div className="studio-row">
        {(["fan", "row", "focus"] as const).map((gallery, i) => (
          <button
            type="button"
            className="dc-ghost"
            key={gallery}
            aria-pressed={design.gallery === gallery}
            onClick={() => change({ appearance: { ...design, gallery } })}
          >
            {(ru ? ["Веер", "В ряд", "Акцент"] : ["Fan", "Row", "Focus"])[i]}
          </button>
        ))}
      </div>
      <div className="studio-row">
        <input
          type="search"
          maxLength={80}
          aria-label={ru ? "Название карты" : "Card title"}
          placeholder={ru ? "Название карты" : "Card title"}
          value={search}
          onChange={(e) => {
            setSearch(e.target.value)
            if (!e.target.value) {
              setQuery("")
              setOffset(0)
            }
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault()
              find()
            }
          }}
        />
        <button
          type="button"
          aria-label={ru ? "Найти" : "Search"}
          className="dc-ghost"
          onClick={find}
        >
          <Icon name="search" size={16} />
        </button>
        <button
          type="button"
          aria-label={ru ? "Только избранное" : "Favorites only"}
          className="dc-ghost"
          aria-pressed={favorites}
          onClick={() => {
            setFavorites(!favorites)
            setOffset(0)
          }}
        >
          <Icon name="star" size={16} />
        </button>
      </div>
      {!inventory.data ? (
        <LoadState error={inventory.error} retry={inventory.reload} />
      ) : (
        <>
          {!inventory.data.items.length && (
            <p>
              {query || favorites || offset
                ? ru
                  ? "Нет подходящих карт."
                  : "No matches."
                : ru
                  ? "Откройте первый пак в коллекции, чтобы добавить карты."
                  : "Open your first pack in Collection to add cards."}
            </p>
          )}
          <div className="profile-picks">
            {inventory.data.items.map(({ card }) => {
              const pinned = cards.find((item) => item.id === card.id)
              return (
                <button
                  type="button"
                  key={card.id}
                  aria-pressed={!!pinned}
                  disabled={!pinned && cards.length >= 3}
                  aria-label={`${card.title} · ${card.hero_name} · ${card.rank}`}
                  onClick={() => (pinned ? remove(pinned) : change({ cards: [...cards, card] }))}
                >
                  <CardPreview card={card} />
                  {pinned && <Icon name="check" />}
                </button>
              )
            })}
          </div>
          {(offset > 0 || inventory.data.total > 18) && (
            <div className="studio-row">
              <button
                type="button"
                className="dc-ghost"
                disabled={!offset}
                onClick={() => setOffset(offset - 18)}
              >
                {ru ? "Назад" : "Back"}
              </button>
              <span>
                {Math.floor(offset / 18) + 1} / {Math.ceil(inventory.data.total / 18)}
              </span>
              <button
                type="button"
                className="dc-ghost"
                disabled={offset + 18 >= inventory.data.total}
                onClick={() => setOffset(offset + 18)}
              >
                {ru ? "Далее" : "Next"}
              </button>
            </div>
          )}
        </>
      )}
    </>
  )
}
