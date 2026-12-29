import { useEffect, useRef, useState, type ReactNode } from "react"
import { ApiError, request, useResource } from "../community/api"
import { useLanguage } from "../i18n"
import Icon from "../icons/Icon"
import { Catalog, Inspector, WardrobePanel } from "./Catalog"
import { JourneyContext, Header, ItemLine, Jump, Meter, Portrait, useJourney } from "./common"
import { Calendar, Digest, History, NewRecord, Records } from "./History"
import { Goals, HeroLine, Mastery, Track } from "./Progression"
import Medal from "./Medal"
import type { Changes, Item, Section, Summary } from "./types"
import "./journey.css"

const sections: Record<Section, [string, string]> = {
  overview: ["Обзор", "Overview"],
  path: ["Путь", "Path"],
  catalog: ["Достижения", "Achievements"],
  mastery: ["Мастерство", "Mastery"],
  goals: ["Цели", "Goals"],
  records: ["Рекорды", "Records"],
  history: ["История", "History"],
  rewards: ["Награды", "Rewards"],
  analysis: ["Разбор матча", "Match review"],
}
function route() {
  const [tab, section, id] = window.location.hash.slice(1).split("/")
  const current: Section =
    tab === "achievements"
      ? "catalog"
      : Object.prototype.hasOwnProperty.call(sections, section)
        ? (section as Section)
        : "overview"
  return { section: current, heroId: id && /^\d+$/.test(id) ? Number(id) : undefined }
}

type Player = { id: string; display_name: string; avatar_url: string | null }
function Banner({ player }: { player: Player }) {
  const { data, go, ru, lang, locale, open } = useJourney()
  const { progression: p, rarest } = data
  const hero = data.heroes.find((h) => h.contracts > 0)
  const next = data.track.find(
    (i) => !i.earned && i.enabled && i.rewards.length > 0 && i.target > (data.metrics.level || 1),
  )
  return (
    <header
      className="journey-banner"
      style={{ "--journey-city": 'url("/static/assets/city/eclipse.webp")' } as React.CSSProperties}
    >
      <div className="journey-player">
        <div className="journey-identity">
          <div className="journey-avatar">
            {player.avatar_url ? (
              <img src={player.avatar_url} alt="" />
            ) : (
              player.display_name.slice(0, 1)
            )}
            <b>{p.level}</b>
          </div>
          <div>
            <p className="journey-label">
              {data.equipped.title?.title[lang] || (ru ? "Личный прогресс" : "Personal journey")}
            </p>
            <h1>{player.display_name}</h1>
          </div>
        </div>
        <div className="journey-pair">
          <strong>
            {ru ? "Уровень" : "Level"} {p.level}
          </strong>
          <span>{p.total_xp.toLocaleString(locale)} XP</span>
        </div>
        <Meter label={ru ? "Опыт на уровне" : "Level progress"} value={p.progress_pct} max={100} />
        <div className="journey-pair">
          <span>
            {p.level === 500
              ? ru
                ? "Высший уровень"
                : "Max level"
              : ru
                ? `Ещё ${p.xp_to_next.toLocaleString(locale)} XP до ур. ${p.level + 1}`
                : `${p.xp_to_next.toLocaleString(locale)} XP to level ${p.level + 1}`}
          </span>
          {hero && (
            <button className="journey-favorite" onClick={() => go("mastery", hero.hero_id)}>
              <Portrait id={hero.hero_id} />
              {hero.name[lang]}
            </button>
          )}
        </div>
      </div>
      <div className="journey-badges">
        {next && (
          <button onClick={() => open(next)}>
            <Medal item={next} />
            <span>
              <small>
                {ru ? "Награда за ур." : "Level reward"} {next.target}
              </small>
              <strong>{next.title[lang]}</strong>
            </span>
          </button>
        )}
        {rarest && (
          <button onClick={() => open(rarest)}>
            <Medal item={rarest} />
            <span>
              <small>{ru ? "Самая редкая" : "Rarest achievement"}</small>
              <strong>{rarest.title[lang]}</strong>
            </span>
          </button>
        )}
      </div>
    </header>
  )
}

