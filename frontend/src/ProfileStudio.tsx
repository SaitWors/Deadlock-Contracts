import { useEffect, useRef, useState } from "react"
import { useLanguage } from "./i18n"
import Icon from "./icons/Icon"
import DossierView, { dossierMode, visibleProfile } from "./community/DossierView"
import { request, useResource } from "./community/api"
import { LoadState } from "./community/Shared"
import type { Module, Profile } from "./community/types"
import { moduleOrder, standard } from "./community/profile-design"
import ProfileAppearance from "./community/ProfileAppearance"
import ProfileCards from "./community/ProfileCards"
import ProfileShare, { StylePreview } from "./community/ProfileShare"
import { prepareImage } from "./image-upload"
import "./profile-studio.css"

type ProfileProgression = NonNullable<Profile["stats"]> & {
  level: number
  total_xp: number
  level_xp: number
  next_level_xp: number
}

type Props = {
  csrf: string
  onNotice: (value: string) => void
  onBureau: (slug: string) => void
  onCollection?: () => void
  identity?: Pick<Profile["player"], "display_name" | "avatar_url" | "badges">
  progression?: ProfileProgression | null
}

export default function ProfileStudio({
  csrf,
  onNotice,
  onBureau,
  onCollection,
  identity,
  progression,
}: Props) {
  const { language } = useLanguage()
  const ru = language === "ru"
  const resource = useResource<{ profile: Profile | null; draft?: Profile }>(
    "/api/profile/public",
    { reloadOnLanguageChange: false },
  )
  const [draft, setDraft] = useState<Profile | null>(null)
  const [styleFrom, setStyleFrom] = useState(
    () => window.location.hash.match(/^#profile\/style\/([a-z0-9-]{3,32})$/)?.[1],
  )
  const [guest, setGuest] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState("")
  const [tab, setTab] = useState(0)
  const [narrow, setNarrow] = useState(false)
  const [past, setPast] = useState<Profile[]>([])
  const [future, setFuture] = useState<Profile[]>([])
  const [preparing, setPreparing] = useState(false)
  const uploadRef = useRef(false)
  const drag = useRef<Module | null>(null)
  const savingRef = useRef(false)
  const editorHeading = useRef<HTMLHeadingElement>(null)
  const visitorHeading = useRef<HTMLButtonElement>(null)
  const editing = draft !== null

  useEffect(() => {
    if (guest) visitorHeading.current?.focus()
    else if (editing) editorHeading.current?.focus()
  }, [editing, guest])
  useEffect(() => {
    if (!editing || draft === resource.data?.profile || draft === resource.data?.draft) return
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = true
    }
    window.addEventListener("beforeunload", warn)
    return () => window.removeEventListener("beforeunload", warn)
  }, [editing, draft, resource.data])

  const saved = resource.data?.profile ?? resource.data?.draft
  if (!saved) return <LoadState error={resource.error} retry={resource.reload} />
  if (styleFrom)
    return (
      <StylePreview
        slug={styleFrom}
        own={saved}
        onChoose={(next) => {
          setStyleFrom(undefined)
          window.history.replaceState(window.history.state, "", "#profile")
          if (next) {
            setPast([saved])
            setDraft(next)
          }
        }}
      />
    )

  const profile = draft ?? saved
  const change = (fields: Partial<Profile>) => {
    if (!draft) return
    setPast((items) => [...items.slice(-29), draft])
    setFuture([])
    setSaveError("")
    setDraft({ ...draft, ...fields })
  }
  const patch = <K extends keyof Profile>(key: K, value: Profile[K]) => change({ [key]: value })
  const design = profile.appearance ?? standard
  const upload = async (kind: "cover" | "avatar", file?: File) => {
    if (!file || uploadRef.current) return
    uploadRef.current = true
    setPreparing(true)
    try {
      const data = await prepareImage(file)
      change({ [`${kind}_image`]: data, appearance: { ...design, [kind]: "upload" } })
    } catch (error) {
      setSaveError((error as Error).message)
    } finally {
      setPreparing(false)
      uploadRef.current = false
    }
  }
  const modules = moduleOrder(profile)
  const move = (key: Module, index: number) => {
    const next = modules.filter((item) => item !== key)
    next.splice(index, 0, key)
    patch("showcase_order", next)
  }
  const tabs = ru
    ? ["Стиль", "О себе", "Карты", "Витрины", "Доступ"]
    : ["Style", "About", "Cards", "Displays", "Privacy"]
  const names: Record<Module, string> = {
    bio: ru ? "О себе" : "About",
    cards: ru ? "Карточки" : "Cards",
    contracts: ru ? "Контракты" : "Contracts",
    achievements: ru ? "Печати" : "Seals",
    bureau: ru ? "Бюро" : "Bureau",
  }
  const beginEdit = () => {
    setTab(0)
    setPast([])
    setFuture([])
    setNarrow(false)
    setGuest(false)
    setSaveError("")
    setDraft(saved)
  }
  const closeEditor = () => {
    setDraft(null)
    setPast([])
    setFuture([])
    setSaveError("")
  }
  const save = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!draft || savingRef.current || uploadRef.current) return
    savingRef.current = true
    setSaving(true)
    setSaveError("")
    try {
      const {
        slug,
        headline,
        bio,
        theme,
        is_public,
        show_stats,
        show_showcase,
        show_links,
        show_achievements,
        show_bureau,
        showcase_order,
        featured_achievement,
      } = draft
      const cardsChanged = draft.show_cards !== saved.show_cards || draft.cards !== saved.cards
      const result = await request<{ profile: Profile }>("/api/profile/public", csrf, {
        method: "PUT",
        body: JSON.stringify({
          slug,
          headline,
          bio,
          theme,
          is_public,
          show_stats,
          show_showcase,
          show_links,
          show_achievements,
          show_bureau,
          showcase_order,
          featured_achievement,
          expected_revision: draft.design_revision,
          appearance: draft.appearance,
          looks: draft.looks,
          avatar_image: draft.avatar_image?.split(",").pop(),
          cover_image: draft.cover_image?.split(",").pop(),
          card_showcase: cardsChanged
            ? {
                revision: draft.cards_revision ?? 0,
                is_public: !!draft.show_cards,
                card_ids: (draft.cards ?? []).map((item) => item.id),
              }
            : undefined,
          pinned_contract_ids: draft.pinned_contract_ids || [],
          links: Object.fromEntries(
            Object.entries(draft.links).filter(([, value]) => value.trim()),
          ),
        }),
      })
      resource.setData({ profile: result.profile })
      closeEditor()
      setGuest(false)
      onNotice(ru ? "Профиль сохранён" : "Profile saved")
    } catch (error) {
      setSaveError((error as Error).message)
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }
  const selected = profile.pinned_contract_ids || []
  const preview = {
    ...profile,
    stats: progression ?? profile.stats,
    player: {
      ...profile.player,
      ...identity,
      ...(progression && {
        level: progression.level,
        xp: progression.total_xp,
        level_xp: progression.level_xp,
        next_level_xp: progression.next_level_xp,
      }),
    },
    showcase: selected.length
      ? selected
          .map(
            (id) =>
              (profile.available_contracts || []).find((item) => item.id === id) ||
              profile.showcase.find((item) => item.id === id),
          )
          .filter((item) => item !== undefined)
      : (profile.available_contracts || profile.showcase).slice(0, 3),
  }
  const visitor = visibleProfile(preview)
  const busy = saving || preparing

  return (
    <section className="community-page profile-studio">
      {draft && !guest ? (
        <div className="profile-editor">
          <form
            onSubmit={(event) => void save(event)}
            aria-busy={busy}
            onInvalidCapture={() => setTab(1)}
          >
            <fieldset disabled={busy}>
              <div className="studio-bar">
                <h1 ref={editorHeading} tabIndex={-1}>
                  {ru ? "Редактировать профиль" : "Edit profile"}
                </h1>
                <div className="studio-history">
                  <button
                    type="button"
                    className="dc-ghost"
                    aria-label={ru ? "Отменить изменение" : "Undo change"}
                    disabled={!past.length}
                    onClick={() => {
                      setFuture([...future, draft])
                      setDraft(past[past.length - 1])
                      setPast(past.slice(0, -1))
                      setSaveError("")
                    }}
                  >
                    <Icon name="arrow-left" size={16} />
                  </button>
                  <button
                    type="button"
                    className="dc-ghost"
                    aria-label={ru ? "Повторить изменение" : "Redo change"}
                    disabled={!future.length}
                    onClick={() => {
                      setPast([...past, draft])
                      setDraft(future[future.length - 1])
                      setFuture(future.slice(0, -1))
                      setSaveError("")
                    }}
                  >
                    <Icon name="arrow-left" size={16} />
                  </button>
                </div>
                <button type="button" className="dc-ghost" onClick={closeEditor}>
                  {ru ? "Отмена" : "Cancel"}
                </button>
                <button type="submit" className="dc-primary">
                  {busy
                    ? ru
                      ? "Обработка…"
                      : "Working…"
                    : ru
                      ? "Сохранить профиль"
                      : "Save profile"}
                </button>
                {saveError && (
                  <p className="community-error" role="alert">
                    {saveError}
                  </p>
                )}
              </div>
              <div className="studio-workspace">
                <div className="studio-controls">
                  <div className="studio-tabs">
                    {tabs.map((name, index) => (
                      <button
                        type="button"
                        key={index}
                        aria-pressed={tab === index}
                        onClick={() => setTab(index)}
                      >
                        {name}
                      </button>
                    ))}
                  </div>
                  {tab === 0 && (
                    <section>
                      <ProfileAppearance draft={draft} change={change} upload={upload} />
                    </section>
                  )}
                  <section hidden={tab !== 1}>
                    <h2>{ru ? "Основное" : "Basics"}</h2>
                    <div className="community-form-grid">
                      <label>
                        {ru ? "Адрес профиля" : "Profile address"}
                        <input
                          required
                          minLength={3}
                          maxLength={32}
                          pattern="[a-z0-9]+(-[a-z0-9]+)*"
                          value={draft.slug}
                          onChange={(event) => patch("slug", event.target.value.toLowerCase())}
                        />
                        <small>/u/{draft.slug}</small>
                      </label>
                      <label>
                        {ru ? "Коротко о себе" : "Headline"}
                        <input
                          maxLength={96}
                          value={draft.headline}
                          onChange={(event) => patch("headline", event.target.value)}
                        />
                      </label>
                      <label className="span-two">
                        {ru ? "О себе" : "About me"}
                        <textarea
                          maxLength={360}
                          rows={3}
                          value={draft.bio}
                          onChange={(event) => patch("bio", event.target.value)}
                        />
                      </label>
                    </div>
                    <div>
                      <h3>{ru ? "Ссылки на мои страницы" : "My social links"}</h3>
                      <div className="community-form-grid">
                        {["twitch", "youtube", "telegram", "discord"].map((key) => (
                          <label key={key}>
                            {key}
                            <input
                              type="url"
                              maxLength={240}
                              placeholder={
                                key === "telegram"
                                  ? "https://t.me/username"
                                  : key === "discord"
                                    ? "https://discord.gg/invite"
                                    : `https://${key}.com/username`
                              }
                              value={draft.links[key] || ""}
                              onChange={(event) =>
                                patch("links", { ...draft.links, [key]: event.target.value })
                              }
                            />
                          </label>
                        ))}
                      </div>
                    </div>
                  </section>
                  {tab === 2 && (
                    <section>
                      <ProfileCards draft={draft} change={change} />
                    </section>
                  )}
                  {tab === 3 && (
                    <section>
                      <h2>{ru ? "Расположение статистики" : "Stats layout"}</h2>
                      <div className="studio-row">
                        {(["left", "right", "column"] as const).map((layout, i) => (
                          <button
                            type="button"
                            className="dc-ghost"
                            key={layout}
                            aria-pressed={layout === design.layout}
                            onClick={() => patch("appearance", { ...design, layout })}
                          >
                            {(ru ? ["Слева", "Справа", "Снизу"] : ["Left", "Right", "Below"])[i]}
                          </button>
                        ))}
                      </div>
                      <details>
                        <summary>
                          {ru
                            ? `Закреплённые дела · ${selected.length}/3`
                            : `Pinned cases · ${selected.length}/3`}
                        </summary>
                        <p className="community-muted">
                          {ru
                            ? "Выберите до трёх. Без выбора показываем лучшие дела автоматически."
                            : "Choose up to three. Leave empty to feature your best cases automatically."}
                        </p>
                        <div className="profile-pin-list">
                          {(draft.available_contracts || []).map((item) => (
                            <label key={item.id} className="community-check">
                              <input
                                type="checkbox"
                                checked={selected.includes(item.id)}
                                disabled={!selected.includes(item.id) && selected.length === 3}
                                onChange={() =>
                                  patch(
                                    "pinned_contract_ids",
                                    selected.includes(item.id)
                                      ? selected.filter((id) => id !== item.id)
                                      : [...selected, item.id],
                                  )
                                }
                              />
                              <span>
                                {item.title_i18n?.[language] || item.title}
                                <small>
                                  {dossierMode(item.mode)} · +{item.reward_xp} XP
                                </small>
                              </span>
                            </label>
                          ))}
                          {!draft.available_contracts?.length && (
                            <p>
                              {ru
                                ? "Здесь появятся ваши завершённые контракты с наградой."
                                : "Your completed, awarded contracts will appear here."}
                            </p>
                          )}
                        </div>
                      </details>
                      <h3>{ru ? "Порядок витрин" : "Showcase order"}</h3>
                      <ol className="profile-module-order">
                        {modules.map((key, index) => (
                          <li
                            key={key}
                            draggable
                            onDragStart={() => {
                              drag.current = key
                            }}
                            onDragEnd={() => {
                              drag.current = null
                            }}
                            onDragOver={(e) => e.preventDefault()}
                            onDrop={(e) => {
                              e.preventDefault()
                              if (drag.current && drag.current !== key) move(drag.current, index)
                              drag.current = null
                            }}
                          >
                            <Icon name="menu" size={15} />
                            <span>{names[key]}</span>
                            {([-1, 1] as const).map((step) => (
                              <button
                                type="button"
                                key={step}
                                disabled={!modules[index + step]}
                                aria-label={`${step === -1 ? (ru ? "Поднять" : "Move up") : ru ? "Опустить" : "Move down"} ${names[key]}`}
                                onClick={() => move(key, index + step)}
                              >
                                <Icon name={step === -1 ? "arrow-up" : "arrow-down"} size={16} />
                              </button>
                            ))}
                          </li>
                        ))}
                      </ol>
                      <label>
                        {ru ? "Главная награда" : "Featured award"}
                        <select
                          value={draft.featured_achievement || ""}
                          onChange={(event) =>
                            patch("featured_achievement", event.target.value || null)
                          }
                        >
                          <option value="">
                            {ru ? "Без главной награды" : "No featured award"}
                          </option>
                          {draft.achievements
                            .filter((item) => item.earned)
                            .map((item) => (
                              <option key={item.id} value={item.id}>
                                {item.title[language]}
                              </option>
                            ))}
                        </select>
                      </label>
                    </section>
                  )}
                  {tab === 4 && (
                    <section>
                      <h2>{ru ? "Приватность" : "Privacy"}</h2>
                      <p>
                        {ru
                          ? "После публикации имя из Steam, уровень, оформление, описание и выбранные витрины доступны по ссылке. Мессенджеры могут сохранить копию визитки."
                          : "Your Steam name, level, artwork, bio and selected showcases will be public. Messaging apps may keep a copy of the card."}
                      </p>
                      {(
                        [
                          ["is_public", ru ? "Опубликовать профиль" : "Publish profile"],
                          [
                            "show_stats",
                            ru
                              ? "Статистика и участие в рейтинге"
                              : "Stats and leaderboard participation",
                          ],
                          ["show_cards", ru ? "Витрина карточек" : "Card showcase"],
                          ["show_showcase", ru ? "Витрина контрактов" : "Contract showcase"],
                          [
                            "show_achievements",
                            ru ? "Печати (при открытой статистике)" : "Seals (with public stats)",
                          ],
                          [
                            "show_bureau",
                            ru
                              ? "Моё бюро и имя в его открытом составе"
                              : "My bureau and my name on its public roster",
                          ],
                          ["show_links", ru ? "Ссылки" : "Social links"],
                        ] as const
                      ).map(([key, label]) => (
                        <label className="community-check" key={key}>
                          <input
                            type="checkbox"
                            checked={!!draft[key]}
                            onChange={(event) => patch(key, event.target.checked)}
                          />
                          {label}
                        </label>
                      ))}
                    </section>
                  )}
                </div>
                <div className="studio-preview">
                  <div className="studio-preview-bar">
                    <span>
                      <Icon name={draft.is_public ? "globe" : "lock-keyhole"} size={16} />
                      {draft.is_public
                        ? ru
                          ? "Публичный профиль"
                          : "Public profile"
                        : ru
                          ? "Профиль скрыт"
                          : "Private profile"}
                    </span>
                    <button
                      type="button"
                      className="studio-text"
                      onClick={() => setNarrow(!narrow)}
                      aria-pressed={narrow}
                    >
                      {narrow
                        ? ru
                          ? "На весь экран"
                          : "Full width"
                        : ru
                          ? "На телефоне"
                          : "Mobile"}
                    </button>
                    <button type="button" className="studio-text" onClick={() => setGuest(true)}>
                      <Icon name="eye" size={16} />
                      {ru ? "Вид для гостя" : "Preview as visitor"}
                    </button>
                  </div>
                  <div className="studio-sample" data-narrow={narrow}>
                    <DossierView profile={visitor} />
                  </div>
                </div>
              </div>
            </fieldset>
          </form>
        </div>
      ) : (
        <>
          {guest && (
            <div className="profile-preview-note">
              <p>
                {profile.is_public
                  ? ru
                    ? "Предпросмотр профиля с текущими настройками приватности."
                    : "Profile preview with the current privacy settings."
                  : ru
                    ? "Профиль скрыт. Ниже показано, как он будет выглядеть после публикации."
                    : "The profile is private. This preview shows how it will look when published."}
              </p>
              <button
                type="button"
                ref={visitorHeading}
                className="dc-ghost"
                onClick={() => setGuest(false)}
              >
                {editing
                  ? ru
                    ? "Вернуться к редактированию"
                    : "Back to editing"
                  : ru
                    ? "Вернуться к профилю"
                    : "Back to profile"}
              </button>
            </div>
          )}
          <DossierView
            profile={guest ? visitor : preview}
            onBureau={guest ? undefined : onBureau}
            onCollection={guest ? undefined : onCollection}
            toolbar={
              !guest && (
                <>
                  <button type="button" className="dc-primary" onClick={beginEdit}>
                    <Icon name="palette" size={16} />
                    {ru ? "Редактировать профиль" : "Edit profile"}
                  </button>
                  <button type="button" className="dc-ghost" onClick={() => setGuest(true)}>
                    <Icon name="eye" size={16} />
                    {ru ? "Вид для гостя" : "Preview as visitor"}
                  </button>
                  <ProfileShare profile={saved} owner />
                  <span className="profile-visibility">
                    {saved.is_public
                      ? ru
                        ? "Публичный профиль"
                        : "Public profile"
                      : ru
                        ? "Профиль скрыт"
                        : "Private profile"}
                  </span>
                </>
              )
            }
          />
        </>
      )}
    </section>
  )
}
