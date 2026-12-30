import { afterEach, before, test } from "node:test"
import assert from "node:assert/strict"
import path from "node:path"
import { build } from "vite"
import { JSDOM } from "jsdom"
let code
const environments = []
before(async () => {
  const output = await build({
    configFile: false,
    logLevel: "silent",
    publicDir: false,
    resolve: { alias: { "@": path.resolve("src") } },
    define: { "process.env.NODE_ENV": '"development"' },
    build: {
      write: false,
      minify: false,
      lib: { entry: "tests/archive-entry.tsx", name: "WorkspaceTest", formats: ["iife"] },
    },
  })
  code = output[0].output.find((item) => item.type === "chunk").code
})
afterEach(async () => {
  for (const env of environments.splice(0)) {
    await env.api.act(async () => env.root.unmount())
    env.w.close()
  }
})
const response = (data, status = 200) => ({ ok: status < 400, status, json: async () => data })
const meta = {
  heroes: [],
  ranks: [],
  account_key: "account-a",
  can_publish: false,
  can_manage_packs: false,
}
const status = (overrides = {}) => ({
  available: true,
  next_reset_at: new Date(Date.now() + 86400000).toISOString(),
  claimed_at: null,
  operation_id: null,
  pack: {
    id: "daily",
    title: "Daily delivery",
    description: "Three collection cards",
    draws: 3,
    ready: true,
  },
  ...overrides,
})
const receipt = {
  id: "receipt-a",
  kind: "DAILY_PACK",
  created_at: new Date().toISOString(),
  pack: { title: "Daily delivery" },
  items: [],
  delta: 0,
  balance_after: 0,
}
const button = (doc, text) =>
  [...doc.querySelectorAll("button")].find((node) => node.textContent.includes(text))
