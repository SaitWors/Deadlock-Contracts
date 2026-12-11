import Icon from "../icons/Icon"
import { lazy, Suspense, useEffect, useState } from "react"
import { request, useResource } from "../community/api"
import { useLanguage } from "../i18n"
import { Pager } from "./ArchivePage"
import CardSurface from "./CardSurface"
import { FavoriteButton, FavoriteError, type FavoriteControls } from "./favorites"
import {
  RANKS,
  type Card,
  type EconomyScope,
  type Inventory,
  type Meta,
  type Receipt,
  type Showcase,
} from "./types"
import PackReveal from "./PackReveal"
import { SOULS, type CollectionSouls } from "../souls/types"
import soulIcon from "../souls/souls.png"

const ExtractDialog = lazy(() => import("../souls/ExtractDialog"))

export default function CollectionPage({
  csrf,
  meta,
  revision,
  favorites,
  scope,
  focusDuplicates = 0,
  onExtracted,
}: {
  csrf: string
  meta: Meta
  revision: number
  favorites: FavoriteControls
  scope: EconomyScope
  focusDuplicates?: number
  onExtracted?: () => void
}) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const [hero, setHero] = useState("")
  const [rank, setRank] = useState("")
  const [winter, setWinter] = useState(false)
  const [q, setQ] = useState("")
  const [search, setSearch] = useState("")
  const [offset, setOffset] = useState(0)
  const [favoritesOnly, setFavoritesOnly] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const [visible, setVisible] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const [historyOffset, setHistoryOffset] = useState(0)
  const [receipt, setReceipt] = useState<Receipt | null>(null)
  const [duplicatesOnly, setDuplicatesOnly] = useState(Boolean(focusDuplicates))
  const [extract, setExtract] = useState<{ card: Card | null; count: number } | null>(null)
  const [excluded, setExcluded] = useState<string[]>([])
  const souls = useResource<CollectionSouls>(`${SOULS}/collection?refresh=${revision}`)
  const collection =
    scope === "REAL" && typeof souls.data?.published_owned === "number" ? souls.data : null
  useEffect(() => {
    if (focusDuplicates) {
      setDuplicatesOnly(true)
      setOffset(0)
    }
  }, [focusDuplicates])
  const inventory = useResource<Inventory>(
    `/api/archive/inventory?hero=${hero}${rank ? `&rank=${rank}` : ""}&q=${encodeURIComponent(search)}&offset=${offset}&refresh=${revision}&favorites_only=${favoritesOnly}&scope=${scope}&duplicates_only=${duplicatesOnly}&winter=${winter}`,
  )
  const coverage = useResource<{ items: { hero: string; rank: string; count: number }[] }>(
    `/api/archive/inventory/coverage?refresh=${revision}&scope=${scope}`,
  )
  const showcase = useResource<Showcase>("/api/archive/showcase")
  const history = useResource<{ items: Receipt[]; total: number }>(
    `/api/archive/openings?offset=${historyOffset}&refresh=${revision}&scope=${scope}`,
  )
  useEffect(() => {
    if (showcase.data) {
      setSelected(showcase.data.card_ids)
      setVisible(showcase.data.is_public)
    }
  }, [showcase.data])
  useEffect(() => {
    if (!favoritesOnly) return
    setOffset(0)
    inventory.reload()
  }, [favorites.revision])
  const save = async () => {
    if (!showcase.data) return
    setSaving(true)
    setError("")
    setNotice("")
    try {
      const result = await request<Showcase>("/api/archive/showcase", csrf, {
        method: "PUT",
        body: JSON.stringify({
          revision: showcase.data.revision,
          card_ids: selected,
          is_public: visible,
        }),
      })
      showcase.setData(result)
      setNotice(ru ? "Витрина сохранена." : "Showcase saved.")
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setSaving(false)
    }
  }
  const toggle = (id: string) =>
    setSelected((old) =>
      old.includes(id) ? old.filter((value) => value !== id) : old.length < 3 ? [...old, id] : old,
    )
  return (
    <section className="archive-collection">
      <h2>{ru ? "Моя коллекция" : "My collection"}</h2>
      <p>
        {ru
          ? "Твои полученные карточки. Добавляй любимые в избранное и выбирай до трёх для витрины профиля."
          : "Your owned cards. Save your favorites and choose up to three for your profile showcase."}
      </p>
      {(error || inventory.error || showcase.error || history.error || coverage.error) && (
        <p role="alert">
          {error || inventory.error || showcase.error || history.error || coverage.error}
          <button
            onClick={() => {
              setError("")
              inventory.reload()
              showcase.reload()
              history.reload()
              coverage.reload()
            }}
          >
            {ru ? "Обновить" : "Refresh"}
          </button>
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      <FavoriteError controls={favorites} />
      {coverage.data && (
        <div className="archive-collection-overview">
          <div className="archive-collection-count">
            <strong>{coverage.data.items.reduce((total, item) => total + item.count, 0)}</strong>
            <span>
              {ru ? "В твоей коллекции" : "In your collection"}
              <small>{ru ? "уникальных дизайнов" : "unique designs"}</small>
            </span>
          </div>
          {!collection && (
            <div className="archive-rarity-summary">
              {(["S", "SS", "SSS"] as const).map((value) => (
                <span key={value} data-rank={value}>
                  <b>{value}</b>
                  <small>
                    {coverage
                      .data!.items.filter((item) => item.rank === value)
                      .reduce((total, item) => total + item.count, 0)}{" "}
                    {ru ? "шт." : "owned"}
                  </small>
                </span>
              ))}
            </div>
          )}
          {collection && (
            <div>
              <p>
                {ru ? "Опубликованный каталог" : "Published catalogue"} ·{" "}
                {collection.published_owned.toLocaleString(locale)} /{" "}
                {collection.total.toLocaleString(locale)}
              </p>
              <div className="archive-coverage">
                {meta.ranks
                  .filter((rank) => collection.ranks[rank])
                  .map((rank) => (
                    <span key={rank} data-filled={collection.ranks[rank].owned > 0}>
                      {rank}{" "}
                      <b>
                        {collection.ranks[rank].owned} / {collection.ranks[rank].total}
                      </b>
                    </span>
                  ))}
              </div>
              <p>
                {ru ? "Лишних экземпляров" : "Extra copies"} ·{" "}
                {collection.duplicates.toLocaleString(locale)}
              </p>
              {collection.extraction_enabled && (
                <p className="souls-balance">
                  <img src={soulIcon} alt="" width="14" height="25" />
                  {ru ? "Доступно для извлечения" : "Available to extract"} ·{" "}
                  {collection.extractable.toLocaleString(locale)} / +
                  {collection.potential.toLocaleString(locale)} {ru ? "душ" : "Souls"}
                </p>
              )}
            </div>
          )}
        </div>
      )}
      {scope === "REAL" && (
        <details className="archive-panel archive-showcase-settings">
          <summary>
            <Icon name="images" size={20} />
            <span>
              {ru
                ? `Витрина профиля: ${selected.length} / 3`
                : `Profile showcase: ${selected.length} / 3`}
            </span>
            <Icon name="chevron-down" size={18} />
          </summary>
          <p>
            {ru
              ? "Отметь до трёх карточек ниже. Они появятся в профиле в порядке выбора."
              : "Select up to three cards below. They appear in the order selected."}
          </p>
          <label className="archive-check">
            <input
              type="checkbox"
              checked={visible}
              disabled={saving}
              onChange={(event) => setVisible(event.target.checked)}
            />
            {ru
              ? "Показывать выбранные карточки в публичном профиле"
              : "Show selected cards on my public profile"}
          </label>
          {visible && !showcase.data?.profile_public && (
            <p>
              {ru
                ? "Сам профиль сейчас закрыт. Его можно открыть в настройках профиля; одна эта галочка не делает профиль публичным."
                : "Your profile is private. Enable its public visibility in profile settings; this checkbox alone does not publish it."}
            </p>
          )}
          <div className="archive-actions">
            <button disabled={saving || !showcase.data} onClick={() => void save()}>
              {ru ? "Сохранить витрину" : "Save showcase"}
            </button>
            <button disabled={saving} onClick={() => setSelected([])}>
              {ru ? "Снять все отметки" : "Clear selection"}
            </button>
          </div>
        </details>
      )}
      <form
        className="archive-filters"
        onSubmit={(event) => {
          event.preventDefault()
          setSearch(q)
          setOffset(0)
        }}
      >
        <label>
          {ru ? "Герой" : "Hero"}
          <select
            value={hero}
            onChange={(event) => {
              setHero(event.target.value)
              setOffset(0)
            }}
          >
            <option value="">{ru ? "Все герои" : "All heroes"}</option>
            {meta.heroes.map((h) => (
              <option key={h.key} value={h.key}>
                {h.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          {ru ? "Ранг" : "Rank"}
          <select
            value={rank}
            onChange={(event) => {
              setRank(event.target.value)
              setOffset(0)
            }}
          >
            <option value="">{ru ? "Все ранги" : "All ranks"}</option>
            {meta.ranks.map((r) => (
              <option key={r}>{r}</option>
            ))}
          </select>
        </label>
        <label>
          {ru ? "Название" : "Title"}
          <input value={q} maxLength={80} onChange={(event) => setQ(event.target.value)} />
        </label>
        <button>{ru ? "Найти" : "Search"}</button>
      </form>
      <label className="archive-check">
        <input
          type="checkbox"
          checked={winter}
          onChange={(event) => {
            setWinter(event.target.checked)
            setOffset(0)
          }}
        />
        {ru ? "Только Winter 2026" : "Winter 2026 only"}
      </label>
      <label className="archive-check">
        <input
          name="favorites_only"
          type="checkbox"
          checked={favoritesOnly}
          onChange={(event) => {
            setFavoritesOnly(event.target.checked)
            setOffset(0)
          }}
        />
        {ru ? "Только избранное" : "Favorites only"}
      </label>
      {scope === "REAL" && (
        <div className="archive-actions">
          <label className="archive-check">
            <input
              type="checkbox"
              checked={duplicatesOnly}
              onChange={(event) => {
                setDuplicatesOnly(event.target.checked)
                setOffset(0)
              }}
            />
            {ru ? "Дубликаты" : "Duplicates"}
          </label>
          {collection?.extraction_enabled && collection.extractable > 0 && (
            <button
              type="button"
              onClick={() => setExtract({ card: null, count: collection.extractable })}
            >
              {ru ? "Извлечь души из дубликатов" : "Extract Souls from duplicates"}
            </button>
          )}
          {excluded.length > 0 && (
            <button type="button" onClick={() => setExcluded([])}>
              {ru ? "Снять исключения" : "Clear exclusions"} · {excluded.length}
            </button>
          )}
        </div>
      )}
      {hero && (
        <>
          <p>
            {ru
              ? "Ранги этого героя в твоей коллекции. Ноль означает, что ранг ещё не собран."
              : "Ranks owned for this hero. Zero means the rank is still missing."}
          </p>
          <div className="archive-coverage">
            {RANKS.map((r) => {
              const count =
                coverage.data?.items.find((item) => item.hero === hero && item.rank === r)?.count ||
                0
              return (
                <span key={r} data-filled={!!count}>
                  {r}
                  <b>{count}</b>
                </span>
              )
            })}
          </div>
        </>
      )}
      {inventory.loading && (
        <p role="status">{ru ? "Загрузка коллекции…" : "Loading collection…"}</p>
      )}
      {inventory.data?.total === 0 && (
        <div className="archive-empty">
          <Icon name="layers" size={30} />
          <h3>{ru ? "Место для новой истории" : "Room for a new story"}</h3>
          <p>
            {duplicatesOnly
              ? ru
                ? "Подходящих дубликатов пока нет."
                : "No matching duplicates yet."
              : favoritesOnly
                ? ru
                  ? "В избранном пока нет подходящих карточек. Отметь понравившиеся звёздочкой в коллекции или при открытии конверта."
                  : "No matching favorites. Star a card in your collection or while opening an envelope."
                : ru
                  ? "Здесь пока нет карточек. Получи бесплатный ежедневный конверт."
                  : "No matching cards yet. Claim your free daily pack."}
          </p>
        </div>
      )}
      <div className="archive-grid">
        {inventory.data?.items.map((item) => {
          const extras = collection?.designs[item.card.id]
          return (
            <article
              key={item.card.id}
              className="archive-collection-item"
              data-selected={selected.includes(item.card.id)}
            >
              <CardSurface card={item.card} />
              <h3 className="archive-item-title">{item.card.title}</h3>
              <p>
                {ru ? "Экземпляров" : "Copies"}: {item.quantity}
                {item.test_count > 0
                  ? ` · ${ru ? "тестовых" : "test copies"}: ${item.test_count}`
                  : ""}
              </p>
              {extras && (
                <div>
                  <p className="souls-balance">
                    <img src={soulIcon} alt="" width="14" height="25" />
                    {extras.count} {ru ? "для извлечения" : "eligible"} · +
                    {extras.amount.toLocaleString(locale)}
                  </p>
                  <div className="archive-actions">
                    <button
                      type="button"
                      onClick={() => setExtract({ card: item.card, count: extras.count })}
                    >
                      {ru ? "Извлечь души" : "Extract Souls"}
                    </button>
                  </div>
                  <label className="archive-check">
                    <input
                      type="checkbox"
                      checked={excluded.includes(item.card.id)}
                      onChange={(event) =>
                        setExcluded((values) =>
                          event.target.checked
                            ? [...values, item.card.id]
                            : values.filter((id) => id !== item.card.id),
                        )
                      }
                    />
                    {ru ? "Пропустить при массовом извлечении" : "Exclude from bulk extraction"}
                  </label>
                </div>
              )}
              <FavoriteButton controls={favorites} cardId={item.card.id} />
              {scope === "REAL" && (
                <label className="archive-check">
                  <input
                    type="checkbox"
                    checked={selected.includes(item.card.id)}
                    disabled={saving || (!selected.includes(item.card.id) && selected.length >= 3)}
                    onChange={() => toggle(item.card.id)}
                  />
                  {ru ? "В витрину профиля" : "Feature on profile"}
                </label>
              )}
            </article>
          )
        })}
      </div>
      {extract && (
        <Suspense fallback={<p role="status">{ru ? "Загрузка…" : "Loading…"}</p>}>
          <ExtractDialog
            card={extract.card}
            maxCount={extract.count}
            exclusions={excluded}
            csrf={csrf}
            close={() => setExtract(null)}
            onDone={() => {
              setOffset(0)
              onExtracted?.()
            }}
          />
        </Suspense>
      )}
      {inventory.data && (
        <Pager offset={offset} total={inventory.data.total} size={18} setOffset={setOffset} />
      )}
      <details className="archive-opening-history">
        <summary>{ru ? "История открытий и выдачи" : "Opening & grant history"}</summary>
        {history.data?.items.map((item) => (
          <button key={item.id} onClick={() => setReceipt({ ...item, scope: item.scope ?? scope })}>
            {item.pack?.title || (ru ? "Выдача карточек" : "Card delivery")} ·{" "}
            {new Date(item.created_at).toLocaleString()} · {item.items.length}{" "}
            {ru ? "карточек" : "cards"}
          </button>
        ))}
        {history.data?.total === 0 && <p>{ru ? "Получений пока нет." : "No deliveries yet."}</p>}
        {history.data && (
          <Pager
            offset={historyOffset}
            total={history.data.total}
            size={10}
            setOffset={setHistoryOffset}
          />
        )}
        {receipt && (
          <div>
            <PackReveal key={receipt.id} receipt={receipt} favorites={favorites} />
            <button onClick={() => setReceipt(null)}>{ru ? "Закрыть" : "Close"}</button>
          </div>
        )}
      </details>
    </section>
  )
}
