import { after, before, test } from "node:test"
import assert from "node:assert/strict"
import path from "node:path"
import { build, normalizePath } from "vite"
import { JSDOM } from "jsdom"

let code
let catalog
let catalogPath
const environments = []
before(async () => {
  const result = await build({
    configFile: false,
    logLevel: "silent",
    publicDir: false,
    resolve: { alias: { "@": path.resolve("src") } },
    plugins: [
      {
        name: "admin-console-test-export",
        transform(source, id) {
          if (id === normalizePath(path.resolve("src/Dashboard.tsx")))
            return `${source}\nexport { AdminConsole }\n`
        },
      },
    ],
    define: { "process.env.NODE_ENV": '"development"' },
    build: {
      write: false,
      minify: false,
      lib: { entry: "tests/admin-i18n-entry.tsx", name: "AdminI18nTest", formats: ["iife"] },
    },
  })
  const assets = result[0].output
  code = assets.find((item) => item.type === "chunk").code
  const catalogAsset = assets.find(
    (item) => item.type === "asset" && /admin-copy.*\.json$/.test(item.fileName),
  )
  assert.ok(catalogAsset, "the translation catalog must be a standalone Vite asset")
  catalog = JSON.parse(Buffer.from(catalogAsset.source).toString("utf8"))
  catalogPath = "/" + catalogAsset.fileName
})
after(() => {
  for (const dom of environments) dom.window.close()
})

test("the production admin catalog keeps its translations in a compact, hashed asset", async () => {
  const result = await build({
    logLevel: "silent",
    publicDir: false,
    build: {
      write: false,
      rolldownOptions: { input: "src/admin/admin-copy.ts", preserveEntrySignatures: "strict" },
    },
  })
  const assets = result.output
  const files = assets.filter(
    (item) =>
      item.type === "asset" &&
      item.fileName.endsWith(".json") &&
      item.fileName.includes("admin-copy"),
  )
  assert.equal(files.length, 1)
  const [file] = files
  assert.match(file.fileName, /^assets\/admin-copy-[\w-]+\.json$/)
  assert.equal(Buffer.from(file.source).toString("utf8"), JSON.stringify(catalog))
  assert.ok(
    assets.some((item) => item.type === "chunk" && item.code.includes("/static/" + file.fileName)),
  )
})

function runtime(fetch, pathname = "/admin", loadCatalog = () => response(catalog)) {
  const dom = new JSDOM('<main id="mount"></main>', {
    url: `https://qa.invalid${pathname}`,
    runScripts: "outside-only",
  })
  environments.push(dom)
  const w = dom.window
  w.MessageChannel = class {
    port1 = { onmessage: null }
    port2 = { postMessage: () => w.setTimeout(() => this.port1.onmessage?.(), 0) }
  }
  w.Headers = Headers
  w.AbortController = AbortController
  w.fetch = (url, init) => (url === catalogPath ? Promise.resolve(loadCatalog()) : fetch(url, init))
  w.IS_REACT_ACT_ENVIRONMENT = true
  w.localStorage.setItem("dc.ui.language", "ru")
  w.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} })
  w.eval(code)
  return { w, doc: w.document, api: w.AdminI18nTest }
}
const response = (data) => ({ ok: true, json: async () => data })
const button = (doc, text) =>
  [...doc.querySelectorAll("button")].find((item) => item.textContent.includes(text))
const field = (doc, text) =>
  [...doc.querySelectorAll("label")]
    .find((item) => item.textContent.includes(text))
    ?.querySelector("input,textarea,select")
function input(w, element, value) {
  const prototype =
    element.tagName === "TEXTAREA"
      ? w.HTMLTextAreaElement.prototype
      : element.tagName === "SELECT"
        ? w.HTMLSelectElement.prototype
        : w.HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(prototype, "value").set.call(element, value)
  element.dispatchEvent(
    new w.Event(element.tagName === "SELECT" ? "change" : "input", { bubbles: true }),
  )
}
const list = {
  items: [],
  total: 0,
  offset: 0,
  limit: 250,
  phase_counts: {},
  server_time: "2026-09-29T00:00:00Z",
  feature_flags: { enabled: true, site: true, companion: true, telegram_mirror: false },
}

test("the owner reward form binds the selected pack and keeps the same request after a lost response", async () => {
  const submissions = []
  const { w, doc, api } = runtime(async (url, init) => {
    if (init.method === "POST") {
      submissions.push({ url, body: JSON.parse(init.body) })
      if (submissions.length === 1) throw new Error("Connection lost")
      if (submissions.length === 2) return new Response("{")
      return response({ id: "grant" })
    }
    assert.equal(url, "/api/owner/archive/packs?offset=0")
    return response({
      items: [{ id: "broadcast", revision: 3, title: "Broadcast pack", active: true, ready: true }],
      total: 1,
    })
  })
  let confirmation
  let grants = 0
  w.confirm = (message) => {
    confirmation = message
    return true
  }
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "rewards", {
      actorId: "owner",
      recipient: { id: "streamer", display_name: "Streamer", status: "ACTIVE" },
      csrf: "csrf",
      onGranted: () => grants++,
    })
  })
  await api.act(async () => {
    doc.querySelector("summary").click()
    input(w, field(doc, "Награда"), "packs")
  })
  await api.act(async () => {
    input(w, field(doc, "Конверт"), "broadcast")
    input(w, field(doc, "Количество"), "3")
    input(w, field(doc, "Причина выдачи"), "Турнир стримеров")
  })
  await api.act(async () => button(doc, "Подтвердить выдачу").click())
  assert.match(confirmation, /Streamer.*Broadcast pack × 3/)
  assert.equal(submissions[0].url, "/api/admin/users/streamer/rewards/packs/broadcast")
  assert.equal(submissions[0].body.revision, 3)
  assert.equal(submissions[0].body.quantity, 3)
  await api.act(async () => button(doc, "Повторить сохранённую выдачу").click())
  assert.deepEqual(submissions[1], submissions[0])
  assert.equal(grants, 0, "a truncated HTTP 200 must not consume the saved request")
  await api.act(async () => button(doc, "Повторить сохранённую выдачу").click())
  assert.deepEqual(submissions[2], submissions[0])
  assert.equal(grants, 1)
  assert.equal(w.sessionStorage.getItem("dc-owner-reward:owner:streamer"), null)
  await api.act(async () => root.unmount())
})

