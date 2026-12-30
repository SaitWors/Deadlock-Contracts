import type { PointerEvent } from "react"

export function tiltSleeve(event: PointerEvent<HTMLElement>) {
  const { left, top, width, height } = event.currentTarget.getBoundingClientRect()
  if (!width || !height) return
  const x = (event.clientX - left) / width
  const y = (event.clientY - top) / height
  const style = event.currentTarget.style
  style.setProperty("--pack-x", `${x * 100}%`)
  style.setProperty("--pack-y", `${y * 100}%`)
  style.setProperty("--pack-rx", `${(0.5 - y) * 12}deg`)
  style.setProperty("--pack-ry", `${(x - 0.5) * 14}deg`)
}
export function restSleeve(event: PointerEvent<HTMLElement>) {
  for (const name of ["--pack-x", "--pack-y", "--pack-rx", "--pack-ry"]) {
    event.currentTarget.style.removeProperty(name)
  }
}

// Original Night Post illustration generated for this release. The detachable seam
// and foil highlights are independent of the printed WebP.
export default function PackSleeve() {
  return (
    <>
      <span className="pack-envelope-body">
        <span>Deadlock Contracts</span>
      </span>
      <span className="pack-tear-light" />
      <span className="pack-tear-strip">
        <b>✦</b>
      </span>
    </>
  )
}