async function mount({ fetcher, mode = "packs", accountKey = "account-a", storage, setup } = {}) {
  const dom = new JSDOM('<main id="mount"></main>', {
    url: "https://qa.invalid",
    runScripts: "outside-only",
    pretendToBeVisual: true,
  })
  const w = dom.window
  w.IS_REACT_ACT_ENVIRONMENT = true
  w.Headers = Headers
  w.AbortController = AbortController
  w.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} })
  w.MessageChannel = class {
    port1 = { onmessage: null }
    port2 = { postMessage: () => w.setTimeout(() => this.port1.onmessage?.(), 0) }
  }
  w.HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "")
  }
  w.HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open")
    this.dispatchEvent(new w.Event("close"))
  }
  w.localStorage.setItem("dc.ui.language", "en")
  if (storage) storage(w.sessionStorage)
  const calls = []
  w.fetch = async (url, init = {}) => {
    calls.push({ url, init })
    const result = await fetcher?.(url, init)
    if (result) return result
    if (url.includes("/wallet")) return response({ balance: 0, history: [], history_total: 0 })
    if (url.includes("/meta")) return response(meta)
    if (url.includes("/daily-pack")) return response(status())
    if (url.includes("/showcase")) return response({ card_ids: [], revision: 0, is_public: false })
    return response({ items: [], total: 0 })
  }
  setup?.(w)
  w.eval(code)
  const api = w.WorkspaceTest
  const props = { csrf: "csrf-token", mode, accountKey, onCollectionChange() {} }
  let root
  await api.act(async () => {
    root = api.mount(w.document.getElementById("mount"), "archive", props)
  })
  const env = { w, api, root, calls, doc: w.document, props }
  environments.push(env)
  return env
}
test("daily pack uses server entitlement, single-flight claim and a real receipt reveal", async () => {
  let resolveClaim
  const env = await mount({
    fetcher(url, init) {
      if (init.method === "POST")
        return new Promise((resolve) => {
          resolveClaim = resolve
        })
    },
  })
  assert.doesNotMatch(env.doc.body.textContent, /coins|cipher|catalogue|Sandbox/i)
  const claim = button(env.doc, "Claim daily pack")
  assert.ok(claim)
  assert.match(env.doc.querySelector(".ritual-pack-reset").textContent, /Claim by/)
  assert.equal(env.doc.querySelector(".ritual-pack-reset strong"), null)
  await env.api.act(async () => {
    claim.click()
    claim.click()
  })
  const posts = env.calls.filter(({ init }) => init.method === "POST")
  assert.equal(posts.length, 1)
  assert.equal(posts[0].url, "/api/archive/daily-pack/claim")
  const body = JSON.parse(posts[0].init.body)
  assert.equal(body.scope, "REAL")
  assert.ok(body.idempotency_key)
  assert.equal(posts[0].init.headers.get("X-CSRF-Token"), "csrf-token")
  await env.api.act(async () => resolveClaim(response(receipt)))
  assert.ok(button(env.doc, "Reveal cards"))
  assert.doesNotMatch(env.doc.body.textContent, /Balance after|Real economy|coins/i)
})
test("daily response loss keeps the exact key and retry recovers the receipt", async () => {
  let attempts = 0
  const env = await mount({
    fetcher(url, init) {
      if (init.method === "POST") {
        attempts++
        if (attempts === 1) throw new Error("Connection lost")
        return response(receipt)
      }
    },
  })
  await env.api.act(async () => button(env.doc, "Claim daily pack").click())
  assert.match(env.doc.body.textContent, /Connection lost/)
  await env.api.act(async () => button(env.doc, "Retry claim").click())
  const posts = env.calls.filter(({ init }) => init.method === "POST")
  assert.equal(
    JSON.parse(posts[0].init.body).idempotency_key,
    JSON.parse(posts[1].init.body).idempotency_key,
  )
  assert.ok(button(env.doc, "Reveal cards"))
})
test("a language refresh keeps the saved daily pack open and never claims it again", async () => {
  const saved = {
    ...receipt,
    items: [{ id: "saved-item", card: { id: "saved-card", rank: "F", title: "Saved card" } }],
  }
  const env = await mount({
    fetcher(_, init) {
      if (init.method === "POST") return response(saved)
    },
    setup(w) {
      w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} })
    },
  })
  await env.api.act(async () => button(env.doc, "Claim daily pack").click())
  await env.api.act(async () => button(env.doc, "Reveal cards").click())
  const dialog = env.doc.querySelector("dialog[open]")
  assert.equal(dialog.querySelector(".pack-reveal-shell").dataset.stage, "sealed")
  await env.api.act(async () => {
    env.w.localStorage.setItem("dc.ui.language", "ru")
    env.w.dispatchEvent(new env.w.StorageEvent("storage", { key: "dc.ui.language" }))
  })
  assert.ok(
    dialog.isConnected && dialog.open,
    "the receipt dialog must survive local retranslation",
  )
  const seal = dialog.querySelector('button[aria-label="Вскрыть конверт"]')
  assert.ok(seal)
  await env.api.act(async () => seal.click())
  assert.equal(dialog.querySelector(".pack-reveal-shell").dataset.stage, "opening")
  assert.equal(env.calls.filter(({ init }) => init.method === "POST").length, 1)
})
test("unavailable pool never exposes a claim action and provides a status refresh", async () => {
  const env = await mount({
    fetcher(url) {
      if (url.includes("/daily-pack")) return response(status({ available: false, pack: null }))
    },
  })
  assert.equal(button(env.doc, "Claim daily pack"), undefined)
  assert.match(env.doc.body.textContent, /unavailable/i)
  assert.equal(env.doc.querySelector(".ritual-pack-reset"), null)
  assert.ok(button(env.doc, "Refresh status"))
})
test("collection retires catalogue, wallet and duplicate recycling actions", async () => {
  const env = await mount({ mode: "wallet" })
  assert.match(env.doc.body.textContent, /My collection/)
  assert.doesNotMatch(
    env.doc.body.textContent,
    /coins|cipher|catalogue|Recycle|battle approval|Sandbox/i,
  )
  assert.equal(
    env.calls.some(({ url }) => /wallet|coverage$|\/cards\?/.test(url)),
    false,
  )
})