test("announcement language changes preserve the draft and submit untranslated API values", async () => {
  let submitted
  const { w, doc, api } = runtime(async (url, init) => {
    if (init.method === "POST") {
      submitted = JSON.parse(init.body)
      return response({
        ok: true,
        item: {
          ...submitted,
          id: "announcement",
          status: "DRAFT",
          phase: "DRAFT",
          revision: 1,
          starts_at: null,
          ends_at: null,
          supersedes_id: null,
          created_by: null,
          updated_by: null,
          published_by: null,
          cancelled_by: null,
          published_at: null,
          cancelled_at: null,
          created_at: list.server_time,
          updated_at: list.server_time,
        },
      })
    }
    return response(list)
  })
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "announcements", {
      csrf: "csrf",
      permissions: ["*"],
      setError: assert.fail,
      setNotice() {},
    })
  })
  await api.act(async () => button(doc, "СОЗДАТЬ УВЕДОМЛЕНИЕ").click())
  await api.act(async () => {
    input(w, field(doc, "Заголовок RU"), "Черновик сохраняется")
    input(w, field(doc, "Текст RU"), "Текст без изменений")
    input(w, field(doc, "Представление"), "MODAL")
  })
  await api.act(async () => doc.getElementById("switch-language").click())
  assert.match(doc.querySelector("h2").textContent, /Announcement center/)
  assert.equal(field(doc, "RU title").value, "Черновик сохраняется")
  assert.equal(field(doc, "RU body").value, "Текст без изменений")
  assert.equal(field(doc, "Presentation").value, "MODAL")
  await api.act(async () => button(doc, "CREATE DRAFT").click())
  assert.equal(submitted.title_ru, "Черновик сохраняется")
  assert.equal(submitted.body_ru, "Текст без изменений")
  assert.equal(submitted.presentation, "MODAL")
  assert.deepEqual(submitted.surfaces, ["SITE_DASHBOARD"])
  assert.deepEqual(submitted.audiences, ["STAFF"])
  await api.act(async () => root.unmount())
})

test("announcement counts wait for success, and cancelling the focused editor never submits", async () => {
  let finish
  const requests = []
  const { w, doc, api } = runtime((url, init) => {
    requests.push(init.method || "GET")
    return new Promise((resolve) => {
      finish = resolve
    })
  })
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "announcements", {
      csrf: "csrf",
      permissions: ["*"],
      setError: assert.fail,
      setNotice() {},
    })
  })
  const listBox = doc.querySelector(".dc-announcement-admin__list")
  const counters = doc.querySelector(".dc-announcement-admin__counters")
  assert.doesNotMatch(listBox.textContent, /0 записей|Ничего не найдено/)
  assert.doesNotMatch(counters.textContent, /0/)
  assert.ok(listBox.querySelector('[role="status"]'))
  await api.act(async () => finish(response({ ...list, phase_counts: { EXPIRED: 3 } })))
  assert.match(counters.textContent, /Истекло3/)
  assert.match(listBox.textContent, /Ничего не найдено/)
  const toggle = button(doc, "СОЗДАТЬ УВЕДОМЛЕНИЕ")
  assert.equal(toggle.getAttribute("aria-expanded"), "false")
  await api.act(async () => toggle.click())
  const editor = doc.getElementById(toggle.getAttribute("aria-controls"))
  assert.equal(toggle.getAttribute("aria-expanded"), "true")
  assert.ok(editor.contains(doc.activeElement))
  await api.act(async () => input(w, field(doc, "Заголовок RU"), "Draft"))
  w.confirm = () => false
  await api.act(async () => button(editor, "Закрыть редактор").click())
  assert.equal(field(doc, "Заголовок RU").value, "Draft")
  w.confirm = () => true
  await api.act(async () => button(editor, "Закрыть редактор").click())
  assert.equal(toggle.getAttribute("aria-expanded"), "false")
  assert.equal(doc.activeElement, toggle)
  assert.deepEqual(requests, ["GET"])
  await api.act(async () => root.unmount())
})

test("bureau moderation language changes retain the selected decision and reviewer note", async () => {
  let submitted
  const report = {
    id: "report",
    revision: 3,
    kind: "CONTENT",
    status: "OPEN",
    bureau_status: "ACTIVE",
    bureau_name: "Night Office",
    message: "Please review",
    snapshot: {},
    current_artwork: {},
    decision_note: null,
  }
  const { w, doc, api } = runtime(async (url, init) => {
    if (init?.method === "POST") submitted = JSON.parse(init.body)
    return response({ items: [report], total: 1 })
  })
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "bureau", { csrf: "csrf" })
  })
  await api.act(async () => button(doc, "Рассмотреть").click())
  await api.act(async () => {
    input(w, field(doc, "Решение"), "FREEZE")
    input(w, field(doc, "Пояснение для автора"), "Moderator note to preserve")
  })
  await api.act(async () => doc.getElementById("switch-language").click())
  assert.match(doc.querySelector("h2").textContent, /Bureau reports/)
  assert.equal(field(doc, "Decision").value, "FREEZE")
  assert.equal(field(doc, "Note for the reporter").value, "Moderator note to preserve")
  await api.act(async () => button(doc, "Confirm decision").click())
  assert.deepEqual(submitted, { revision: 3, action: "FREEZE", note: "Moderator note to preserve" })
  await api.act(async () => root.unmount())
})

test("review language changes retain queue filters and their API codes", async () => {
  const requests = []
  const { w, doc, api } = runtime(async (url) => {
    requests.push(url)
    return response({ items: [], total: 0, offset: 0, limit: 20 })
  })
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "reviews", {
      onExpired: assert.fail,
      csrf: "csrf",
      currentUserId: "moderator",
      canForceClaim: false,
      setError: assert.fail,
      setNotice() {},
      reloadAll: async () => {},
    })
  })
  assert.doesNotMatch(
    doc.querySelector(".dc-review3-filters").textContent,
    /claims|settlement|audit/,
  )
  assert.ok(doc.querySelector('input[placeholder="Причина проверки"]'))
  await api.act(async () => input(w, doc.querySelectorAll("select")[1], "RANKED"))
  await api.act(async () => doc.getElementById("switch-language").click())
  assert.equal(doc.querySelectorAll("select")[1].value, "RANKED")
  assert.ok(
    [...doc.querySelectorAll("option")].some(
      (item) => item.value === "ALL" && item.textContent === "All modes",
    ),
  )
  assert.ok(
    requests.some(
      (url) => new URL(url, "https://qa.invalid").searchParams.get("mode") === "RANKED",
    ),
  )
  await api.act(async () => root.unmount())
})

