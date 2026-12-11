import {
  createContext,
  lazy,
  Suspense,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react"
import { useAppearance, useEffectsQuality, useReducedMotion } from "../Appearance"
import { request } from "../community/api"
import "./winter.css"

const EventPanel = lazy(() => import("./WinterEvent"))

export type WinterStage = {
  stage: number
  target: number
  reward: boolean
  claimed: boolean
  claimable: boolean
}

export type WinterPack = {
  title: string
  description: string
  draws: number
  duplicate_protection: boolean
  entries: { id: string; title: string; rank: string; percent: number }[]
}

export type WinterEvent = {
  state: "upcoming" | "active" | "paused" | "claims"
  starts_at: string
  ends_at: string
  claims_end_at: string
  total: number
  participants: number
  personal: number | null
  minimum_contribution: number
  stages: WinterStage[]
  pack_title: string | null
  pack: WinterPack | null
}

type WinterStatus = {
  server_time: string
  theme_enabled: boolean
  starts_at?: string
  ends_at?: string
  event: WinterEvent | null
}

const Context = createContext<{
  theme: boolean
  event: WinterEvent | null
  clockOffset: number
  refresh: () => void
}>({ theme: false, event: null, clockOffset: 0, refresh: () => {} })

export function useWinter() {
  return useContext(Context)
}

export function WinterHome(props: { csrf?: string; onCollection?: () => void }) {
  const { event } = useWinter()
  if (!event) return null
  return (
    <Suspense fallback={null}>
      <EventPanel {...props} />
    </Suspense>
  )
}

export function WinterProvider({ children }: { children: ReactNode }) {
  const { appearance } = useAppearance()
  const abort = useRef<AbortController | null>(null)
  const [snapshot, setSnapshot] = useState<{ payload: WinterStatus; clockOffset: number } | null>(
    null,
  )
  const [clock, setClock] = useState(Date.now)
  const refresh = useCallback(() => {
    abort.current?.abort()
    const controller = new AbortController()
    abort.current = controller
    const timeout = window.setTimeout(() => controller.abort(), 12000)
    void request<WinterStatus>("/api/public/winter", "", { signal: controller.signal })
      .then((payload) => {
        if (controller.signal.aborted) return
        const localTime = Date.now()
        setSnapshot({ payload, clockOffset: Date.parse(payload.server_time) - localTime })
        setClock(localTime)
      })
      .catch(() => {
        // Keep the last server schedule until its deadline during a transient outage.
      })
      .finally(() => window.clearTimeout(timeout))
  }, [])

  useEffect(() => {
    refresh()
    const whenVisible = () => {
      if (!document.hidden) refresh()
    }
    const timer = window.setInterval(whenVisible, 45000)
    document.addEventListener("visibilitychange", whenVisible)
    return () => {
      abort.current?.abort()
      window.clearInterval(timer)
      document.removeEventListener("visibilitychange", whenVisible)
    }
  }, [refresh])

  const { payload, clockOffset } = snapshot ?? { payload: undefined, clockOffset: 0 }
  const now = clock + clockOffset
  const start = Date.parse(payload?.starts_at ?? "")
  const end = Date.parse(payload?.ends_at ?? "")
  const eventStart = Date.parse(payload?.event?.starts_at ?? "")
  const claimEnd = Date.parse(payload?.event?.claims_end_at ?? "")
  const theme = Boolean(
    appearance.winterEffects && payload?.theme_enabled && now >= start && now < end,
  )
  const event = payload?.event && now < claimEnd ? payload.event : null
  const eventState = event && now >= Date.parse(event.ends_at) ? "claims" : event?.state

  useEffect(() => {
    const next = Math.min(...[start, end, eventStart, claimEnd].filter((date) => date > now))
    if (!Number.isFinite(next)) return
    const timeout = window.setTimeout(
      () => {
        setClock(Date.now())
        refresh()
      },
      Math.min(2147483647, Math.max(0, next - (Date.now() + clockOffset))),
    )
    return () => window.clearTimeout(timeout)
  }, [start, end, eventStart, claimEnd, now, clockOffset, refresh])

  useEffect(() => {
    if (!theme) return
    const html = document.documentElement
    const favicon = document.querySelector<HTMLLinkElement>('link[rel~="icon"]')
    const original = favicon?.getAttribute("href")
    html.dataset.winterTheme = "true"
    favicon?.setAttribute("href", import.meta.env.BASE_URL + "brand/winter-favicon.svg")
    return () => {
      delete html.dataset.winterTheme
      if (original) favicon?.setAttribute("href", original)
    }
  }, [theme])

  return (
    <Context.Provider
      value={{
        theme,
        event: event && eventState ? { ...event, state: eventState } : null,
        clockOffset,
        refresh,
      }}
    >
      {children}
      {theme && <Snow />}
    </Context.Provider>
  )
}

function Snow() {
  const reduced = useReducedMotion()
  const lite = useEffectsQuality() === "LITE"
  const [hidden, setHidden] = useState(() => document.hidden)
  useEffect(() => {
    const check = () => setHidden(document.hidden)
    document.addEventListener("visibilitychange", check)
    return () => document.removeEventListener("visibilitychange", check)
  }, [])
  if (reduced) return null
  return (
    <div className="winter-snow" aria-hidden="true" data-paused={hidden}>
      {Array.from({ length: lite ? 12 : 26 }, (_, index) => (
        <i
          key={index}
          style={
            {
              "--snow-x": `${(index * 47 + 13) % 100}%`,
              "--snow-size": `${1 + (index % 7) * 0.35}px`,
              "--snow-time": `${15 + (index % 9) * 1.8}s`,
              "--snow-delay": `${-index * 3.9}s`,
              "--snow-drift": `${((index % 5) - 2) * 13 + 19}px`,
              "--snow-opacity": 0.23 + (index % 7) * 0.075,
            } as CSSProperties
          }
        />
      ))}
    </div>
  )
}
