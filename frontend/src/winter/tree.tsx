import { useEffect, useRef } from "react"
import { useAppearance, useEffectsQuality, useReducedMotion } from "../Appearance"

const { PI, sin, cos, hypot } = Math
const turn = 2 * PI
const glass = ["#da312c", "#ecad45", "#1cb9a6", "#468ec9"]

function randomSource() {
  let seed = 12132026
  return () => (seed = (Math.imul(1664525, seed) + 1013904223) >>> 0) / 4294967296
}

// A reusable spray of needles, with a second pass of frost on the top edge.
function spray(shade: number, frost: boolean) {
  const tile = document.createElement("canvas")
  tile.width = 200
  tile.height = 120
  const c = tile.getContext("2d")!
  const random = randomSource()
  const greens = [
    ["#041817", "#082525", "#104039", "#225546"],
    ["#082a29", "#104039", "#175246", "#2f705b"],
    ["#10453f", "#1b5b54", "#297565", "#589588"],
    ["#165356", "#30756d", "#619689", "#9dc2ad"],
  ][shade]
  function needle(x: number, y: number, dx: number, dy: number, w: number, color: string) {
    c.fillStyle = color
    c.beginPath()
    c.moveTo(x, y + w)
    c.lineTo(x + dx, y + dy)
    c.lineTo(x, y - w)
    c.fill()
  }
  for (const side of [1, -1, 0]) {
    for (let i = 0; i < 36; i++) {
      const t = i / 36,
        x = 115 * t,
        y = 61 + 9 * sin(t * PI)
      const dx = 35 + random() * 35,
        dy = side * (15 + random() * 34) * (1 - t * 0.54) - 16 * t * t
      needle(x, y, dx, dy, 13, greens[0])
      for (let j = 0; j < 20; j++) {
        const s = j / 20
        needle(
          x + s * dx,
          y + s * dy,
          13 + random() * 19,
          dy * 0.4 + random() * 25 - 12,
          1 + random() * 3,
          greens[Math.floor(random() * 4)],
        )
      }
    }
  }
  if (frost) {
    const snow = ["#315765", "#638894", "#9dbece", "#e7f6f7"]
    for (let i = 0; i < 38; i++) {
      const t = random(),
        x = 15 + t * 142,
        y = 49 + 11 * sin(t * PI) - 16 * t * t + random() * 15
      needle(
        x,
        y,
        14 + random() * 34,
        -8 - random() * 22,
        1 + random() * 5,
        snow[Math.max(0, shade - (random() > 0.7 ? 1 : 0))],
      )
      if (random() < 0.18) {
        c.fillStyle = snow[shade]
        c.beginPath()
        c.ellipse(x, y - 8, 3 + random() * 6, 2 + random() * 4, -0.32, 0, turn)
        c.fill()
      }
    }
  }
  return tile
}

type Point = { x: number; y: number; z: number }
type Bough = Point & { end: Point; width: number; frost: boolean; light: number }
type Trim = Point & { radius: number; color: string; bulb: boolean }