function Overview() {
  const { data, go, ru } = useJourney()
  return (
    <>
      <Track preview />
      <div className="journey-panes">
        <div>
          <Header action={<Jump to="catalog">{ru ? "Каталог" : "Browse"}</Jump>}>
            {ru ? "Ближайшие достижения" : "Within reach"}
          </Header>
          {data.nearest.slice(0, 3).map((i) => (
            <ItemLine key={i.id} item={i} />
          ))}
          {!data.nearest.length && (
            <p>
              {ru
                ? "Когда появятся новые условия, мы покажем их здесь."
                : "New challenges will appear here as they become available."}
            </p>
          )}
        </div>
        <div>
          <Goals preview />
          <Header action={<Jump to="mastery">{ru ? "Все" : "View all"}</Jump>}>
            {ru ? "Мастерство героев" : "Hero mastery"}
          </Header>
          {data.heroes
            .filter((h) => h.points || h.cards)
            .slice(0, 3)
            .map((hero) => (
              <HeroLine key={hero.hero_id} hero={hero} select={() => go("mastery", hero.hero_id)} />
            ))}
          {!data.heroes.some((h) => h.points || h.cards) && (
            <p>
              {ru
                ? "Выполните контракт за любимого героя, чтобы начать путь."
                : "Complete a contract on your favorite hero to start earning mastery."}
            </p>
          )}
        </div>
      </div>
      <div className="journey-panes">
        <Digest preview />
        <Calendar preview />
      </div>
      <div className="journey-panes">
        <div>
          <Header action={<Jump to="rewards">{ru ? "Витрина" : "Showcase"}</Jump>}>
            {ru ? "Недавние награды" : "Recent rewards"}
          </Header>
          {data.latest.slice(0, 3).map((i) => (
            <ItemLine key={i.id} item={i} compact />
          ))}
          {!data.latest.length && (
            <p>{ru ? "Здесь будут ваши первые медали." : "Your first medals will appear here."}</p>
          )}
        </div>
        <Records preview />
      </div>
    </>
  )
}

