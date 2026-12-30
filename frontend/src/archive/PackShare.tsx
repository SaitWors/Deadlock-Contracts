import { useEffect, useRef, useState } from "react"
import { useLanguage } from "../i18n"
import { CARD_RANK_COLORS } from "./card-palette"
import { RANKS, type Receipt } from "./types"
import "./pack-share.css"

const ink = "#102828"
const paper = "#fff1ce"
const gold = "#dfba75"
const oracle = '"Valve Oracle", Georgia, serif'
const filename = "deadlock-contracts.png"

async function artwork(path: string | null, signal: AbortSignal) {
  if (!path) return
  try {
    const url = new URL(path, location.origin)
    if (url.origin !== location.origin || !/^https?:$/.test(url.protocol)) return
    const response = await fetch(url, { signal, mode: "same-origin", redirect: "error" })
    if (response.ok) return await createImageBitmap(await response.blob())
  } catch {
    // Offline, withdrawn and unsupported art all use the engraved edition.
  }
}

function printSheet(
  canvas: HTMLCanvasElement,
  receipt: Receipt,
  ru: boolean,
  [logo, ...art]: Array<ImageBitmap | undefined>,
) {
  const { items } = receipt
  const w = (canvas.width = items.length === 1 ? 960 : items.length === 2 ? 1280 : 1600)
  const h = (canvas.height = items.length > 3 ? 900 : 1040)
  const ctx = canvas.getContext("2d")
  if (!ctx) throw new Error("Canvas unavailable")
  ctx.textAlign = "center"
  ctx.textBaseline = "middle"

  function type(
    text: string,
    x: number,
    y: number,
    size: number,
    color: string,
    maxWidth: number,
    display = false,
  ) {
    ctx!.font = display ? `600 ${size}px ${oracle}` : `700 ${size}px Inter, sans-serif`
    ctx!.fillStyle = color
    const limit = Math.floor((maxWidth / size) * 2.4)
    const value = Array.from(text)
    ctx!.fillText(
      value.length > limit ? value.slice(0, limit).join("") + "…" : text,
      x,
      y,
      maxWidth,
    )
  }

  // Brass registration marks and engraved rays on the album's cloth cover.
  ctx.fillStyle = ink
  ctx.fillRect(0, 0, w, h)
  ctx.save()
  ctx.translate(w / 2, h / 2)
  ctx.strokeStyle = "#29433d"
  ctx.beginPath()
  for (let i = 0; i < 180; i++) {
    ctx.rotate(Math.PI / 90)
    ctx.moveTo(0, 90)
    ctx.lineTo(0, w)
  }
  ctx.stroke()
  ctx.restore()
  ctx.strokeStyle = gold
  ctx.lineWidth = 2
  for (const pad of [28, 35]) ctx.strokeRect(pad, pad, w - 2 * pad, h - 2 * pad)
  for (const x of [36, w - 36])
    for (const y of [36, h - 36]) {
      ctx.save()
      ctx.translate(x, y)
      ctx.scale(x < w / 2 ? 1 : -1, y < h / 2 ? 1 : -1)
      ctx.beginPath()
      for (const offset of [0, 12, 24]) {
        ctx.moveTo(0, 68 + offset)
        ctx.lineTo(26 + offset, 26 + offset)
        ctx.lineTo(68 + offset, 0)
      }
      ctx.stroke()
      ctx.restore()
    }
  if (logo) {
    ctx.save()
    ctx.globalCompositeOperation = "screen"
    ctx.drawImage(logo, w / 2 - 160, 55, 320, 80)
    ctx.restore()
  } else type("DEADLOCK CONTRACTS", w / 2, 98, 50, paper, w - 250, true)
  const title = receipt.pack?.title || (ru ? "Карточки архива" : "Archive cards")
  const split = title.split(" / ")
  type(split.length === 2 ? split[ru ? 0 : 1] : title, w / 2, 181, 56, paper, w - 180, true)

  const best = Math.max(
    ...items.map(({ card }) => (card.rank === "EX" ? -1 : RANKS.indexOf(card.rank))),
  )
  const gap = 25
  const width = Math.min(417, (w - 160 + gap) / items.length - gap)
  const height = width * 1.49
  const cy = h / 2 + 41

  items.forEach(({ card, duplicate }, i) => {
    const tint = CARD_RANK_COLORS[card.rank]
    const hero = card.hero_name || "DEADLOCK CONTRACTS"
    const highlight = card.rank !== "EX" && best === RANKS.indexOf(card.rank)
    const pos = i - (items.length - 1) / 2
    const margin = 12
    const artW = width - 2 * margin
    const artH = height - width * 0.41 - margin
    ctx.save()
    ctx.translate(w / 2 + pos * (width + gap), cy + (highlight ? -11 : 10))
    ctx.rotate(pos * 0.018)
    ctx.translate(-width / 2, -height / 2)
    ctx.fillStyle = "#071312"
    ctx.fillRect(6, 11, width, height)
    ctx.fillStyle = highlight ? gold : tint
    ctx.fillRect(0, 0, width, height)
    ctx.fillStyle = "#0c1819"
    ctx.fillRect(4, 4, width - 8, height - 8)
    ctx.strokeStyle = tint
    ctx.lineWidth = 1
    ctx.strokeRect(8, 8, width - 16, height - 16)
    const image = art[i]
    if (image) {
      ctx.save()
      ctx.beginPath()
      ctx.rect(margin, margin, artW, artH)
      ctx.clip()
      const full = card.release_poster || card.rank === "EX" || card.category === "BASE"
      const ratio = (full ? Math.min : Math.max)(artW / image.width, artH / image.height)
      const zoom = full ? 1 : (card.zoom ?? 1)
      const scale = ratio * zoom
      const x = (artW - image.width * ratio) * (full ? 0.5 : (card.crop_x ?? 50) / 100)
      const y = (artH - image.height * ratio) * (full ? 0.5 : (card.crop_y ?? 50) / 100)
      ctx.drawImage(
        image,
        margin + x * zoom - (artW * (zoom - 1)) / 2,
        margin + y * zoom - (artH * (zoom - 1)) / 2,
        image.width * scale,
        image.height * scale,
      )
      ctx.restore()
    } else {
      ctx.save()
      ctx.translate(width / 2, artH / 2 + margin)
      for (let j = 0; j < 16; j++) {
        ctx.rotate(Math.PI / 32)
        ctx.strokeRect(-width * 0.23, -width * 0.23, width * 0.46, width * 0.46)
      }
      type(card.rank, 0, 0, width * 0.19, tint, width * 0.42, true)
      ctx.restore()
    }
    const label = duplicate ? (ru ? "ПОВТОР" : "DUPLICATE") : ru ? "НОВАЯ" : "NEW"
    ctx.fillStyle = duplicate ? "#142727" : paper
    ctx.fillRect(18, 19, width * 0.39, width * 0.118)
    type(
      label,
      18 + width * 0.195,
      19 + width * 0.061,
      width * 0.057,
      duplicate ? paper : ink,
      width * 0.345,
    )
    ctx.fillStyle = tint
    ctx.fillRect(width * 0.7, 0, width * 0.24, width * 0.19)
    type(card.rank, width * 0.82, width * 0.1, width * 0.115, ink, width * 0.21, true)
    const [series, ...subtitle] = (card.title || hero).split(" · ")
    type(
      (subtitle.length ? series : hero).toUpperCase(),
      width / 2,
      height - width * 0.295,
      width * 0.06,
      tint,
      artW - 10,
    )
    type(
      subtitle.join(" · ") || series,
      width / 2,
      height - width * 0.15,
      width * 0.083,
      paper,
      artW - 12,
      true,
    )
    ctx.restore()
  })
  const fresh = items.filter((item) => !item.duplicate).length
  const test = receipt.scope === "SANDBOX" || items.some((item) => item.test_grant)
  type(
    test
      ? ru
        ? "ПРОБНЫЙ ВЫПУСК"
        : "TEST EDITION"
      : ru
        ? `НОВЫХ КАРТОЧЕК   ${fresh} / ${items.length}`
        : `NEW CARDS   ${fresh} / ${items.length}`,
    w / 2,
    h - 111,
    28,
    gold,
    w - 280,
  )
  type("DEADLOCK-CONTRACTS.ONLINE", w / 2, h - 66, 19, paper, w - 240)
}

