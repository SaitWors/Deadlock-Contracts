import type { Card, Rank } from "../archive/types"

type Point = readonly [number, number]
type Shard = { points: Point[]; center: Point; angle: number; delay: number }

export function soulDuration(rank: Rank) {
  switch (rank) {
    case "SSS":
      return 1800
    case "SS":
      return 1600
    case "S":
      return 1400
    case "A":
      return 1100
    case "B":
    case "C":
      return 900
    default:
      return 700
  }
}

const perimeter: Point[] = [
  [0, 0],
  [0.31, 0],
  [0.76, 0],
  [1, 0],
  [1, 0.34],
  [1, 0.72],
  [1, 1],
  [0.63, 1],
  [0.27, 1],
  [0, 1],
  [0, 0.63],
  [0, 0.24],
]
const shorterOutline = new Set([0, 2, 3, 5, 6, 8, 9, 11])

function makeShards(simplified: boolean, dense: boolean): Shard[] {
  const outline = simplified
    ? perimeter.filter((_, index) => shorterOutline.has(index))
    : perimeter.flatMap(([x, y], index) => {
        const next = perimeter[(index + 1) % perimeter.length]
        const point: Point = [x, y]
        return dense && index % 3 === 0
          ? [point, [mix(x, next[0], 0.52), mix(y, next[1], 0.52)] as Point]
          : [point]
      })
  const center: Point = [0.46, 0.53]
  const bends: Point[] = outline.map(([x, y], index) => {
    const depth = 0.42 + ((index * 7) % 11) * 0.035
    return [mix(center[0], x, depth), mix(center[1], y, depth)]
  })
  return outline.flatMap((point, index) => {
    const next = (index + 1) % outline.length
    const polygons = [
      [center, bends[index], bends[next]],
      [bends[index], point, outline[next], bends[next]],
    ]
    return polygons.map((points, position) => ({
      points,
      center: [
        points.reduce((total, [x]) => total + x, 0) / points.length,
        points.reduce((total, [, y]) => total + y, 0) / points.length,
      ],
      angle: (index % 2 ? -1 : 1) * (0.18 + index * 0.09),
      delay: ((index + position * 3) % 5) * 0.023,
    }))
  })
}

function mix(a: number, b: number, p: number) {
  return a + (b - a) * p
}
function clamp(p: number) {
  return Math.max(0, Math.min(1, p))
}

function texture(card: Card, image: HTMLImageElement | null) {
  const canvas = document.createElement("canvas")
  canvas.width = 192
  canvas.height = 288
  const ctx = canvas.getContext("2d")
  if (!ctx) return canvas
  const { width, height } = canvas
  ctx.fillStyle = "#172420"
  ctx.fillRect(0, 0, width, height)
  if (image?.naturalWidth) {
    const scale = card.release_poster
      ? Math.min(width / image.naturalWidth, height / image.naturalHeight)
      : Math.max(width / image.naturalWidth, height / image.naturalHeight)
    const iw = image.naturalWidth * scale
    const ih = image.naturalHeight * scale
    ctx.save()
    ctx.translate(width / 2, height / 2)
    ctx.scale(card.zoom, card.zoom)
    ctx.drawImage(
      image,
      ((width - iw) * card.crop_x) / 100 - width / 2,
      ((height - ih) * card.crop_y) / 100 - height / 2,
      iw,
      ih,
    )
    ctx.restore()
  }
  ctx.fillStyle = "#0a100cba"
  ctx.fillRect(0, height - 38, width, 38)
  ctx.fillStyle = "#eceee4"
  ctx.font = "600 13px system-ui"
  ctx.fillText(card.title, 10, height - 16, width - 20)
  ctx.fillStyle = "#a6dac7"
  ctx.fillText(card.rank, 10, 23)
  ctx.strokeStyle = "#86ad9a"
  ctx.strokeRect(3, 3, width - 6, height - 6)
  return canvas
}