test("claimed server status shows a countdown and can replay the saved daily receipt", async () => {
  const env = await mount({
    fetcher(url) {
      if (url === "/api/archive/openings/" + receipt.id) return response({ operation: receipt })
      if (url.includes("/daily-pack"))
        return response(
          status({
            available: false,
            claimed_at: new Date().toISOString(),
            operation_id: receipt.id,
          }),
        )
    },
  })
  assert.equal(button(env.doc, "Claim daily pack"), undefined)
  assert.ok(env.doc.querySelector('[aria-label="Time to next reset"]'))
  assert.match(env.doc.querySelector(".ritual-pack-reset").textContent, /Next pack in/)
  assert.equal(button(env.doc, "Show today's pack").classList.contains("archive-primary"), false)
  await env.api.act(async () => button(env.doc, "Show today's pack").click())
  assert.ok(button(env.doc, "Reveal cards"))
  assert.equal(
    env.calls.filter(({ url }) => url === "/api/archive/openings/" + receipt.id).length,
    1,
  )
  assert.equal(
    env.calls.some(({ init }) => init.method === "POST"),
    false,
  )
})

test("expired session blocks another claim and keeps the original request for sign-in", async () => {
  const env = await mount({
    fetcher(_, init) {
      if (init.method === "POST") return response({ detail: "Login required" }, 401)
    },
  })
  await env.api.act(async () => button(env.doc, "Claim daily pack").click())
  assert.match(
    env.doc.querySelector(".ritual-daily-pack [role=alert]").textContent,
    /Sign in again/,
  )
  assert.ok(button(env.doc, "Reload page"))
  assert.equal(button(env.doc, "Retry claim"), undefined)
  assert.equal(button(env.doc, "Claim daily pack"), undefined)
  assert.equal(env.doc.querySelector("dialog[open]"), null)
  assert.ok(env.w.sessionStorage.getItem("dc-daily-pack:account-a"))
})

test("retry after midnight uses the original UTC claim day and never silently claims the new day", async () => {
  let day = "2026-12-21"
  const env = await mount({
    fetcher(url, init) {
      if (init.method === "POST") {
        if (day === "2026-12-21") throw new Error("Offline")
        return response({ detail: "Day changed" }, 409)
      }
      if (url.includes("/daily-pack")) return response(status({ claim_day: day }))
    },
  })
  await env.api.act(async () => button(env.doc, "Claim daily pack").click())
  day = "2026-12-22"
  await env.api.act(async () => env.w.dispatchEvent(new env.w.Event("focus")))
  await env.api.act(async () => button(env.doc, "Retry claim").click())
  const posts = env.calls.filter(({ init }) => init.method === "POST")
  assert.equal(posts.length, 2)
  assert.equal(JSON.parse(posts[0].init.body).claim_day, "2026-12-21")
  assert.equal(posts[1].init.body, posts[0].init.body)
  assert.equal(env.w.sessionStorage.getItem("dc-daily-pack:account-a"), null)
  assert.equal(button(env.doc, "Retry claim"), undefined)
  await env.api.act(async () => button(env.doc, "Refresh status").click())
  assert.ok(button(env.doc, "Claim daily pack"))
  assert.equal(env.calls.filter(({ init }) => init.method === "POST").length, 2)
})