test("the admin console keeps all 20 sections and the selected user filter when language changes", async () => {
  const requests = []
  const { w, doc, api } = runtime(async (url) => {
    requests.push(url)
    if (url === "/api/admin/auth/status")
      return response({
        configured: true,
        elevated: true,
        expires_at: "2026-09-29T12:00:00Z",
        ttl_minutes: 30,
        can_manage_roles: true,
        is_staff: true,
        permissions: ["*"],
        admin: {
          id: "owner",
          display_name: "Owner",
          steam_id64: "76561198000000000",
          access_role: "OWNER",
          badges: [],
        },
      })
    return response({ items: [], total: 0, offset: 0, limit: 20 })
  }, "/admin/reviews")
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "console", {
      csrf: "csrf",
      setError: assert.fail,
      setNotice() {},
      reloadAll: async () => {},
    })
  })
  const sections = () =>
    [...doc.querySelectorAll(".dc-admin-mobile-section option")].map((item) => item.value)
  const expectedSections = [
    "overview",
    "foundation_analytics",
    "souls",
    "users",
    "reviews",
    "bureau_reports",
    "cards",
    "packs",
    "announcements",
    "hero_votes",
    "matches",
    "boards",
    "companions",
    "missions",
    "generator",
    "jobs",
    "outbox",
    "audit",
    "system",
    "contract_relay",
  ]
  assert.deepEqual(sections(), expectedSections)
  await api.act(async () => button(doc, "Игроки").click())
  await api.act(async () => {
    input(w, doc.querySelector(".dc-admin-filterbar input"), "Mandarin")
    input(w, doc.querySelector(".dc-admin-filterbar select"), "MODERATOR")
  })
  await api.act(async () => doc.getElementById("switch-language").click())
  assert.equal(doc.querySelector(".dc-admin-tabs .active").textContent.trim(), "Players")
  assert.equal(doc.querySelector(".dc-admin-mobile-section select").value, "users")
  assert.equal(doc.querySelector(".dc-admin-filterbar input").value, "Mandarin")
  assert.equal(doc.querySelector(".dc-admin-filterbar select").value, "MODERATOR")
  assert.equal(doc.querySelector("select[aria-label='Player role']").value, "MODERATOR")
  assert.equal(doc.querySelectorAll(".dc-player-filters select[aria-label]").length, 5)
  assert.deepEqual(sections(), expectedSections)
  assert.equal(doc.querySelectorAll(".dc-admin-tabs button").length, 20)
  assert.ok(button(doc, "Souls Economy"))
  assert.ok(button(doc, "Hero votes"))
  assert.ok(button(doc, "Analytics"))
  await api.act(async () => button(doc, "Apply").click())
  assert.ok(
    requests.some((url) => {
      const query = new URL(url, "https://qa.invalid").searchParams
      return query.get("query") === "Mandarin" && query.get("role") === "MODERATOR"
    }),
  )
  await api.act(async () => root.unmount())
})

const relayEndpoint = "/api/admin/contract-relay"
const relayObservedAt = "2026-11-27T12:00:00Z"
const emptyEffectiveness = {
  window_start: "2026-11-20T12:00:00Z",
  window_end: relayObservedAt,
  observed_until: relayObservedAt,
  sample_size: 0,
  truncated: false,
  quota_at_match_time: "unobserved",
  cohorts: [],
}
const relayNode = {
  id: "mcg-node",
  enabled: true,
  has_token: true,
  friendship_writes: true,
  status: "online",
  agent_version: "1.2.3",
  last_heartbeat_at: relayObservedAt,
  last_observed_at: relayObservedAt,
  last_successful_cycle_at: null,
  ingest_status: "stale",
  ingest: {
    container_status: "running",
    gc_logs: "stale",
    observed_at: relayObservedAt,
    metrics: { metadata_used: 0 },
  },
  history: [
    {
      observed_at: relayObservedAt,
      received_at: relayObservedAt,
      events: ["friendship_sync_failed"],
      container_status: "running",
    },
  ],
}
const relayOverview = {
  integration_enabled: true,
  nodes: [relayNode],
  participants: { connected: 2, pending: 1, disconnected: 0, error: 0 },
}

function relayAuth(accessRole, permissions, elevated = true) {
  return {
    configured: true,
    elevated,
    expires_at: elevated ? relayObservedAt : null,
    ttl_minutes: 30,
    is_staff: true,
    permissions,
    admin: {
      id: "operator",
      display_name: "Operator",
      steam_id64: "76561198000000000",
      access_role: accessRole,
      badges: [],
    },
  }
}

const mountRelayConsole = ({ doc, api }) =>
  api.mount(doc.getElementById("mount"), "console", {
    csrf: "relay-csrf",
    setError: assert.fail,
    setNotice() {},
    reloadAll: async () => {},
  })

test("TOTP status stays in the console, translates in place, expires and can be dismissed", async () => {
  const view = runtime(async (url) => {
    if (url === "/api/admin/auth/status") return response(relayAuth("ADMIN", ["users.read"], false))
    if (url === "/api/admin/auth/totp") return response(relayAuth("ADMIN", ["users.read"]))
    return response(list)
  })
  const { w, doc, api } = view
  const globalNotices = []
  let expire
  const timeout = w.setTimeout
  w.setTimeout = (callback, delay) => {
    if (delay >= 3000 && delay <= 10000) expire = callback
    else return timeout(callback, delay)
  }
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "console", {
      csrf: "csrf",
      setError: assert.fail,
      setNotice: (value) => globalNotices.push(value),
      reloadAll: async () => {},
    })
  })
  const unlock = async () => {
    await api.act(async () =>
      input(w, doc.querySelector('[autocomplete="one-time-code"]'), "123456"),
    )
    await api.act(async () => doc.querySelector(".dc-admin-unlock button.dc-primary").click())
  }
  await unlock()
  const status = () => doc.querySelector(".dc-admin-session-notice")
  assert.equal(globalNotices.length, 0)
  assert.match(status().textContent, /30 мин/)
  await api.act(async () => doc.getElementById("switch-language").click())
  assert.match(status().textContent, /30 minutes/)
  await api.act(async () => expire())
  assert.equal(status(), null)
  await api.act(async () => doc.querySelector(".dc-admin-session button").click())
  await unlock()
  await api.act(async () => status().querySelector("button").click())
  assert.equal(status(), null)
  await api.act(async () => root.unmount())
})

test("admin list sections show empty only after success and support failed requests and retry", async () => {
  let finish
  const view = runtime(async (url) => {
    if (url === "/api/admin/auth/status") return response(relayAuth("OWNER", ["*"]))
    if (url.startsWith("/api/admin/auto-reviews?")) return response(list)
    return new Promise((resolve) => {
      finish = resolve
    })
  }, "/admin/reviews")
  const { doc, api } = view
  let root
  await api.act(async () => {
    root = mountRelayConsole(view)
  })
  const tabs = doc.querySelector(".dc-admin-tabs")
  for (const label of [
    "Игроки",
    "Матчи",
    "Дела",
    "Companion",
    "Контракты",
    "Задачи",
    "Исходящие события",
    "Аудит",
  ]) {
    await api.act(async () => button(tabs, label).click())
    assert.equal(button(tabs, label).getAttribute("aria-current"), "page")
    assert.doesNotMatch(doc.body.textContent, /Нет записей|0\s+найдено|0\s+событий/)
    assert.ok(doc.querySelector('[role="status"]'))
    await api.act(async () =>
      finish({ ok: false, status: 503, json: async () => ({ detail: "Test error" }) }),
    )
    assert.ok(doc.querySelector('[role="alert"]'))
    assert.doesNotMatch(doc.body.textContent, /Нет записей|0\s+найдено|0\s+событий/)
    await api.act(async () => button(doc, "Повторить").click())
    await api.act(async () => finish(response({ ...list, version_counts: {} })))
    assert.match(doc.body.textContent, /Нет записей по выбранным фильтрам/)
  }
  await api.act(async () => root.unmount())
})