function seal(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  radius: number,
  progress: number,
  intensity: number,
) {
  ctx.save()
  ctx.strokeStyle = "#8ed3b9"
  ctx.globalAlpha = Math.sin(Math.PI * clamp(progress / 0.82)) * (0.26 + intensity * 0.065)
  ctx.lineWidth = 1.4
  for (let ring = 0; ring < intensity; ring++) {
    ctx.beginPath()
    ctx.arc(x, y, radius * (1 + ring * 0.1), 0, Math.PI * 2)
    ctx.stroke()
  }
  ctx.beginPath()
  for (let index = 0; index < 5; index++) {
    const angle = -Math.PI / 2 + (index * Math.PI * 4) / 5 + progress * 0.5
    const sx = x + Math.cos(angle) * radius * 0.93
    const sy = y + Math.sin(angle) * radius * 0.93
    if (index === 0) ctx.moveTo(sx, sy)
    else ctx.lineTo(sx, sy)
  }
  ctx.closePath()
  ctx.stroke()
  ctx.restore()
}

function polygon(ctx: CanvasRenderingContext2D, points: Point[], width: number, height: number) {
  ctx.beginPath()
  points.forEach(([x, y], index) => {
    if (index === 0) ctx.moveTo(x * width, y * height)
    else ctx.lineTo(x * width, y * height)
  })
  ctx.closePath()
}

