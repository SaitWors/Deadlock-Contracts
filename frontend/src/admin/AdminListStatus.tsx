import { useAdminCopy } from "./admin-copy"

export type ListState = "loading" | "ready" | "error"

export default function AdminListStatus({ state, retry }: { state: ListState; retry: () => void }) {
  const { copy } = useAdminCopy()
  if (state === "ready") return null
  if (state === "error")
    return (
      <div role="alert" className="dc-admin-load-error">
        {copy("Не удалось загрузить данные.")}
        <button type="button" className="dc-ghost" onClick={retry}>
          {copy("Повторить")}
        </button>
      </div>
    )
  return (
    <div role="status" className="dc-admin-loading">
      {copy("Загрузка…")}
    </div>
  )
}
