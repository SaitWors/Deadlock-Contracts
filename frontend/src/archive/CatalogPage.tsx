import CardFilters, { useCardFilters } from "./CardFilters"
import { useResource } from "../community/api"
import { useLanguage } from "../i18n"
import { Pager } from "./ArchivePage"
import CardSurface from "./CardSurface"
import type { Card, Meta } from "./types"

type Catalog = { items: { card: Card; quantity: number }[]; total: number }

export default function CatalogPage({ meta }: { meta: Meta }) {
  const { language } = useLanguage()
  const ru = language === "ru"
  const filters = useCardFilters()
  const { hero, rank, search, winter, offset, setOffset } = filters
  const params = new URLSearchParams({ offset: String(offset), hero, q: search })
  if (rank) params.set("rank", rank)
  if (winter) params.set("winter", "true")
  const catalog = useResource<Catalog>(`/api/archive/catalog?${params}`)
  const foundLabel = ru ? "Найдено карточек" : "Cards found"

  return (
    <section className="archive-collection archive-catalog">
      <CardFilters mode="catalog" meta={meta} filters={filters} />
      {catalog.error && (
        <p role="alert">
          {catalog.error} <button onClick={catalog.reload}>{ru ? "Повторить" : "Retry"}</button>
        </p>
      )}
      {catalog.loading && <p role="status">{ru ? "Загружаем…" : "Loading…"}</p>}
      {!catalog.loading && catalog.data && (
        <>
          <p>{`${foundLabel}: ${catalog.data.total}`}</p>
          {catalog.data.total === 0 && (
            <div className="archive-empty">
              <h3>{ru ? "Нет подходящих карточек" : "No matching cards"}</h3>
              <p>{ru ? "Попробуй изменить фильтры." : "Try changing the filters."}</p>
            </div>
          )}
          <div className="archive-grid">
            {catalog.data.items.map(({ card, quantity }) => {
              const owned = quantity > 0
              const ownedLabel = ru ? "В коллекции" : "Owned"
              const missingLabel = ru ? "Не получена" : "Not owned"
              const label = owned ? `${ownedLabel} · ${quantity}` : missingLabel
              const status = owned ? "PUBLISHED" : undefined
              return (
                <article key={card.id} className="archive-catalog-item" data-owned={owned}>
                  <CardSurface card={card} />
                  <h3 className="archive-item-title">{card.title}</h3>
                  <span className="archive-status" data-status={status}>
                    {label}
                  </span>
                </article>
              )
            })}
          </div>
          <Pager offset={offset} total={catalog.data.total} size={18} setOffset={setOffset} />
        </>
      )}
    </section>
  )
}
