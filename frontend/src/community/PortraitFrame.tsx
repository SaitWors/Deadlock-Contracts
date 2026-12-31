import { useState, type ReactNode } from "react"
import Icon from "../icons/Icon"
import type { ProfileDesign } from "./types"
import { standard } from "./profile-design"
import "./portrait-frame.css"

export default function PortraitFrame({
  name,
  src,
  appearance = standard,
  lazy = false,
  children,
}: {
  name: string
  src?: string | null
  appearance?: ProfileDesign
  lazy?: boolean
  children?: ReactNode
}) {
  const { frame, shape } = appearance
  const [broken, setBroken] = useState<string>()
  const initial = Array.from(name.trim())[0]
  return (
    <span className="profile-portrait" data-shape={shape} data-frame={frame} aria-hidden="true">
      {src && src !== broken ? (
        <img
          className="dossier-avatar"
          alt=""
          src={src}
          loading={lazy ? "lazy" : undefined}
          onError={() => setBroken(src)}
        />
      ) : (
        <span className="dossier-avatar dossier-avatar-fallback">
          {initial || <Icon name="user-round" />}
        </span>
      )}
      {children}
      {(frame === "orbit" || frame === "rays") && (
        <svg className="portrait-ornament" viewBox="0 0 160 160" fill="none" stroke="currentColor">
          {frame === "orbit" ? (
            <>
              <circle cx="80" cy="80" r="67" strokeDasharray="1 4" />
              <ellipse cx="80" cy="80" rx="76" ry="60" transform="rotate(-32 80 80)" />
              <path
                d="M139 25L142 34L151 37L142 40L139 49L136 40L127 37L136 34Z M19 115L21 121L27 123L21 125L19 131L17 125L11 123L17 121Z"
                fill="currentColor"
              />
            </>
          ) : (
            Array.from({ length: 32 }, (_, i) => (
              <path
                key={i}
                transform={`rotate(${i * 11.25} 80 80)`}
                d={i % 4 === 0 ? "M80 1L82 14L80 18L78 14Z" : "M80 9V17"}
              />
            ))
          )}
        </svg>
      )}
    </span>
  )
}
