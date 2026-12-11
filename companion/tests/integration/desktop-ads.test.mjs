import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'

const source = readFileSync(new URL('../../src/desktop-ads.js', import.meta.url), 'utf8')
const desktop = readFileSync(new URL('../../src/desktop.js', import.meta.url), 'utf8')

function launch({ native = true, failures = 0, qaReady } = {}) {
  const bounds = (width, height) => ({ left: 0, top: 0, right: width, bottom: height, width, height })
  const workspace = {
    width: 900, height: 600, viewWidth: 800,
    getBoundingClientRect() { return bounds(this.width, this.height) },
    querySelector() { return { clientWidth: this.viewWidth } },
  }
  const rail = height => ({ hidden: true, parentElement: workspace,
    getBoundingClientRect: () => bounds(workspace.width, height),
  })
  const container = height => ({ replaceChildren() {}, getBoundingClientRect: () => bounds(400, height) })
  const elements = {
    desktopAdRail: rail(60), desktopAdContainer: container(60),
    desktopAdStudio: rail(300), desktopStudioContainer: container(300),
  }
  const scripts = []
  const attempts = []
  const started = []
  const stopped = []
  const timers = new Set()
  const listeners = new Map()
  const addEventListener = (name, fn) => listeners.set(name, fn)
  const wideWindow = { matches: false, addEventListener }
  let now = 0
  class FakeDate extends Date { static now() { return now } }
  const document = {
    visibilityState: 'visible', addEventListener,
    getElementById: id => elements[id],
    createElement: () => ({ removed: false, remove() { this.removed = true } }),
    head: { appendChild: script => scripts.push(script) },
  }
  const window = {
    matchMedia: () => wideWindow, addEventListener, DCAdsQaReady: qaReady,
    innerWidth: 900, innerHeight: 620,
  }
  vm.runInNewContext(source, {
    window, document, Date: FakeDate,
    setTimeout: (callback, delay) => {
      const timer = { callback, at: now + delay }
      timers.add(timer)
      return timer
    },
    clearTimeout: timer => timers.delete(timer),
    console: { warn() {} },
    ...(native ? { overwolf: {} } : {}),
  })
  return {
    ads: window.DCDesktopAds, scripts, wideWindow, elements, attempts, started, stopped, timers, listeners, workspace, document, window,
    tick(ms) {
      const end = now + ms
      while (timers.size) {
        const timer = [...timers].sort((a, b) => a.at - b.at)[0]
        if (timer.at > end) break
        timers.delete(timer)
        now = timer.at
        timer.callback()
      }
      now = end
    },
    sdkReady(script = scripts.at(-1)) {
      // A no-fill result does not emit a creative callback.
      window.OwAd = class {
        constructor(container, { containerId, size }) {
          assert.equal(container, size.height === 60 ? elements.desktopAdContainer : elements.desktopStudioContainer)
          attempts.push(containerId)
          if (failures > 0) {
            failures -= 1
            throw new Error('SDK constructor failed')
          }
          started.push([size.width, size.height])
          this.id = containerId
        }
        shutdown() { stopped.push(this.id) }
      }
      script.onload()
    },
  }
}

test('temporary hiding and no-fill preserve instances, while disabling ads shuts them down', () => {
  const browser = launch()
  browser.ads.setEligible(true, true)
  assert.equal(browser.scripts.length, 0)
  browser.ads.setWindowVisible(true)
  assert.equal(browser.scripts[0].src, 'https://content.overwolf.com/libs/ads/latest/owads.min.js')
  browser.sdkReady()
  for (let i = 0; i < 5; i++) browser.ads.setEligible(true, true)
  assert.deepEqual(browser.started, [[400, 60]])

  browser.wideWindow.matches = true
  browser.listeners.get('change')()
  assert.deepEqual(browser.started, [[400, 60], [400, 300]])
  browser.document.visibilityState = 'hidden'
  browser.listeners.get('visibilitychange')()
  assert.equal(browser.elements.desktopAdRail.hidden, true)
  assert.equal(browser.elements.desktopAdStudio.hidden, true)
  assert.deepEqual(browser.stopped, [])
  browser.document.visibilityState = 'visible'
  browser.listeners.get('visibilitychange')()
  browser.ads.setEligible(false, true, 'view-ineligible')
  assert.equal(browser.elements.desktopAdRail.hidden, true)
  assert.equal(browser.ads.diagnostics().slots[0].state, 'view-ineligible')
  browser.ads.setEligible(true, true)
  assert.equal(browser.elements.desktopAdStudio.hidden, false)
  browser.tick(300000)
  assert.deepEqual(browser.started, [[400, 60], [400, 300]])
  browser.ads.setWindowVisible(false)
  assert.deepEqual(browser.stopped, ['dc_400x60_dt_top', 'dc_400x300_dt_right'])
  browser.ads.setWindowVisible(true)
  assert.deepEqual(browser.started, [[400, 60], [400, 300], [400, 60], [400, 300]])
  browser.ads.setEligible(false, false)
  assert.equal(browser.stopped.length, 4)
})

