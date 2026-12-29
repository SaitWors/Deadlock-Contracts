import Icon, { type IconName } from "../icons/Icon"

const glyphs: Record<string, IconName> = {
  scroll: "file-text",
  seal: "clipboard-check",
  feather: "feather",
  shield: "shield",
  swords: "swords",
  heart: "heart-pulse",
  coin: "coins",
  star: "star",
  archive: "archive",
  card: "images",
  gem: "gem",
  pack: "mail",
  clock: "hourglass",
  calendar: "calendar-days",
  crown: "crown",
  lock: "lock-keyhole",
  hero: "user-round",
  medal: "medal",
  snow: "moon",
}
const levelGlyphs: Record<string, IconName> = {
  "level.5": "user-round",
  "level.10": "handshake",
  "level.15": "feather",
  "level.20": "hourglass",
  "level.25": "briefcase-business",
  "level.30": "shield-check",
  "level.40": "scale",
  "level.50": "medal",
  "level.75": "crown",
  "level.100": "building-2",
}

const metals: Record<string, string> = {
  common: "#d4ccad",
  uncommon: "#a8d7ac",
  rare: "#90cbe3",
  epic: "#c9a9ee",
  legendary: "#f6c164",
  mythic: "#ff937b",
}

export default function Medal({
  item,
}: {
  item: {
    id?: string
    icon: string
    rarity: string
    hero_id?: number | null
    earned?: boolean
    secret?: boolean
  }
}) {
  const hidden = item.secret && !item.earned
  const metal = hidden ? "#9ea9ad" : metals[item.rarity] || metals.common
  const crowned = !hidden && ["legendary", "mythic"].includes(item.rarity)
  const shape = hidden ? "lock" : item.icon
  return (
    <svg
      className="journey-medal"
      width="100%"
      viewBox="0 0 80 80"
      aria-hidden="true"
      focusable="false"
      style={{ color: metal }}
    >
      <g stroke="currentColor" fill="#141b1a" strokeLinejoin="round">
        {crowned && (
          <path d="M40 1l9 15 18-6-3 19 15 11-15 10 3 19-18-6-9 16-9-16-18 6 3-19L1 40l15-11-3-19 18 6z" />
        )}
        <path d="M40 5l20 7 11 15v26L60 68l-20 7-20-7L9 53V27l11-15z" strokeWidth="1.8" />
        <circle cx="40" cy="40" r="30" fill="currentColor" fillOpacity=".08" />
        <circle cx="40" cy="40" r="25" strokeDasharray="1 3" strokeWidth="3" />
        <circle cx="40" cy="40" r="21" />
        {item.earned && (
          <path
            d="M15 56Q7 38 19 23Q12 36 18 43Q19 37 22 35Q20 46 23 50Q24 47 27 46Q25 55 35 62ZM65 56Q73 38 61 23Q68 36 62 43Q61 37 58 35Q60 46 57 50Q56 47 53 46Q55 55 45 62Z"
            fill="currentColor"
            stroke="none"
            transform="translate(-8 -8) scale(1.2)"
          />
        )}
        <path
          fill="currentColor"
          d="M40 4l4 6-4 5-4-5Zm0 61 4 5-4 6-4-6ZM4 40l6-4 5 4-5 4Zm61 0 5-4 6 4-6 4Z"
        />
      </g>
      {item.hero_id && !hidden ? (
        <>
          <image
            href={`/static/assets/heroes/${item.hero_id}.webp`}
            x="23"
            y="21"
            width="34"
            height="34"
          />
          <circle cx={40} cy={58} r={10} stroke="currentColor" fill="#121918" />
          <g transform="translate(33 51)">
            <Icon size={14} name={glyphs[shape] || "star"} />
          </g>
        </>
      ) : (
        <g transform="translate(26 26)">
          <Icon
            size={28}
            name={(!hidden && levelGlyphs[item.id ?? ""]) || glyphs[shape] || "star"}
          />
        </g>
      )}
    </svg>
  )
}
