import { lazy, Suspense, useContext, useEffect, useRef, useState, type CSSProperties } from "react"
import Icon from "../icons/Icon"
import { useLanguage } from "../i18n"
import { useAppearance, useEffectsQuality, useReducedMotion } from "../Appearance"
import { bookmarks, PackRoom, remember, sleeve } from "./opening"
import PackShare from "./PackShare"
import PackSleeve, { restSleeve, tiltSleeve } from "./PackSleeve"
import CardSurface from "./CardSurface"
import { FavoriteButton, FavoriteError, type FavoriteControls } from "./favorites"
import { createPackAudio } from "./pack-audio"
import { deckRows, restingOffset, wideCard } from "./pack-layout"
import { createRevealEffects, prewarmRevealEffects } from "./reveal-effects"
import { PACK_REVEAL_PROFILE, revealProfile, type RevealProfile } from "./reveal-profiles"
import { RANKS, type Receipt } from "./types"
import "./pack-reveal.css"
import "./nightshift-archive.css"
import "./night-post.css"

const loadWinterGift = () => import("./WinterGift")
const WinterGift = lazy(loadWinterGift)

type Stage = "sealed" | "opening" | "cards" | "results"
type Flight = {
  id: string
  phase: "lifting" | "charging" | "revealing" | "inspect" | "returning"
  first: boolean
  starred?: boolean
  position: CSSProperties
}

const TEAR_MS = 420
const DEAL_MS = 660
const LAND_MS = 600
const STAGGER_MS = 70