test("a partial opening survives close and reload, reveal all shows the same server receipt", async () => {
  const saved = {
    ...receipt,
    collection: { before: 7, after: 8 },
    items: [
      { id: "first", duplicate: false, card: { id: "rare", rank: "SSS", title: "Night watch" } },
      { id: "second", duplicate: true, card: { id: "common", rank: "F", title: "Office copy" } },
    ],
  }
  let issued = false
  function fetcher(url, init) {
    if (init.method === "POST") {
      issued = true
      return response(saved)
    }
    if (url.includes("/daily-pack") && issued)
      return response(
        status({ available: false, claimed_at: saved.created_at, operation_id: saved.id }),
      )
    if (url === "/api/archive/openings/" + saved.id) return response({ operation: saved })
  }
  function motion(w) {
    w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} })
  }
  const { w, doc, api, calls } = await mount({ fetcher, setup: motion })
  await api.act(async () => button(doc, "Claim daily pack").click())
  await api.act(async () => doc.querySelector(".pack-opening-scene").click())
  async function finish(selector, eventName, props) {
    const event = Object.assign(new w.Event(eventName, { bubbles: true }), props)
    await api.act(async () => doc.querySelector(selector).dispatchEvent(event))
  }
  await finish(".pack-opening-scene", "animationend", { animationName: "pack-burst" })
  await api.act(async () =>
    doc.querySelectorAll("dialog button[aria-label='Reveal card']")[1].click(),
  )
  await finish('[data-flight="lifting"]', "transitionend", { propertyName: "transform" })
  await finish('[data-flight="revealing"] .card-surface-turn', "animationend", {
    animationName: "pack-turn",
  })
  await api.act(async () => doc.querySelector("dialog[open]").close())
  assert.equal(doc.querySelector(".pack-reveal-inline"), null)
  assert.ok(button(doc, "Continue · 1/2"))
  assert.equal(calls.filter(({ init }) => init.method === "POST").length, 1)
  const env = await mount({
    fetcher,
    setup(newWindow) {
      motion(newWindow)
      const key = "dc-openings:account-a"
      newWindow.localStorage.setItem(key, w.localStorage.getItem(key))
    },
  })
  await env.api.act(async () => button(env.doc, "Continue · 1/2").click())
  const dialog = env.doc.querySelector("dialog[open]")
  assert.equal(dialog.querySelector(".pack-reveal-shell").dataset.stage, "cards")
  assert.deepEqual(
    [...dialog.querySelectorAll(".card-surface")].map((node) => node.dataset.revealed),
    ["false", "true"],
  )
  await env.api.act(async () => button(dialog, "Reveal all").click())
  assert.equal(dialog.querySelector(".pack-reveal-shell").dataset.stage, "results")
  assert.equal(dialog.querySelectorAll(".card-surface[data-revealed=true]").length, 2)
  assert.match(dialog.querySelector(".ritual-summary").textContent, /Collection · 7 → 8/)
  assert.match(dialog.querySelector(".ritual-summary").textContent, /Top find · SSS\s+Night watch/)
  assert.equal(dialog.querySelectorAll(".ritual-caption[data-copy=true]").length, 1)
  await env.api.act(async () => button(dialog, "Back to packs").click())
  await env.api.act(async () => button(env.doc, "View results").click())
  assert.equal(env.doc.querySelector(".pack-reveal-shell").dataset.stage, "results")
  assert.equal(
    env.calls.some(({ init }) => init.method === "POST"),
    false,
  )
})

test("a saved uncertain daily claim survives remount and repeats the stored key", async () => {
  const key = "5d59c23d-4576-432f-8a0a-e63e59b3a9c1"
  const env = await mount({
    storage(storage) {
      storage.setItem("dc-daily-pack:account-a", key)
    },
    fetcher(url, init) {
      if (init.method === "POST") return response(receipt)
    },
  })
  await env.api.act(async () => button(env.doc, "Retry claim").click())
  const post = env.calls.find(({ init }) => init.method === "POST")
  assert.equal(JSON.parse(post.init.body).idempotency_key, key)
  assert.equal(env.w.sessionStorage.getItem("dc-daily-pack:account-a"), null)
})

test("switching accounts hides an old in-flight receipt and aborts its request", async () => {
  let resolveClaim
  const env = await mount({
    fetcher(url, init) {
      if (init.method === "POST")
        return new Promise((resolve) => {
          resolveClaim = resolve
        })
    },
  })
  await env.api.act(async () => button(env.doc, "Claim daily pack").click())
  const first = env.calls.find(({ init }) => init.method === "POST")
  await env.api.act(async () => env.root.rerender({ ...env.props, accountKey: "account-b" }))
  assert.equal(first.init.signal.aborted, true)
  await env.api.act(async () => resolveClaim(response(receipt)))
  assert.equal(button(env.doc, "Reveal cards"), undefined)
  assert.ok(button(env.doc, "Claim daily pack"))
  assert.ok(env.w.sessionStorage.getItem("dc-daily-pack:account-a"))
  assert.equal(env.w.sessionStorage.getItem("dc-daily-pack:account-b"), null)
})

test("midnight rollover refetches the server before exposing a new entitlement", async () => {
  let resetCallback
  let dailyRequests = 0
  const env = await mount({
    setup(w) {
      const original = w.setTimeout.bind(w)
      w.setTimeout = (callback, delay, ...args) => {
        if (delay >= 100 && delay <= 1000) {
          resetCallback = callback
          return 991
        }
        return original(callback, delay, ...args)
      }
    },
    fetcher(url) {
      if (url.includes("/daily-pack")) {
        dailyRequests++
        return response(
          dailyRequests === 1
            ? status({
                available: false,
                claimed_at: new Date().toISOString(),
                next_reset_at: new Date(Date.now() + 300).toISOString(),
              })
            : status(),
        )
      }
    },
  })
  assert.equal(button(env.doc, "Claim daily pack"), undefined)
  assert.equal(dailyRequests, 1)
  assert.equal(typeof resetCallback, "function")
  await env.api.act(async () => resetCallback())
  assert.equal(dailyRequests, 2)
  assert.ok(button(env.doc, "Claim daily pack"))
})

