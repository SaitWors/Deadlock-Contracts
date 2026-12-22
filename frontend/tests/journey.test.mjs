import { before, test } from "node:test"
import assert from "node:assert/strict"
import path from "node:path"
import { build } from "vite"
import { JSDOM } from "jsdom"

let code
before(async () => {
  const result = await build({
    configFile: false,
    publicDir: false,
    logLevel: "silent",
    resolve: { alias: { "@": path.resolve("src") } },
    define: { "process.env.NODE_ENV": '"development"' },
    build: {
      write: false,
      minify: false,
      lib: { entry: "tests/journey-entry.tsx", name: "JourneyUX", formats: ["iife"] },
    },
  })
  code = result[0].output.find((item) => item.type === "chunk").code
})

const now = new Date().toISOString()
const medal = {
  id: "first_case",
  title: { ru: "Первое дело", en: "First case" },
  description: { ru: "Выполните первый контракт", en: "Complete your first contract" },
  source: "contract",
  series: "completed",
  category: "contracts",
  rarity: "common",
  icon: "seal",
  earned: true,
  earned_at: now,
  target: 1,
  current: 1,
  rewards: ["medal", "title"],
  enabled: true,
  percent: null,
}
const snapshot = {
  status: "ready",
  updated_at: now,
  earned: 1,
  total: 987,
  progression: { level: 4, total_xp: 600, progress_pct: 7, xp_to_next: 98 },
  metrics: { level: 2 },
  track: [],
  latest: [medal],
  rarest: medal,
  nearest: [],
  showcase_items: [],
  favorites: [],
  showcase: [],
  goals: [],
  completed_goals: 0,
  heroes: [
    {
      hero_id: 6,
      name: { ru: "Абрамс", en: "Abrams" },
      contracts: 1,
      history: [],
      level: 1,
      points: 2,
      next_points: 3,
      cards: 0,
      matches: 1,
      wins: 1,
    },
  ],
  records: [{ id: "streak", title: { ru: "Серия", en: "Streak" }, value: 1, at: now }],
  record_history: [],
  calendar: [],
  levels: [],
  periods: {},
  equipped: { title: null, frame: null, background: null },
  publish: false,
}
async function mount(t, hash, initial = {}, items = [medal], lang = "ru") {
  const dom = new JSDOM('<div id="mount"></div>', {
    url: "https://qa.invalid/#" + hash,
    runScripts: "outside-only",
  })
  const w = dom.window
  w.MessageChannel = class {
    port1 = { onmessage: null }
    port2 = { postMessage: () => w.setTimeout(() => this.port1.onmessage?.(), 0) }
  }
  w.IS_REACT_ACT_ENVIRONMENT = true
  w.Headers = Headers
  w.AbortController = AbortController
  w.HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "")
  }
  w.HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open")
  }
  w.localStorage.setItem("dc.ui.language", lang)
  w.localStorage.setItem("dc.journey.records.journey-test", "2020-01-01")
  const calls = []
  let state = { ...snapshot, ...initial }
  w.fetch = async (url, options) => {
    const change = options.body && JSON.parse(options.body)
    calls.push({ url, method: options.method, token: options.headers.get("X-CSRF-Token"), change })
    if (change) {
      state = { ...state, ...change }
      if (change.goals) state.goals = change.goals.map((g) => ({ ...g, current: 1 }))
    }
    const value = url.startsWith("/api/journey/achievements")
      ? { items, total: 987, page: 1, limit: 24 }
      : state
    return { ok: true, json: async () => value }
  }
  w.eval(code)
  const { act, render } = w.JourneyUX
  let root
  await act(async () => {
    root = render(w.document.getElementById("mount"))
  })
  t.after(async () => {
    await act(async () => root.unmount())
    w.close()
  })
  const find = (selector) => w.document.querySelector(selector)
  const click = async (node) =>
    act(async () => {
      assert.ok(node)
      node.click()
    })
  const named = (name, parent = w.document) =>
    [...parent.querySelectorAll("button")].find((el) => el.textContent.includes(name))
  return { w, act, find, named, click, calls }
}

