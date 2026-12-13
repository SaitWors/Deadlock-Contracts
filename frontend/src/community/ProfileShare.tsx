import { useEffect, useId, useRef, useState } from "react"
import { useLanguage } from "../i18n"
import Icon from "../icons/Icon"
import DossierView, { visibleProfile } from "./DossierView"
import { standard } from "./profile-design"
import { useResource } from "./api"
import type { Profile } from "./types"

export function StylePreview({
  slug,
  own,
  onChoose,
}: {
  slug: string
  own: Profile
  onChoose: (draft?: Profile) => void
}) {
  const ru = useLanguage().language === "ru"
  const source = useResource<{ profile: Profile }>(`/api/public/profiles/${slug}`, {
    reloadOnLanguageChange: false,
  })
  const style = source.data?.profile.appearance
  const personal = own.appearance ?? standard
  // Only public style settings cross between players. Preserve the visitor's
  // identity, private uploads, cards, order and all publication preferences.
  const draft: Profile | null = style
    ? {
        ...own,
        appearance: {
          ...standard,
          ...style,
          avatar: personal.avatar,
          cover:
            style.cover === "upload" ||
            (style.cover === "card" && !(own.show_cards && own.cards?.length))
              ? personal.cover
              : style.cover,
        },
      }
    : null
  return (
    <section className="community-page">
      <div className="profile-preview-note">
        <p role="status">
          {draft
            ? ru
              ? `Стиль @${slug} на вашем профиле. Ваши картинки и настройки доступа сохранятся.`
              : `Trying @${slug}'s style. Your uploads and privacy settings stay yours.`
            : source.loading
              ? ru
                ? "Загружаем стиль…"
                : "Loading style…"
              : ru
                ? "Стиль больше недоступен."
                : "This style is unavailable."}
        </p>
        <div className="community-actions">
          <button type="button" className="dc-ghost" onClick={() => onChoose()}>
            {ru ? "Отмена" : "Cancel"}
          </button>
          {draft && (
            <button type="button" className="dc-primary" onClick={() => onChoose(draft)}>
              {ru ? "Открыть в редакторе" : "Open in editor"}
            </button>
          )}
        </div>
      </div>
      {draft && <DossierView profile={visibleProfile(draft)} />}
    </section>
  )
}

export default function ProfileShare({
  profile,
  owner = false,
}: {
  profile: Profile
  owner?: boolean
}) {
  const ru = useLanguage().language === "ru"
  const [open, setOpen] = useState(false)
  const [status, setStatus] = useState("")
  const input = useRef<HTMLInputElement>(null)
  const id = useId()
  useEffect(() => {
    if (open) input.current?.focus()
  }, [open])
  if (!profile.is_public || !profile.public_url) return null
  const url = new URL(profile.public_url, window.location.origin).href
  const image = `/u/${profile.slug}/card.jpg`
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url)
      setStatus(ru ? "Ссылка скопирована" : "Link copied")
    } catch {
      input.current?.focus()
      input.current?.select()
      setStatus(ru ? "Скопируйте выделенную ссылку" : "Copy the selected link")
    }
  }
  const share = async () => {
    try {
      await navigator.share({ title: `${profile.player.display_name} · Deadlock Contracts`, url })
    } catch (error) {
      if ((error as Error).name !== "AbortError")
        setStatus(
          ru
            ? "Не удалось отправить. Скопируйте ссылку."
            : "Sharing unavailable. Copy the link instead.",
        )
    }
  }
  return (
    <>
      <button
        type="button"
        className="dc-ghost"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => {
          setOpen(!open)
          setStatus("")
        }}
      >
        <Icon name="arrow-up-right" size={16} />
        {ru ? "Поделиться" : "Share"}
      </button>
      {!owner && (
        <a className="dc-ghost" href={`/#profile/style/${profile.slug}`}>
          <Icon name="palette" size={16} />
          {ru ? "Примерить стиль" : "Try this style"}
        </a>
      )}
      {open && (
        <div id={id} className="dossier-share">
          <a href={image} download={`deadlock-${profile.slug}.jpg`}>
            <img
              src={image}
              width="1280"
              height="640"
              alt={ru ? "Скачать визитку игрока" : "Download player card"}
            />
          </a>
          <div>
            <label>
              {ru ? "Ссылка на профиль" : "Profile link"}
              <input ref={input} readOnly value={url} onFocus={(event) => event.target.select()} />
            </label>
            <div className="community-actions">
              {typeof navigator.share === "function" && (
                <button className="dc-primary" type="button" onClick={share}>
                  {ru ? "Отправить" : "Send"}
                </button>
              )}
              <button type="button" className="dc-ghost" onClick={copy}>
                {ru ? "Копировать ссылку" : "Copy link"}
              </button>
              <a className="dc-ghost" href={image} download={`deadlock-${profile.slug}.jpg`}>
                {ru ? "Скачать визитку" : "Download card"}
              </a>
              {owner && (
                <a className="dc-ghost" href={url}>
                  {ru ? "Открыть профиль" : "Open public profile"}
                </a>
              )}
            </div>
            <span role="status">{status}</span>
          </div>
        </div>
      )}
    </>
  )
}