export function animateSoulShatter(
  canvas: HTMLCanvasElement,
  cards: { card: Card; rank: Rank }[],
  iconURL: string,
  lite: boolean,
  onFrame: (progress: number) => void,
) {
  const ctx = canvas.getContext("2d")
  const width = canvas.clientWidth,
    height = canvas.clientHeight
  if (!ctx || !width || !height || !cards.length) {
    onFrame(1)
    return () => {}
  }
  const ratio = Math.min(devicePixelRatio || 1, lite ? 1 : 1.75)
  canvas.width = Math.round(width * ratio)
  canvas.height = Math.round(height * ratio)
  ctx.scale(ratio, ratio)
  const art = cards.map(({ card }) => {
    const img = new Image()
    if (card.image_url) img.src = card.image_url
    return img
  })
  const soul = new Image()
  soul.src = iconURL
  const highest = cards[0].rank
  const intensity = ({ S: 1, SS: 2, SSS: 3 } as Partial<Record<Rank, number>>)[highest] ?? 0
  const shards = makeShards(lite || cards.length > 1, highest === "SSS")
  const cardHeight = Math.min(height * 0.58, width * 0.47)
  const cardWidth = (cardHeight * 2) / 3
  const duration = soulDuration(highest)
  const volume = duration >= 1100
  let textures: HTMLCanvasElement[] = []
  let animation = 0
  let timeout = 0
  let alive = true
  let started = 0
  let lastTick = 0
  const draw = (now: number) => {
    if (!alive) return
    started ||= now
    const value = clamp((now - started) / duration)
    ctx.clearRect(0, 0, width, height)
    if (intensity)
      seal(ctx, width / 2, height * 0.46, cardHeight * 0.65, value, lite ? 1 : intensity)
    textures.forEach((bitmap, stack) => {
      const lag = stack * 0.028
      const p = clamp((value - lag) / (1 - lag))
      const scatter = clamp((p - 0.33) / 0.39)
      const cracks = clamp((p - 0.12) / 0.19)
      const lift = Math.sin(Math.PI * clamp(p / 0.48)) * 7
      const x = (width - cardWidth) / 2 + (stack - (cards.length - 1) / 2) * cardWidth * 0.24
      const y = (height - cardHeight) * 0.37 - lift + stack * 4
      if (p < 0.74) {
        ctx.save()
        ctx.translate(x + cardWidth / 2, y + cardHeight / 2)
        ctx.rotate(
          (stack - (cards.length - 1) / 2) * 0.105 + Math.sin(p * 48) * 0.012 * (1 - scatter),
        )
        ctx.translate(-cardWidth / 2, -cardHeight / 2)
        if (p < 0.33) ctx.drawImage(bitmap, 0, 0, cardWidth, cardHeight)
        shards.forEach((shard) => {
          const [cx, cy] = shard.center
          if (p < 0.33) {
            ctx.strokeStyle = `rgba(174, 231, 208, ${cracks * 0.78})`
            ctx.lineWidth = 0.55 + cracks * (duration >= 900 ? 0.9 : 0.55)
            polygon(ctx, shard.points, cardWidth, cardHeight)
            ctx.stroke()
            return
          }
          const flight = clamp((scatter - shard.delay) / (1 - shard.delay))
          const spread = 1 - (1 - flight) ** 2
          ctx.save()
          ctx.translate(
            (cx - 0.5) * cardWidth * spread * 1.8,
            (cy - 0.49) * cardHeight * spread * 1.22 + flight ** 2 * 17,
          )
          ctx.translate(cx * cardWidth, cy * cardHeight)
          ctx.rotate(shard.angle * flight * (volume ? 1.9 : 1))
          ctx.scale(
            volume ? Math.max(0.23, Math.cos(shard.angle * 1.37 * flight)) : 1,
            1 - flight * 0.38,
          )
          ctx.translate(-cx * cardWidth, -cy * cardHeight)
          ctx.globalAlpha = (1 - flight) ** 0.68
          polygon(ctx, shard.points, cardWidth, cardHeight)
          ctx.clip()
          ctx.drawImage(bitmap, 0, 0, cardWidth, cardHeight)
          ctx.strokeStyle = "#8cdfbc"
          ctx.lineWidth = 1.3
          ctx.stroke()
          ctx.restore()
        })
        ctx.restore()
      }
      shards.forEach((shard, i) => {
        if (lite && i % 2) return
        const flight = clamp((p - 0.47 - shard.delay) / (0.53 - shard.delay))
        if (!flight || flight === 1) return
        const [cx, cy] = shard.center
        const px = x + cx * cardWidth + (cx - 0.5) * cardWidth * 1.65
        const py = y + cy * cardHeight + (cy - 0.52) * cardHeight
        const bend = Math.sin(Math.PI * flight)
        const sx = mix(px, width / 2, flight ** 1.4) + bend * (i % 2 ? -1 : 1) * (9 + (i % 5) * 5)
        const sy = mix(py, height - 3, flight) - bend * (15 + (i % 6) * 5)
        ctx.globalAlpha = Math.sin(Math.PI * flight) ** 0.38
        const radius = (1.25 + (i % 4) * 0.4) * (1 - flight * 0.62)
        if (intensity && !lite && i % (12 - intensity * 2) === 0 && soul.naturalWidth) {
          ctx.drawImage(soul, sx - 3, sy - 5, 6, 11)
        } else {
          ctx.fillStyle = i % 3 ? "#8dd9be" : "#d8f1e7"
          ctx.beginPath()
          ctx.arc(sx, sy, radius, 0, Math.PI * 2)
          ctx.fill()
        }
        ctx.globalAlpha = 1
      })
    })
    if (value === 1 || now - lastTick > 40) {
      onFrame(value)
      lastTick = now
    }
    if (value < 1) animation = requestAnimationFrame(draw)
  }
  const start = () => {
    if (!alive || textures.length) return
    textures = cards.map(({ card }, index) => texture(card, art[index]))
    animation = requestAnimationFrame(draw)
  }
  timeout = window.setTimeout(start, 400)
  void Promise.all(art.map((img) => img.decode().catch(() => {}))).then(() => {
    clearTimeout(timeout)
    start()
  })
  return () => {
    alive = false
    clearTimeout(timeout)
    cancelAnimationFrame(animation)
    textures = []
    ctx.clearRect(0, 0, width, height)
  }
}
