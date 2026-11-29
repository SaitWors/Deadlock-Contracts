import { useState } from "react"
import { useResource } from "../community/api"
import { useLanguage } from "../i18n"
import SoulDialog from "./SoulDialog"
import { entryLabel, SOULS, type LedgerPage, type Wallet } from "./types"
import icon from "./souls.png"

export default function SoulWallet({
  wallet,
  close,
  navigate,
  revision,
}: {
  wallet: Wallet
  close: () => void
  navigate: (view: "collection" | "packs") => void
  revision: number
}) {
  const { locale, language } = useLanguage()
  const ru = language === "ru"
  const [offset, setOffset] = useState(0)
  const history = useResource<LedgerPage>(`${SOULS}/history?offset=${offset}&refresh=${revision}`)
  return (
    <SoulDialog
      title={ru ? "Кошелёк душ" : "Souls wallet"}
      closeLabel={ru ? "Закрыть" : "Close"}
      close={close}
    >
      <div className="souls-balance">
        <img src={icon} width="14" height="25" alt="" />
        <strong>{wallet.balance.toLocaleString(locale)}</strong> {ru ? "душ" : "Souls"}
      </div>
      {wallet.debt > 0 && (
        <p>
          {ru ? "Долг по корректировкам" : "Outstanding corrections"} ·{" "}
          {wallet.debt.toLocaleString(locale)}
        </p>
      )}
      <p>
        {ru
          ? "Души можно потратить на дополнительный конверт в коллекции."
          : "Spend Souls on an extra envelope in your collection."}
      </p>
      <div className="archive-actions">
        <button onClick={() => navigate("packs")}>{ru ? "К конвертам" : "View envelopes"}</button>
        <button onClick={() => navigate("collection")}>
          {ru ? "К дубликатам" : "View duplicates"}
        </button>
      </div>
      <h3>{ru ? "История операций" : "Transaction history"}</h3>
      {history.loading && (
        <p role="status">{ru ? "Загружаем операции…" : "Loading transactions…"}</p>
      )}
      {history.error && (
        <p role="alert">
          <button onClick={history.reload}>{ru ? "Загрузить ещё раз" : "Try again"}</button>
        </p>
      )}
      {history.data?.items.length === 0 && (
        <p>{ru ? "Операций пока нет." : "No transactions yet."}</p>
      )}
      <ul className="souls-entries">
        {history.data?.items.map((entry) => (
          <li key={entry.id}>
            <div>
              {entryLabel(entry.kind, ru)}
              {entry.data.ranks && (
                <small>
                  {Object.entries(entry.data.ranks)
                    .map(([rank, count]) => `${rank} ×${count}`)
                    .join(" · ")}
                </small>
              )}
              <time dateTime={entry.created_at}>
                {new Date(entry.created_at).toLocaleString(locale)}
              </time>
            </div>
            <strong data-credit={entry.delta > 0}>
              {entry.delta > 0 ? "+" : "−"}
              {Math.abs(entry.delta).toLocaleString(locale)}
            </strong>
          </li>
        ))}
      </ul>
      {(offset > 0 || history.data?.has_more) && (
        <div className="archive-actions">
          <button disabled={!offset || history.loading} onClick={() => setOffset(offset - 20)}>
            {ru ? "Назад" : "Previous"}
          </button>
          <button disabled={!history.data?.has_more} onClick={() => setOffset(offset + 20)}>
            {ru ? "Далее" : "Next"}
          </button>
        </div>
      )}
    </SoulDialog>
  )
}
