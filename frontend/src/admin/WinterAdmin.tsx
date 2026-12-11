import { useState, type FormEvent } from "react"
import { request, useResource } from "../community/api"
import { localizeServerText, useLanguage } from "../i18n"
import { useWinter } from "../winter/WinterProvider"
import "./winter-admin.css"

type Settings = {
  revision: number
  theme_enabled: boolean
  tree_enabled: boolean
  starts_at: string
  ends_at: string
  claims_end_at: string
  locked: boolean
  pack_id: string | null
  pack_revision: number | null
  rules: { thresholds: number[]; minimum_contribution: number; reward_stages: number[] }
  available_packs: { id: string; title: string; active: boolean }[]
  checked_at: string | null
  check_failed: boolean
  total: number
  participants: number
  issued: number
}

function localInput(date: string) {
  const instant = new Date(date)
  return new Date(instant.getTime() - instant.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 16)
}

export default function WinterAdmin({ csrf }: { csrf: string }) {
  const { language } = useLanguage()
  const ru = language === "ru"
  const [expanded, setExpanded] = useState(false)
  return (
    <details
      className="archive-owner-tools"
      onToggle={(event) => setExpanded(event.currentTarget.open)}
    >
      <summary>Winter Ritual 2026</summary>
      {expanded && <WinterSettings csrf={csrf} ru={ru} />}
    </details>
  )
}

function WinterSettings({ csrf, ru }: { csrf: string; ru: boolean }) {
  const state = useResource<Settings>("/api/owner/winter")
  if (!state.data) {
    return (
      <p role={state.error ? "alert" : "status"}>
        {state.error || (ru ? "Загрузка настроек…" : "Loading settings…")}{" "}
        {state.error && (
          <button type="button" onClick={state.reload}>
            {ru ? "Повторить" : "Retry"}
          </button>
        )}
      </p>
    )
  }
  return (
    <SettingsForm key={state.data.revision} data={state.data} csrf={csrf} reload={state.reload} />
  )
}

