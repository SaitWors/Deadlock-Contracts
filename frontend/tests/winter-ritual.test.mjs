import { before, test } from "node:test"
import assert from "node:assert/strict"
import path from "node:path"
import { build } from "vite"
import { JSDOM } from "jsdom"

let code
before(async () => {
  const result = await build({
    configFile: false,
    logLevel: "silent",
    publicDir: false,
    resolve: { alias: { "@": path.resolve("src") } },
    define: { "process.env.NODE_ENV": '"development"' },
    build: {
      write: false,
      minify: false,
      lib: { entry: "tests/winter-entry.tsx", name: "WinterTest", formats: ["iife"] },
    },
  })
  code = result[0].output.find((item) => item.type === "chunk").code
})

const targets = [25, 50, 100, 150, 175, 200, 250]

function status(now, { closed = false, total = 0, thresholds = targets } = {}) {
  const start = new Date(now - 3600000).toISOString()
  const end = new Date(now + (closed ? -1000 : 3600000)).toISOString()
  return {
    server_time: new Date(now).toISOString(),
    theme_enabled: !closed,
    starts_at: start,
    ends_at: end,
    event: closed
      ? null
      : {
          state: "active",
          starts_at: start,
          ends_at: end,
          claims_end_at: new Date(now + 86400000).toISOString(),
          pack_title: null,
          pack: null,
          total,
          participants: total > 0 ? 1 : 0,
          personal: total,
          minimum_contribution: 1,
          stages: thresholds.map((target, index) => ({
            stage: index + 1,
            target,
            reward: false,
            claimed: false,
            claimable: false,
          })),
        },
  }
}

async function setup(t, data, receipt, reduced = false) {
  const dom = new JSDOM('<link rel="icon" href="/brand/favicon.ico"><main id="mount"></main>', {
    url: "https://qa.invalid",
    runScripts: "outside-only",
    pretendToBeVisual: true,
  })
  const w = dom.window
  w.IS_REACT_ACT_ENVIRONMENT = true
  w.Headers = Headers
  w.AbortController = AbortController
  w.MessageChannel = class {
    port1 = { onmessage: null }
    port2 = { postMessage: () => w.setTimeout(() => this.port1.onmessage?.(), 0) }
  }
  w.fetch = async () => ({ ok: true, json: async () => data.current })
  w.localStorage.setItem("dc.ui.language", "en")
  w.matchMedia = (query) => ({
    matches: reduced && query.includes("prefers-reduced-motion"),
    addEventListener() {},
    removeEventListener() {},
  })
  w.HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "")
  }
  w.HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open")
    this.dispatchEvent(new w.Event("close"))
  }
  w.eval(code)
  const { act, mount } = w.WinterTest
  let root
  t.after(async () => {
    if (root) await act(async () => root.unmount())
    w.close()
  })
  await act(async () => {
    root = mount(w.document.getElementById("mount"), receipt)
  })
  return { w, act, doc: w.document }
}

test("winter decoration honors opt-out and rolls back when the season ends", async (t) => {
  const now = Date.now()
  const data = { current: status(now) }
  const { w, doc, act } = await setup(t, data)
  assert.equal(doc.documentElement.dataset.winterTheme, "true")
  const treeStage = () => Number(doc.querySelector("canvas.winter-tree").dataset.stage)
  const selected = () =>
    [...doc.querySelectorAll('.winter-stop[aria-pressed="true"]')].map((button) =>
      Number(button.textContent),
    )
  assert.equal(treeStage(), 0)
  assert.deepEqual(selected(), [targets[0]])
  assert.ok(doc.querySelector(".winter-event-timer time"))
  assert.ok(doc.querySelector(".winter-snow i"))
  for (const [index, total] of targets.entries()) {
    data.current = status(now, { total })
    await act(async () => doc.dispatchEvent(new w.Event("visibilitychange")))
    assert.equal(treeStage(), index + 1)
    assert.deepEqual(selected(), [targets[index + 1] ?? total])
  }
  const disable = [...doc.querySelectorAll("button")].find((item) =>
    item.textContent.includes("Disable holiday effects"),
  )
  await act(async () => disable.click())
  assert.equal(doc.documentElement.dataset.winterTheme, undefined)
  assert.equal(doc.querySelector(".winter-snow"), null)
  assert.ok(doc.querySelector(".winter-tree"))
  assert.equal(JSON.parse(w.localStorage.getItem("dc.ui.appearance")).winterEffects, false)
  data.current = status(now, { closed: true })
  await act(async () => doc.dispatchEvent(new w.Event("visibilitychange")))
  assert.equal(doc.querySelector(".winter-event"), null)
  assert.equal(doc.querySelector("link").getAttribute("href"), "/brand/favicon.ico")
})