test("untracked accounts opt into historical processing and pending never shows invented totals", async (t) => {
  const { find, calls, named, click } = await mount(t, "progress", {
    status: "untracked",
    updated_at: null,
  })
  assert.equal(calls.length, 1)
  assert.equal(find(".journey-calendar"), null)
  await click(named("Собрать историю"))
  assert.deepEqual(calls.at(-1), {
    method: "POST",
    token: "test-csrf",
    url: "/api/journey/refresh",
    change: undefined,
  })
  assert.match(find(".journey-notice").textContent, /Собираем/)
})

test("overview uses account XP, verified path XP and account-specific record notices", async (t) => {
  const { find, calls, w } = await mount(t, "progress", {}, [medal], "en")
  assert.match(find(".journey-player").textContent, /Level 4/)
  assert.match(find(".journey-road").textContent, /Reward level · 2/)
  assert.match(find(".journey-notice").textContent, /New personal best/)
  assert.equal(w.localStorage.getItem("dc.journey.records.journey-test"), now)
  assert.deepEqual(
    calls.map((c) => c.url),
    ["/api/journey"],
  )
})

test("catalog loads one page and refuses to publish a medal implicitly", async (t) => {
  const { find, named, act, click, calls, w } = await mount(t, "achievements")
  assert.match(calls.at(-1).url, /page=1&limit=24/)
  const opener = find(".journey-item")
  opener.focus()
  await click(opener)
  const dialog = find("dialog")
  assert.ok(dialog.open)
  await click(named("На витрину", dialog))
  assert.deepEqual(calls.at(-1).change, { showcase: ["first_case"] })
  assert.equal(calls.at(-1).token, "test-csrf")
  await act(async () => dialog.dispatchEvent(new w.Event("cancel", { cancelable: true })))
  assert.equal(find("dialog"), null)
  assert.equal(w.document.activeElement, opener)
  await click(named("Далее"))
  assert.match(calls.at(-1).url, /page=2&limit=24/)
})

test("sealed achievements cannot be favorited, showcased or equipped", async (t) => {
  const hidden = {
    ...medal,
    id: "sealed-2",
    secret: true,
    earned: false,
    earned_at: null,
    rewards: [],
    title: { ru: "Закрытая печать", en: "Sealed" },
  }
  const { find, click, named, calls } = await mount(t, "achievements", {}, [hidden])
  await click(find(".journey-item"))
  assert.equal(named("На витрину"), undefined)
  assert.equal(named("В избранное"), undefined)
  assert.equal(find("dialog progress"), null)
  assert.equal(calls.length, 2)
})

test("hero deep link uses the actual dossier and scoped achievement filter", async (t) => {
  const { w, find, named, act, calls } = await mount(t, "progress/mastery/6", {}, [medal], "en")
  assert.match(find(".journey-hero-detail").textContent, /Abrams/)
  await act(async () => {
    named("Hero achievements").click()
    w.dispatchEvent(new w.Event("hashchange"))
  })
  assert.match(calls.at(-1).url, /hero_id=6/)
  assert.equal(find(".journey-filters select:nth-of-type(2)").value, "6")
})

test("goals submit only the selected metric and threshold, including edits and removals", async (t) => {
  const { w, find, named, act, click, calls } = await mount(t, "progress/goals")
  const choose = async (value) =>
    act(async () => {
      const input = find("input[type=number]")
      Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, "value").set.call(input, value)
      input.dispatchEvent(new w.Event("input", { bubbles: true }))
    })
  await choose("12")
  await click(named("Закрепить"))
  assert.deepEqual(calls.at(-1).change, { goals: [{ metric: "completed", target: 12 }] })
  await click(named("Изменить"))
  await choose("27")
  await click(named("Сохранить"))
  assert.deepEqual(calls.at(-1).change, { goals: [{ metric: "completed", target: 27 }] })
  await click(named("Убрать"))
  assert.deepEqual(calls.at(-1).change, { goals: [] })
})