test("older player searches cannot overwrite a newer result", async () => {
  const responses = []
  const view = runtime(async (url) =>
    url === "/api/admin/auth/status"
      ? response(relayAuth("ADMIN", ["users.read"]))
      : new Promise((resolve) => responses.push(resolve)),
  )
  const { w, doc, api } = view
  let root
  await api.act(async () => {
    root = mountRelayConsole(view)
  })
  await api.act(async () => input(w, doc.querySelector(".dc-admin-filterbar input"), "Test"))
  await api.act(async () => responses[1](response({ ...list, total: 12 })))
  await api.act(async () => responses[0](response(list)))
  assert.match(doc.querySelector(".dc-admin-filterbar").textContent, /12\s+найдено/)
  await api.act(async () => root.unmount())
})

test("the review queue loads once per filter, retries locally, and locks when elevation expires", async () => {
  const inbox = []
  const requests = []
  const errors = []
  const { doc, api } = runtime(async (url) => {
    if (url === "/api/admin/auth/status") return response(relayAuth("MODERATOR", ["reviews.read"]))
    requests.push(new URL(url, "https://qa.invalid"))
    return new Promise((resolve) => inbox.push(resolve))
  }, "/admin/reviews")
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "console", {
      csrf: "csrf",
      setError: (message) => errors.push(message),
      setNotice() {},
      reloadAll: async () => {},
    })
  })
  assert.equal(inbox.length, 1)
  assert.equal(requests[0].pathname, "/api/admin/auto-reviews")
  assert.equal(requests[0].searchParams.get("status"), "OPEN")
  assert.ok(doc.querySelector(".dc-review3-inbox [role=status]"))
  assert.doesNotMatch(doc.body.textContent, /Очередь пуста/)
  const fail = (status) => ({ ok: false, status, json: async () => ({ detail: "Expired" }) })
  await api.act(async () => inbox[0](fail(503)))
  assert.equal(errors.length, 0)
  assert.ok(doc.querySelector(".dc-review3-inbox [role=alert]"))
  await api.act(async () => button(doc, "Повторить").click())
  assert.equal(requests[1].href, requests[0].href)
  await api.act(async () => inbox[1](fail(403)))
  assert.ok(doc.querySelector(".dc-admin-unlock"))
  await api.act(async () => root.unmount())
})

test("access decisions explain the effect for the chosen player and dispatch only with confirmation", async () => {
  const profile = { sample_size: 0, confidence: "LOW", metrics: {} }
  const player = {
    id: "player-1",
    display_name: "Test Pilot",
    steam_id64: "76561198000000099",
    badges: [],
    status: "ACTIVE",
    access_role: "PLAYER",
    companion: { paired: true },
  }
  const writes = []
  const view = runtime(async (url, init) => {
    if (url === "/api/admin/auth/status")
      return response({ ...relayAuth("OWNER", ["users.read"]), can_manage_roles: true })
    if (url.startsWith("/api/admin/users?")) return response({ items: [player], total: 1 })
    if (url.endsWith("/contract-relay")) return response({ connection: null })
    if (init.method === "POST") {
      writes.push({
        url,
        csrf: init.headers.get("X-CSRF-Token"),
        body: init.body && JSON.parse(init.body),
      })
      return response({ ok: true })
    }
    return response({
      user: player,
      boards: [],
      matches: [],
      rewards: [],
      sessions: [],
      events: [],
      audit: [],
      adaptive_profiles: { STANDARD: profile, RANKED: profile, STREET_BRAWL: profile },
    })
  })
  const { w, doc, api } = view
  let root
  await api.act(async () => {
    root = mountRelayConsole(view)
  })
  await api.act(async () => button(doc, player.display_name).click())
  let confirmed = false
  let question
  w.prompt = () => "manual restriction"
  w.confirm = (text) => {
    question = text
    return confirmed
  }
  for (const [label, expected, endpoint] of [
    ["Отозвать Companion", /привязать заново/, "revoke-companion"],
    ["Завершить сессии", /заново войти/, "terminate-sessions"],
    ["Приостановить", /Companion и Telegram/, "status"],
  ]) {
    const action = button(doc.querySelector(".dc-admin-user-actions"), label)
    assert.ok(action.classList.contains("dc-danger"))
    confirmed = false
    await api.act(async () => action.click())
    assert.equal(writes.length, 0)
    assert.match(question, expected)
    assert.ok(question.includes(player.display_name) && question.includes(player.steam_id64))
    confirmed = true
    await api.act(async () => action.click())
    assert.equal(writes.length, 1)
    assert.deepEqual(writes.pop(), {
      url: `/api/admin/users/${player.id}/${endpoint}`,
      csrf: "relay-csrf",
      body:
        endpoint === "status" ? { status: "SUSPENDED", reason: "manual restriction" } : undefined,
    })
  }
  await api.act(async () => root.unmount())
})

