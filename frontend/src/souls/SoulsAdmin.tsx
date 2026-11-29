import { useState } from "react"
import { request, useResource } from "../community/api"
import { useLanguage } from "../i18n"
import SoulDialog from "./SoulDialog"
import { entryLabel, SOULS_ADMIN, soulError, type LedgerEntry, type LedgerPage } from "./types"

const options = {
  duplicate_protection: ["Защита от дубликатов", "Duplicate protection"],
  extraction_enabled: ["Извлечение душ", "Soul extraction"],
  envelopes_enabled: ["Дополнительные конверты", "Extra envelopes"],
  rewards_enabled: ["Награды за дела", "Case rewards"],
} as const
type Flags = Record<keyof typeof options, boolean>
type Policy = Flags & {
  revision: number
  version: string
  price: number
  case_reward: number
  extraction_values: Record<string, number>
  rewards_active_since: string | null
}
type Source = { kind: string; count: number; net: number }
type Report = {
  policy: Policy
  policy_versions: string[]
  circulating: number
  holders: number
  debt: number
  net_issued: number
  issued: number
  spent: number
  corrections: number
  recycled: number
  participants: number
  active_users: number
  rejected: number
  ranks: Record<string, number>
  sources: Source[]
  legacy: {
    balances: { scope: string; holders: number; net: number; anomalies: number }[]
    sources: { scope: string; reason: string; count: number; net: number }[]
  }
}

export default function SoulsAdmin({ csrf }: { csrf: string }) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const [days, setDays] = useState(30)
  const [offset, setOffset] = useState(0)
  const [showHistory, setShowHistory] = useState(false)
  const [correction, setCorrection] = useState<LedgerEntry | null>(null)
  const [reason, setReason] = useState("")
  const [draft, setDraft] = useState<{
    revision: number
    changes: Partial<Flags & { version: string }>
  } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [historyRevision, setHistoryRevision] = useState(0)
  const report = useResource<Report>(`${SOULS_ADMIN}?days=${days}`)
  const data = report.data
  const fmt = (value: number) => value.toLocaleString(locale)
  const apply = async () => {
    if (!draft || busy) return
    setBusy(true)
    setError("")
    try {
      await request<Policy>(SOULS_ADMIN + "/policy", csrf, {
        method: "PATCH",
        body: JSON.stringify({ revision: draft.revision, ...draft.changes }),
      })
      setDraft(null)
    } catch (failure) {
      setDraft(null)
      setError(soulError(failure, ru))
    } finally {
      report.reload()
      setBusy(false)
    }
  }
  const reverse = async () => {
    if (!correction || busy || reason.trim().length < 8) return
    setBusy(true)
    setError("")
    try {
      await request(`${SOULS_ADMIN}/cases/${correction.source_id}/correct`, csrf, {
        method: "POST",
        body: JSON.stringify({ reason }),
      })
      setCorrection(null)
      setHistoryRevision((value) => value + 1)
      report.reload()
    } catch (failure) {
      setError(soulError(failure, ru))
    } finally {
      setBusy(false)
    }
  }
  const edit = (patch: Partial<Flags & { version: string }>) => {
    if (!data) return
    setDraft((prior) => ({
      revision: prior?.revision ?? data.policy.revision,
      changes: { ...prior?.changes, ...patch },
    }))
  }
  return (
    <article className="dc-panel">
      <h2>{ru ? "Экономика душ" : "Souls Economy"}</h2>
      <label>
        {ru ? "Период" : "Period"}{" "}
        <select value={days} onChange={(event) => setDays(Number(event.target.value))}>
          {[7, 30, 90].map((value) => (
            <option key={value} value={value}>
              {value} {ru ? "дн." : "days"}
            </option>
          ))}
        </select>
      </label>
      {(error || report.error) && (
        <p role="alert">
          {error || report.error}{" "}
          <button className="dc-ghost" onClick={report.reload}>
            {ru ? "Обновить" : "Refresh"}
          </button>
        </p>
      )}
      {report.loading && <p role="status">{ru ? "Загрузка экономики…" : "Loading economy…"}</p>}
      {data && (
        <>
          <dl className="dc-admin-grid">
            {[
              [ru ? "В обращении" : "In circulation", data.circulating],
              [ru ? "Ненулевой баланс" : "Nonzero wallets", data.holders],
              [ru ? "Общий долг" : "Outstanding debt", data.debt],
              [ru ? "Начислено" : "Issued", data.issued],
              [ru ? "Потрачено" : "Spent", data.spent],
              [ru ? "Корректировки" : "Corrections", data.corrections],
              [ru ? "Чистая эмиссия" : "Net issuance", data.net_issued],
              [ru ? "Переработано дублей" : "Duplicates extracted", data.recycled],
              [ru ? "Отклонённые операции" : "Rejected attempts", data.rejected],
            ].map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{fmt(Number(value))}</dd>
              </div>
            ))}
            <div>
              <dt>{ru ? "Участие за период" : "Participation this period"}</dt>
              <dd>
                {data.participants} / {data.active_users} (
                {data.active_users
                  ? ((data.participants * 100) / data.active_users).toFixed(1)
                  : "0"}
                %)
              </dd>
            </div>
          </dl>
          <p>
            {Object.entries(data.ranks)
              .map(([rank, count]) => `${rank} ×${fmt(count)}`)
              .join(" · ")}
          </p>
          <ul className="souls-entries">
            {data.sources.map((source) => (
              <li key={source.kind}>
                <span>
                  {entryLabel(source.kind, ru)} · {fmt(source.count)}
                </span>
                <b>{fmt(source.net)}</b>
              </li>
            ))}
          </ul>
          <h3>
            {ru ? "Действующая политика" : "Current policy"} · {data.policy.version}
          </h3>
          <p>
            {ru ? "Цена конверта" : "Envelope price"} · {data.policy.price} /{" "}
            {ru ? "За дело" : "Case reward"} · {data.policy.case_reward}
          </p>
          <p>
            {Object.entries(data.policy.extraction_values)
              .map(([rank, value]) => `${rank} +${value}`)
              .join(" · ")}
          </p>
          <div className="souls-options">
            {data.policy_versions.length > 1 && (
              <label>
                {ru ? "Версия политики" : "Policy version"}{" "}
                <select
                  value={draft?.changes.version ?? data.policy.version}
                  onChange={(event) => edit({ version: event.target.value })}
                >
                  {data.policy_versions.map((version) => (
                    <option key={version}>{version}</option>
                  ))}
                </select>
              </label>
            )}
            {Object.entries(options).map(([key, label]) => {
              const flag = key as keyof Flags
              return (
                <label key={key} className="archive-check">
                  <input
                    type="checkbox"
                    checked={draft?.changes[flag] ?? data.policy[flag]}
                    disabled={busy}
                    onChange={(event) => edit({ [flag]: event.target.checked })}
                  />
                  {label[ru ? 0 : 1]}
                </label>
              )
            })}
            <div>
              <button
                type="button"
                className="dc-primary"
                disabled={!draft || busy}
                onClick={() => void apply()}
              >
                {ru ? "Применить настройки" : "Apply policy settings"}
              </button>
            </div>
          </div>
          <details>
            <summary>{ru ? "Аудит старых жетонов" : "Audit old tokens"}</summary>
            <ul className="souls-entries">
              {data.legacy.balances.map((row) => (
                <li key={row.scope}>
                  <span>
                    {row.scope} · {ru ? "кошельков" : "wallets"} {row.holders} ·{" "}
                    {ru ? "аномалий" : "anomalies"} {row.anomalies}
                  </span>
                  <b>{fmt(row.net)}</b>
                </li>
              ))}
              {data.legacy.sources.map((row) => (
                <li key={row.scope + row.reason}>
                  <span>
                    {row.scope} · {row.reason} ({row.count})
                  </span>
                  <b>{fmt(row.net)}</b>
                </li>
              ))}
            </ul>
          </details>
        </>
      )}
      <button
        type="button"
        className="dc-ghost"
        aria-expanded={showHistory}
        onClick={() => setShowHistory(!showHistory)}
      >
        {ru ? "История операций" : "Transaction history"}
      </button>
      {showHistory && (
        <AdminHistory
          offset={offset}
          setOffset={setOffset}
          revision={historyRevision}
          onCorrect={(entry) => {
            setCorrection(entry)
            setReason("")
            setError("")
          }}
        />
      )}
      {correction && (
        <SoulDialog
          title={ru ? "Скорректировать награду за дело" : "Reverse a case reward"}
          closeLabel={ru ? "Закрыть" : "Close"}
          close={() => setCorrection(null)}
        >
          <p>
            {ru ? "Списание" : "Debit"} · {correction.delta}
          </p>
          <label>
            {ru ? "Причина отмены результата" : "Reason the result was cancelled"}
            <input
              maxLength={300}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          {error && <p role="alert">{error}</p>}
          <button
            type="button"
            disabled={busy || reason.trim().length < 8}
            onClick={() => void reverse()}
          >
            {ru ? "Подтвердить корректировку" : "Confirm correction"}
          </button>
        </SoulDialog>
      )}
    </article>
  )
}

