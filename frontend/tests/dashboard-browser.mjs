// After pnpm build, run node tests/dashboard-browser.mjs [dist directory].
// As with pack-reveal-browser.mjs, Playwright may be installed separately.
import assert from "node:assert/strict"
import { createRequire } from "node:module"
import { resolve } from "node:path"
import { auxiliaryResponse, boardsPayload, session } from "./contract-board-fixtures.mjs"

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PACK_REVEAL_PLAYWRIGHT || "playwright")
const dist = resolve(process.argv[2] || "dist")
const browser = await chromium.launch({ executablePath: process.env.PACK_REVEAL_CHROMIUM })

function layoutIssues() {
  const issues = []
  const rect = (selector) => document.querySelector(selector).getBoundingClientRect()
  const sidebar = rect(".ns-sidebar")
  for (const selector of [".bureau-header", ".dc-app-shell-topnav"]) {
    if (Math.abs(rect(selector).left - sidebar.width) > 1) issues.push(selector + " offset")
  }
  const label = document.querySelector(".dc-motion-reroll span")
  if (label.scrollWidth > label.clientWidth + 1) issues.push("refresh label clipped")
  const controls = document.querySelectorAll(
    ".bureau-header-inner button, .dc-mobile-bottom-nav button, .dc-motion-reroll button",
  )
  for (const button of controls) {
    const box = button.getBoundingClientRect()
    if (!box.width || !box.height) continue
    const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)
    if (!button.contains(hit) || box.left < 0 || box.right > document.documentElement.clientWidth)
      issues.push(button.className + " unreachable")
  }
  return issues
}

try {
  for (const language of ["ru", "en"]) {
    const page = await browser.newPage({ reducedMotion: "reduce", locale: language })
    const errors = []
    page.on("pageerror", (error) => errors.push(error.message))
    // Intercept the entire origin so this test never opens Steam or a live account.
    await page.route("**/*", (route) => {
      const { origin, pathname, search } = new URL(route.request().url())
      if (origin !== "https://qa.invalid") return route.abort()
      if (pathname === "/") return route.fulfill({ path: resolve(dist, "index.html") })
      if (pathname.startsWith("/static/"))
        return route.fulfill({ path: resolve(dist, pathname.slice(8)) })
      let json
      if (pathname === "/api/me") {
        json = {
          ...session,
          user: {
            ...session.user,
            locale: language,
            display_name: "Player with a very long Steam name",
          },
        }
      } else if (pathname === "/api/boards/today") json = boardsPayload()
      else if (pathname === "/api/foundation/overview")
        json = {
          completed_cases: 0,
          weekly: [],
          collection: { items: 0, designs: 0 },
          souls: { balance: 12345678, features: {} },
        }
      else if (pathname === "/api/public/winter") json = { event: null }
      else if (pathname === "/api/archive/daily-pack") json = { available: false, pack: null }
      else if (pathname === "/api/archive/meta") json = { heroes: [], ranks: [] }
      else if (pathname.startsWith("/api/archive/")) json = { items: [], total: 0 }
      else if (pathname.startsWith("/api/foundation/")) json = { card: null }
      else json = auxiliaryResponse(pathname + search)
      return route.fulfill({ json })
    })
    await page.goto("https://qa.invalid/#quests")
    const first = page.locator(".dc-motion-contract-card").first()
    await first.waitFor()
    await page.locator(".souls-chip").waitFor()
    await page.evaluate(() => document.fonts.ready)
    for (const width of [320, 360, 390, 600, 768, 900, 901, 1024, 1199, 1200, 1440]) {
      await page.setViewportSize({ width, height: 850 })
      assert.deepEqual(await page.evaluate(layoutIssues), [], language + " at " + width)
    }
    await page.setViewportSize({ width: 320, height: 740 })
    const toggle = page.locator(".bureau-menu-toggle")
    await toggle.click()
    await page.locator(".bureau-mobile-nav .dc-language-switch").waitFor()
    await page.keyboard.press("Escape")
    assert.equal(await toggle.getAttribute("aria-expanded"), "false")
    await first.click()
    const heights = await page
      .locator(".dc-motion-selection-actions > button")
      .evaluateAll((buttons) => buttons.map((button) => button.getBoundingClientRect().height))
    assert.equal(heights.length, 2)
    assert.equal(heights[0], heights[1], "Reset and sign buttons must align")
    await page.locator(".dc-motion-lock").click()
    await page.locator(".signing-dialog[open]").waitFor()
    await page.keyboard.press("Escape")
    await page.locator(".signing-dialog[open]").waitFor({ state: "hidden" })
    await page
      .locator(".dc-mobile-bottom-nav")
      .getByRole("button", { name: language === "ru" ? "Конверт" : "Daily pack" })
      .click()
    const artwork = page.locator(".ritual-pack-art")
    await artwork.waitFor()
    for (const width of [320, 768, 1280]) {
      await page.setViewportSize({ width, height: 850 })
      assert.ok(
        await artwork.evaluate((art) => {
          const box = art.getBoundingClientRect()
          const panel = art.parentElement.getBoundingClientRect()
          return (
            box.left >= panel.left &&
            box.right <= panel.right &&
            art.querySelector("span").getBoundingClientRect().bottom <
              art.querySelector("i").getBoundingClientRect().top
          )
        }),
        "Daily pack artwork should fit its panel and clear the stamp at " + width,
      )
    }
    assert.deepEqual(errors, [])
    await page.close()
  }
} finally {
  await browser.close()
}