test("moderation confirms the exact card, action and note before writing the current revision", async () => {
  const card = {
    id: "abcd1234-card",
    title: "Test card",
    hero_name: "Abrams",
    hero: "abrams",
    rank: "A",
    status: "PENDING",
    revision: 3,
    crop_x: 50,
    crop_y: 50,
    zoom: 1,
  }
  const writes = []
  const view = runtime(async (url, init) => {
    if (url === "/api/admin/auth/status") return response(relayAuth("ADMIN", ["cards.publish"]))
    if (init.method === "POST") {
      writes.push({ url, csrf: init.headers.get("X-CSRF-Token"), body: JSON.parse(init.body) })
      return response({ ok: true })
    }
    const status = new URL(url, "https://qa.invalid").searchParams.get("status")
    return response({ items: [{ ...card, status }], total: 1 })
  })
  const { w, doc, api } = view
  let root
  await api.act(async () => {
    root = mountRelayConsole(view)
  })
  let question
  let accept = false
  w.confirm = (text) => {
    question = text
    return accept
  }
  for (const [label, effect, action] of [
    ["Опубликовать", /зафиксирован/, "PUBLISH"],
    ["Вернуть на доработку", /неопубликованной/, "REJECT"],
    ["Снять с публикации", /перейдёт в архив/, "ARCHIVE"],
  ]) {
    if (action === "ARCHIVE")
      await api.act(async () =>
        input(w, doc.querySelector(".dc-admin-filterbar select"), "PUBLISHED"),
      )
    const controls = doc.querySelector(".archive-review-grid")
    const submit = button(controls, label)
    assert.ok(submit.classList.contains(action === "PUBLISH" ? "archive-primary" : "dc-danger"))
    await api.act(async () => input(w, controls.querySelector("textarea"), "Reviewer note"))
    accept = false
    await api.act(async () => submit.click())
    assert.equal(writes.length, 0)
    assert.match(question, effect)
    assert.match(question, /Test card.*#abcd1234/)
    assert.equal(controls.querySelector("textarea").value, "Reviewer note")
    accept = true
    await api.act(async () => submit.click())
    assert.equal(writes.length, 1)
    assert.deepEqual(writes.pop(), {
      url: `/api/admin/archive/cards/${card.id}/decision`,
      csrf: "relay-csrf",
      body: { action, revision: 3, note: "Reviewer note" },
    })
  }
  await api.act(async () => root.unmount())
})

test("the admin console loads its catalog lazily and can recover after a failed fetch", async () => {
  let catalogRequests = 0
  const view = runtime(
    async (url) => {
      assert.equal(url, "/api/admin/auth/status")
      return response(relayAuth("OWNER", ["*"], false))
    },
    "/admin",
    () => {
      catalogRequests += 1
      return catalogRequests === 1 ? { ok: false } : response(catalog)
    },
  )
  const { doc, api } = view
  assert.equal(catalogRequests, 0)
  let root
  await api.act(async () => {
    root = mountRelayConsole(view)
  })
  assert.equal(catalogRequests, 1)
  assert.match(doc.querySelector('[role="alert"]').textContent, /Не удалось загрузить перевод/)
  assert.ok(button(doc, "Разблокировать"))
  await api.act(async () => button(doc, "Повторить").click())
  assert.equal(catalogRequests, 2)
  assert.equal(doc.querySelector('[role="alert"]'), null)
  assert.equal(doc.querySelector("h1").textContent, "Консоль администратора")
  await api.act(async () => doc.getElementById("switch-language").click())
  assert.ok(button(doc, "Unlock"))
  assert.equal(catalogRequests, 2)
  await api.act(async () => root.unmount())
})

test("Steam Community uses its own freshness, countdown and translated status in the Relay admin", async () => {
  let now = Date.parse(relayObservedAt)
  const clock = []
  const base = {
    status: "expiring",
    observed_at: relayObservedAt,
    relationship_check: "confirmed",
    relationship_checked_at: relayObservedAt,
    last_confirmed_at: relayObservedAt,
    fresh_until: new Date(now + 60000).toISOString(),
    relationship_fresh_until: new Date(now + 60000).toISOString(),
    renewal_mode: "manual",
    expires_at: (now + 2000) / 1000,
    requires_manual_authorization: false,
    expiry_inferred: false,
    cookie: "secret-field-must-not-render",
  }
  const snapshots = [
    base,
    { ...base, status: "valid", expires_at: base.expires_at + 36 * 3600 },
    { ...base, status: "stale", expires_at: base.expires_at + 3600, fresh_until: null },
    {
      ...base,
      status: "rejected",
      expires_at: base.expires_at + 3600,
      relationship_check: "rejected",
      requires_manual_authorization: true,
    },
    null,
    base,
    {
      ...base,
      status: "invalid",
      expires_at: null,
      reason: "invalid_audience",
      relationship_check: "unchecked",
    },
    { ...base, status: "missing", expires_at: null, relationship_check: "unchecked" },
    { ...base, status: "unavailable", expires_at: null, relationship_check: "unchecked" },
  ]
  const nodes = snapshots.map((steam_community, index) => ({
    ...relayNode,
    id: `node-${index}`,
    status: index === 5 ? "disabled" : "online",
    ingest: { ...relayNode.ingest, steam_session: "active" },
    steam_community,
  }))
  const { w, doc, api } = runtime(async (url) => {
    if (url === relayEndpoint) return response({ ...relayOverview, nodes })
    assert.equal(url, `${relayEndpoint}/effectiveness`)
    return response(emptyEffectiveness)
  })
  w.Date.now = () => now
  w.innerWidth = 390
  w.setInterval = (callback, delay) => {
    assert.equal(delay, 1000)
    clock.push(callback)
    return clock.length
  }
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "relayAdmin", {
      csrf: "csrf",
      canManage: false,
      onAuthExpired: () => assert.fail("successful responses must not expire auth"),
    })
  })

  const panels = [...doc.querySelectorAll(".dc-relay-community")]
  assert.equal(panels.length, snapshots.length)
  assert.equal(doc.querySelector(".dc-relay-community details"), null)
  assert.deepEqual(
    panels.map((panel) => panel.querySelector("[data-tone]").dataset.tone),
    ["warn", "ok", "muted", "error", "muted", "muted", "warn", "warn", "warn"],
  )
  assert.match(panels[0].textContent, /Подтверждена.*Ручной.*00:00:02/)
  assert.match(panels[6].textContent, /Cookie для другого сервиса/)
  assert.match(panels[7].textContent, /Cookie отсутствует/)
  assert.match(panels[8].textContent, /Недоступна/)
  assert.match(doc.querySelector(".dc-relay-node").textContent, /Сессия Steam GCАктивна/)
  assert.doesNotMatch(doc.body.textContent, /secret-field-must-not-render/)

  now += 3000
  await api.act(async () => clock.forEach((tick) => tick()))
  assert.match(panels[0].textContent, /Истекла по сроку cookie/)
  assert.match(panels[0].textContent, /Требуется ручная авторизация/)
  assert.equal(panels[0].querySelector("[data-tone]").dataset.tone, "error")
  await api.act(async () => doc.getElementById("switch-language").click())
  assert.match(panels[0].textContent, /Session expired by cookie expiry/)
  assert.match(panels[2].textContent, /Stale data/)
  assert.match(panels[3].textContent, /Rejected by Steam/)
  assert.match(panels[4].textContent, /Unknown/)
  assert.match(panels[5].textContent, /Disabled/)

  now += 60000
  await api.act(async () => clock.forEach((tick) => tick()))
  assert.match(panels[1].textContent, /Stale data/)
  assert.match(panels[0].textContent, /Session expired by cookie expiry/)
  await api.act(async () => root.unmount())
})

