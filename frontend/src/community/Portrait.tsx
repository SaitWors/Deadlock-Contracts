import { useState } from "react"
import { useLanguage } from "../i18n"
import PortraitFrame from "./PortraitFrame"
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
  return (
    <PortraitFrame
      name={profile.player.display_name}
      src={avatarSource(profile)}
      appearance={profile.appearance}
    >
      {decoration && (
        <span className="dossier-pin">
          <Medal item={{ ...decoration, earned: true }} />
        </span>
      )}
    </PortraitFrame>
  )
}