export default function PackReveal({
  receipt,
  favorites,
  preview = false,
  onDismiss,
  onDuplicates,
}: {
  receipt: Receipt
  favorites?: FavoriteControls
  preview?: boolean
  onDismiss?: () => void
  onDuplicates?: () => void
}) {
  const { language } = useLanguage()
  const ru = language === "ru"
  const reduced = useReducedMotion()
  const { appearance, update } = useAppearance()
  const room = useContext(PackRoom)
  const account = room?.account ?? ""
  const releaseLock = useRef<(() => void) | null>(null)
  const [locked, setLocked] = useState(false)
  const winter = receipt.pack?.kind === "WINTER_RITUAL" && appearance.winterEffects
  const dialogRef = useRef<HTMLDialogElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const sealRef = useRef<HTMLButtonElement>(null)
  const seats = useRef(new Map<string, HTMLElement>())
  const effectsLayer = useRef<HTMLDivElement>(null)
  const effects = useRef<ReturnType<typeof createRevealEffects> | null>(null)
  const audio = useRef<ReturnType<typeof createPackAudio>>(undefined)
  const session = useRef(0)
  const saving = useRef(false)
  const favoriteRequest = useRef(0)
  const pointerStart = useRef<{ object: boolean; x: number; y: number } | null>(null)
  const [stage, setStage] = useState<Stage>("sealed")
  const [isOpen, setIsOpen] = useState(false)
  const [revealed, setRevealed] = useState<string[]>([])
  const [flight, setFlight] = useState<Flight | null>(null)
  const [completed, setCompleted] = useState(false)
  const [showInlineResults, setShowInlineResults] = useState(false)
  const [favoriteError, setFavoriteError] = useState<string | null>(null)
  const results = stage === "results" || reduced
  const title = receipt.pack?.title || (ru ? "Карточки архива" : "Archive cards")
  const activeItem = receipt.items.find(({ id }) => flight?.id === id)
  const profile = activeItem && revealProfile(activeItem.card)
  const fast = activeItem && ["F", "E", "D", "C", "B"].includes(activeItem.card.rank)
  const dealTime = DEAL_MS + LAND_MS + STAGGER_MS * Math.max(0, receipt.items.length - 1)
  const mixed = receipt.items.some(({ card }) => wideCard(card))
  const quality = useEffectsQuality()
  const lite = quality === "LITE"
  const chargeMs = (profile?.chargeMs ?? 0) * (lite ? 0.6 : 1)
  const highlight = results
    ? receipt.items.reduce<Receipt["items"][number] | undefined>((best, item) => {
        const rank = item.card.rank
        if (rank === "EX") return best
        return !best ||
          RANKS.indexOf(rank) > RANKS.indexOf(best.card.rank as (typeof RANKS)[number])
          ? item
          : best
      }, undefined)?.id
    : undefined

  useEffect(() => {
    if (reduced && dialogRef.current?.open) {
      stopSession()
      setFlight(null)
      setStage("results")
    }
  }, [reduced])

  useEffect(() => {
    if (!appearance.packSound) stopAudio()
  }, [appearance.packSound])

  useEffect(() => {
    const controller = new AbortController()
    if (account && receipt.items.length) {
      // A discarded StrictMode mount must not contend with its own replacement.
      queueMicrotask(() => {
        if (!controller.signal.aborted) open(controller.signal)
      })
    }
    return () => {
      controller.abort()
      releaseLock.current?.()
      stopSession()
    }
  }, [account, receipt.id])

  useEffect(() => {
    if (!isOpen || !account) return
    remember(
      account,
      receipt,
      results ? receipt.items.map((item) => item.id) : revealed,
      stage !== "sealed",
    )
  }, [isOpen, stage, results, revealed, account, receipt])

  useEffect(() => {
    if (isOpen && results && !reduced) audio.current?.play("complete")
  }, [isOpen, results, reduced])

  useEffect(() => {
    if (!isOpen) return
    if (stage === "sealed") sealRef.current?.focus()
    if (stage === "cards" || results) {
      const seat = seats.current.values().next().value
      seat?.querySelector("button")?.focus({ preventScroll: true })
    }
  }, [stage, isOpen, reduced])

  useEffect(() => {
    if (!isOpen || reduced) return
    const phase = flight?.phase
    const phaseDelay = {
      lifting: fast ? 460 : 850,
      charging: chargeMs,
      revealing: (profile?.turnMs ?? 600) + 110,
      returning: 460,
      inspect: undefined,
    }
    const delay = stage === "opening" ? dealTime + 150 : phase && phaseDelay[phase]
    if (delay === undefined) return
    const epoch = session.current
    const timer = window.setTimeout(() => {
      if (epoch !== session.current) return
      if (stage === "opening") finishOpening()
      else if (phase) finishFlight(phase)
    }, delay)
    return () => window.clearTimeout(timer)
  }, [isOpen, reduced, stage, flight?.id, flight?.phase, dealTime, chargeMs, profile?.turnMs, fast])

  useEffect(() => {
    if (!isOpen || reduced) return
    const epoch = session.current
    const play = (cue: "pack" | "hum" | "reveal", anchor: HTMLElement, recipe: RevealProfile) => {
      if (epoch !== session.current || !effectsLayer.current) return
      const handle = (effects.current ??= createRevealEffects(effectsLayer.current))
      handle.play(cue, anchor, recipe, lite ? "lite" : "full")
    }

    if (stage === "opening") {
      const count = receipt.items.length
      audio.current?.play("press")
      audio.current?.play("tear", TEAR_MS / 1000)
      for (let i = 0; i < count; i++) {
        const launch = DEAL_MS + STAGGER_MS * i
        audio.current?.play("deal", launch / 1000)
        audio.current?.play("land", (launch + LAND_MS - 70) / 1000)
      }
      const timer = window.setTimeout(() => {
        if (!winter && sealRef.current) play("pack", sealRef.current, PACK_REVEAL_PROFILE)
      }, TEAR_MS)
      return () => window.clearTimeout(timer)
    }

    const subject =
      flight && seats.current.get(flight.id)?.querySelector<HTMLElement>(".card-surface")
    if (!flight || !profile || !subject) return
    if (flight.phase === "lifting") audio.current?.play("lift")
    if (flight.phase === "charging") {
      play("hum", subject, profile)
      audio.current?.play("hum", 0, profile.sound, chargeMs / 1000)
    }
    if (flight.phase === "revealing") {
      play("reveal", subject, profile)
      audio.current?.play("reveal", profile.turnMs / 2000, profile.sound)
    }
    if (flight.phase === "returning") {
      effects.current?.clear()
      audio.current?.play("return")
    }
  }, [isOpen, reduced, stage, flight?.id, flight?.phase, winter])

  useEffect(() => {
    if (!flight || flight.phase === "returning") return
    const { id } = flight
    const recenter = () => {
      effects.current?.clear()
      const position = flightPosition(id)
      setFlight((current) =>
        current?.id === id && current.phase !== "returning" ? { ...current, position } : current,
      )
    }
    window.addEventListener("resize", recenter)
    return () => window.removeEventListener("resize", recenter)
  }, [flight?.id, flight?.phase])

  function stopAudio() {
    audio.current?.close()
    audio.current = undefined
  }

  function stopSession() {
    ++session.current
    saving.current = false
    effects.current?.clear()
    effects.current = null
    stopAudio()
  }

  function finishOpening() {
    if (dialogRef.current?.open) setStage((current) => (current === "opening" ? "cards" : current))
  }

  function markRevealed(id: string) {
    setRevealed((ids) => (ids.includes(id) ? ids : [...ids, id]))
  }

  function finishFlight(expected: Flight["phase"]) {
    if (flight?.phase !== expected || !dialogRef.current?.open) return
    if (expected === "returning") {
      setFlight((current) =>
        current?.id === flight.id && current.phase === expected ? null : current,
      )
      if (revealed.length === receipt.items.length) setStage("results")
      return
    }
    const phase =
      expected === "revealing" || !flight.first
        ? "inspect"
        : expected === "lifting" && chargeMs > 0
          ? "charging"
          : "revealing"
    if (phase === "revealing") markRevealed(flight.id)
    setFlight((current) =>
      current?.id === flight.id && current.phase === expected ? { ...current, phase } : current,
    )
  }

  // A second tab may read the same receipt, never run two interactive scenes for it.
  function open(signal?: AbortSignal) {
    if (dialogRef.current?.open) return
    if (!account || !navigator.locks) return enter()
    void navigator.locks
      .request("dc:opening:" + receipt.id, { ifAvailable: true }, (lock) => {
        if (signal?.aborted || !dialogRef.current) return
        if (!lock) {
          setLocked(true)
          return
        }
        return new Promise<void>((release) => {
          releaseLock.current = release
          enter()
        })
      })
      .catch(() => {
        if (!signal?.aborted && dialogRef.current) enter()
      })
  }

  function enter() {
    if (winter && !reduced) void loadWinterGift().catch(() => {})
    if (dialogRef.current?.open) return
    stopSession()
    setLocked(false)
    const saved = account ? bookmarks(account).find((entry) => entry.id === receipt.id) : null
    const seen = saved
      ? receipt.items.filter((item) => saved.seen.includes(item.id)).map((item) => item.id)
      : account
        ? revealed
        : []
    const done = seen.length === receipt.items.length || reduced || (account && completed)
    setRevealed(seen)
    setFlight(null)
    setFavoriteError(null)
    pointerStart.current = null
    setShowInlineResults(false)
    setStage(
      done ? "results" : saved?.opened || (account && stage === "cards") ? "cards" : "sealed",
    )
    dialogRef.current?.showModal()
    setIsOpen(true)
    if (!reduced) {
      void prewarmRevealEffects()
      if (appearance.packSound && !account) {
        audio.current = createPackAudio()
        audio.current?.play("appear")
      }
    }
  }

  function positionFromCenter(id: string) {
    const seat = seats.current.get(id)?.getBoundingClientRect()
    const scene = dialogRef.current?.getBoundingClientRect()
    if (!seat || !scene) return { x: 0, y: 0, scale: 1, picked: seat, scene }
    const ratio = seat.width ? seat.height / seat.width : 1.5
    const width = Math.min(
      ratio < 1 ? 520 : 360,
      scene.width * (ratio < 1 ? 0.88 : 0.8),
      (scene.height * 0.76) / ratio,
    )
    return {
      x: scene.left + (scene.width - seat.width) / 2 - seat.left,
      y: scene.top + (scene.height - seat.height) / 2 - seat.top,
      scale: seat.width ? width / seat.width : 1,
      picked: seat,
      scene,
    }
  }

  function flightPosition(id: string) {
    const { x, y, scale, picked, scene } = positionFromCenter(id)
    if (scene && picked?.width) {
      for (const [other, seat] of seats.current) {
        if (other === id) continue
        const offset = restingOffset(
          seat.getBoundingClientRect(),
          picked,
          scene,
          picked.width * scale,
        )
        seat.style.setProperty("--rest-shift", `${offset.x}px,${offset.y}px`)
        seat.style.setProperty("--rest-opacity", String(offset.opacity))
      }
    }
    return {
      "--flight-shift": `${x}px,${y}px`,
      "--flight-scale": scale,
    } as CSSProperties
  }

  const resumeAudio = () => {
    if (appearance.packSound && !reduced) {
      audio.current ??= createPackAudio()
      audio.current?.resume()
    }
  }

  const breakSeal = () => {
    resumeAudio()
    const exitOffset = (sealRef.current?.getBoundingClientRect().height ?? 0) * 0.24
    for (const [id, seat] of seats.current) {
      const { x, y } = positionFromCenter(id)
      seat.style.setProperty("--deal-x", `${x}px`)
      seat.style.setProperty("--deal-y", `${y - exitOffset}px`)
    }
    setStage("opening")
  }

  const inspect = (id: string) => {
    if (flight || stage === "opening" || stage === "sealed") return
    resumeAudio()
    setFavoriteError(null)
    const position = flightPosition(id)
    setFlight(
      (current) =>
        current ?? {
          id,
          phase: reduced ? "inspect" : "lifting",
          position,
          first: !results && !revealed.includes(id),
        },
    )
  }

  const returnCard = async (direction: "left" | "right" = "right") => {
    if (flight?.phase !== "inspect") return
    setFavoriteError(null)
    if (direction === "left") {
      if (saving.current) return
      if (!activeItem || !favorites?.ids || favorites.loading || favorites.pendingId) return
      const epoch = session.current
      const request = ++favoriteRequest.current
      saving.current = true
      const saved = await favorites.setFavorite(activeItem.card.id, true).catch(() => false)
      if (
        epoch !== session.current ||
        request !== favoriteRequest.current ||
        !dialogRef.current?.open
      )
        return
      saving.current = false
      if (!saved) {
        setFavoriteError(ru ? "Не удалось сохранить" : "Could not save favorite")
        return
      }
      audio.current?.play("favorite")
    }
    favoriteRequest.current++
    saving.current = false
    if (reduced) {
      setFlight(null)
      return
    }
    setFlight((current) =>
      current?.id === flight.id && current.phase === "inspect"
        ? { ...current, phase: "returning", starred: direction === "left" }
        : current,
    )
  }

  function revealAll() {
    stopSession()
    setFlight(null)
    setStage("results")
    resumeAudio()
  }

  function leave(action?: () => void) {
    dialogRef.current?.close()
    action?.()
  }

  const rare = receipt.items.find((item) => item.id === highlight)?.card
  const newCount = receipt.items.filter((item) => !item.duplicate).length
  const inspected = flight?.phase === "inspect" && activeItem
  const controlSelector =
    ".pack-opening-scene, .pack-card-seat, .winter-reveal-actions, .ritual-controls"
  const backdropAction = () => {
    if (!flight) {
      dialogRef.current?.close()
    } else if (flight.phase === "inspect") {
      void returnCard()
    } else if (flight.phase !== "returning") {
      markRevealed(flight.id)
      setFlight({ ...flight, phase: "returning", first: false })
    }
  }

  return (
    <>
      <button ref={triggerRef} type="button" className="archive-primary" onClick={() => open()}>
        {account && completed
          ? ru
            ? "Итоги открытия"
            : "View results"
          : account && stage === "cards"
            ? (ru ? "Продолжить" : "Continue") +
              " · " +
              revealed.length +
              "/" +
              receipt.items.length
            : preview
              ? ru
                ? "Просмотреть анимацию"
                : "Preview animation"
              : completed
                ? ru
                  ? "Повторить открытие"
                  : "Replay reveal"
                : ru
                  ? "Раскрыть карточки"
                  : "Reveal cards"}
      </button>
      {locked && (
        <p role="status">
          {ru
            ? "Конверт открыт в другой вкладке. Закрой её и продолжи здесь."
            : "This pack is open in another tab. Close it to continue here."}
        </p>
      )}
      {showInlineResults && (
        <div
          className="pack-reveal-inline archive-grid"
          aria-label={ru ? "Полученные карточки" : "Received cards"}
        >
          {receipt.items.map((item) => (
            <article key={item.id} data-rank={item.card.rank}>
              <CardSurface card={item.card} reduced={reduced} />
              <p>
                {item.duplicate ? (ru ? "Дубль" : "Duplicate") : ru ? "Новая карточка" : "New card"}
                {item.test_grant && (ru ? " · Тестовый экземпляр" : " · Sandbox copy")}
                {item.forced && (
                  <span>
                    {" · "}
                    {ru ? "Гарантированный ранг" : "Guaranteed rank"}: {item.card.rank} (
                    {ru ? "исходный" : "natural"}: {item.natural_rank})
                  </span>
                )}
              </p>
              {favorites && <FavoriteButton controls={favorites} cardId={item.card.id} />}
            </article>
          ))}
        </div>
      )}
      {showInlineResults && favorites && <FavoriteError controls={favorites} />}
      <dialog
        ref={dialogRef}
        className="pack-reveal"
        data-reduced={reduced}
        aria-label={title}
        onPointerDownCapture={(event) => {
          pointerStart.current = {
            object: Boolean((event.target as Element).closest(controlSelector)),
            x: event.clientX,
            y: event.clientY,
          }
        }}
        onClick={(event) => {
          const origin = pointerStart.current
          pointerStart.current = null
          if (
            event.detail &&
            origin &&
            (origin.object || Math.hypot(event.clientX - origin.x, event.clientY - origin.y) > 12)
          )
            return
          if (!(event.target as Element).closest(controlSelector)) backdropAction()
        }}
        onClose={() => {
          if (dialogRef.current?.open) return
          stopSession()
          setIsOpen(false)
          setFlight(null)
          releaseLock.current?.()
          releaseLock.current = null
          setShowInlineResults(!account)
          setCompleted(!account || results)
          if (stage === "opening") setStage("cards")
          onDismiss?.()
          if (!document.activeElement?.closest("[data-next-pack],dialog[open]"))
            triggerRef.current?.focus({ preventScroll: true })
        }}
      >
        {isOpen && (
          <div
            className="pack-reveal-shell"
            data-room={!!room}
            data-stage={stage}
            data-sleeve={sleeve(receipt.pack?.kind)}
            data-focus={!!flight}
            data-rarity={
              flight && ["revealing", "inspect"].includes(flight.phase)
                ? activeItem?.card.rank
                : undefined
            }
            data-winter={winter || undefined}
            data-reduced={reduced}
            data-quality={quality}
            style={{ "--tear-at": `${TEAR_MS}ms`, "--deal-at": `${DEAL_MS}ms` } as CSSProperties}
          >
            <div
              className="pack-effects-layer rco-fx-layer"
              ref={effectsLayer}
              aria-hidden="true"
              data-phase={
                flight?.phase === "charging"
                  ? "hum"
                  : flight?.phase === "revealing"
                    ? "turn"
                    : undefined
              }
            />
            {room && !flight && (
              <div className="ritual-controls ritual-hud">
                {!reduced && !results && (
                  <button
                    type="button"
                    aria-pressed={appearance.packSound}
                    onClick={() => {
                      if (!appearance.packSound) {
                        audio.current = createPackAudio()
                        audio.current?.play("press")
                      }
                      update({ packSound: !appearance.packSound })
                    }}
                  >
                    {ru ? "Звук" : "Sound"} ·{" "}
                    {appearance.packSound ? (ru ? "вкл" : "on") : ru ? "выкл" : "off"}
                  </button>
                )}
                <button
                  className="ritual-close"
                  aria-label={ru ? "Закрыть" : "Close"}
                  type="button"
                  onClick={() => leave()}
                >
                  <Icon name="x" size={20} />
                </button>
              </div>
            )}
            {room && !results && !flight && (
              <div className="ritual-controls ritual-guide">
                <span>
                  {stage === "cards"
                    ? (ru ? "Выбери карточку" : "Choose a card") +
                      " · " +
                      revealed.length +
                      "/" +
                      receipt.items.length
                    : stage === "sealed"
                      ? winter
                        ? ru
                          ? "Развяжи подарок"
                          : "Unwrap the gift"
                        : ru
                          ? "Нажми на печать"
                          : "Tap the seal"
                      : ""}
                </span>
                <button type="button" className="ritual-all" onClick={revealAll}>
                  {ru ? "Раскрыть все" : "Reveal all"}
                </button>
              </div>
            )}
            {room && flight && (
              <div className="ritual-controls ritual-inspect">
                {inspected ? (
                  <>
                    <strong className="ritual-find">
                      {inspected.card.rank} ·{" "}
                      {inspected.duplicate
                        ? ru
                          ? "Дубль"
                          : "Duplicate"
                        : ru
                          ? "Новая карточка"
                          : "New card"}
                    </strong>
                    {favorites && (
                      <FavoriteButton controls={favorites} cardId={inspected.card.id} />
                    )}
                    <button type="button" onClick={() => void returnCard()}>
                      {ru ? "Вернуть карту" : "Return card"}
                    </button>
                    {favorites && <FavoriteError controls={favorites} />}
                  </>
                ) : (
                  flight.phase !== "returning" && (
                    <button type="button" onClick={backdropAction}>
                      {ru ? "Пропустить" : "Skip"}
                    </button>
                  )
                )}
              </div>
            )}
            {room && results && (
              <div className="ritual-controls ritual-summary" inert={!!flight}>
                <small>{title}</small>
                <h2>{ru ? "Итоги открытия" : "Pack results"}</h2>
                <p>
                  {ru ? "Новых" : "New"} · {newCount}　{ru ? "Дублей" : "Duplicates"} ·{" "}
                  {receipt.items.length - newCount}
                  {receipt.collection && (
                    <span>
                      {ru ? "Коллекция" : "Collection"} · {receipt.collection.before} →{" "}
                      {receipt.collection.after}
                    </span>
                  )}
                </p>
                {rare && (
                  <strong>
                    {ru ? "Лучшая находка" : "Top find"} · {rare.rank}　{rare.title}
                  </strong>
                )}
              </div>
            )}
            {winter && !room && !results && (
              <div className="winter-reveal-actions">
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => dialogRef.current?.close()}
                >
                  {ru ? "Пропустить анимацию" : "Skip animation"}
                </button>
              </div>
            )}
            <span className="sr-only" role="status">
              {flight?.phase === "inspect" && activeItem
                ? `${activeItem.card.title} · ${activeItem.card.rank}`
                : ""}
            </span>
            {(stage === "sealed" || stage === "opening") && (
              <button
                ref={sealRef}
                type="button"
                className="pack-opening-scene"
                aria-label={
                  winter
                    ? ru
                      ? "Развязать подарок"
                      : "Unwrap gift"
                    : ru
                      ? "Вскрыть конверт"
                      : "Break the seal"
                }
                aria-disabled={stage === "opening"}
                onPointerMove={stage === "sealed" && !reduced ? tiltSleeve : undefined}
                onPointerLeave={restSleeve}
                onPointerCancel={restSleeve}
                onPointerUp={restSleeve}
                onClick={() => {
                  if (stage === "sealed") breakSeal()
                }}
                onAnimationEnd={(event) => {
                  if (
                    stage === "opening" &&
                    event.target === event.currentTarget &&
                    event.animationName === "pack-burst"
                  ) {
                    finishOpening()
                  }
                }}
                style={{ "--deal-time": `${dealTime}ms` } as CSSProperties}
              >
                <span className="pack-arrival" aria-hidden="true">
                  <span className="pack-wrapper">
                    <span className="pack-wrapper-pose">
                      {winter ? (
                        <Suspense fallback={null}>
                          <WinterGift />
                        </Suspense>
                      ) : (
                        <PackSleeve />
                      )}
                    </span>
                  </span>
                </span>
              </button>
            )}

            <div
              className={results ? "pack-deck pack-reveal-results" : "pack-deck"}
              data-pentagon={receipt.items.length === 5 && !(room && results)}
              data-trio={receipt.items.length <= 3 && !mixed}
              data-occupied={!!flight}
              data-dense={receipt.items.length > 6}
              data-mixed={mixed}
              style={
                {
                  "--rows-wide": deckRows(receipt.items, mixed ? 5.52 : 5),
                  "--rows-mobile": deckRows(receipt.items, 3),
                  "--rows-narrow": deckRows(receipt.items, 2),
                } as CSSProperties
              }
              inert={stage === "sealed" || stage === "opening"}
            >
              {receipt.items.map((item, index) => {
                const itemFlight = flight?.id === item.id ? flight : null
                const faceUp = results || revealed.includes(item.id)
                const label = itemFlight
                  ? ru
                    ? "Вернуть карточку в раскладку"
                    : "Return card to pack"
                  : faceUp
                    ? ru
                      ? "Рассмотреть карточку"
                      : "Inspect card"
                    : ru
                      ? "Перевернуть карточку"
                      : "Reveal card"
                return (
                  <article
                    key={item.id}
                    className="pack-card-seat"
                    data-active={!!itemFlight}
                    data-wide={wideCard(item.card)}
                    data-highlight={item.id === highlight}
                    data-fast={itemFlight ? fast : undefined}
                    ref={(node) => {
                      if (node) seats.current.set(item.id, node)
                      else seats.current.delete(item.id)
                    }}
                    style={
                      {
                        "--deal-delay": `${DEAL_MS + STAGGER_MS * index}ms`,
                        "--deal-rotation": `${[28, -34, 15, 38, -22][index % 5]}deg`,
                      } as CSSProperties
                    }
                    onKeyDown={(event) => {
                      if (!itemFlight || (event.key !== "ArrowLeft" && event.key !== "ArrowRight"))
                        return
                      event.preventDefault()
                      if (!event.repeat)
                        void returnCard(event.key === "ArrowLeft" ? "left" : "right")
                    }}
                  >
                    <div
                      className="pack-card-motion"
                      data-flight={itemFlight?.phase}
                      style={
                        itemFlight && profile
                          ? ({
                              ...itemFlight.position,
                              "--turn-time": `${profile.turnMs}ms`,
                              "--reveal-color": profile.color,
                              "--charge-time": `${chargeMs}ms`,
                              "--charge-glow": profile.glow,
                            } as CSSProperties)
                          : undefined
                      }
                      onTransitionEnd={(event) => {
                        if (!itemFlight || event.propertyName !== "transform") return
                        if (
                          event.target === event.currentTarget &&
                          (itemFlight.phase === "lifting" || itemFlight.phase === "returning")
                        )
                          finishFlight(itemFlight.phase)
                      }}
                      onAnimationEnd={(event) => {
                        if (
                          itemFlight?.phase === "revealing" &&
                          event.animationName === "pack-turn"
                        )
                          finishFlight("revealing")
                      }}
                    >
                      <div className="pack-card-scale">
                        <div className="pack-card-recoil">
                          <CardSurface
                            card={item.card}
                            revealed={faceUp}
                            reduced={reduced}
                            preloadArtwork
                            disabled={!!flight && !itemFlight}
                            actionLabel={
                              room && faceUp && !itemFlight
                                ? label +
                                  " · " +
                                  item.card.title +
                                  " · " +
                                  item.card.rank +
                                  " · " +
                                  (item.duplicate
                                    ? ru
                                      ? "Дубль"
                                      : "Duplicate"
                                    : ru
                                      ? "Новая"
                                      : "New")
                                : label
                            }
                            onFlip={() => {
                              if (itemFlight) void returnCard()
                              else inspect(item.id)
                            }}
                            onSwipe={
                              itemFlight ? (direction) => void returnCard(direction) : undefined
                            }
                            edgeMark={
                              !room &&
                              itemFlight?.first &&
                              (itemFlight.phase === "revealing" ||
                                itemFlight.phase === "inspect") && (
                                <span
                                  className="pack-receipt-mark"
                                  data-duplicate={item.duplicate}
                                  aria-hidden="true"
                                >
                                  {item.duplicate ? (ru ? "ДУБЛЬ" : "COPY") : ru ? "НОВАЯ" : "NEW"}
                                </span>
                              )
                            }
                          />
                        </div>
                      </div>
                      {itemFlight?.starred && (
                        <span className="pack-favorite-spark" aria-hidden="true">
                          <Icon name="star" size={18} />
                        </span>
                      )}
                      {itemFlight && favoriteError && (
                        <span className="pack-favorite-notice" role="alert">
                          {favoriteError}
                        </span>
                      )}
                    </div>
                    {results && room && (
                      <span className="ritual-caption" data-copy={item.duplicate}>
                        <b>{item.card.rank}</b>{" "}
                        {item.duplicate ? (ru ? "Дубль" : "Copy") : ru ? "Новая" : "New"}
                      </span>
                    )}
                  </article>
                )
              })}
            </div>
            {room && results && (
              <div className="ritual-controls ritual-result-actions" inert={!!flight}>
                <button type="button" onClick={() => leave()}>
                  {ru ? "К конвертам" : "Back to packs"}
                </button>
                {onDuplicates && newCount < receipt.items.length && (
                  <button type="button" onClick={() => leave(onDuplicates)}>
                    {ru ? "К дубликатам" : "View duplicates"}
                  </button>
                )}
                <PackShare receipt={receipt} />
                <button
                  type="button"
                  className="archive-primary"
                  onClick={() => leave(room.collection)}
                >
                  {ru ? "В коллекцию" : "My collection"}
                </button>
                <NextPack close={() => leave()} />
              </div>
            )}
          </div>
        )}
      </dialog>
    </>
  )
}

// Offers update independently (e.g. the Souls offer arrives after a fast reveal).
// Keep the existing confirmation and entitlement checks on their original buttons.
function NextPack({ close }: { close: () => void }) {
  const { language } = useLanguage()
  const ref = useRef<HTMLButtonElement>(null)
  const [next, setNext] = useState<HTMLButtonElement | null>(null)
  useEffect(() => {
    const page = ref.current?.closest(".archive-page")
    if (!page) return
    const sync = () =>
      setNext(page.querySelector<HTMLButtonElement>("[data-next-pack]:not(:disabled)"))
    const watcher = new MutationObserver(sync)
    watcher.observe(page, {
      subtree: true,
      childList: true,
      attributeFilter: ["disabled", "data-next-pack"],
    })
    sync()
    return () => watcher.disconnect()
  }, [])
  return (
    <button
      type="button"
      ref={ref}
      hidden={!next}
      onClick={() => {
        if (!next?.isConnected || next.disabled) return
        close()
        next.focus()
        next.scrollIntoView?.({ block: "center" })
        next.click()
      }}
    >
      {language === "ru" ? "Следующий конверт" : "Next pack"}
    </button>
  )
}