function SettingsForm({
  data,
  csrf,
  reload,
}: {
  data: Settings
  csrf: string
  reload: () => void
}) {
  const { language, locale } = useLanguage()
  const { refresh } = useWinter()
  const ru = language === "ru"
  const [saved, setSaved] = useState(data)
  const [dates, setDates] = useState({
    starts_at: localInput(data.starts_at),
    ends_at: localInput(data.ends_at),
    claims_end_at: localInput(data.claims_end_at),
  })
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const [busy, setBusy] = useState(false)
  const locked = data.locked || saved.locked
  const save = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError("")
    setNotice("")
    try {
      const current = await request<Settings>("/api/owner/winter", csrf, {
        method: "PUT",
        body: JSON.stringify({
          revision: saved.revision,
          theme_enabled: saved.theme_enabled,
          tree_enabled: saved.tree_enabled,
          starts_at: locked ? saved.starts_at : new Date(dates.starts_at).toISOString(),
          ends_at: locked ? saved.ends_at : new Date(dates.ends_at).toISOString(),
          claims_end_at: locked ? saved.claims_end_at : new Date(dates.claims_end_at).toISOString(),
          pack_id: saved.pack_id,
          ...saved.rules,
        }),
      })
      setSaved(current)
      setNotice(ru ? "Настройки сохранены." : "Settings saved.")
      refresh()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="archive-form winter-admin-form" onSubmit={(event) => void save(event)}>
      <div className="winter-admin-stats">
        <span>
          {ru ? "Контракты" : "Contracts"} <b>{saved.total}</b>
        </span>
        <span>
          {ru ? "Участники" : "Participants"} <b>{saved.participants}</b>
        </span>
        <span>
          {ru ? "Выдано паков" : "Packs issued"} <b>{saved.issued}</b>
        </span>
      </div>
      {saved.checked_at && (
        <p>
          {ru ? "Последний подсчёт" : "Last reconciliation"}{" "}
          {new Date(saved.checked_at).toLocaleString(locale)}
        </p>
      )}
      {saved.check_failed && (
        <p role="alert">
          {ru
            ? "Последний подсчёт не удался. Воркер повторит попытку."
            : "Reconciliation failed. The worker will retry."}
        </p>
      )}
      {locked && (
        <p>
          {ru
            ? "Сроки, пороги и версия пака закреплены с начала события. Оформление и начисление можно переключать."
            : "Dates, thresholds and the pack version are pinned. The theme and scoring can still be toggled."}
        </p>
      )}
      <fieldset disabled={busy}>
        <label className="archive-check">
          <input
            type="checkbox"
            checked={saved.theme_enabled}
            onChange={(event) => setSaved({ ...saved, theme_enabled: event.target.checked })}
          />
          {ru ? "Зимнее оформление" : "Winter theme"}
        </label>
        <label className="archive-check">
          <input
            type="checkbox"
            checked={saved.tree_enabled}
            onChange={(event) => setSaved({ ...saved, tree_enabled: event.target.checked })}
          />
          {ru ? "Начислять прогресс ёлки" : "Score tree progress"}
        </label>
      </fieldset>
      <fieldset disabled={busy || locked}>
        <legend>{ru ? "Сроки по местному времени" : "Schedule in local time"}</legend>
        {(
          [
            ["starts_at", ru ? "Начало" : "Start"],
            ["ends_at", ru ? "Конец события" : "End of event"],
            ["claims_end_at", ru ? "Конец выдачи наград" : "Claim deadline"],
          ] as const
        ).map(([field, label]) => (
          <label key={field}>
            {label}
            <input
              type="datetime-local"
              required
              value={dates[field]}
              onChange={(event) => setDates({ ...dates, [field]: event.target.value })}
            />
          </label>
        ))}
        <label>
          {ru ? "Пак для наград" : "Reward pack"}
          <select
            value={saved.pack_id ?? ""}
            onChange={(event) => setSaved({ ...saved, pack_id: event.target.value || null })}
          >
            <option value="">{ru ? "Выбрать сезонный пак" : "Choose a seasonal pack"}</option>
            {saved.available_packs.map((pack) => (
              <option key={pack.id} value={pack.id} disabled={!pack.active}>
                {pack.title}
              </option>
            ))}
          </select>
          {saved.pack_revision && (
            <small>
              {ru ? "Версия" : "Revision"} {saved.pack_revision}
            </small>
          )}
        </label>
        <label>
          {ru ? "Минимальный личный вклад" : "Minimum personal contribution"}
          <input
            type="number"
            min={1}
            max={100000}
            required
            value={saved.rules.minimum_contribution}
            onChange={(event) =>
              setSaved({
                ...saved,
                rules: { ...saved.rules, minimum_contribution: Number(event.target.value) },
              })
            }
          />
        </label>
        <div className="winter-admin-milestones">
          {saved.rules.thresholds.map((target, index) => {
            const stage = index + 1
            return (
              <div key={stage}>
                <label>
                  {ru ? "Порог этапа" : "Milestone target"} {stage}
                  <input
                    type="number"
                    min={1}
                    max={100000}
                    required
                    value={target}
                    onChange={(event) => {
                      const value = Number(event.target.value)
                      setSaved({
                        ...saved,
                        rules: {
                          ...saved.rules,
                          thresholds: saved.rules.thresholds.map((n, i) =>
                            i === index ? value : n,
                          ),
                        },
                      })
                    }}
                  />
                </label>
                <label className="archive-check">
                  <input
                    type="checkbox"
                    checked={saved.rules.reward_stages.includes(stage)}
                    onChange={(event) => {
                      const stages = saved.rules.reward_stages.filter((value) => value !== stage)
                      if (event.target.checked) stages.push(stage)
                      setSaved({
                        ...saved,
                        rules: { ...saved.rules, reward_stages: stages.sort((a, b) => a - b) },
                      })
                    }}
                  />
                  {ru ? "Выдать пак" : "Award pack"}
                </label>
              </div>
            )
          })}
        </div>
      </fieldset>
      {error && <p role="alert">{localizeServerText(error, language)}</p>}
      {notice && <p role="status">{notice}</p>}
      <div className="archive-actions">
        <button className="archive-primary" disabled={busy}>
          {ru ? "Сохранить настройки" : "Save settings"}
        </button>
        <button type="button" disabled={busy} onClick={reload}>
          {ru ? "Обновить статус" : "Refresh status"}
        </button>
      </div>
    </form>
  )
}
