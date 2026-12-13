import { useState } from "react"
import Icon from "../icons/Icon"
import { useLanguage } from "../i18n"
import { coverSource, locations, standard, uploadOf } from "./profile-design"
import type { Profile, ProfileDesign } from "./types"

const presets: [string, string, Partial<ProfileDesign>][] = [
  ["Затмение", "Eclipse", {}],
  [
    "Нуар",
    "Noir",
    {
      cover: "skyline",
      accent: "#e6c187",
      ink: "#292724",
      effect: "rain",
      frame: "double",
      shape: "square",
      font: "serif",
      gallery: "row",
    },
  ],
  [
    "После полуночи",
    "Midnight",
    {
      cover: "uptown",
      accent: "#99cdff",
      ink: "#163b5a",
      effect: "rain",
      frame: "none",
      shape: "arch",
      font: "mono",
    },
  ],
  [
    "Иней",
    "First frost",
    {
      cover: "park",
      accent: "#c9e6ff",
      ink: "#304058",
      effect: "snow",
      frame: "rays",
      position: 35,
      layout: "left",
      height: "cinema",
    },
  ],
  [
    "Последний рейс",
    "Last train",
    {
      cover: "uptown",
      accent: "#ff9a76",
      ink: "#6c2819",
      position: 76,
      shade: 22,
      shape: "square",
      frame: "double",
      gallery: "focus",
      font: "sans",
    },
  ],
  [
    "Сепия",
    "Sepia",
    {
      cover: "eclipse",
      accent: "#ffcc80",
      ink: "#5a3a22",
      effect: "none",
      frame: "rays",
      font: "serif",
      height: "compact",
      layout: "column",
    },
  ],
]

type Props = {
  draft: Profile
  change: (fields: Partial<Profile>) => void
  upload: (kind: "avatar" | "cover", file?: File) => void
}

