import { useRef, useState, type CSSProperties, type ReactNode } from "react"
import { useTilt } from "../motion"
import type { Card } from "../archive/types"
import Icon from "../icons/Icon"
import { ProfilePortrait, ProfileCover } from "./Portrait"
import { moduleOrder, standard } from "./profile-design"
import { BureauEmblem, appearanceOf } from "./BureauIdentity"
import { contractTitle, useLanguage } from "../i18n"
import { Seal } from "./Shared"
import type { Module, Profile } from "./types"
import CardPreview from "../archive/CardPreview"
import Medal from "../journey/Medal"
import "./dossier.css"

export function visibleProfile(profile: Profile): Profile {
  const achievements =
    profile.show_stats && profile.show_achievements
      ? profile.achievements.filter((item) => item.earned)
      : []
  return {
    ...profile,
    looks: undefined,
    available_contracts: undefined,
    pinned_contract_ids: undefined,
    stats: profile.show_stats ? profile.stats : null,
    player: {
      ...profile.player,
      xp: profile.show_stats ? profile.player.xp : null,
      level_xp: profile.show_stats ? profile.player.level_xp : null,
      next_level_xp: profile.show_stats ? profile.player.next_level_xp : null,
    },
    achievements,
    journey:
      profile.is_public && profile.show_stats && profile.show_achievements && profile.show_showcase
        ? profile.journey
        : null,
    featured_achievement: achievements.some((item) => item.id === profile.featured_achievement)
      ? profile.featured_achievement
      : null,
    showcase: profile.show_showcase ? profile.showcase : [],
    cards: profile.show_cards ? profile.cards : [],
    bureau: profile.show_bureau ? profile.bureau : null,
    links: profile.show_links ? profile.links : {},
  }
}
const roleNames: Record<string, [string, string]> = {
  CREATOR: ["Создатель", "Creator"],
  ADMIN: ["Администратор", "Admin"],
  DEVELOPER: ["Разработчик", "Developer"],
  STREAMER: ["Стример", "Streamer"],
  EARLY_TESTER: ["Ранний тестировщик", "Early tester"],
  TESTER: ["Тестировщик", "Tester"],
  CONTRIBUTOR: ["Участник проекта", "Contributor"],
}

const modeNames: Record<string, string> = {
  STANDARD: "Standard",
  RANKED: "Ranked",
  STREET_BRAWL: "Street Brawl",
}

export function dossierMode(mode: string) {
  return modeNames[mode] ?? mode.replace(/_/g, " ")
}

function CardGallery({ cards, style }: { cards: Card[]; style: string }) {
  const { language } = useLanguage()
  const [selected, setSelected] = useState<Card>()
  const dialog = useRef<HTMLDialogElement>(null)
  const tilt = useTilt(14)
  return (
    <>
      <div className="dossier-card-showcase" data-gallery={style}>
        {cards.map((card) => (
          <button
            key={card.id}
            type="button"
            {...tilt}
            aria-label={`${card.hero_name} · ${card.title} · ${card.rank}`}
            onClick={() => {
              setSelected(card)
              dialog.current?.showModal()
            }}
          >
            <CardPreview card={card} />
          </button>
        ))}
      </div>
      <dialog
        className="dossier-art"
        ref={dialog}
        onClose={() => setSelected(undefined)}
        aria-label={selected?.title}
        onClick={(event) => {
          if (event.target === event.currentTarget) dialog.current?.close()
        }}
      >
        <button
          type="button"
          aria-label={language === "ru" ? "Закрыть" : "Close"}
          onClick={() => dialog.current?.close()}
        >
          <Icon name="x" />
        </button>
        {selected && (
          <>
            <CardPreview card={selected} preloadArtwork />
            <strong>
              {selected.hero_name} · {selected.title}
            </strong>
            {selected.artist && <span>{selected.artist}</span>}
            {selected.description && <p>{selected.description}</p>}
          </>
        )}
      </dialog>
    </>
  )
}