function deadlineTimers(w) {
  const pending = new Map()
  let nextId = 90000
  const set = w.setTimeout.bind(w),
    clear = w.clearTimeout.bind(w)
  w.setTimeout = (callback, delay, ...args) => {
    if (delay === 15000) {
      const id = ++nextId
      pending.set(id, callback)
      return id
    }
    return set(callback, delay, ...args)
  }
  w.clearTimeout = (id) => {
    pending.delete(id)
    return clear(id)
  }
  return {
    get size() {
      return pending.size
    },
    expire() {
      assert.equal(pending.size, 1)
      const [id, callback] = pending.entries().next().value
      pending.delete(id)
      callback()
    },
  }
}

test("gift packs refresh on return and retry a timed-out opening without browser storage", async () => {
  let timers
  let awarded = false
  let attempts = 0
  const giftPath = "/api/archive/gift-packs/recipient-gift/open"
  const env = await mount({
    setup(w) {
      timers = deadlineTimers(w)
      const setItem = w.Storage.prototype.setItem
      w.Storage.prototype.setItem = function (key, value) {
        if (this === w.sessionStorage) throw new Error("Session storage disabled")
        return setItem.call(this, key, value)
      }
    },
    fetcher(url) {
      if (url === giftPath) {
        attempts++
        if (attempts === 1) return new Promise(() => {})
        awarded = false
        return response({ ...receipt, kind: "GIFT_PACK_OPEN" })
      }
      if (url === "/api/archive/gift-packs")
        return response({
          items: awarded
            ? [{ id: "recipient-gift", title: "Stream gift", remaining: 2, draws: 3, active: true }]
            : [],
        })
    },
  })
  assert.equal(button(env.doc, "Open gift"), undefined)
  awarded = true
  await env.api.act(async () => env.w.dispatchEvent(new env.w.Event("focus")))
  await env.api.act(async () => button(env.doc, "Open gift").click())
  const first = env.calls.find(({ url }) => url === giftPath)
  assert.equal(JSON.parse(first.init.body).remaining, 2)
  await env.api.act(async () => timers.expire())
  assert.equal(first.init.signal.aborted, true)
  await env.api.act(async () => button(env.doc, "Retry request").click())
  const requests = env.calls.filter(({ url }) => url === giftPath)
  assert.equal(requests[0].init.body, requests[1].init.body)
  assert.ok(button(env.doc, "Claim daily pack"))
  assert.ok(button(env.doc, "Reveal cards"))
  assert.doesNotMatch(env.doc.body.textContent, /Balance after transaction/)
})

test("a hanging daily claim times out, releases its action and retries with the saved key", async () => {
  let timers,
    firstSignal,
    attempts = 0
  const env = await mount({
    setup(w) {
      timers = deadlineTimers(w)
    },
    fetcher(url, init) {
      if (init.method === "POST") {
        attempts++
        if (attempts === 1) {
          firstSignal = init.signal
          return new Promise(() => {})
        }
        return response(receipt)
      }
    },
  })
  await env.api.act(async () => button(env.doc, "Claim daily pack").click())
  assert.equal(button(env.doc, "Claiming").disabled, true)
  await env.api.act(async () => timers.expire())
  assert.equal(firstSignal.aborted, true)
  assert.match(env.doc.querySelector('[role="alert"]').textContent, /timed out/i)
  assert.equal(button(env.doc, "Retry claim").disabled, false)
  await env.api.act(async () => button(env.doc, "Retry claim").click())
  const posts = env.calls.filter(({ init }) => init.method === "POST")
  assert.equal(
    JSON.parse(posts[0].init.body).idempotency_key,
    JSON.parse(posts[1].init.body).idempotency_key,
  )
  assert.ok(button(env.doc, "Reveal cards"))
  assert.equal(timers.size, 0)
})

