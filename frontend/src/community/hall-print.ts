type PrintData = {
  name: string
  rank: number
  total: number
  score: string
  scope: string
  level: number
  contracts: number
  date: string
  ru: boolean
  cover?: string
  title?: string
  avatar?: string | null
}

// Only fetch the public artwork already selected for the standings.
async function artwork(path: string | null | undefined, signal: AbortSignal) {
  if (!path) return
  try {
    const url = new URL(path, location.origin)
    if (
      url.origin !== location.origin ||
      !/^\/(static\/(assets|brand)\/|api\/public\/(profiles|players)\/)/.test(url.pathname)
    )
      return
    const response = await fetch(url, { signal, mode: "same-origin", redirect: "error" })
    if (response.ok) return await createImageBitmap(await response.blob())
  } catch {
    // The print also works offline or after a player withdraws artwork.
  }
}

export async function hallPrint(data: PrintData): Promise<Blob> {
  const { ru, rank, total, level, contracts, title } = data
  const canvas = document.createElement("canvas")
  const w = (canvas.width = 1280)
  const h = (canvas.height = 680)
  const ctx = canvas.getContext("2d")
  if (!ctx) throw new Error("Canvas unavailable")
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 4500)
  const [cover, logo, avatar] = await Promise.all(
    [
      data.cover || "/static/assets/city/header_city.webp",
      "/static/brand/wordmark.png",
      data.avatar,
    ].map((src) => artwork(src, controller.signal)),
  )
  window.clearTimeout(timeout)
  const gold = "#edc57d"
  const paper = "#fff1d2"
  ctx.textBaseline = "middle"
  function label(
    value: string,
    x: number,
    y: number,
    size: number,
    width: number,
    color = paper,
    display = false,
  ) {
    ctx!.font = display
      ? `600 ${size}px "Valve Oracle", Georgia, serif`
      : `700 ${size}px Inter, sans-serif`
    ctx!.fillStyle = color
    const letters = Array.from(value)
    while (letters.length > 1 && ctx!.measureText(letters.join("")).width > width * 1.45)
      letters.pop()
    ctx!.fillText(
      letters.join("") + (letters.length < Array.from(value).length ? "…" : ""),
      x,
      y,
      width,
    )
  }

  ctx.fillStyle = "#0e2721"
  ctx.fillRect(0, 0, w, h)
  if (cover) {
    const scale = Math.max(w / cover.width, h / cover.height)
    const cw = cover.width * scale
    const ch = cover.height * scale
    ctx.drawImage(cover, (w - cw) / 2, (h - ch) / 2, cw, ch)
    cover.close()
  }
  const shade = ctx.createLinearGradient(0, 0, 0, h)
  shade.addColorStop(0, "#03130d9c")
  shade.addColorStop(0.55, "#041912d0")
  shade.addColorStop(1, "#071915fa")
  ctx.fillStyle = shade
  ctx.fillRect(0, 0, w, h)
  ctx.fillStyle = gold
  for (const y of [148, 553]) ctx.fillRect(70, y, 1140, 2)
  if (logo) {
    ctx.globalCompositeOperation = "screen"
    ctx.drawImage(logo, 66, 42, 304, 76)
    ctx.globalCompositeOperation = "source-over"
    logo.close()
  } else label("DEADLOCK CONTRACTS", 70, 83, 34, 400, paper, true)
  ctx.textAlign = "right"
  label(ru ? "Зал славы Бюро" : "Bureau Hall of Fame", 1210, 84, 48, 710, paper, true)
  label(data.date, 1210, 610, 25, 490)
  ctx.textAlign = "center"
  label("#" + rank, 260, 328, 222, 398, gold, true)
  label((ru ? "из " : "of ") + total, 260, 478, 32, 370)
  ctx.textAlign = "left"
  if (avatar) {
    const size = Math.min(avatar.width, avatar.height)
    ctx.drawImage(
      avatar,
      (avatar.width - size) / 2,
      (avatar.height - size) / 2,
      size,
      size,
      500,
      207,
      100,
      100,
    )
    avatar.close()
    ctx.strokeStyle = gold
    ctx.strokeRect(496, 203, 108, 108)
  }
  const x = avatar ? 630 : 500
  label(data.name, x, title ? 236 : 257, 55, 1210 - x)
  if (title) label(title, x, 290, 27, 1210 - x, gold)
  label(data.score, 500, 406, 86, 690, gold, true)
  label(data.scope, 500, 488, 26, 700)
  label(
    ru
      ? `Уровень ${level}    ·    Контрактов за всё время  ${contracts}`
      : `Level ${level}    ·    All-time contracts  ${contracts}`,
    70,
    610,
    25,
    610,
  )
  return new Promise((resolve, reject) =>
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error("PNG unavailable"))),
      "image/png",
    ),
  )
}