test("Relay operators open a local one-shot form only after confirming the SSH tunnel", async () => {
  const manual = {
    ...relayNode,
    id: "untrusted-node; echo malicious",
    steam_community: { status: "expired", renewal_mode: "manual", relationship_check: "unchecked" },
  }
  const nodes = [
    manual,
    { ...manual, id: "paused", enabled: false },
    { ...manual, id: "disabled", status: "disabled" },
    {
      ...manual,
      id: "automatic",
      steam_community: { ...manual.steam_community, renewal_mode: "automatic" },
    },
    relayNode,
  ]
  const calls = []
  const { w, doc, api } = runtime(async (url) => {
    calls.push(url)
    if (url === relayEndpoint) return response({ ...relayOverview, nodes })
    assert.equal(url, `${relayEndpoint}/effectiveness`)
    return response(emptyEffectiveness)
  })
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "relayAdmin", {
      csrf: "csrf",
      canManage: true,
      onAuthExpired: assert.fail,
    })
  })

  const panels = doc.querySelectorAll(".dc-relay-community details")
  assert.equal(panels.length, 1)
  const panel = panels[0]
  const toggle = () =>
    api.act(async () => {
      const changed = new Promise((resolve) =>
        panel.addEventListener("toggle", resolve, { once: true }),
      )
      panel.querySelector("summary").click()
      await changed
    })
  assert.match(panel.textContent, /Обновить cookie Steam/)
  assert.equal(panel.querySelector("code"), null)
  await toggle()

  const host = field(panel, "SSH-адрес")
  assert.equal(host.value, "mcg-server")
  const command = () => panel.querySelector("code")?.textContent
  const first = command()
  assert.match(
    first,
    /^ssh -t -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=yes -L 127\.0\.0\.1:17461:\/tmp\/contract-relay-portal-([a-f0-9]{32})\/session\.sock mcg-server "python3 -I -B ~\/\.local\/share\/contract-relay\/portal\.py \1"$/,
  )
  assert.equal(panel.querySelector("a"), null)
  for (const invalid of [
    "",
    "-v",
    "user@-host",
    "user@two@hosts",
    "a;echo",
    'a "b"',
    "a|b",
    "$(id)",
    "a`id`",
    "a&b",
    "a".repeat(254),
  ]) {
    await api.act(async () => input(w, host, invalid))
    assert.equal(command(), undefined)
    assert.equal(panel.querySelector("button, a"), null)
    assert.ok(panel.querySelector('[role="alert"]'))
  }
  await api.act(async () => input(w, host, "operator@relay.example"))
  assert.equal(command(), first.replace("mcg-server", "operator@relay.example"))
  let copied
  w.navigator.clipboard = {
    writeText: async (value) => {
      copied = value
    },
  }
  await api.act(async () => button(panel, "Скопировать команду").click())
  assert.equal(copied, command())
  await api.act(async () => field(panel, "READY").click())
  const link = panel.querySelector("a")
  assert.equal(link.href, "http://127.0.0.1:17461/")
  assert.equal(link.target, "_blank")
  assert.ok(link.relList.contains("noopener") && link.relList.contains("noreferrer"))
  assert.equal(panel.querySelector('input[type="password"], form'), null)
  assert.match(panel.textContent, /6 цифр.*steamLoginSecure.*YES/)
  await api.act(async () => doc.getElementById("switch-language").click())
  assert.equal(panel.querySelector("a").href, "http://127.0.0.1:17461/en")
  assert.match(panel.textContent, /Open local form.*YES/)
  const paste = new w.Event("paste", { bubbles: true, cancelable: true })
  Object.defineProperty(paste, "clipboardData", {
    value: { getData: () => "steamLoginSecure=never-display-this" },
  })
  await api.act(async () => host.dispatchEvent(paste))
  assert.ok(paste.defaultPrevented)
  assert.equal(host.value, "")
  assert.equal(panel.querySelector("code, a"), null)
  assert.doesNotMatch(panel.innerHTML, /never-display-this/)
  await api.act(async () => input(w, host, "other"))
  assert.equal(panel.querySelector("a"), null)
  await toggle()
  assert.equal(command(), undefined)
  await toggle()
  assert.notEqual(command(), first)
  assert.equal(field(panel, "SSH").value, "mcg-server")
  assert.equal(panel.querySelector("a"), null)
  assert.deepEqual(calls.sort(), [relayEndpoint, `${relayEndpoint}/effectiveness`])
  await api.act(async () => root.unmount())
})

test("Relay operations show independent host freshness and require confirmation and CSRF", async () => {
  const mutations = []
  let nodes = relayOverview.nodes
  const view = runtime(async (url, init) => {
    if (url === "/api/admin/auth/status") return response(relayAuth("OWNER", ["*"]))
    if (url === relayEndpoint) return response({ ...relayOverview, nodes })
    if (url === `${relayEndpoint}/effectiveness`) return response(emptyEffectiveness)
    if (url === `${relayEndpoint}/nodes/mcg-node`) {
      const action = JSON.parse(init.body).action
      mutations.push({ action, csrf: init.headers.get("X-CSRF-Token"), method: init.method })
      nodes = [{ ...relayNode, enabled: false, has_token: action !== "revoke", status: "disabled" }]
      return response({ ok: true })
    }
    return response(list)
  }, "/admin/reviews")
  const { w, doc, api } = view
  let root
  await api.act(async () => {
    root = mountRelayConsole(view)
  })
  await api.act(async () => button(doc, "Contract Relay").click())
  const remote = doc.querySelector(".dc-relay-node")
  assert.match(remote.textContent, /На связи/)
  assert.match(remote.textContent, /Устаревший отчёт/)
  assert.match(remote.textContent, /Квота метаданныхИспользовано 0/)
  assert.match(remote.textContent, /Квота истории матчейНеизвестно/)
  assert.equal(remote.querySelector("time").dateTime, relayObservedAt)
  assert.match(doc.querySelector(".dc-relay-console").textContent, /Пока нет наблюдений/)
  assert.ok(remote.querySelector("details summary"))

  w.confirm = () => false
  await api.act(async () => button(doc, "Отключить узел").click())
  assert.deepEqual(mutations, [])

  let question
  w.confirm = (value) => {
    question = value
    return true
  }
  await api.act(async () => button(doc, "Отключить узел").click())
  assert.match(question, /mcg-node.*ключ можно снова включить/)
  assert.deepEqual(mutations[0], { action: "disable", csrf: "relay-csrf", method: "POST" })
  assert.ok(button(doc, "Включить узел"))

  await api.act(async () => button(doc, "Отозвать ключ").click())
  assert.match(question, /mcg-node.*нужен новый ключ/)
  assert.deepEqual(mutations[1], { action: "revoke", csrf: "relay-csrf", method: "POST" })
  assert.equal(button(doc, "Включить узел"), undefined)
  assert.equal(button(doc, "Отозвать ключ"), undefined)
  await api.act(async () => root.unmount())
})