export default function ProfileAppearance({ draft, change, upload }: Props) {
  const ru = useLanguage().language === "ru"
  const [name, setName] = useState("")
  const design = draft.appearance ?? standard
  const looks = draft.looks ?? []
  const set = (settings: Partial<ProfileDesign>) =>
    change({ appearance: { ...design, ...settings } })
  const apply = (look: ProfileDesign) =>
    set({
      ...look,
      ...(!uploadOf(draft, "avatar") && look.avatar === "upload" && { avatar: "steam" as const }),
      ...(!uploadOf(draft, "cover") && look.cover === "upload" && { cover: "eclipse" as const }),
    })
  const choose = <K extends keyof ProfileDesign>(
    key: K,
    label: string,
    options: [ProfileDesign[K], string][],
  ) => (
    <div role="group" aria-label={label} className="design-choice">
      <span>{label}</span>
      <div>
        {options.map(([value, caption]) => (
          <button
            type="button"
            key={value}
            aria-pressed={design[key] === value}
            disabled={value === "card" && (!draft.show_cards || !draft.cards?.[0]?.image_url)}
            onClick={() => set({ [key]: value })}
          >
            {caption}
          </button>
        ))}
      </div>
    </div>
  )
  const media = (kind: "avatar" | "cover") => {
    const current = uploadOf(draft, kind)
    const label =
      kind === "cover"
        ? ru
          ? "Загрузить обложку"
          : "Upload cover"
        : ru
          ? "Загрузить аватар"
          : "Upload avatar"
    return (
      <div className="design-media">
        {current && (
          <button
            type="button"
            aria-label={ru ? "Выбрать загруженное изображение" : "Use upload"}
            aria-pressed={design[kind] === "upload"}
            onClick={() => set({ [kind]: "upload" })}
          >
            <img src={current} alt="" />
          </button>
        )}
        <label className="dc-ghost">
          <Icon name="upload" size={16} />
          {label}
          <input
            type="file"
            accept="image/png,image/jpeg,image/webp"
            onChange={(event) => {
              upload(kind, event.target.files?.[0])
              event.target.value = ""
            }}
          />
        </label>
        {current && (
          <button
            className="dc-ghost"
            type="button"
            aria-label={ru ? "Удалить изображение" : "Remove upload"}
            onClick={() =>
              change({
                [`${kind}_image`]: "",
                appearance: {
                  ...design,
                  ...(design[kind] === "upload" && { [kind]: standard[kind] }),
                },
              })
            }
          >
            <Icon name="x" size={16} />
          </button>
        )}
      </div>
    )
  }
  const firstCard = ru ? "Первая карта" : "First card"
  const shuffle = () => {
    const draw = <T,>(items: T[]) => items[Math.floor(Math.random() * items.length)]
    const [, , palette] = draw(presets)
    set({
      ...standard,
      ...palette,
      avatar: design.avatar,
      cover: draw(Object.keys(locations) as (keyof typeof locations)[]),
      frame: draw(["rays", "orbit", "double"] as const),
      font: draw(["poster", "serif", "mono", "sans"] as const),
      effect: draw(["snow", "dust", "rain"] as const),
    })
  }
  return (
    <>
      <div className="studio-row">
        <h2>{ru ? "Готовые стили" : "Styles"}</h2>
        <button type="button" className="studio-text" onClick={shuffle}>
          <Icon name="shuffle" size={16} />
          {ru ? "Удиви меня" : "Surprise me"}
        </button>
      </div>
      <div className="look-grid">
        {presets.map(([title, en, settings]) => {
          const preset = { ...standard, ...settings }
          return (
            <button
              type="button"
              key={en}
              onClick={() => set({ ...preset, avatar: design.avatar })}
              aria-pressed={
                design.accent === preset.accent &&
                design.cover === preset.cover &&
                design.ink === preset.ink
              }
              style={{ backgroundColor: preset.ink, color: preset.accent }}
            >
              <img
                src={coverSource(draft, preset.cover)}
                alt=""
                style={{ objectPosition: `50% ${preset.position}%` }}
              />
              <span>{ru ? title : en}</span>
            </button>
          )
        })}
      </div>
      <div className="studio-pair">
        {(["accent", "ink"] as const).map((key) => (
          <label key={key} className="design-color">
            <input
              type="color"
              value={design[key]}
              onChange={(e) => set({ [key]: e.target.value })}
            />
            <span>
              {key === "accent" ? (ru ? "Акцент" : "Accent") : ru ? "Фон" : "Surface"}
              <small>{design[key]}</small>
            </span>
          </label>
        ))}
      </div>
      {choose("effect", ru ? "Эффект на обложке" : "Cover effect", [
        ["none", ru ? "Нет" : "None"],
        ["dust", ru ? "Искры" : "Embers"],
        ["rain", ru ? "Дождь" : "Rain"],
        ["snow", ru ? "Снег" : "Snow"],
      ])}
      <details>
        <summary>{ru ? "Обложка и кадрирование" : "Cover & crop"}</summary>
        {choose("cover", ru ? "Панорама" : "Panorama", [
          ["eclipse", ru ? "Затмение" : "Eclipse"],
          ["skyline", ru ? "Город" : "City"],
          ["uptown", ru ? "Авеню" : "Avenue"],
          ["park", ru ? "Парк" : "Park"],
          ["card", firstCard],
          ["plain", ru ? "Без арта" : "Solid"],
        ])}
        {media("cover")}
        {choose("height", ru ? "Высота" : "Height", [
          ["compact", ru ? "Низкая" : "Short"],
          ["wide", ru ? "Средняя" : "Medium"],
          ["cinema", ru ? "Постер" : "Poster"],
        ])}
        {design.cover !== "plain" &&
          (["position", "shade"] as const).map((key) => (
            <label key={key}>
              {key === "position"
                ? ru
                  ? "Положение по вертикали"
                  : "Vertical focus"
                : ru
                  ? "Затемнение"
                  : "Shade"}{" "}
              · {design[key]}%
              <input
                type="range"
                min="0"
                max={key === "position" ? 100 : 80}
                value={design[key]}
                onChange={(e) => set({ [key]: e.target.valueAsNumber })}
              />
            </label>
          ))}
      </details>
      <details>
        <summary>{ru ? "Портрет, рамка и шрифт" : "Portrait, frame & type"}</summary>
        {choose("avatar", ru ? "Аватар" : "Avatar", [
          ["steam", "Steam"],
          ["initials", ru ? "Буква" : "Initial"],
          ["card", firstCard],
        ])}
        {media("avatar")}
        {choose("shape", ru ? "Форма" : "Shape", [
          ["circle", ru ? "Круг" : "Circle"],
          ["arch", ru ? "Арка" : "Arch"],
          ["square", ru ? "Квадрат" : "Square"],
        ])}
        {choose("frame", ru ? "Рамка" : "Frame", [
          ["orbit", ru ? "Орбита" : "Orbit"],
          ["rays", ru ? "Солнце" : "Sun"],
          ["double", ru ? "Двойная" : "Double"],
          ["none", ru ? "Нет" : "None"],
        ])}
        {choose("font", ru ? "Шрифт имени" : "Name font", [
          ["poster", ru ? "Афиша" : "Poster"],
          ["sans", ru ? "Гротеск" : "Sans"],
          ["serif", ru ? "Газета" : "Serif"],
          ["mono", ru ? "Моно" : "Mono"],
        ])}
      </details>
      <details>
        <summary>
          {ru ? "Мои стили" : "My styles"} · {looks.length}/3
        </summary>
        <p>
          {ru
            ? "Стили запоминают настройки оформления. Загруженные изображения и карточки у всех стилей общие."
            : "Styles keep design settings. Uploads and cards are shared across styles."}
        </p>
        {looks.map((look, i) => (
          <div key={i} className="studio-row">
            <button type="button" className="dc-ghost" onClick={() => apply(look.appearance)}>
              <i style={{ backgroundColor: look.appearance.accent }} />
              {look.name}
            </button>
            <button
              type="button"
              className="dc-ghost"
              aria-label={`${ru ? "Удалить" : "Remove"} ${look.name}`}
              onClick={() => change({ looks: looks.filter((item) => item !== look) })}
            >
              <Icon name="x" size={16} />
            </button>
          </div>
        ))}
        {looks.length < 3 && (
          <div className="studio-row">
            <input
              type="text"
              maxLength={24}
              aria-label={ru ? "Название стиля" : "Style name"}
              placeholder={ru ? "Название стиля" : "Style name"}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <button
              type="button"
              className="dc-ghost"
              disabled={!name.trim()}
              onClick={() => {
                change({ looks: [...looks, { name: name.trim(), appearance: design }] })
                setName("")
              }}
            >
              {ru ? "Запомнить" : "Remember"}
            </button>
          </div>
        )}
      </details>
      <small>
        {ru
          ? "PNG, JPEG или WebP до 8 МБ, от 240 пикселей по каждой стороне. Для портрета или обложки из карты откройте витрину во вкладке «Карты»."
          : "PNG, JPEG or WebP up to 8 MB, at least 240 px on both sides. Enable your showcase in Cards to use the first card as a portrait or cover."}
      </small>
    </>
  )
}
