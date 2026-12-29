import { useState } from "react"
import Icon from "../icons/Icon"
import { DateLabel, Header, Jump, Meter, Portrait, useJourney } from "./common"
import Medal from "./Medal"
import type { Hero } from "./types"

const ranks = [
  ["Новичок", "Novice"],
  ["Ученик", "Apprentice"],
  ["Практик", "Practitioner"],
  ["Специалист", "Specialist"],
  ["Эксперт", "Expert"],
  ["Мастер", "Master"],
  ["Ветеран", "Veteran"],
  ["Грандмастер", "Grandmaster"],
  ["Легенда", "Legend"],
  ["Воплощение", "Incarnation"],
]
const modes: Record<string, string[]> = {
  STANDARD: ["Обычный", "Standard"],
  RANKED: ["Рейтинговый", "Ranked"],
  STREET_BRAWL: ["Уличная драка", "Street Brawl"],
}

export function HeroLine({ hero, select }: { hero: Hero; select: () => void }) {
  const { lang, ru } = useJourney()
  return (
    <button className="journey-hero-line" onClick={select}>
      <Portrait id={hero.hero_id} />
      <span>
        <strong>{hero.name[lang]}</strong>
        <span>
          {ranks[hero.level - 1]?.[ru ? 0 : 1]} · {hero.level}/10
        </span>
        <Meter label={hero.name[lang]} value={hero.points} max={hero.next_points ?? hero.points} />
      </span>
      <span>
        {hero.points.toLocaleString(lang)}
        <Icon name="chevron-right" size={16} />
      </span>
    </button>
  )
}