test("Relay admin visibility follows system permission and elevation, and admins cannot change node keys", async () => {
  for (const [auth, tabExpected] of [
    [relayAuth("ADMIN", ["users.read"]), false],
    [relayAuth("OWNER", ["*"], false), false],
    [relayAuth("ADMIN", ["system.read"]), true],
  ]) {
    let relayRequests = 0
    const view = runtime(async (url) => {
      if (url === "/api/admin/auth/status") return response(auth)
      if (url === "/api/admin/system") return response(null)
      if (url === relayEndpoint) {
        relayRequests++
        return response(relayOverview)
      }
      if (url === `${relayEndpoint}/effectiveness`) return response(emptyEffectiveness)
      return response(list)
    }, "/admin/reviews")
    const { doc, api } = view
    let root
    await api.act(async () => {
      root = mountRelayConsole(view)
    })
    assert.equal(Boolean(button(doc, "Contract Relay")), tabExpected)
    assert.equal(relayRequests, 0)
    if (tabExpected) {
      await api.act(async () => button(doc, "Contract Relay").click())
      assert.equal(relayRequests, 1)
      assert.ok(doc.querySelector(".dc-relay-node"))
      assert.equal(button(doc, "Отключить узел"), undefined)
      assert.equal(button(doc, "Отозвать ключ"), undefined)
    }
    await api.act(async () => root.unmount())
  }
})

test("an expired Relay admin session returns to TOTP", async () => {
  const view = runtime(async (url) => {
    if (url === "/api/admin/auth/status") return response(relayAuth("OWNER", ["*"]))
    if (url === relayEndpoint)
      return { ok: false, status: 403, json: async () => ({ detail: "TOTP" }) }
    if (url === `${relayEndpoint}/effectiveness`) return response(emptyEffectiveness)
    return response(list)
  }, "/admin/reviews")
  const { doc, api } = view
  let root
  await api.act(async () => {
    root = mountRelayConsole(view)
  })
  await api.act(async () => button(doc, "Contract Relay").click())
  assert.ok(doc.querySelector('input[autocomplete="one-time-code"]'))
  assert.equal(doc.querySelector(".dc-relay-console"), null)
  await api.act(async () => root.unmount())
})

test("player Relay status preserves opt-out and distinguishes sync from manual confirmation", async () => {
  const connection = {
    id: "connection-id",
    consented_at: relayObservedAt,
    friendship_confirmed_at: null,
    status: "connected",
    friendship_source: "relay_manual",
    friendship_observed_at: relayObservedAt,
  }
  const requests = []
  const statuses = [
    [{ ...connection }, /подтверждена на узле Relay/],
    [{ ...connection, friendship_source: "manual" }, /подтверждена вручную/],
    [
      { ...connection, status: "pending", friendship_source: null, friendship_observed_at: null },
      /ожидает проверки/,
    ],
    [{ ...connection, status: "error" }, /не удалось проверить/],
    [{ ...connection, status: "disconnected" }, /не найдена/],
    [{ ...connection, status: "pending" }, /состояние дружбы неизвестно/i],
  ]
  for (const [data, expected] of statuses) {
    const { doc, api } = runtime(async (url, init) => {
      assert.equal(url, "/api/profile/contract-relay")
      if (init.method === "DELETE") {
        requests.push(init.headers.get("X-CSRF-Token"))
        return response({ connection: null })
      }
      return response({ connection: data })
    })
    let root
    await api.act(async () => {
      root = api.mount(doc.getElementById("mount"), "relayProfile", { csrf: "relay-csrf" })
    })
    assert.match(doc.querySelector('[role="status"]').textContent, expected)
    assert.equal(doc.querySelector(".dc-relay-consent-id"), null)
    assert.equal(doc.querySelector("time")?.dateTime ?? null, data.friendship_observed_at)
    await api.act(async () => button(doc, "Отключить участие").click())
    assert.match(doc.querySelector('[role="status"]').textContent, /Участие выключено/)
    await api.act(async () => root.unmount())
  }
  assert.deepEqual(requests, Array(statuses.length).fill("relay-csrf"))
})

test("Quick Invite opens Steam only after the player invokes the protected action", async () => {
  const inviteUrl = "https://s.team/p/abcd-efgh/AbC123XY"
  const actionCalls = []
  const { w, doc, api } = runtime(async (url, init) => {
    if (url === "/api/profile/contract-relay/quick-invite") {
      actionCalls.push([init.method, init.headers.get("X-CSRF-Token")])
      return response({ url: inviteUrl })
    }
    assert.equal(url, "/api/profile/contract-relay")
    return response({
      connection: {
        id: "connection-id",
        consented_at: relayObservedAt,
        friendship_confirmed_at: null,
        status: "pending",
        quick_invite_expires_at: relayObservedAt,
      },
    })
  })
  const navigations = []
  w.HTMLAnchorElement.prototype.click = function () {
    navigations.push([this.href, this.referrerPolicy])
  }
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "relayProfile", { csrf: "relay-csrf" })
  })
  assert.deepEqual(actionCalls, [])
  assert.ok(doc.querySelector('a[href="https://steamcommunity.com/id/deadlock-contracts-relay/"]'))
  assert.equal(doc.querySelector(`a[href="${inviteUrl}"]`), null)
  await api.act(async () => button(doc, "Открыть Quick Invite в Steam").click())
  assert.deepEqual(actionCalls, [["POST", "relay-csrf"]])
  assert.deepEqual(navigations, [[inviteUrl, "no-referrer"]])
  await api.act(async () => root.unmount())
})

test("Relay cohort latency renders only observed values and exposes missing outcomes", async () => {
  const observed = { observed_count: 1, median_seconds: 30, p90_seconds: 30 }
  const unobserved = { observed_count: 0, median_seconds: null, p90_seconds: null }
  const effectiveness = {
    ...emptyEffectiveness,
    sample_size: 2,
    unknown_match_end_count: 1,
    cohorts: [
      {
        relay: "unknown",
        companion: "unobserved",
        mode: "STANDARD",
        sample_size: 2,
        metadata_unobserved_count: 1,
        unresolved_count: 2,
        confirmed_share: 0,
        discovery: observed,
        verification: unobserved,
        after_discovery: unobserved,
      },
    ],
  }
  const view = runtime(async (url) => {
    if (url === "/api/admin/auth/status") return response(relayAuth("OWNER", ["*"]))
    if (url === relayEndpoint) return response(relayOverview)
    if (url === `${relayEndpoint}/effectiveness`) return response(effectiveness)
    return response(list)
  }, "/admin/reviews")
  const { doc, api } = view
  let root
  await api.act(async () => {
    root = mountRelayConsole(view)
  })
  await api.act(async () => button(doc, "Contract Relay").click())
  const row = doc.querySelector(".dc-relay-table tbody tr")
  assert.match(row.querySelector("th").textContent, /Статус Relay неизвестен/)
  assert.match(row.textContent, /Сигнал не зафиксирован/)
  assert.match(row.textContent, /30.*n=1/)
  assert.match(row.textContent, /— \/ — · n=0/)
  assert.match(doc.querySelector(".dc-relay-console").textContent, /Без времени окончания · 1/)
  await api.act(async () => root.unmount())
})

