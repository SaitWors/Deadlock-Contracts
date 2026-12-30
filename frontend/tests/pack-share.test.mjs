import assert from "node:assert/strict"
import path from "node:path"
import { before, test } from "node:test"
import { JSDOM } from "jsdom"
import { build } from "vite"

let code
before(async () => {
  // Bundle just the share sheet. No archive requests or pack claims in these tests.
  const entry = "tests/pack-share.test.mjs"
  const output = await build({
    configFile: false,
    logLevel: "silent",
    publicDir: false,
    define: { "process.env.NODE_ENV": '"development"' },
    plugins: [
      {
        name: "share-test",
        load: (id) =>
          path.basename(id) === path.basename(entry)
            ? `
        export { createElement, act } from "react"
        export { createRoot } from "react-dom/client"
        export { default as PackShare } from "../src/archive/PackShare"
      `
            : null,
      },
    ],
    build: { write: false, minify: false, lib: { entry, name: "ShareTest", formats: ["iife"] } },
  })
  code = output[0].output.find((item) => item.type === "chunk").code
})

const item = (rank, image_url, duplicate = false) => ({
  card: { title: "Edition " + rank, rank, image_url, zoom: 1, crop_x: 50, crop_y: 50 },
  duplicate,
})
const local = "/api/archive/cards/one/image"
const logo = "/static/brand/wordmark.png"

async function mount(t, items = [item("A", local)]) {
  const { window: w } = new JSDOM("<main></main>", {
    url: "https://qa.invalid",
    runScripts: "outside-only",
    pretendToBeVisual: true,
  })
  w.IS_REACT_ACT_ENVIRONMENT = true
  w.MessageChannel = class {
    port1 = { onmessage: null }
    port2 = { postMessage: () => w.setTimeout(() => this.port1.onmessage?.(), 0) }
  }
  w.HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  w.HTMLDialogElement.prototype.close = function () {
    this.open = false
    this.dispatchEvent(new w.Event("close"))
  }
  const requests = [],
    labels = [],
    released = [],
    shared = [],
    downloads = []
  w.fetch = async (url, options) => {
    requests.push({ url, options })
    return { ok: url.pathname !== "/missing", blob: async () => url.pathname }
  }
  w.createImageBitmap = async (path) => ({
    width: 350,
    height: 525,
    close: () => released.push(path),
  })
  const context = { fillText: (label) => labels.push(label) }
  for (const method of [
    "drawImage",
    "save",
    "restore",
    "scale",
    "rotate",
    "translate",
    "moveTo",
    "lineTo",
    "beginPath",
    "stroke",
    "strokeRect",
    "fillRect",
    "rect",
    "clip",
  ]) {
    context[method] = () => {}
  }
  w.HTMLCanvasElement.prototype.getContext = () => context
  w.HTMLCanvasElement.prototype.toBlob = (callback, type) =>
    callback(new w.Blob(["sheet"], { type }))
  w.navigator.canShare = ({ files }) => files[0]?.type === "image/png"
  w.navigator.share = async ({ files }) => shared.push(...files)
  w.URL.createObjectURL = (file) => {
    downloads.push(file)
    return "blob:https://qa.invalid/preview"
  }
  w.HTMLAnchorElement.prototype.click = () => {}
  w.eval(code)
  const { act, createElement, createRoot, PackShare } = w.ShareTest
  const root = createRoot(w.document.querySelector("main"))
  t.after(async () => {
    await act(async () => root.unmount())
    w.close()
  })
  await act(async () => root.render(createElement(PackShare, { receipt: { id: "test", items } })))
  const button = (name) =>
    [...w.document.querySelectorAll("button")].find((b) => b.textContent === name)
  const click = (name) => act(async () => button(name).click())
  return {
    w,
    requests,
    labels,
    released,
    shared,
    downloads,
    button,
    click,
    canvas: w.document.querySelector("canvas"),
  }
}

test("the PNG stays local until a second, explicit download or share action", async (t) => {
  const { requests, released, shared, downloads, click, canvas } = await mount(t)
  assert.equal(requests.length, 0)
  await click("Share")
  assert.equal(canvas.hidden, false)
  assert.equal(shared.length, 0)
  assert.equal(downloads.length, 0)
  assert.deepEqual(released, [logo, local])
  await click("Download PNG")
  assert.equal(downloads[0].type, "image/png")
  assert.equal(downloads[0].name, "deadlock-contracts.png")
  assert.equal(shared.length, 0)
  await click("Send")
  assert.deepEqual(shared, downloads)
  await click("Close")
  assert.equal(canvas.hidden, true)
  assert.equal(canvas.width, 0)
})

test("blocked and missing illustrations use rank seals and keep every result", async (t) => {
  const { w, requests, labels, button, click } = await mount(t, [
    item("F", "https://untrusted.invalid/card"),
    item("B", "/missing", true),
    item("SSS", local),
  ])
  delete w.navigator.share
  await click("Share")
  assert.deepEqual(
    requests.map(({ url }) => url.href),
    [logo, "/missing", local].map((path) => w.location.origin + path),
  )
  assert.ok(
    requests.every(({ options }) => options.mode === "same-origin" && options.redirect === "error"),
  )
  assert.match(w.document.querySelector("[role=status]").textContent, /rank seals/)
  for (const label of ["Edition F", "Edition B", "Edition SSS", "DUPLICATE", "NEW"])
    assert.ok(labels.includes(label), label)
  assert.equal(button("Send"), undefined)
  assert.ok(button("Download PNG"))
})

test("a failed PNG encoder offers a plain card list and a fresh attempt", async (t) => {
  const { w, canvas, button, click } = await mount(t, [item("S", local, true)])
  canvas.toBlob = (callback) => callback(null)
  await click("Share")
  assert.match(w.document.querySelector("pre").textContent, /Edition S · S · Duplicate/)
  assert.equal(button("Send"), undefined)
  assert.equal(button("Download PNG"), undefined)
  delete canvas.toBlob
  await click("Retry")
  assert.equal(w.document.querySelector("pre"), null)
  assert.ok(button("Download PNG"))
})

test("closing the preview cancels in-flight fetches and ignores late responses", async (t) => {
  const { w, labels, released, canvas, button, click } = await mount(t)
  const pending = []
  w.fetch = (url, { signal }) => new Promise((resolve) => pending.push({ signal, resolve, url }))
  await click("Share")
  assert.equal(pending.length, 2)
  await click("Close")
  assert.ok(pending.every(({ signal }) => signal.aborted))
  await w.ShareTest.act(async () => {
    for (const { resolve, url } of pending) resolve({ ok: true, blob: async () => url.pathname })
  })
  assert.deepEqual(released, [logo, local])
  assert.deepEqual(labels, [])
  assert.equal(canvas.width, 0)
  assert.equal(button("Download PNG"), undefined)
})
