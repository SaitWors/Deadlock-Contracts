import Icon from "../icons/Icon"
import { useState, type CSSProperties, type ReactNode } from "react"
import { useLanguage } from "../i18n"
import { CARD_RANK_COLORS } from "./card-palette"
import { RANKS, type Card } from "./types"
import "./card-preview.css"

function Artwork({ src, eager, style }: { src: string; eager: boolean; style: CSSProperties }) {
  const ru = useLanguage().language === "ru"
  const [state, setState] = useState<"loading" | "ready" | "error">("loading")
  return (
    <>
      {state !== "error" && (
        <img
          src={src}
          alt=""
          loading={eager ? "eager" : "lazy"}
          decoding="async"
          onLoad={() => setState("ready")}
          onError={() => setState("error")}
          style={style}
        />
      )}
      {state !== "ready" && (
        <span className="archive-art-placeholder" aria-busy={state === "loading"}>
          {state === "loading"
            ? ru
              ? "Загрузка…"
              : "Loading…"
            : ru
              ? "Иллюстрация недоступна"
              : "Artwork unavailable"}
        </span>
      )}
    </>
  )
}

export default function CardPreview({
  card,
  artOverlay,
  preserveArtwork = false,
  preloadArtwork = false,
}: {
  card: Pick<Card, "rank" | "title" | "hero_name" | "image_url" | "crop_x" | "crop_y" | "zoom"> &
    Partial<Pick<Card, "id" | "source_url" | "release_poster" | "category" | "season">>
  artOverlay?: ReactNode
  preserveArtwork?: boolean
  preloadArtwork?: boolean
}) {
  const base = card.rank === "EX" || card.category === "BASE"
  const image = card.image_url
  const tier = base ? 9 : RANKS.indexOf(card.rank as (typeof RANKS)[number])
  const releasePoster =
    card.release_poster === true &&
    card.source_url === "https://www.playdeadlock.com/cityneversleeps" &&
    card.crop_x === 50 &&
    card.crop_y === 50 &&
    card.zoom === 1
  return (
    <figure
      className="archive-card"
      data-rank={card.rank}
      data-category={base ? "BASE" : "HERO"}
      data-tier={tier}
      data-season={card.season || undefined}
      data-release={releasePoster ? "city-never-sleeps" : undefined}
      data-full-artwork={releasePoster || preserveArtwork ? "true" : undefined}
      style={{ "--rank": CARD_RANK_COLORS[base ? "EX" : card.rank] } as React.CSSProperties}
      aria-label={`${card.hero_name} · ${card.title} · ${card.rank}${card.season ? " · Winter 2026" : ""}`}
      title={`${card.hero_name} · ${card.title} · ${card.rank}`}
    >
      <div className="archive-card-art">
        {image ? (
          <Artwork
            key={image}
            src={image}
            eager={preloadArtwork}
            style={{
              objectFit: releasePoster || preserveArtwork ? "contain" : undefined,
              objectPosition: preserveArtwork ? "50% 50%" : `${card.crop_x}% ${card.crop_y}%`,
              transform: preserveArtwork ? "none" : `scale(${card.zoom})`,
            }}
          />
        ) : (
          <span className="archive-art-placeholder" aria-hidden="true">
            <Icon name="images" size={40} />
          </span>
        )}
        {artOverlay}
      </div>
      <svg
        className="archive-card-frame"
        viewBox="0 0 400 600"
        preserveAspectRatio="none"
        fill="none"
        aria-hidden="true"
      >
        <rect
          x="3"
          y="3"
          width="394"
          height="594"
          rx="11"
          stroke="currentColor"
          strokeWidth={tier > 5 ? 4 : 2}
        />
        <rect x="11" y="11" width="378" height="578" rx="7" stroke="currentColor" opacity=".48" />
        <path d="M27 549H373" stroke="currentColor" opacity=".35" />
        {Array.from({ length: tier + 1 }, (_, index) => (
          <circle
            key={index}
            cx={30 + index * 9}
            cy="566"
            r="2"
            fill="currentColor"
            opacity=".75"
          />
        ))}
        <path d="M361 558V574M353 566H369" stroke="currentColor" opacity=".7" />
      </svg>
      <span className="archive-card-edition" aria-hidden="true">
        {card.season ? "WINTER 2026" : base ? "EX / BASE" : "DC / ARCHIVE"}
      </span>
      <span className="archive-rank">{card.rank}</span>
      <figcaption>
        <small>{card.hero_name || "DEADLOCK CONTRACTS"}</small>
        <strong>{card.title || "…"}</strong>
      </figcaption>
    </figure>
  )
}