export default function DossierView({
  profile,
  toolbar,
  onBureau,
  onCollection,
}: {
  profile: Profile
  toolbar?: ReactNode
  onBureau?: (slug: string) => void
  onCollection?: () => void
}) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const { player, stats, bureau } = profile
  const decoration =
    profile.is_public && profile.show_stats && profile.show_achievements && profile.show_showcase
      ? profile.journey
      : null
  const medals = decoration?.medals ?? []
  const earned = profile.achievements.filter((item) => item.earned)
  const remaining = earned.filter((item) => !medals.some((m) => m.id === item.id))
  const featured = earned.find((item) => item.id === profile.featured_achievement)
  const cards = profile.show_cards || onCollection ? profile.cards : undefined
  const hasCards = Boolean(cards?.length)
  const links = Object.entries(profile.links).filter(([, href]) => /^https:\/\//i.test(href))
  const { level_xp: levelXp, next_level_xp: nextLevelXp } = player
  const order = moduleOrder(profile)
  const design = profile.appearance ?? standard
  const modules: Record<Module, ReactNode> = {
    bio: profile.bio && <p className="dossier-bio">{profile.bio}</p>,
    cards: (hasCards || onCollection) && (
      <section className="dossier-module">
        <header>
          <div>
            <h2>
              <Icon name="layers" />
              {ru ? "Витрина карточек" : "Card showcase"}
            </h2>
            {!profile.show_cards && hasCards && (
              <small>{ru ? "Скрыта от посетителей" : "Hidden from visitors"}</small>
            )}
          </div>
          {onCollection && (
            <button type="button" className="dc-ghost dossier-compact" onClick={onCollection}>
              {ru ? "Коллекция" : "Collection"}
              <Icon name="arrow-up-right" size={14} />
            </button>
          )}
        </header>
        {cards?.length ? (
          <CardGallery cards={cards} style={design.gallery} />
        ) : (
          <p className="dossier-empty">
            {ru
              ? "Закрепите до трёх любимых карточек в редакторе профиля."
              : "Pin up to three favorite cards in the profile editor."}
          </p>
        )}
      </section>
    ),
    contracts: profile.show_showcase && (profile.showcase.length > 0 || onCollection) && (
      <section className="dossier-module">
        <header>
          <h2>
            <Icon name="file-text" />
            {ru ? "Избранные контракты" : "Featured contracts"}
          </h2>
          <span>{profile.showcase.length} / 3</span>
        </header>
        {profile.showcase.length ? (
          <ul className="dossier-cases">
            {profile.showcase.map((item) => (
              <li key={item.id}>
                <div>
                  <h3>{item.title_i18n?.[language] || contractTitle(item.title, language)}</h3>
                  <span>{dossierMode(item.mode)}</span>
                </div>
                <b>+{item.reward_xp.toLocaleString(locale)} XP</b>
              </li>
            ))}
          </ul>
        ) : (
          <p className="dossier-empty">
            {ru ? "Пока нет завершённых контрактов." : "No completed contracts yet."}
          </p>
        )}
      </section>
    ),
    achievements: profile.show_achievements &&
      profile.show_stats &&
      (earned.length > 0 || medals.length > 0 || onCollection) && (
        <section className="dossier-module">
          <header>
            <h2>
              <Icon name="medal" />
              {ru ? "Печати" : "Seals"}
            </h2>
            <span>{remaining.length + medals.length}</span>
          </header>
          {medals.length > 0 && (
            <ul className="dossier-medallions">
              {medals.map((m) => (
                <li key={m.id}>
                  <Medal item={{ ...m, earned: true }} />
                  <span>{m.title[language]}</span>
                </li>
              ))}
            </ul>
          )}
          {remaining.length ? (
            <ul className="dossier-seals">
              {remaining.map((item) => (
                <li key={item.id} title={item.description[language]}>
                  <Seal item={item} />
                  <span>{item.title[language]}</span>
                </li>
              ))}
            </ul>
          ) : medals.length ? null : (
            <p className="dossier-empty">
              {ru ? "Пока нет полученных печатей." : "No seals earned yet."}
            </p>
          )}
        </section>
      ),
    bureau: bureau && (
      <section className="dossier-module">
        <header>
          <h2>
            <Icon name="building-2" />
            {ru ? "Бюро" : "Bureau"}
          </h2>
          <span>
            {bureau.member_count} / {bureau.capacity}
          </span>
        </header>
        <div className={`dossier-bureau accent-${appearanceOf(bureau).accent.toLowerCase()}`}>
          <BureauEmblem item={bureau} />
          <div>
            <h3>{bureau.name}</h3>
            {bureau.tagline && <p>{bureau.tagline}</p>}
          </div>
          {onBureau ? (
            <button
              type="button"
              className="dc-ghost dossier-compact"
              onClick={() => onBureau(bureau.slug)}
            >
              {ru ? "Открыть бюро" : "Open bureau"}
            </button>
          ) : (
            <a className="dc-ghost dossier-compact" href={`/#bureaus/${bureau.slug}`}>
              {ru ? "Открыть бюро" : "Open bureau"}
            </a>
          )}
        </div>
      </section>
    ),
  }

  return (
    <article
      className={`dossier-view theme-${profile.theme.toLowerCase()}`}
      style={{ "--folio-accent": design.accent, "--folio-ink": design.ink } as CSSProperties}
      data-layout={design.layout}
      data-font={design.font}
    >
      <div className="dossier-header" data-medal-frame={decoration?.frame?.rarity}>
        <ProfileCover profile={profile} decoration={decoration?.background} />
        <div className="dossier-identity">
          <ProfilePortrait profile={profile} decoration={decoration?.frame} />
          <div className="dossier-title">
            <h1>{player.display_name}</h1>
            {decoration?.title && (
              <div className="dossier-earned-title">{decoration.title.title[language]}</div>
            )}
            <div className="dossier-handle">
              <span>@{profile.slug}</span>
              {player.badges
                .filter((badge) => badge !== "PLAYER")
                .map((badge) => (
                  <span className="dossier-role" key={badge}>
                    {roleNames[badge]?.[ru ? 0 : 1] ?? badge}
                  </span>
                ))}
            </div>
            {profile.headline && <p>{profile.headline}</p>}
          </div>
          <div className="dossier-level">
            <p>
              {ru ? "Уровень" : "Level"} <strong>{player.level.toLocaleString(locale)}</strong>
            </p>
            {player.xp !== null && levelXp != null && nextLevelXp != null && nextLevelXp > 0 && (
              <>
                <progress
                  value={levelXp}
                  max={nextLevelXp}
                  aria-label={ru ? "Опыт текущего уровня" : "Current level experience"}
                />
                <span>
                  {levelXp.toLocaleString(locale)} / {nextLevelXp.toLocaleString(locale)} XP
                </span>
                <span>
                  {Math.max(0, nextLevelXp - levelXp).toLocaleString(locale)}{" "}
                  {ru ? "XP до следующего уровня" : "XP to next level"}
                </span>
              </>
            )}
          </div>
        </div>
        {toolbar && <div className="dossier-toolbar">{toolbar}</div>}
      </div>
      <div className="dossier-columns" data-empty={!order.some((key) => modules[key]) || undefined}>
        <div className="dossier-main">
          {order
            .filter((key) => modules[key])
            .map((key) => (
              <div key={key} data-showcase={key}>
                {modules[key]}
              </div>
            ))}
        </div>
        {(featured || stats || links.length > 0) && (
          <aside className="dossier-sidebar">
            {featured && (
              <section className="dossier-featured-seal">
                <h2>{ru ? "Главная печать" : "Featured seal"}</h2>
                <div>
                  <Seal item={featured} />
                  <div>
                    <h3>{featured.title[language]}</h3>
                    <p>{featured.description[language]}</p>
                  </div>
                </div>
              </section>
            )}
            {stats && (
              <section>
                <h2>
                  <Icon name="chart-no-axes-column-increasing" />
                  {ru ? "Статистика" : "Stats"}
                </h2>
                <dl>
                  <div>
                    <dt>{ru ? "Контракты завершены" : "Contracts completed"}</dt>
                    <dd>{stats.contracts_completed.toLocaleString(locale)}</dd>
                  </div>
                  {player.xp !== null && (
                    <div>
                      <dt>{ru ? "Всего опыта" : "Total experience"}</dt>
                      <dd>{player.xp.toLocaleString(locale)} XP</dd>
                    </div>
                  )}
                  {profile.show_achievements && (
                    <div>
                      <dt>{ru ? "Печати" : "Seals"}</dt>
                      <dd>{earned.length.toLocaleString(locale)}</dd>
                    </div>
                  )}
                  {Object.entries(stats.mode_stats).map(([mode, stat]) => (
                    <div key={mode}>
                      <dt>{dossierMode(mode)}</dt>
                      <dd>{stat.completed.toLocaleString(locale)}</dd>
                    </div>
                  ))}
                </dl>
              </section>
            )}
            {links.length > 0 && (
              <section>
                <h2>{ru ? "Ссылки" : "Links"}</h2>
                <div className="dossier-links">
                  {links.map(([key, href]) => (
                    <a
                      key={key}
                      className="dc-ghost dossier-compact"
                      href={href}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {key}
                    </a>
                  ))}
                </div>
              </section>
            )}
          </aside>
        )}
      </div>
    </article>
  )
}