export default function PackShare({ receipt }: { receipt: Receipt }) {
  const ru = useLanguage().language === "ru"
  return <ShareSheet key={receipt.id + ru} receipt={receipt} ru={ru} />
}

function ShareSheet({ receipt, ru }: { receipt: Receipt; ru: boolean }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const current = useRef<AbortController | null>(null)
  const [file, setFile] = useState<File>()
  const [status, setStatus] = useState("")
  const [failed, setFailed] = useState(false)
  const [sending, setSending] = useState(false)
  const summary = receipt.items
    .map(({ card, duplicate }) =>
      [
        card.title || card.hero_name,
        card.rank,
        duplicate ? (ru ? "Повтор" : "Duplicate") : ru ? "Новая" : "New",
      ].join(" · "),
    )
    .join("\n")
  useEffect(() => () => current.current?.abort(), [])

  async function prepare() {
    current.current?.abort()
    const job = (current.current = new AbortController())
    setFile(undefined)
    setFailed(false)
    setStatus(ru ? "Готовим витрину…" : "Preparing the showcase…")
    if (!dialog.current?.open) dialog.current?.showModal()
    const timeout = window.setTimeout(() => job.abort(), 8000)
    const images = await Promise.all(
      ["/static/brand/wordmark.png", ...receipt.items.map(({ card }) => card.image_url)].map(
        (path) => artwork(path, job.signal),
      ),
    )
    window.clearTimeout(timeout)
    try {
      if (job !== current.current || !canvas.current || !dialog.current?.open) return
      printSheet(canvas.current, receipt, ru, images)
      const blob = await new Promise<Blob | null>((resolve) =>
        canvas.current!.toBlob(resolve, "image/png"),
      )
      if (job !== current.current || !blob) throw new Error()
      setFile(new File([blob], filename, { type: "image/png" }))
      setStatus(
        images.slice(1).some((image) => !image)
          ? ru
            ? "Часть иллюстраций заменена печатями ранга."
            : "Some illustrations were replaced with rank seals."
          : "",
      )
    } catch {
      if (job !== current.current) return
      setFailed(true)
      setStatus(
        ru
          ? "Не удалось создать PNG. Скопируйте список карточек."
          : "Could not create an image. Copy the card list instead.",
      )
    } finally {
      images.forEach((image) => image?.close())
    }
  }

  const share = async () => {
    if (!file || sending) return
    setSending(true)
    try {
      await navigator.share({ files: [file], title: "Deadlock Contracts" })
    } catch (error) {
      if ((error as Error).name !== "AbortError")
        setStatus(
          ru
            ? "Не удалось поделиться. Скачайте PNG."
            : "Sharing unavailable. Download the PNG instead.",
        )
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="ritual-share">
      <button type="button" className="dc-ghost" onClick={() => void prepare()}>
        {ru ? "Поделиться" : "Share"}
      </button>
      <dialog
        ref={dialog}
        aria-label={ru ? "Витрина карточек" : "Card showcase"}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => e.stopPropagation()}
        onClose={(e) => {
          e.stopPropagation()
          current.current?.abort()
          current.current = null
          setFile(undefined)
          if (canvas.current) canvas.current.width = 0
        }}
      >
        <canvas
          ref={canvas}
          hidden={!file}
          role="img"
          aria-label={"Deadlock Contracts\n" + summary}
        />
        <p role="status">{status}</p>
        {failed && <pre>{summary}</pre>}
        <div>
          {file && (
            <button
              type="button"
              className="dc-primary"
              disabled={sending}
              onClick={() => {
                const link = document.createElement("a")
                link.download = filename
                link.href = URL.createObjectURL(file)
                link.click()
                window.setTimeout(() => URL.revokeObjectURL(link.href), 30000)
              }}
            >
              {ru ? "Скачать PNG" : "Download PNG"}
            </button>
          )}
          {file &&
            typeof navigator.share === "function" &&
            navigator.canShare?.({ files: [file] }) && (
              <button
                type="button"
                className="dc-primary"
                disabled={sending}
                onClick={() => void share()}
              >
                {ru ? "Отправить" : "Send"}
              </button>
            )}
          {(failed || (file && status)) && (
            <button type="button" className="dc-ghost" onClick={() => void prepare()}>
              {ru ? "Повторить" : "Retry"}
            </button>
          )}
          <button type="button" className="dc-ghost" onClick={() => dialog.current?.close()}>
            {ru ? "Закрыть" : "Close"}
          </button>
        </div>
      </dialog>
    </div>
  )
}
