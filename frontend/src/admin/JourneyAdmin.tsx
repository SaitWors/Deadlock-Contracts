import { useState, type FormEvent } from "react"
import { request, useResource } from "../community/api"
import { useLanguage } from "../i18n"
import type { Text } from "../journey/types"
import "./journey-admin.css"

type Entry = {
  id: string
  title: Text
  description: Text
  source: string
  version: number
  awarded: number | null
  enabled: boolean
  reward_enabled: boolean
  editable: boolean
  updated_at: string | null
  season: string | null
  archived: boolean
  rewards: string[]
}
type Data = {
  items: Entry[]
  total: number
  pending: number
  errors: { user_id: string; error: string; attempts: number }[]
  corrections: { user_id: string; id: string; action: string; at: string }[]
}

export default function JourneyAdmin({ csrf }: { csrf: string }) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const [search, setSearch] = useState("")
  const [offset, setOffset] = useState(0)
  const [query, setQuery] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const [account, setAccount] = useState("")
  const {
    data,
    error: loadError,
    loading,
    reload,
  } = useResource<Data>(`/api/owner/journey?offset=${offset}&q=${encodeURIComponent(query)}`)
  const send = async (path: string, body?: object) => {
    if (busy) return
    setBusy(true)
    setError("")
    setNotice("")
    try {
      await request("/api/owner/journey/" + path, csrf, {
        method: body ? "PATCH" : "POST",
        body: body ? JSON.stringify(body) : undefined,
      })
      setNotice(
        body
          ? ru
            ? "Настройки сохранены"
            : "Changes saved"
          : ru
            ? "Пересчёт в очереди"
            : "Recalculation queued",
      )
      if (!body) setAccount("")
      reload()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const edit = (event: FormEvent<HTMLFormElement>, item: Entry) => {
    event.preventDefault()
    const f = new FormData(event.currentTarget)
    void send(encodeURIComponent(item.id), {
      enabled: f.has("enabled"),
      reward_enabled: f.has("rewards"),
      reason: f.get("reason"),
      expected_updated_at: item.updated_at,
    })
  }
  return (
    <div className="journey-control">
      <form
        onSubmit={(e) => {
          e.preventDefault()
          setQuery(search.trim())
          setOffset(0)
        }}
      >
        <input
          type="search"
          aria-label={ru ? "Найти достижение" : "Find an achievement"}
          value={search}
          maxLength={100}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={ru ? "Название, условие или ID" : "Name, rule or ID"}
        />
        <button className="dc-ghost">{ru ? "Найти" : "Search"}</button>
        <button className="dc-ghost" type="button" onClick={reload}>
          {ru ? "Обновить" : "Refresh"}
        </button>
      </form>
      {(error || loadError) && <p role="alert">{error || loadError}</p>}
      {(notice || loading) && (
        <p role="status">{loading ? (ru ? "Загрузка…" : "Loading…") : notice}</p>
      )}
      {data && (
        <>
          <p>
            {ru ? "Найдено" : "Results"} · {data.total}　{ru ? "В очереди" : "Queued"} ·{" "}
            {data.pending}
          </p>
          <details>
            <summary>
              {ru
                ? "Ошибки, последние исправления и пересчёт"
                : "Errors, recent corrections and recalculation"}
            </summary>
            {!data.errors.length && !data.corrections.length && (
              <p>{ru ? "Ошибок и исправлений нет." : "No errors or corrections."}</p>
            )}
            {data.errors.map((e) => (
              <p key={e.user_id}>
                {e.user_id} · {e.error} × {e.attempts}{" "}
                <button type="button" className="dc-ghost" onClick={() => setAccount(e.user_id)}>
                  {ru ? "Выбрать" : "Select"}
                </button>
              </p>
            ))}
            {data.corrections.map((c, i) => (
              <p key={i}>
                {new Date(c.at).toLocaleString(locale)} · {c.user_id} · {c.action} · {c.id}
              </p>
            ))}
            <form
              onSubmit={(e) => {
                e.preventDefault()
                void send("recalculate/" + encodeURIComponent(account.trim()))
              }}
            >
              <input
                aria-label={ru ? "ID игрока" : "Player ID"}
                required
                value={account}
                onChange={(e) => setAccount(e.target.value)}
                maxLength={36}
                placeholder={ru ? "ID игрока" : "Player ID"}
              />
              <button className="dc-ghost" disabled={busy || !account.trim()}>
                {ru ? "Пересчитать одного игрока" : "Recalculate one player"}
              </button>
            </form>
          </details>
          {data.items.map((i) => (
            <details key={i.id + i.updated_at}>
              <summary>
                <b>{i.title[language]}</b> · {i.awarded ?? "—"}{" "}
                {i.archived
                  ? ru
                    ? "· Архив"
                    : "· Archived"
                  : !i.enabled
                    ? ru
                      ? "· Отключено"
                      : "· Disabled"
                    : ""}
              </summary>
              <p>{i.description[language]}</p>
              <p>
                {i.id} · v{i.version} · {i.source} {i.season} · {i.rewards.join(" · ")}
              </p>
              {i.editable ? (
                <form onSubmit={(e) => edit(e, i)}>
                  <label>
                    <input type="checkbox" name="enabled" defaultChecked={i.enabled} />
                    {ru ? "Новые начисления" : "New awards"}
                  </label>
                  <label>
                    <input type="checkbox" name="rewards" defaultChecked={i.reward_enabled} />
                    {ru ? "Оформление доступно" : "Cosmetics available"}
                  </label>
                  <input
                    required
                    name="reason"
                    minLength={3}
                    maxLength={240}
                    placeholder={ru ? "Причина изменения" : "Reason for change"}
                    aria-label={ru ? "Причина изменения" : "Reason for change"}
                  />
                  <button className="dc-ghost" disabled={busy}>
                    {ru ? "Сохранить" : "Save"}
                  </button>
                </form>
              ) : (
                <small>
                  {ru ? "Системное условие. Только просмотр." : "System rule. Read only."}
                </small>
              )}
            </details>
          ))}
          <nav aria-label={ru ? "Страницы каталога" : "Catalogue pages"}>
            <button className="dc-ghost" disabled={!offset} onClick={() => setOffset(offset - 20)}>
              {ru ? "Назад" : "Back"}
            </button>
            <span>
              {offset / 20 + 1} / {Math.max(1, Math.ceil(data.total / 20))}
            </span>
            <button
              className="dc-ghost"
              disabled={offset + 20 >= data.total}
              onClick={() => setOffset(offset + 20)}
            >
              {ru ? "Далее" : "Next"}
            </button>
          </nav>
        </>
      )}
    </div>
  )
}
