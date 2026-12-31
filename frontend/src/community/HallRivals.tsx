import { useEffect, useRef, useState, type ReactNode } from "react"
import Icon from "../icons/Icon"
import { imageDataUrl } from "../image-upload"
import { cover, inscription, type BoardCopy, type Place, type Standing } from "./hall"
import { hallPrint } from "./hall-print"

function Sheet({
  label,
  ru,
  onClose,
  children,
}: {
  label: string
  ru: boolean
  onClose: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  return (
    <dialog ref={ref} className="hall-sheet" aria-label={label} onClose={onClose}>
      <header>
        <h2>{label}</h2>
        <button
          className="hall-compare"
          aria-label={ru ? "Закрыть" : "Close"}
          onClick={() => ref.current?.close()}
        >
          <Icon name="x" />
        </button>
      </header>
      {children}
    </dialog>
  )
}

export function Comparison({
  mine,
  other,
  copy,
  onClose,
}: {
  mine: Standing
  other: Standing
  copy: BoardCopy
  onClose: () => void
}) {
  const { ru, label, score, number } = copy
  const diff = mine.score - other.score
  return (
    <Sheet label={ru ? "Сравнение" : "Head to head"} ru={ru} onClose={onClose}>
      <p>
        {diff === 0
          ? ru
            ? "Счёт равный. Места определены по дополнительным показателям."
            : "Level on score. Tiebreakers decide the order."
          : diff > 0
            ? (ru ? "Ваш отрыв · " : "Your lead · ") + score(diff)
            : (ru ? "Для гарантированного обгона · +" : "To take the lead · +") + score(1 - diff)}
      </p>
      <table>
        <thead>
          <tr>
            <th scope="col">{copy.names[copy.scope]}</th>
            <th scope="col">{ru ? "Вы" : "You"}</th>
            <th scope="col">
              <bdi>{other.display_name}</bdi>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">{ru ? "Место" : "Rank"}</th>
            <td>#{mine.rank}</td>
            <td>#{other.rank}</td>
          </tr>
          <tr>
            <th scope="row">{label}</th>
            <td>{number(mine.score)}</td>
            <td>{number(other.score)}</td>
          </tr>
          {copy.scope !== "all_time" && (
            <tr>
              <th scope="row">{ru ? "XP рейтинга за всё время" : "All-time verified XP"}</th>
              <td>{number(mine.verified_xp)}</td>
              <td>{number(other.verified_xp)}</td>
            </tr>
          )}
          <tr>
            <th scope="row">{ru ? "Контракты за всё время" : "All-time contracts"}</th>
            <td>{number(mine.contracts_completed)}</td>
            <td>{number(other.contracts_completed)}</td>
          </tr>
          <tr>
            <th scope="row">{ru ? "Уровень" : "Level"}</th>
            <td>{mine.level}</td>
            <td>{other.level}</td>
          </tr>
        </tbody>
      </table>
      <a className="dc-ghost" href={"/u/" + encodeURIComponent(other.slug)}>
        {ru ? "Открыть профиль" : "View profile"}
        <Icon name="arrow-up-right" size={16} />
      </a>
    </Sheet>
  )
}

type Personal = { total: number; copy: BoardCopy; generated: string }

function Share({
  player,
  copy,
  total,
  generated,
  onClose,
}: Personal & { player: Standing; onClose: () => void }) {
  const { ru, scope, names, locale, score } = copy
  const [print, setPrint] = useState<{ url: string; file: File }>()
  const [failed, setFailed] = useState(false)
  const [shareError, setShareError] = useState(false)
  useEffect(() => {
    let active = true
    const date = new Date(generated).toLocaleDateString(locale, {
      timeZone: "UTC",
      day: "numeric",
      month: "short",
      year: "numeric",
    })
    hallPrint({
      name: player.display_name,
      rank: player.rank,
      total,
      score: score(player.score),
      scope: names[scope],
      level: player.level,
      contracts: player.contracts_completed,
      date,
      ru,
      cover: cover(player),
      title: inscription(player, ru),
      avatar: player.avatar_url,
    })
      .then(async (blob) => {
        if (!active) return
        // The site's img-src policy permits data images, but blocks blob URLs.
        const url = await imageDataUrl(blob)
        if (!active) return
        setPrint({
          url,
          file: new File([blob], "deadlock-contracts-" + scope + ".png", { type: "image/png" }),
        })
      })
      .catch(() => {
        if (active) setFailed(true)
      })
    return () => {
      active = false
    }
  }, [player, generated, scope, total, ru, locale])
  return (
    <Sheet label={ru ? "Моя позиция" : "My standing"} ru={ru} onClose={onClose}>
      {failed ? (
        <p role="alert">
          {ru
            ? "Не удалось собрать изображение. Закройте окно и повторите попытку."
            : "Could not create the image. Close and try again."}
        </p>
      ) : print ? (
        <>
          <img
            src={print.url}
            alt={player.display_name + " · #" + player.rank + " · " + score(player.score)}
          />
          <div className="hall-pages">
            <a className="dc-primary" href={print.url} download={print.file.name}>
              {ru ? "Скачать PNG" : "Download PNG"}
            </a>
            {navigator.share && navigator.canShare?.({ files: [print.file] }) && (
              <button
                type="button"
                className="dc-ghost"
                onClick={() =>
                  navigator.share({ files: [print.file] }).catch((e) => {
                    if (e?.name !== "AbortError") setShareError(true)
                  })
                }
              >
                {ru ? "Отправить" : "Share"}
              </button>
            )}
          </div>
          {shareError && (
            <p role="alert">
              {ru
                ? "Отправка недоступна. Скачайте PNG."
                : "Sharing unavailable. Download the PNG instead."}
            </p>
          )}
        </>
      ) : (
        <p role="status">{ru ? "Готовим изображение…" : "Preparing image…"}</p>
      )}
    </Sheet>
  )
}

function Rival({ row }: { row: Standing }) {
  return (
    <a href={"/u/" + encodeURIComponent(row.slug)}>
      <bdi>{row.display_name}</bdi>
    </a>
  )
}

export function MyPlace({
  me,
  onProfile,
  ...props
}: Personal & { me: Place; onProfile?: () => void }) {
  const { ru, score, locale, scope } = props.copy
  const { row, reason, above, below, to_pass, milestone, best_observed: best } = me
  const [share, setShare] = useState(false)
  if (!row) {
    const hidden = reason === "PRIVATE_PROFILE"
    return (
      <section className="hall-entry">
        <div>
          <h2>
            {hidden
              ? ru
                ? "Ваш профиль скрыт"
                : "Your profile is private"
              : ru
                ? "Как попасть в зачёт"
                : "How to enter"}
          </h2>
          <p>
            {hidden
              ? ru
                ? "Опубликуйте профиль и откройте статистику в настройках."
                : "Publish your profile and enable public stats in settings."
              : {
                  all_time: ru
                    ? "Завершите контракт и получите подтверждённый XP."
                    : "Complete a contract to earn verified XP.",
                  today: ru
                    ? "Получите XP за подтверждённый контракт до 00:00 UTC."
                    : "Earn verified contract XP before 00:00 UTC.",
                  rare: ru
                    ? "Завершите редкое или эпическое дело."
                    : "Complete a rare or epic case.",
                  mastery: ru
                    ? "Завершите сложный или экстремальный контракт."
                    : "Complete a hard or extreme contract.",
                }[scope]}
          </p>
        </div>
        {!hidden && (
          <a className="dc-ghost" href="#quests">
            {ru ? "К контрактам" : "View contracts"}
          </a>
        )}
        {hidden && onProfile && (
          <button className="dc-ghost" onClick={onProfile}>
            {ru ? "Настроить профиль" : "Profile settings"}
          </button>
        )}
      </section>
    )
  }
  return (
    <section className="hall-me" aria-label={ru ? "Моя позиция" : "My standing"}>
      <div className="hall-mine">
        <strong>#{row.rank}</strong>
        <div>
          <b>
            <bdi>{row.display_name}</bdi>
          </b>
          <span>
            {ru ? "Вы" : "You"} · {score(row.score)}
          </span>
        </div>
      </div>
      <div className="hall-chase">
        {above && to_pass != null ? (
          <>
            <div>
              {ru ? "Чтобы обойти " : "To pass "}
              <Rival row={above} /> · <strong>+{score(to_pass)}</strong>
            </div>
            <progress
              max={above.score + 1}
              value={row.score}
              aria-label={ru ? "Прогресс до обгона" : "Progress to overtake"}
            />
          </>
        ) : (
          row.rank === 1 && <b>{ru ? "Вы лидируете" : "You lead the board"}</b>
        )}
        <div className="hall-gaps">
          {below && (
            <span>
              {row.score === below.score
                ? ru
                  ? "Равный счёт с "
                  : "Level with "
                : ru
                  ? "Отрыв от "
                  : "Lead over "}
              <Rival row={below} />
              {row.score !== below.score && " · " + score(row.score - below.score)}
            </span>
          )}
          {milestone && milestone.rank !== above?.rank && (
            <span>
              {milestone.rank === 1
                ? ru
                  ? "До 1-го места"
                  : "To first place"
                : (ru ? "До топ-" : "Top ") + milestone.rank}{" "}
              · +{score(milestone.to_pass)}
            </span>
          )}
          {best && best.rank <= row.rank && (
            <span>
              {ru ? "Лучшее место" : "Best recorded"} #{best.rank} ·{" "}
              <time dateTime={best.observed_at}>
                {new Date(best.observed_at).toLocaleDateString(locale)}
              </time>
            </span>
          )}
        </div>
      </div>
      <button className="dc-ghost" onClick={() => setShare(true)}>
        <Icon name="upload" size={16} />
        {ru ? "Поделиться" : "Share"}
      </button>
      {share && <Share {...props} player={row} onClose={() => setShare(false)} />}
    </section>
  )
}