test("Relay scheduler distinguishes observed quota from shadow requests and hides expired values", async () => {
  const lifecycle = { observed_count: 1, median_seconds: 60, p90_seconds: 60 }
  const scheduler = {
    mode: "shadow",
    status: "ready",
    observed_at: Date.parse(relayObservedAt) / 1000,
    queued_streamer: 1,
    queued_regular: 2,
    history: { used: 0, limit: 20, remaining: 20, reserve: 4 },
    simulated: { history: 1, metadata: 2 },
    decisions: [
      {
        operation: "history",
        streamer: true,
        score: 140,
        streamer_bonus: 40,
        wait_seconds: 0,
        reason: "selected",
      },
    ],
  }
  const cohorts = [
    {
      streamer: true,
      sample_size: 1,
      confirmed_contracts: 2,
      discovery: lifecycle,
      verification: lifecycle,
    },
  ]
  let freshness = "fresh"
  const view = runtime(async (url) => {
    if (url === "/api/admin/auth/status") return response(relayAuth("OWNER", ["*"]))
    if (url === relayEndpoint)
      return response({
        ...relayOverview,
        nodes: [
          {
            ...relayNode,
            scheduler_freshness: freshness,
            ingest: { ...relayNode.ingest, scheduler },
          },
        ],
      })
    if (url === `${relayEndpoint}/effectiveness`)
      return response({ ...emptyEffectiveness, priority_cohorts: cohorts })
    return response(list)
  }, "/admin/reviews")
  const { doc, api } = view
  let root
  await api.act(async () => {
    root = mountRelayConsole(view)
  })
  await api.act(async () => button(doc, "Contract Relay").click())
  const panel = doc.querySelector(".dc-relay-scheduler")
  const quotaRows = panel.querySelectorAll("tbody tr")
  assert.match(quotaRows[0].textContent, /0 \/ 20/)
  assert.match(quotaRows[1].textContent, /Неизвестно/)
  assert.match(panel.textContent, /Смоделированные запросы.*1.*2/)
  assert.match(panel.querySelector(".dc-relay-decisions li").textContent, /Бонус \+40/)
  assert.ok(panel.querySelector(".dc-role-badge.streamer"))
  assert.match(doc.querySelector(".dc-relay-priority-table tbody").textContent, /STREAMER12/)
  await api.act(async () => doc.getElementById("switch-language").click())
  assert.match(panel.textContent, /Shadow mode/)
  assert.match(panel.textContent, /Selected for request/)
  freshness = "stale"
  await api.act(async () => button(doc, "Refresh data").click())
  const stalePanel = doc.querySelector(".dc-relay-scheduler")
  assert.match(stalePanel.textContent, /Observation expired/)
  assert.equal(stalePanel.querySelector(".dc-relay-quota-table"), null)
  await api.act(async () => root.unmount())
})

test("Relay exposes the current consent ID on the admin player detail only", async () => {
  const consentId = "0f6b25d7-bac1-4f82-8979-b46996274f61"
  const { doc, api } = runtime(async (url) => {
    assert.equal(url, "/api/admin/users/player-id/contract-relay")
    return response({
      connection: {
        id: consentId,
        consented_at: relayObservedAt,
        friendship_confirmed_at: null,
        status: "pending",
      },
    })
  })
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "relayProfile", {
      csrf: "relay-csrf",
      userId: "player-id",
    })
  })
  assert.equal(doc.querySelector(".dc-relay-consent-id").textContent, consentId)
  await api.act(async () => root.unmount())
})

test("Relay automatic enrollment shows one Steam link without a separate opt-in", async () => {
  const calls = []
  const { doc, api } = runtime(async (url, init) => {
    calls.push([url, init.method])
    return response({ connection: null, auto_enrollment: { blocked: false } })
  })
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "relayProfile", { csrf: "relay-csrf" })
  })
  assert.match(doc.querySelector('[role="status"]').textContent, /Не подключён/)
  const link = doc.querySelector(
    'a[href="https://steamcommunity.com/id/deadlock-contracts-relay/"]',
  )
  assert.match(link.textContent, /Добавить в друзья/)
  assert.equal(button(doc, "Согласен участвовать"), undefined)
  assert.equal(calls.length, 1)
  await api.act(async () => root.unmount())
})

test("Relay automatic enrollment hides technical details and keeps the opt-out", async () => {
  const { doc, api } = runtime(async () =>
    response({
      auto_enrollment: { blocked: false },
      connection: {
        id: "connection-id",
        consented_at: relayObservedAt,
        friendship_confirmed_at: null,
        friendship_observed_at: relayObservedAt,
        status: "connected",
        friendship_source: "steam_web_api",
      },
    }),
  )
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "relayProfile", { csrf: "relay-csrf" })
  })
  assert.match(doc.querySelector('[role="status"]').textContent, /Подключён/)
  assert.equal(doc.querySelector("time"), null)
  assert.equal(doc.querySelector(".dc-relay-consent-id"), null)
  assert.ok(button(doc, "Отключить участие"))
  await api.act(async () => root.unmount())
})

test("an existing Steam friend can explicitly opt in without sending another invitation", async () => {
  const mutations = []
  const { doc, api } = runtime(async (url, init) => {
    assert.equal(url, "/api/profile/contract-relay")
    const optIn = init.method === "PUT"
    if (optIn) mutations.push([init.method, init.headers.get("X-CSRF-Token")])
    return response({
      connection: optIn ? { id: "connection-id", status: "pending" } : null,
      auto_enrollment: { blocked: false },
    })
  })
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "relayProfile", { csrf: "relay-csrf" })
  })
  assert.deepEqual(mutations, [])
  assert.ok(doc.querySelector('a[href="https://steamcommunity.com/id/deadlock-contracts-relay/"]'))
  await api.act(async () => button(doc, "Я уже в друзьях, согласен участвовать").click())
  assert.deepEqual(mutations, [["PUT", "relay-csrf"]])
  assert.equal(doc.querySelector('[role="status"]').textContent, "Ожидает проверки")
  assert.equal(button(doc, "Я уже в друзьях, согласен участвовать"), undefined)
  await api.act(async () => root.unmount())
})

test("the Relay profile refreshes after the player returns from Steam", async () => {
  let connected = false
  const { w, doc, api } = runtime(async (url) => {
    assert.equal(url, "/api/profile/contract-relay")
    return response({
      auto_enrollment: { blocked: false },
      connection: connected
        ? { id: "connection-id", status: "connected", friendship_source: "steam_session" }
        : null,
    })
  })
  Object.defineProperty(doc, "visibilityState", { value: "visible" })
  let root
  await api.act(async () => {
    root = api.mount(doc.getElementById("mount"), "relayProfile", { csrf: "relay-csrf" })
  })
  assert.equal(doc.querySelector('[role="status"]').textContent, "Не подключён")
  connected = true
  await api.act(async () => doc.dispatchEvent(new w.Event("visibilitychange")))
  assert.equal(doc.querySelector('[role="status"]').textContent, "Подключён")
  assert.ok(button(doc, "Отключить участие"))
  await api.act(async () => root.unmount())
})