export function Mastery({ heroId }: { heroId?: number }) {
  const {
    go,
    ru,
    lang,
    data: { heroes },
  } = useJourney()
  const [search, setSearch] = useState("")
  const hero = heroes.find((h) => h.hero_id === heroId)
  const filtered = heroes.filter((h) =>
    Object.values(h.name).some((name) => name.toLowerCase().includes(search.trim().toLowerCase())),
  )
  if (!hero)
    return (
      <>
        <Header>{ru ? "Мастерство героев" : "Hero mastery"}</Header>
        <p>
          {ru
            ? "За контракт — 1 очко, за сложный или экстремальный — 3. Первый выполненный контракт в каждой категории даёт ещё одно очко. Эти очки не меняют XP аккаунта."
            : "Earn one point per contract, or three for Hard or Extreme. The first clear in each contract category adds one point. Mastery is separate from account XP."}
        </p>
        <input
          type="search"
          value={search}
          placeholder={ru ? "Найти героя" : "Find a hero"}
          aria-label={ru ? "Имя героя" : "Hero name"}
          onChange={(event) => setSearch(event.target.value)}
        />
        <div className="journey-grid">
          {filtered.map((h) => (
            <HeroLine key={h.hero_id} hero={h} select={() => go("mastery", h.hero_id)} />
          ))}
        </div>
        {!filtered.length && <p role="status">{ru ? "Герои не найдены" : "No heroes found"}</p>}
      </>
    )
  const values = [
    [ru ? "Контракты" : "Contracts", hero.contracts],
    [ru ? "Сложные и экстремальные" : "Hard and Extreme", hero.hard],
    [ru ? "Победы / матчи" : "Wins / matches", hero.wins + " / " + hero.matches],
    [ru ? "Рекорд по помощи" : "Best assists", hero.best_assists ?? "—"],
    [
      ru ? "Ранги карточек" : "Card tiers",
      hero.card_total ? hero.cards + " / " + hero.card_total : "—",
    ],
  ]
  return (
    <>
      <button className="journey-link" onClick={() => go("mastery")}>
        <Icon name="arrow-left" size={16} />
        {ru ? "Все герои" : "All heroes"}
      </button>
      <div className="journey-hero-detail">
        <Portrait id={hero.hero_id} />
        <div>
          <div className="journey-label">
            {ranks[hero.level - 1]?.[ru ? 0 : 1]} · {hero.level}/10
          </div>
          <h2>{hero.name[lang]}</h2>
          <Meter
            label={hero.name[lang]}
            value={hero.points}
            max={hero.next_points ?? hero.points}
          />
          <p>
            {ru ? "Очки мастерства" : "Mastery points"} · {hero.points}
            {hero.next_points && " / " + hero.next_points}
          </p>
        </div>
        <button className="journey-btn" onClick={() => go("catalog", hero.hero_id)}>
          {ru ? "Достижения героя" : "Hero achievements"} <Icon name="chevron-right" size={16} />
        </button>
      </div>
      <dl className="journey-stats">
        {values.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      {hero.missing_card && (
        <p>
          {ru ? "Для коллекции не хватает" : "Missing from this collection"} · {hero.missing_card}
        </p>
      )}
      <Header>{ru ? "Подтверждённые контракты" : "Verified contracts"}</Header>
      {hero.history.map((entry, i) => (
        <div className="journey-row" key={i}>
          <strong>{entry.title}</strong>
          <span>{modes[entry.mode]?.[ru ? 0 : 1]}</span>
          <DateLabel at={entry.at} />
        </div>
      ))}
      {!hero.history.length && (
        <p>
          {ru
            ? "Выполните первый контракт за этого героя. Он появится здесь после проверки."
            : "Complete a contract on this hero. It will appear here after verification."}
        </p>
      )}
    </>
  )
}

export function Track({ preview = false }: { preview?: boolean }) {
  const { data, go, ru, open, lang } = useJourney()
  const milestones = data.track
  const level = data.metrics.level || 1
  const next = milestones.findIndex((i) => i.target > level)
  const start = Math.max(
    0,
    Math.min(milestones.length - 5, next === -1 ? milestones.length : next - 1),
  )
  const items = preview ? milestones.slice(start, start + 5) : milestones
  const [from, setFrom] = useState(Math.max(1, Math.min(491, level - 2)))
  return (
    <div className="journey-road">
      <Header action={preview ? <Jump to="path">{ru ? "Весь путь" : "Full path"}</Jump> : null}>
        {ru ? "Путь развития" : "Level path"}
      </Header>
      <p className="journey-note">
        {ru
          ? "Засчитывается только подтверждённый опыт за контракты. Уровень наград"
          : "Only verified contract XP counts. Reward level"}{" "}
        · {level}
      </p>
      {!preview && (
        <>
          <div className="journey-actions">
            <button
              className="journey-btn"
              disabled={from === 1}
              onClick={() => setFrom(Math.max(1, from - 10))}
            >
              {ru ? "Раньше" : "Earlier"}
            </button>
            <button
              className="journey-link"
              onClick={() => setFrom(Math.max(1, Math.min(491, level - 2)))}
            >
              {ru ? "Уровень" : "Level"} {level}
            </button>
            <button
              className="journey-btn"
              disabled={from >= 491}
              onClick={() => setFrom(Math.min(491, from + 10))}
            >
              {ru ? "Дальше" : "Later"}
            </button>
          </div>
          <ol className="journey-numbers">
            {Array.from({ length: 10 }, (_, i) => {
              const n = from + i
              const reward = milestones.find((m) => m.target === n)
              return (
                <li
                  key={n}
                  aria-current={n === level ? "step" : undefined}
                  data-earned={n <= level}
                >
                  {reward ? (
                    <button
                      onClick={() => open(reward)}
                      aria-label={n + " · " + reward.title[lang]}
                    >
                      {n}
                      <Icon name="star" size={12} />
                    </button>
                  ) : (
                    n
                  )}
                </li>
              )
            })}
          </ol>
        </>
      )}
      <div className="journey-stops">
        {items.map((item) => (
          <button
            key={item.id}
            className="journey-stop"
            aria-label={`${ru ? "Уровень" : "Level"} ${item.target} · ${item.title[lang]}`}
            data-locked={!item.earned}
            onClick={() => open(item)}
          >
            <Medal item={item} />
            <small>
              {item.earned && <Icon name="check" size={14} />} {ru ? "Ур." : "Lv."} {item.target}
            </small>
            <strong>{item.title[lang]}</strong>
          </button>
        ))}
      </div>
      {!items.length && (
        <button className="journey-link" onClick={() => go("catalog")}>
          {ru ? "Открыть каталог наград" : "Browse achievements"}
        </button>
      )}
    </div>
  )
}

export function Goals({ preview = false }: { preview?: boolean }) {
  const { data, ru, lang, locale, save, busy } = useJourney()
  const { goals, heroes } = data
  const [editing, setEditing] = useState<number | null>(null)
  const list = goals.map(({ metric, target }) => ({ metric, target }))
  const firstAvailable = () =>
    ["completed", "hard", "level", "cards", "packs", "days"].find(
      (v) => !list.some((g) => g.metric === v),
    ) || "completed"
  const [metric, setMetric] = useState(firstAvailable)
  const [target, setTarget] = useState("")
  const labels: Record<string, string> = {
    completed: ru ? "Выполненные контракты" : "Completed contracts",
    hard: ru ? "Сложные и экстремальные" : "Hard and Extreme",
    xp: ru ? "Подтверждённый XP" : "Verified XP",
    level: ru ? "Уровень наград" : "Reward level",
    streak: ru ? "Серия успешных контрактов" : "Contract streak",
    week_contracts: ru ? "Рекорд за неделю" : "Best week",
    month_contracts: ru ? "Рекорд за месяц" : "Best month",
    best_assists: ru ? "Рекорд по помощи" : "Best assists",
    cards: ru ? "Уникальные карточки" : "Unique cards",
    packs: ru ? "Открытые паки" : "Packs opened",
    days: ru ? "Активные дни" : "Active days",
    achievements: ru ? "Достижения" : "Achievements",
    rank: ru ? "Место в топ-100 или выше" : "Top 100 position or better",
  }
  for (const hero of heroes) {
    labels["hero." + hero.hero_id + ".contracts"] =
      hero.name[lang] + (ru ? " · Контракты" : " · Contracts")
    labels["hero." + hero.hero_id + ".level"] =
      hero.name[lang] + (ru ? " · Мастерство" : " · Mastery")
  }
  const maxima: Record<string, number> = {
    level: 500,
    cards: 10000,
    achievements: data.total,
    rank: 100,
  }
  const max = metric.endsWith(".level") ? 10 : (maxima[metric] ?? 1000000)
  const duplicate = goals.some((g, i) => g.metric === metric && i !== editing)
  const clear = () => {
    setEditing(null)
    setTarget("")
    setMetric(firstAvailable())
  }
  const form = async (e: React.FormEvent) => {
    e.preventDefault()
    const next = { metric, target: Number(target) }
    if (duplicate || !Number.isInteger(next.target) || next.target < 1 || next.target > max) return
    if (editing === null) list.push(next)
    else list[editing] = next
    if (await save({ goals: list })) clear()
  }
  return (
    <div className="journey-goals">
      <Header action={preview ? <Jump to="goals">{ru ? "Изменить" : "Edit"}</Jump> : null}>
        {ru ? "Личные цели" : "Personal goals"} · {goals.length}/5
      </Header>
      {!preview && (
        <p>
          {ru
            ? "Задайте итоговое значение. Перерывы не сбрасывают прогресс. За постановку цели XP не начисляется."
            : "Set an absolute target. Taking a break won’t reset your progress. Setting goals grants no XP."}
        </p>
      )}
      {!preview && (metric === "rank" || goals.some((g) => g.metric === "rank")) && (
        <p className="journey-note">
          {ru
            ? "Лучшее место в общем рейтинге по часовым снимкам с запуска обновления. Нужны открытый профиль и статистика."
            : "Best all-time rank in hourly snapshots since launch. Requires a public profile and public stats."}
        </p>
      )}
      {goals.map((goal, index) => (
        <div key={goal.metric} className="journey-goal">
          <div className="journey-pair">
            <strong>
              {goal.complete && <Icon name="circle-check" size={16} />}{" "}
              {labels[goal.metric] ?? goal.metric}
            </strong>
            <span>
              {goal.metric === "rank" && !goal.current ? "—" : goal.current.toLocaleString(locale)}{" "}
              / {goal.target.toLocaleString(locale)}
            </span>
          </div>
          <Meter
            label={labels[goal.metric] ?? goal.metric}
            value={goal.metric === "rank" ? (goal.current ? 101 - goal.current : 0) : goal.current}
            max={goal.metric === "rank" ? 101 - goal.target : goal.target}
          />
          {!preview && (
            <div className="journey-actions">
              <button
                className="journey-link"
                disabled={busy}
                onClick={() => {
                  setEditing(index)
                  setMetric(goal.metric)
                  setTarget(String(goal.target))
                }}
              >
                {ru ? "Изменить" : "Edit"}
              </button>
              <button
                className="journey-link"
                disabled={busy}
                onClick={async () => {
                  if (await save({ goals: list.filter((_, i) => i !== index) })) clear()
                }}
              >
                {ru ? "Убрать" : "Remove"}
              </button>
            </div>
          )}
        </div>
      ))}
      {preview && !goals.length && (
        <>
          <p>
            {ru
              ? "Выберите, за чем следить — от первого набора карточек до мастерства героя."
              : "Track what matters to you, from your first card set to hero mastery."}
          </p>
          <Jump to="goals">{ru ? "Выбрать цель" : "Set a goal"}</Jump>
        </>
      )}
      {!preview && (goals.length < 5 || editing !== null) && (
        <form onSubmit={form}>
          <label>
            {ru ? "Показатель" : "Metric"}
            <select
              required
              value={metric}
              onChange={(e) => {
                setMetric(e.target.value)
                setTarget("")
              }}
            >
              {Object.entries(labels).map(([v, label]) => (
                <option
                  value={v}
                  key={v}
                  disabled={goals.some((g, i) => g.metric === v && i !== editing)}
                >
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            {ru ? "Цель" : "Target"}
            <input
              type="number"
              step={1}
              required
              min={1}
              max={max}
              placeholder={"1 – " + max.toLocaleString(locale)}
              value={target}
              onChange={(e) => setTarget(e.target.value)}
            />
          </label>
          <button className="journey-btn" disabled={busy || duplicate || !target}>
            {editing === null ? (ru ? "Закрепить" : "Pin goal") : ru ? "Сохранить" : "Save"}
          </button>
          {editing !== null && (
            <button type="button" className="journey-link" onClick={clear}>
              {ru ? "Отмена" : "Cancel"}
            </button>
          )}
        </form>
      )}
      {!preview && (
        <p>
          {ru ? "Достигнуто из закреплённых" : "Pinned goals reached"} · {data.completed_goals}
        </p>
      )}
    </div>
  )
}