test("a hanging status request times out and can be explicitly refreshed", async () => {
  let timers,
    statusSignal,
    reads = 0
  const env = await mount({
    setup(w) {
      timers = deadlineTimers(w)
    },
    fetcher(url, init) {
      if (url.includes("/daily-pack")) {
        reads++
        if (reads === 1) {
          statusSignal = init.signal
          return new Promise(() => {})
        }
        return response(status())
      }
    },
  })
  assert.equal(button(env.doc, "Refresh status").disabled, true)
  await env.api.act(async () => timers.expire())
  assert.equal(statusSignal.aborted, true)
  assert.match(env.doc.querySelector('[role="alert"]').textContent, /timed out/i)
  assert.equal(button(env.doc, "Refresh status").disabled, false)
  await env.api.act(async () => button(env.doc, "Refresh status").click())
  assert.ok(button(env.doc, "Claim daily pack"))
  assert.equal(timers.size, 0)
})

test("a confirmed pack remains revealable while the follow-up status request times out", async () => {
  let timers,
    reads = 0
  const env = await mount({
    setup(w) {
      timers = deadlineTimers(w)
    },
    fetcher(url, init) {
      if (init.method === "POST") return response(receipt)
      if (url.includes("/daily-pack")) {
        reads++
        return reads === 1 ? response(status()) : new Promise(() => {})
      }
    },
  })
  await env.api.act(async () => button(env.doc, "Claim daily pack").click())
  assert.ok(button(env.doc, "Reveal cards"))
  await env.api.act(async () => timers.expire())
  assert.ok(button(env.doc, "Reveal cards"))
  assert.equal(button(env.doc, "Claim daily pack"), undefined)
  assert.equal(env.doc.querySelector(".ritual-pack-reset"), null)
  assert.equal(button(env.doc, "Refresh status").disabled, false)
  assert.match(env.doc.querySelector('[role="alert"]').textContent, /timed out/i)
  assert.equal(env.w.sessionStorage.getItem("dc-daily-pack:account-a"), null)
})

test("daily deadlines are cleared when an account changes or the page unmounts", async () => {
  let timers
  const signals = []
  const env = await mount({
    setup(w) {
      timers = deadlineTimers(w)
    },
    fetcher(url, init) {
      if (url.includes("/daily-pack")) {
        signals.push(init.signal)
        return new Promise(() => {})
      }
    },
  })
  assert.equal(timers.size, 1)
  await env.api.act(async () => env.root.rerender({ ...env.props, accountKey: "account-b" }))
  assert.equal(signals[0].aborted, true)
  assert.equal(timers.size, 1)
  await env.api.act(async () => env.root.unmount())
  assert.equal(signals[1].aborted, true)
  assert.equal(timers.size, 0)
})

test("all collection shows owned and missing cards without acquisition actions", async () => {
  const makeCard = (id, title) => ({
    id,
    title,
    hero: "abrams",
    hero_name: "Abrams",
    rank: "F",
    status: "PUBLISHED",
    image_url: null,
    crop_x: 50,
    crop_y: 50,
    zoom: 1,
  })
  const env = await mount({
    mode: "all-collection",
    fetcher(url) {
      if (url.startsWith("/api/archive/catalog?"))
        return response({
          items: [
            { card: makeCard("owned", "Owned design"), quantity: 2 },
            { card: makeCard("missing", "Missing design"), quantity: 0 },
          ],
          total: 2,
        })
    },
  })
  assert.match(env.doc.body.textContent, /All collection/)
  const items = [...env.doc.querySelectorAll(".archive-catalog-item")]
  assert.equal(items.length, 2)
  assert.match(items[0].textContent, /Owned · 2/)
  assert.match(items[1].textContent, /Not owned/)
  assert.equal(items[1].querySelector("button"), null)
  const isInventory = ({ url }) => url.includes("/api/archive/inventory?")
  const isWrite = ({ init }) => init.method === "POST"
  assert.equal(env.calls.some(isInventory), false)
  assert.equal(env.calls.some(isWrite), false)
  await env.api.act(async () => button(env.doc, "My collection").click())
  assert.match(env.doc.body.textContent, /Your owned cards/)
})