test('real bounds protect against too little width, height or usable content space', () => {
  const browser = launch()
  browser.wideWindow.matches = true
  browser.workspace.width = 390
  browser.ads.setWindowVisible(true)
  browser.ads.setEligible(true, true)
  assert.equal(browser.scripts.length, 0)
  browser.workspace.width = 900
  browser.workspace.height = 299
  browser.listeners.get('resize')()
  browser.sdkReady()
  assert.deepEqual(browser.started, [[400, 60]])
  assert.equal(browser.elements.desktopAdStudio.hidden, true)
  browser.workspace.height = 600
  browser.window.innerHeight = 299
  browser.listeners.get('resize')()
  assert.deepEqual(browser.started, [[400, 60]])
  browser.window.innerHeight = 620
  browser.workspace.viewWidth = 699
  browser.listeners.get('resize')()
  assert.deepEqual(browser.started, [[400, 60]])
  browser.workspace.viewWidth = 700
  browser.listeners.get('resize')()
  assert.deepEqual(browser.started, [[400, 60], [400, 300]])
  browser.listeners.get('pagehide')()
  assert.deepEqual(browser.stopped, ['dc_400x60_dt_top', 'dc_400x300_dt_right'])
})

test('SDK callbacks after navigation and previews outside Overwolf do not create slots', () => {
  const browser = launch()
  browser.ads.setWindowVisible(true)
  browser.ads.setEligible(true, true)
  browser.ads.setEligible(false, true, 'view-ineligible')
  browser.sdkReady()
  assert.deepEqual(browser.started, [])
  browser.ads.setEligible(true, true)
  assert.deepEqual(browser.started, [[400, 60]])

  const preview = launch({ native: false })
  preview.ads.setWindowVisible(true)
  preview.ads.setEligible(true, true)
  assert.equal(preview.scripts.length, 0)

  const qa = launch({ qaReady: false })
  qa.ads.setWindowVisible(true)
  qa.ads.setEligible(true, true)
  assert.equal(qa.scripts.length, 0)
  assert.equal(qa.ads.diagnostics().sdk, 'qa-test-mode-unavailable')
})

test('SDK timeout schedules bounded retries without renders and ignores a retired callback while hidden', () => {
  const browser = launch()
  browser.ads.setWindowVisible(true)
  browser.ads.setEligible(true, true)
  browser.tick(12000)
  assert.equal(browser.scripts[0].removed, true)
  assert.equal(browser.ads.diagnostics().sdk, 'timeout')
  assert.equal(browser.elements.desktopAdRail.hidden, true)
  browser.tick(60000)
  assert.equal(browser.scripts.length, 2)
  browser.scripts[1].onload()
  assert.equal(browser.ads.diagnostics().sdk, 'sdk-unavailable')
  browser.tick(60000)
  assert.equal(browser.scripts.length, 3)
  browser.scripts[2].onerror()
  browser.tick(600000)
  assert.equal(browser.scripts.length, 3)
  assert.equal(browser.timers.size, 0)
  browser.ads.setWindowVisible(false)
  browser.sdkReady(browser.scripts[0])
  assert.deepEqual(browser.started, [])
})

test('slot constructor failure retries only while eligible and stops after three failed attempts', () => {
  const browser = launch({ failures: 4 })
  browser.ads.setWindowVisible(true)
  browser.ads.setEligible(true, true)
  browser.sdkReady()
  assert.equal(browser.ads.diagnostics().slots[0].error, 'constructor-failed')
  browser.ads.setEligible(false, true, 'view-obscured')
  browser.tick(120000)
  assert.equal(browser.attempts.length, 1)
  browser.ads.setEligible(true, true)
  browser.tick(60000)
  assert.equal(browser.attempts.length, 3)
  browser.tick(600000)
  assert.equal(browser.attempts.length, 3)
  assert.equal(browser.timers.size, 0)
  assert.equal(browser.elements.desktopAdRail.hidden, true)
})

test('desktop allows ads only in populated HQ and Contracts with fresh authenticated server state', () => {
  const policy = desktop.slice(desktop.indexOf('  function syncDesktopAdSlot()'), desktop.indexOf('  function setView('))
  const board = { options: [{ id: 'contract' }] }
  const product = { status: 'ONLINE', stale: false, boards: [board], server_features: ['desktop_ads_v1'] }
  const snapshot = { paired: true, product }
  const hidden = { ftue: true, confirmModal: true, offlineBar: true }
  let view = 'hq', modal = false, notice = false, activeMode = 'STANDARD', gameSafe = true, eligible
  const context = vm.createContext({
    PREVIEW: false, busy: false, modalResolve: null, snapshot,
    document: { querySelector: selector => selector === '[data-view].active' ? { dataset: { view } }
      : selector.includes('backdrop') ? modal : notice },
    $: id => id === 'toastRegion' ? { matches: () => !notice } : { hidden: hidden[id] },
    Product: { boardForMode: (_product, mode) => mode === 'STANDARD' ? board : null },
    navigator: { onLine: true },
    isSafeDesktopAdMoment: () => gameSafe,
    window: { DCDesktopAds: { setEligible: value => { eligible = value } } },
  })
  const check = expected => {
    context.activeMode = activeMode
    vm.runInContext(policy + '\nsyncDesktopAdSlot()', context)
    assert.equal(!!eligible, expected)
  }
  check(true)
  view = 'contracts'; check(true)
  activeMode = 'RANKED'; check(false)
  view = 'settings'; check(false)
  view = 'hq'; snapshot.paired = false; check(false)
  snapshot.paired = true; product.server_features = []; check(false)
  product.server_features = ['desktop_ads_v1']; product.stale = true; check(false)
  product.stale = false; gameSafe = false; check(false)
  gameSafe = true; hidden.ftue = false; check(false)
  hidden.ftue = true; modal = true; check(false)
  modal = false; notice = true; check(false)
  notice = false; check(true)
})
