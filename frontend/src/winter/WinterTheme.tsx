import { useEffect, useState, type CSSProperties } from "react"
import { useEffectsQuality, useReducedMotion } from "../Appearance"
import "./winter-theme.css"

export default function WinterTheme() {
  useEffect(() => {
    const html = document.documentElement
    const favicon = document.querySelector<HTMLLinkElement>('link[rel~="icon"]')
    const original = favicon?.getAttribute("href")
    html.dataset.winterTheme = "true"
    favicon?.setAttribute("href", import.meta.env.BASE_URL + "brand/winter-favicon.svg")
    return () => {
      delete html.dataset.winterTheme
      if (original) favicon?.setAttribute("href", original)
    }
  }, [])
  return <Snow />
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