function fir(stage: number) {
  const random = randomSource()
  const branches: Bough[] = []
  const ornaments: Trim[] = []
  for (let row = 0; row < 19; row++) {
    const amount = 6 + row
    const radius = 18 + row * 10.25
    for (let n = 0; n < amount; n++) {
      const yaw = ((n + random() * 0.5) * turn) / amount + row * 2.4
      const length = radius * (0.83 + random() * 0.26)
      const base = 99 + row * 22 + random() * 14
      const drop = 32 + length * (0.34 + random() * 0.1)
      function point(t: number, side: number): Point {
        const reach = t * length
        return {
          x: sin(yaw) * reach + side * cos(yaw),
          z: cos(yaw) * reach - side * sin(yaw),
          y: base + drop * (1 - (1 - t) ** 2) + t * 7,
        }
      }
      const frost = random() < 0.54
      const parts = 3 + Math.floor(row * 0.24)
      for (let j = 0; j < parts; j++) {
        const t = (j + 0.2) / parts
        const joint = point(t, 0)
        for (const side of [-1, 1]) {
          const end = point(t + 0.7 / parts, side * (10 + radius * 0.12) * (0.65 + random() * 0.62))
          end.y += random() * 17 - 12
          const light = t + random() * 0.6
          const snow = (frost && random() < 0.7) || random() < 0.06
          // The outer sprays hide the core of the lower, denser tiers.
          if (row > 4 && t < 0.44) continue
          branches.push({
            ...joint,
            end,
            width: (17 + row * 0.88) * (0.8 + random() * 0.5),
            light,
            frost: snow,
          })
        }
      }
      if (row % 2 === 1 && n % 3 === 0) {
        const tip = point(1.09, 0)
        const color = glass[(row + n) % 4]
        if (stage >= 1 && (stage >= 2 || color === glass[0] || color === glass[1]))
          ornaments.push({ ...tip, y: tip.y + 13, color, radius: 10 + row * 0.21, bulb: false })
      }
    }
  }
  // Narrow, upright leader above the first ring of branches.
  for (let n = 0; n < 9; n++) {
    const a = (n * turn) / 9
    branches.push({
      x: 0,
      y: 132,
      z: 0,
      end: { x: 12 * cos(a), z: 12 * sin(a), y: 94 + n * 3 },
      width: 13,
      light: 1.35,
      frost: n % 3 === 0,
    })
  }
  if (stage >= 3) {
    for (let j = 0; j < 170; j++) {
      const t = j / 170,
        a = t * turn * 5,
        r = 40 + 177 * t
      ornaments.push({
        x: r * sin(a),
        z: r * cos(a),
        y: 171 + 414 * t + 17 * cos(3 * a),
        radius: 2.85,
        bulb: true,
        color: stage >= 6 && j % 3 ? glass[j % 4] : "#ffa431",
      })
    }
  }
  return { branches, ornaments }
}

