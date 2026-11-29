import { useEffect, useId, useRef, type ReactNode } from "react"
import "./souls.css"

export default function SoulDialog({
  title,
  closeLabel,
  close,
  children,
}: {
  title: string
  closeLabel: string
  close: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (dialog.showModal) dialog.showModal()
    else dialog.open = true
    return () => dialog.close?.()
  }, [])
  return (
    <dialog
      ref={ref}
      className="souls-dialog"
      aria-labelledby={id}
      onCancel={(event) => {
        event.preventDefault()
        close()
      }}
    >
      <header>
        <h2 id={id}>{title}</h2>
        <button type="button" onClick={close} aria-label={closeLabel}>
          ×
        </button>
      </header>
      {children}
    </dialog>
  )
}
