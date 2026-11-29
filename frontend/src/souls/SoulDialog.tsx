import { useLayoutEffect, useId, useRef, type ReactNode } from "react"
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
  useLayoutEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    const trigger = document.activeElement
    const previousOverflow = document.body.style.overflow
    if (dialog.showModal) dialog.showModal()
    else dialog.open = true
    document.body.style.overflow = "hidden"
    return () => {
      dialog.close?.()
      document.body.style.overflow = previousOverflow
      requestAnimationFrame(() => {
        if (
          trigger instanceof HTMLElement &&
          trigger.isConnected &&
          !trigger.matches(":disabled") &&
          !document.querySelector("dialog[open]")
        )
          trigger.focus({ preventScroll: true })
      })
    }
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