function drawTree(ctx: CanvasRenderingContext2D, stage: number) {
  const { branches, ornaments } = fir(stage)
  const tiles = [false, true].flatMap((snow) => [0, 1, 2, 3].map((shade) => spray(shade, snow)))
  function disc(x: number, y: number, r: number, fill: string | CanvasGradient) {
    ctx.fillStyle = fill
    ctx.beginPath()
    ctx.arc(x, y, r, 0, turn)
    ctx.fill()
  }
  function glow(x: number, y: number, r: number, color: string) {
    const g = ctx.createRadialGradient(x, y, 0, x, y, r)
    g.addColorStop(0, color)
    g.addColorStop(1, color.slice(0, 7) + "00")
    disc(x, y, r, g)
  }
  function sparkle(x: number, y: number, r: number) {
    glow(x, y, r * 2.7, "#ffbe5e5c")
    ctx.fillStyle = "#fff6ca"
    ctx.beginPath()
    for (let i = 0; i < 8; i++) {
      const a = (i * PI) / 4,
        len = i % 2 ? r * 0.17 : r
      ctx.lineTo(x + cos(a) * len * 0.7, y + sin(a) * len)
    }
    ctx.fill()
  }
  function decorate(x: number, y: number, item: Trim) {
    const { color, radius: r, bulb } = item
    if (bulb) {
      glow(x, y, 22, color + "65")
      glow(x, y, 8, color)
      disc(x, y, r, color === "#ffa431" ? "#fff6ae" : color)
      disc(x - 0.5, y - 0.5, 1.6, "#fffdec")
      return
    }
    ctx.fillStyle = "#fed586"
    ctx.fillRect(x - 2, y - r - 4, 4, 6)
    const g = ctx.createRadialGradient(x - r * 0.36, y - r * 0.5, 0.1, x, y, r)
    g.addColorStop(0, "#fff7dd")
    g.addColorStop(0.24, color)
    g.addColorStop(0.52, color)
    g.addColorStop(0.88, "#321625")
    g.addColorStop(1, color)
    disc(x, y, r, g)
    disc(x - r * 0.32, y - r * 0.51, r * 0.14, "white")
    disc(x + r * 0.51, y + r * 0.24, r * 0.1, "#ffce94")
  }

  return (angle: number) => {
    const random = randomSource()
    const c = cos(angle),
      s = sin(angle)
    // Orthographic camera slightly above the snow. Depth order changes as the tree turns.
    const project = ({ x, y, z }: Point) => {
      const depth = z * c - x * s
      return { x: x * c + z * s, y: y + depth * 0.135, z: depth - y * 0.135 }
    }
    ctx.clearRect(-300, 0, 600, 740)
    glow(0, 305, 290, "#72d3ff5e")
    glow(-40, 211, 210, "#ffd9914a")
    for (let i = 0; i < 132; i++) {
      const x = random() * 530 - 265,
        y = 50 + random() * 585
      if (i % 11 === 0) sparkle(x, y, 3 + random() * 7)
      else disc(x, y, random() * 2, i % 3 ? "#ceeeff94" : "#ffdc8a")
    }
    ctx.save()
    ctx.translate(0, 644)
    ctx.scale(1, 0.234)
    glow(0, 0, 292, "#b0d7e9ef")
    for (let i = 0; i < 420; i++) {
      const x = random() * 530 - 265,
        z = random() * 260 - 85
      if (x * x + z * z < 65000) disc(x, z, random() * 2.9, "#d4fbff98")
    }
    glow(0, 10, 205, "#091c27e6")
    ctx.restore()
    ctx.fillStyle = "#432e22"
    ctx.fillRect(-18, 526, 36, 120)
    const pieces = [...branches.filter(({ x, z }) => z * c - x * s >= -14), ...ornaments]
      .map((item) => ({ ...project(item), item }))
      .sort((a, b) => a.z - b.z)
    for (const { x, y, item } of pieces) {
      if ("bulb" in item) {
        decorate(x, y, item)
        continue
      }
      const tip = project(item.end),
        dx = tip.x - x,
        dy = tip.y - y
      const length = hypot(dx, dy) + item.width * 0.73
      const shade = Math.min(
        3,
        Math.max(0, Math.floor(item.light * 1.8 - x / 205 + Math.abs(x) / 270)),
      )
      const tile = tiles[shade + (item.frost ? 4 : 0)]
      ctx.save()
      ctx.translate(x, y)
      if (dx < 0) ctx.scale(-1, 1)
      ctx.rotate(Math.atan2(dy, Math.abs(dx)))
      ctx.drawImage(tile, 0, -item.width * 0.62, length, item.width * 1.24)
      ctx.restore()
    }
    for (let i = 0; i < 92; i++) {
      const t = random(),
        x = (random() - 0.5) * (50 + 430 * t),
        y = 125 + 490 * t
      if (i % 10 === 0) sparkle(x, y, 4 + random() * 4)
      else {
        glow(x, y, 7 + random() * 13, "#ffc25970")
        disc(x, y, random() * 1.7 + 0.6, "#fff4c0")
      }
    }
    // Wrapped parcels on the snow. The two sides and lid use the same local box axes.
    function parcel(
      x: number,
      y: number,
      size: number,
      paper: string,
      ribbon: string,
      flip: number,
    ) {
      ctx.save()
      ctx.translate(x, y)
      ctx.scale((flip * size) / 60, size / 60)
      ctx.save()
      ctx.scale(1, 0.23)
      glow(0, -12, 64, "#000d18ee")
      ctx.restore()
      function face(
        x: number,
        y: number,
        width: number,
        skew: number,
        height: number,
        tint: string,
      ) {
        ctx.save()
        ctx.transform(width, skew, 0, height, x, y)
        ctx.fillStyle = paper
        ctx.fillRect(0, 0, 1, 1)
        ctx.fillStyle = ribbon
        ctx.fillRect(0.43, 0, 0.15, 1)
        const shade = ctx.createLinearGradient(0, 0, 1, 0.4)
        shade.addColorStop(0, tint)
        shade.addColorStop(0.8, "#1a0a1622")
        shade.addColorStop(1, "#ffdc9e33")
        ctx.fillStyle = shade
        ctx.fillRect(0, 0, 1, 1)
        ctx.restore()
      }
      face(-32, -50, 44, 5, 45, "#fbd1854a")
      face(12, -45, 20, -7, 45, "#15091ba8")
      face(-34, -58, 46, 5, 11, "#fff1c560")
      face(12, -53, 22, -7, 11, "#14112e80")
      ctx.save()
      ctx.transform(46, 5, 22, -7, -34, -58)
      ctx.fillStyle = paper
      ctx.fillRect(0, 0, 1, 1)
      ctx.fillStyle = "#fff6ca55"
      ctx.fillRect(0, 0, 1, 1)
      ctx.fillStyle = ribbon
      ctx.fillRect(0.43, 0, 0.15, 1)
      ctx.fillRect(0, 0.39, 1, 0.22)
      ctx.restore()
      const trim = ctx.createLinearGradient(-18, -54, 18, -66)
      for (const [n, tone] of [ribbon, "#fff5b4", ribbon, "#ffdb85", ribbon].entries())
        trim.addColorStop(n / 4, tone)
      ctx.strokeStyle = trim
      ctx.lineWidth = 4
      for (const n of [-1, 1]) {
        ctx.beginPath()
        ctx.ellipse(n * 9, -65, 11, 5, -n * 0.56, 0, turn)
        ctx.stroke()
      }
      disc(0, -60, 3.8, trim)
      ctx.restore()
    }
    if (stage >= 4) {
      parcel(-92, 658, 72, "#ad1c26", "#ffba44", 1)
      parcel(78, 652, 86, "#146869", "#ffcc58", -1)
      parcel(13, 684, 55, "#a61b2b", "#f9bd61", 1)
      if (stage >= 5) parcel(-43, 684, 58, "#efab33", "#ba2630", -1)
    }
    if (stage >= 7) {
      glow(0, 81, 81, "#fdb03396")
      const point = (i: number) => {
        const a = (i * PI) / 5,
          r = i % 2 ? 17 : 39
        ctx.lineTo(sin(a) * r * c, 81 - cos(a) * r)
      }
      for (let i = 0; i < 10; i++) {
        ctx.beginPath()
        ctx.moveTo(12 * s, 81)
        point(i)
        point(i + 1)
        ctx.fillStyle = i % 2 ? "#ffbb43" : "#fff7b2"
        ctx.fill()
      }
      sparkle(12 * s, 81, 13)
    }
  }
}

