import { useEffect, useRef, useState } from "react"
import { useEffectsQuality } from "../Appearance"
import { useLanguage } from "../i18n"
import { animateSoulShatter } from "./shatter-motion"
import type { ExtractReceipt } from "./types"
import icon from "./souls.png"
import "./shatter.css"

export default function SoulShatter({
  receipt,
  before,
}: {
  receipt: ExtractReceipt
  before: number
}) {
  const { language, locale } = useLanguage()
  const ru = language === "ru"
  const canvas = useRef<HTMLCanvasElement>(null)
  const [progress, setProgress] = useState(0)
  const [skipped, setSkipped] = useState(false)
  const quality = useEffectsQuality()
  const ready = skipped || progress === 1
  useEffect(() => {
    if (!canvas.current || ready) return
    const lite = quality === "LITE"
    return animateSoulShatter(canvas.current, receipt.designs, icon, lite, setProgress)
  }, [receipt, quality, ready])
  const credit = Math.max(0, (progress - 0.68) / 0.32)
  const count = ready
    ? receipt.balance_after
    : Math.round(before + (receipt.balance_after - before) * credit)
  return (
    <div className="soul-shatter" data-complete={ready}>
      <canvas ref={canvas} aria-hidden="true" />
      <div className="souls-balance" role={ready ? "status" : undefined}>
        <img src={icon} alt="" width="14" height="25" />
        {ready && <strong>+{receipt.delta.toLocaleString(locale)} · </strong>}
        <span>
          {ru ? "Баланс" : "Balance"} · {count.toLocaleString(locale)}
        </span>
      </div>
      {!ready && (
        <button type="button" onClick={() => setSkipped(true)}>
          {ru ? "Пропустить эффект" : "Skip effect"}
        </button>
      )}
    </div>
  )
}
