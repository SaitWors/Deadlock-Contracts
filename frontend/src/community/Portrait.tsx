import { useState } from "react"
import { useLanguage } from "../i18n"
import Icon from "../icons/Icon"
import { avatarSource, coverSource, standard } from "./profile-design"
import type { JourneyInsignia, Profile } from "./types"
import Medal from "../journey/Medal"

type PortraitProps = { profile: Profile; decoration?: JourneyInsignia | null }

export function ProfileCover({ profile, decoration }: PortraitProps) {
  const ru = useLanguage().language === "ru"
  const { effect, position, shade, height } = profile.appearance ?? standard
  const source = coverSource(profile)
  const [paused, setPaused] = useState(false)
  return (
    <div className="dossier-cover" data-height={height}>
      {source && (
        <img
          alt=""
          src={source}
          style={{ objectPosition: `60% ${position}%`, opacity: 1 - shade / 100 }}
        />
      )}
      {decoration && (
        <div aria-hidden="true" className="dossier-medal-print" data-grade={decoration.rarity}>
          <Medal item={{ ...decoration, earned: true }} />
        </div>
      )}
      {effect !== "none" && (
        <>
          {!paused && (
            <div className="profile-weather" data-effect={effect} aria-hidden="true">
              {Array.from({ length: 32 }, (_, i) => (
                <i
                  key={i}
                  style={{
                    left: `${(i * 47) % 103}%`,
                    animationDelay: `-${(i * 2.67) % 8}s`,
                    animationDuration: `${(effect === "rain" ? 0.9 : 6) * (1 + (i % 5) * 0.18)}s`,
                  }}
                />
              ))}
            </div>
          )}
          <button
            type="button"
            className="weather-toggle"
            aria-label={
              paused
                ? ru
                  ? "Включить эффект"
                  : "Play effect"
                : ru
                  ? "Остановить эффект"
                  : "Pause effect"
            }
            onClick={() => setPaused(!paused)}
          >
            <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
              <path
                fill="currentColor"
                d={paused ? "M3 1L15 8L3 15Z" : "M3 2H6V14H3ZM10 2H13V14H10Z"}
              />
            </svg>
          </button>
        </>
      )}
    </div>
  )
}

export function ProfilePortrait({ profile, decoration }: PortraitProps) {
  const { frame, shape } = profile.appearance ?? standard
  const [broken, setBroken] = useState<string>()
  const src = avatarSource(profile)
  const initial = Array.from(profile.player.display_name.trim())[0]
  return (
    <div className="profile-portrait" data-shape={shape} data-frame={frame} aria-hidden="true">
      {src && src !== broken ? (
        <img className="dossier-avatar" alt="" src={src} onError={() => setBroken(src)} />
      ) : (
        <span className="dossier-avatar dossier-avatar-fallback">
          {initial || <Icon name="user-round" />}
        </span>
      )}
      {decoration && (
        <span className="dossier-pin">
          <Medal item={{ ...decoration, earned: true }} />
        </span>
      )}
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
    </div>
  )
}