export default function Tree({ stage }: { stage: number }) {
  const ref = useRef<HTMLCanvasElement>(null)
  const { appearance } = useAppearance()
  const reduced = useReducedMotion()
  const lite = useEffectsQuality() === "LITE"
  const move = appearance.winterEffects && !reduced && !lite
  useEffect(() => {
    const canvas = ref.current
    if (!canvas || !window.CanvasRenderingContext2D) return
    const ctx = canvas.getContext("2d")
    if (!ctx) return
    const scale = lite ? 1 : Math.max(1.25, Math.min(1.5, window.devicePixelRatio || 1))
    canvas.width = 600 * scale
    canvas.height = 740 * scale
    ctx.setTransform(scale, 0, 0, scale, 300 * scale, 0)
    const draw = drawTree(ctx, stage)
    draw(0)
    if (!move) return
    let frame = 0,
      last = 0,
      angle = 0,
      target = 0
    const turnTree = (now: number) => {
      angle += (target - angle) * (1 - Math.exp(-Math.max(1, now - last) / 83))
      last = now
      draw(angle)
      frame = Math.abs(angle - target) > 0.002 ? requestAnimationFrame(turnTree) : 0
    }
    const follow = (e: PointerEvent) => {
      const box = canvas.getBoundingClientRect()
      target = e.type === "pointerleave" ? 0 : (0.5 - (e.clientX - box.left) / box.width) * 1.3
      if (!frame && Math.abs(angle - target) > 0.002) {
        last = performance.now() - 16
        frame = requestAnimationFrame(turnTree)
      }
    }
    canvas.addEventListener("pointermove", follow)
    canvas.addEventListener("pointerleave", follow)
    return () => {
      cancelAnimationFrame(frame)
      canvas.removeEventListener("pointermove", follow)
      canvas.removeEventListener("pointerleave", follow)
    }
  }, [stage, move, lite])
  return (
    <canvas
      width={600}
      height={740}
      ref={ref}
      className="winter-tree"
      data-stage={stage}
      aria-hidden="true"
    />
  )
}