test("pack odds open with keyboard focus, disclose their state and return focus on dismissal", async (t) => {
  const data = { current: status(Date.now()) }
  data.current.event.pack_title = "Winter gift"
  const { w, doc, act } = await setup(t, data)
  const toggle = doc.querySelector(".winter-event-actions button")
  const panel = doc.getElementById(toggle.getAttribute("aria-controls"))
  const requests = []
  w.fetch = async (url, init) => {
    requests.push([url, init.method ?? "GET"])
    return { ok: true, json: async () => data.current }
  }
  assert.ok(panel.hidden)
  assert.equal(toggle.getAttribute("aria-expanded"), "false")
  await act(async () => toggle.click())
  assert.equal(doc.activeElement, panel)
  assert.equal(toggle.getAttribute("aria-expanded"), "true")
  assert.match(toggle.textContent, /Hide pack contents/)
  assert.match(panel.textContent, /contents unavailable/)
  await act(async () =>
    panel.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Escape", bubbles: true })),
  )
  assert.ok(panel.hidden)
  assert.equal(doc.activeElement, toggle)
  data.current.event.pack = {
    title: "Winter gift",
    draws: 1,
    entries: [{ id: "entry", rank: "A", title: "Frost", percent: 100 }],
  }
  await act(async () => toggle.click())
  assert.match(panel.textContent, /Frost100%/)
  await act(async () => panel.querySelector("button").click())
  assert.ok(panel.hidden)
  assert.equal(doc.activeElement, toggle)
  assert.deepEqual(requests, Array(2).fill(["/api/public/winter?details=true", "GET"]))
})

test("custom milestones separate preview from claim and ignore stale reward status", async (t) => {
  const thresholds = [5, 10, 15, 20, 25, 30, 40]
  const data = { current: status(Date.now(), { total: 17, thresholds }) }
  for (const step of data.current.event.stages) {
    step.reward = true
    step.claimable = step.stage === 2 || step.stage === 3
  }
  const { w, doc, act } = await setup(t, data)
  const stale = structuredClone(data.current)
  const posts = []
  let refreshes = 0
  let finish
  w.fetch = async (url, init) => {
    if (url === "/api/public/winter" && init.method !== "POST") {
      refreshes++
      return { ok: true, json: async () => stale }
    }
    posts.push([url, init.headers.get("X-CSRF-Token")])
    return new Promise((resolve) => {
      finish = () => resolve({ ok: true, json: async () => ({}) })
    })
  }
  const stops = [...doc.querySelectorAll(".winter-stop")]
  const claim = () => doc.querySelector(".winter-detail button")
  const detail = () => doc.querySelector(".winter-detail").textContent
  assert.deepEqual(
    stops.map((button) => Number(button.textContent)),
    thresholds,
  )
  assert.equal(doc.querySelector('[role="progressbar"]').getAttribute("aria-valuemax"), "40")
  assert.equal(stops[1].getAttribute("aria-pressed"), "true")
  await act(async () => stops[0].click())
  assert.match(detail(), /Milestone reached/)
  assert.equal(claim(), null)
  await act(async () => stops[3].click())
  assert.match(detail(), /Points left · 3/)
  assert.equal(claim(), null)
  await act(async () => stops[1].click())
  assert.equal(posts.length, 0)
  await act(async () => claim().click())
  assert.ok(claim().disabled)
  await act(async () => claim().click())
  await act(async () => finish())
  assert.equal(refreshes, 1)
  assert.deepEqual(posts, [["/api/winter/rewards/2/claim", "test-csrf"]])
  assert.equal(stops[2].getAttribute("aria-pressed"), "true")
  assert.equal(claim().textContent, "Claim pack")
  await act(async () => stops[1].click())
  assert.match(detail(), /Pack claimed/)
  assert.equal(claim(), null)
})

function receipt() {
  return {
    id: "gift-opening",
    kind: "GIFT_PACK_OPEN",
    pack: { kind: "WINTER_RITUAL", title: "Winter gift" },
    items: [
      {
        id: "copy",
        card: {
          id: "card",
          title: "Winter design",
          hero_name: "Abrams",
          rank: "F",
          season: "winter-2026",
        },
      },
    ],
  }
}

test("an owned winter pack can use its gift reveal after the event and skip to cards", async (t) => {
  const data = { current: status(Date.now(), { closed: true }) }
  const { act, doc } = await setup(t, data, receipt())
  const reveal = doc.querySelector(".archive-primary")
  await act(async () => reveal.click())
  assert.ok(doc.querySelector("dialog[open] .winter-gift"))
  await act(async () => doc.querySelector(".winter-reveal-actions button").click())
  assert.equal(doc.querySelector("dialog[open]"), null)
  assert.match(doc.querySelector(".pack-reveal-inline").textContent, /Winter design/)
})

test("reduced motion goes straight to the seasonal cards", async (t) => {
  const data = { current: status(Date.now()) }
  const { act, doc } = await setup(t, data, receipt(), true)
  assert.equal(doc.querySelector(".winter-snow"), null)
  await act(async () => doc.querySelector(".archive-primary").click())
  assert.equal(doc.querySelector(".winter-gift"), null)
  assert.ok(doc.querySelector(".pack-reveal-results .card-surface"))
})