function AdminHistory({
  offset,
  setOffset,
  revision,
  onCorrect,
}: {
  offset: number
  setOffset: (offset: number) => void
  revision: number
  onCorrect: (entry: LedgerEntry) => void
}) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const history = useResource<LedgerPage>(
    `${SOULS_ADMIN}/history?offset=${offset}&revision=${revision}`,
  )
  return (
    <>
      {history.error && <p role="alert">{history.error}</p>}
      {history.loading && <p role="status">{ru ? "Загрузка…" : "Loading…"}</p>}
      {history.data?.items.length === 0 && (
        <p>{ru ? "Операций пока нет." : "No transactions yet."}</p>
      )}
      <ul className="souls-entries">
        {history.data?.items.map((entry) => (
          <li key={entry.id}>
            <div>
              {entryLabel(entry.kind, ru)} · {entry.delta.toLocaleString(locale)}
              <time dateTime={entry.created_at}>
                {new Date(entry.created_at).toLocaleString(locale)}
              </time>
              <small>
                {entry.user_id} / {entry.source_id}
              </small>
              {entry.data.reason && <small>{entry.data.reason}</small>}
            </div>
            {entry.kind === "CASE_REWARD" && (
              <button className="dc-ghost" onClick={() => onCorrect(entry)}>
                {ru ? "Корректировка" : "Reverse"}
              </button>
            )}
          </li>
        ))}
      </ul>
      {(offset > 0 || history.data?.has_more) && (
        <div className="archive-actions">
          <button disabled={offset === 0 || history.loading} onClick={() => setOffset(offset - 20)}>
            {ru ? "Назад" : "Previous"}
          </button>
          <button disabled={!history.data?.has_more} onClick={() => setOffset(offset + 20)}>
            {ru ? "Далее" : "Next"}
          </button>
        </div>
      )}
    </>
  )
}