type Props = { player: Player; csrf: string; profile: () => void; analysis: ReactNode }
export default function Journey({ player, csrf, profile, analysis }: Props) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const [{ section, heroId }, setRoute] = useState(route)
  const [selected, open] = useState<Item | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [delayed, setDelayed] = useState(false)
  const lock = useRef(false)
  const {
    data,
    setData,
    reload,
    loading,
    error: loadError,
  } = useResource<Summary>("/api/journey", { reloadOnLanguageChange: false })
  useEffect(() => {
    const change = () => {
      setRoute(route())
      open(null)
      setError("")
    }
    window.addEventListener("hashchange", change)
    return () => window.removeEventListener("hashchange", change)
  }, [])
  const go = (next: Section, id?: number) => {
    const path =
      next === "overview"
        ? "progress"
        : next === "catalog" && !id
          ? "achievements"
          : "progress/" + next + (id ? "/" + id : "")
    window.location.hash = path
  }
  useEffect(() => {
    if (data?.status !== "pending" || busy) return
    let timer: number
    const controller = new AbortController()
    const deadline = window.setTimeout(() => {
      controller.abort()
      window.clearTimeout(timer)
      setDelayed(true)
    }, 75000)
    let attempts = 0
    setDelayed(false)
    const poll = async () => {
      try {
        const next = await request<Summary>("/api/journey", "", { signal: controller.signal })
        if (controller.signal.aborted) return
        if (next.status !== "pending") {
          setData(next)
          return
        }
      } catch (reason) {
        if (controller.signal.aborted) return
        if (reason instanceof ApiError && reason.status === 401) {
          open(null)
          setData(null)
          return
        }
      }
      if (++attempts < 8) timer = window.setTimeout(poll, Math.min(10000, 2000 * attempts))
      else setDelayed(true)
    }
    timer = window.setTimeout(poll, 2000)
    return () => {
      window.clearTimeout(timer)
      window.clearTimeout(deadline)
      controller.abort()
    }
  }, [data?.status, busy, setData])
  const save = async (changes?: Changes) => {
    if (lock.current) return false
    lock.current = true
    setBusy(true)
    setError("")
    const abort = new AbortController()
    const timer = setTimeout(() => abort.abort(), 15000)
    try {
      if (changes) {
        const result = await request<Summary>("/api/journey", csrf, {
          method: "PATCH",
          body: JSON.stringify(changes),
          signal: abort.signal,
        })
        setData(result)
      } else {
        await request("/api/journey/refresh", csrf, { method: "POST", signal: abort.signal })
        setData((previous) => previous && { ...previous, status: "pending" })
      }
      return true
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) {
        open(null)
        setData(null)
        return false
      }
      setError(
        reason instanceof ApiError && reason.status === 429
          ? ru
            ? "Подождите минуту и попробуйте ещё раз."
            : "Wait a minute and try again."
          : ru
            ? "Не удалось обновить прогресс. Проверьте данные и повторите."
            : "Could not update your journey. Review your selection and retry.",
      )
      return false
    } finally {
      clearTimeout(timer)
      lock.current = false
      setBusy(false)
    }
  }
  if (loading)
    return <p role="status">{ru ? "Открываем личный прогресс…" : "Loading your journey…"}</p>
  if (loadError || !data)
    return (
      <>
        <p role="alert">
          {ru ? "Не удалось загрузить прогресс." : "Could not load your journey."}{" "}
          <button className="dc-ghost" onClick={reload}>
            {ru ? "Повторить" : "Retry"}
          </button>
        </p>
        {analysis}
      </>
    )
  const ready = !!data.updated_at
  const pending = data.status === "pending"
  const fallback =
    section === "catalog" || section === "rewards" || section === "path" || section === "analysis"
  return (
    <JourneyContext.Provider value={{ data, go, profile, open, save, busy, error }}>
      <section className="journey-shell" aria-label={ru ? "Личный прогресс" : "Personal journey"}>
        {section === "overview" ? (
          <Banner player={player} />
        ) : (
          section !== "analysis" && (
            <div className="journey-title">
              <h1>{sections[section][ru ? 0 : 1]}</h1>
              <span>
                {ru ? "Постоянные достижения" : "Permanent achievements"} · {data.earned} /{" "}
                {data.total}
              </span>
            </div>
          )
        )}
        <nav className="journey-nav" aria-label={ru ? "Разделы прогресса" : "Journey sections"}>
          {(Object.keys(sections) as Section[]).map((key) => (
            <button
              key={key}
              aria-current={section === key ? "page" : undefined}
              onClick={() => go(key)}
            >
              {sections[key][ru ? 0 : 1]}
            </button>
          ))}
        </nav>
        {section !== "analysis" && (
          <>
            {data.status !== "ready" && (
              <aside className="journey-notice">
                <p role="status">
                  {pending
                    ? ru
                      ? "Собираем подтверждённые результаты. Можно вернуться позже."
                      : "Collecting verified results. You can come back later."
                    : data.status === "untracked"
                      ? ru
                        ? "Соберите историю, чтобы увидеть мастерство героев и личные рекорды. Учтём только сохранённые результаты."
                        : "Build your history to see hero mastery and personal bests. Only stored results count."
                      : ru
                        ? "Обновление временно недоступно."
                        : "Updates are temporarily unavailable."}
                </p>
                {!pending && (
                  <button className="journey-btn" disabled={busy} onClick={() => save()}>
                    {data.status === "untracked"
                      ? ru
                        ? "Собрать историю"
                        : "Build history"
                      : ru
                        ? "Повторить"
                        : "Try again"}
                  </button>
                )}
                {pending && delayed && (
                  <button className="journey-link" onClick={reload}>
                    {ru ? "Проверить" : "Check status"}
                  </button>
                )}
              </aside>
            )}
            {data.pending && (
              <p role="status">
                {ru
                  ? "Ожидаем подтверждения матча. Результат появится после проверки."
                  : "Waiting for match confirmation. Results appear after verification."}
              </p>
            )}
            {ready && <NewRecord accountId={player.id} />}
            {error && !selected && <p role="alert">{error}</p>}
          </>
        )}
        {!ready && !fallback ? (
          <Track preview />
        ) : section === "overview" ? (
          <Overview />
        ) : section === "path" ? (
          <Track />
        ) : section === "catalog" ? (
          <Catalog key={heroId || 0} heroId={heroId} />
        ) : section === "goals" ? (
          <Goals />
        ) : section === "mastery" ? (
          <Mastery heroId={heroId} />
        ) : section === "records" ? (
          <Records />
        ) : section === "history" ? (
          <History />
        ) : section === "rewards" ? (
          <>
            <WardrobePanel />
            <Catalog reward />
          </>
        ) : (
          analysis
        )}
        {ready && section !== "analysis" && (
          <div className="journey-pair journey-footer">
            <span>
              {ru ? "Обновлено" : "Updated"} · {new Date(data.updated_at!).toLocaleString(locale)}
            </span>
            <button className="journey-link" disabled={busy || pending} onClick={() => save()}>
              <Icon name="repeat" size={16} />
              {ru ? "Обновить" : "Refresh"}
            </button>
          </div>
        )}
        {selected && (
          <Inspector
            item={selected}
            close={() => {
              open(null)
              setError("")
            }}
          />
        )}
      </section>
    </JourneyContext.Provider>
  )
}
