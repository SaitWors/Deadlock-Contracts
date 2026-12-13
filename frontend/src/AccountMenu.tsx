import { BureauEmblem, appearanceOf } from "./community/BureauIdentity"
import type { BureauSummary } from "./community/types"
import Icon from "./icons/Icon"
import { useEffect, useId, useRef, useState } from "react"
import { request, useResource } from "./community/api"
import { useLanguage } from "./i18n"
import "./account-menu.css"

export function SignOutButton({
  csrf,
  label,
  className,
}: {
  csrf: string
  label: string
  className?: string
}) {
  const [busy, setBusy] = useState(false)
  const { language } = useLanguage()
  const [error, setError] = useState(false)
  return (
    <>
      {error && (
        <p role="alert">
          {language === "ru" ? "Не удалось выйти из аккаунта." : "Could not sign out."}
        </p>
      )}
      <button
        type="button"
        className={className}
        disabled={busy}
        onClick={async () => {
          setBusy(true)
          setError(false)
          try {
            const result = await request<{ ok: boolean }>("/api/auth/logout", csrf, {
              method: "POST",
              signal: AbortSignal.timeout(15000),
            })
            if (!result.ok) throw new Error()
            location.assign("/")
          } catch {
            setError(true)
            setBusy(false)
          }
        }}
      >
        {label}
      </button>
    </>
  )
}

export default function AccountMenu({
  user,
  level,
  csrf,
  onNavigate,
  onOpenGuide,
}: {
  user: { display_name: string; avatar_url: string | null; xp: number; is_staff: boolean }
  level: number
  csrf: string
  revision?: number
  onNavigate: (tab: string) => void
  onOpenGuide?: () => void
}) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const first = useRef<HTMLButtonElement>(null)
  const bureau = useResource<{ my_bureau: BureauSummary | null }>(
    `/api/bureaus?menu=${open ? "open" : "closed"}`,
  )
  useEffect(() => {
    if (!open) return
    first.current?.focus()
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false)
    }
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false)
        trigger.current?.focus()
      }
    }
    const route = () => setOpen(false)
    document.addEventListener("pointerdown", outside)
    document.addEventListener("keydown", escape)
    window.addEventListener("hashchange", route)
    return () => {
      document.removeEventListener("pointerdown", outside)
      document.removeEventListener("keydown", escape)
      window.removeEventListener("hashchange", route)
    }
  }, [open])
  const go = (tab: string) => {
    setOpen(false)
    trigger.current?.focus()
    onNavigate(tab)
  }
  return (
    <div
      className="bureau-profile-menu"
      ref={root}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget as Node))
          setOpen(false)
      }}
    >
      <button
        ref={trigger}
        className="bureau-profile-trigger"
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={ru ? "Меню аккаунта" : "Account menu"}
        onClick={() => setOpen((value) => !value)}
      >
        {user.avatar_url ? <img src={user.avatar_url} alt="" /> : <span>DC</span>}
        <span>
          <b>{user.display_name}</b>
          <small>
            LVL {level} · {user.xp.toLocaleString(locale)} XP
          </small>
        </span>
        <Icon name="chevron-down" size={16} />
      </button>
      {open && (
        <section
          id={panelId}
          className="bureau-profile-popover"
          aria-label={ru ? "Личное досье" : "Account dossier"}
        >
          <header>
            <small>{ru ? "Личное досье" : "Personal dossier"}</small>
            <strong>{user.display_name}</strong>
            <span>
              LVL {level} · {user.xp.toLocaleString(locale)} XP
            </span>
          </header>
          <div className="bureau-profile-links">
            <button ref={first} onClick={() => go("profile")}>
              {ru ? "Мой профиль и настройки" : "Profile & settings"}
              <Icon name="arrow-up-right" />
            </button>
            <button onClick={() => go("leaderboard")}>
              {ru ? "Моё место в рейтинге" : "My leaderboard position"}
              <Icon name="arrow-up-right" />
            </button>
            <button onClick={() => go("achievements")}>
              {ru ? "Достижения" : "Achievements"}
              <Icon name="medal" />
            </button>
          </div>
          <div className="bureau-profile-section">
            <small>{ru ? "МОЁ БЮРО" : "MY BUREAU"}</small>
            <button
              className={`accent-${appearanceOf(bureau.data?.my_bureau || {}).accent.toLowerCase()}`}
              onClick={() => {
                go("bureaus")
                if (bureau.data?.my_bureau?.slug)
                  window.location.hash = `bureaus/${bureau.data.my_bureau.slug}`
              }}
            >
              {bureau.data?.my_bureau && <BureauEmblem item={bureau.data.my_bureau} />}
              {bureau.data?.my_bureau?.name || (ru ? "Найти своё бюро" : "Find a bureau")}
              <Icon name="arrow-up-right" />
            </button>
          </div>
          <div className="bureau-profile-links">
            <button onClick={() => go("packs")}>
              {ru ? "Ежедневный конверт" : "Daily pack"}
              <Icon name="mail" />
            </button>
            <button onClick={() => go("collection")}>
              {ru ? "Моя коллекция" : "My collection"}
              <Icon name="layers" />
            </button>
            <button onClick={() => go("history")}>
              {ru ? "История контрактов" : "Contract history"}
              <Icon name="arrow-up-right" />
            </button>
            {user.is_staff && (
              <button onClick={() => go("admin")}>
                {ru ? "Панель сотрудников" : "Staff desk"}
                <Icon name="arrow-up-right" />
              </button>
            )}
          </div>
          {onOpenGuide && (
            <div className="bureau-profile-links">
              <button
                onClick={() => {
                  setOpen(false)
                  trigger.current?.focus()
                  onOpenGuide()
                }}
              >
                {ru ? "Как работает бюро · 3 шага" : "How the bureau works · 3 steps"}
                <Icon name="info" />
              </button>
            </div>
          )}
          <SignOutButton
            className="bureau-profile-logout"
            csrf={csrf}
            label={ru ? "Выйти" : "Sign out"}
          />
        </section>
      )}
    </div>
  )
}
