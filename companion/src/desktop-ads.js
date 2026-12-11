(() => {
  const SDK_URL = 'https://content.overwolf.com/libs/ads/latest/owads.min.js'
  const RETRY_MS = 60000
  const MAX_ATTEMPTS = 3
  const WIDTH = 400
  const MIN_VIEW_WIDTH = 700
  const wideWindow = window.matchMedia('(min-width: 1440px)')
  const slots = [
    { rail: 'desktopAdRail', container: 'desktopAdContainer', id: 'dc_400x60_dt_top', height: 60 },
    { rail: 'desktopAdStudio', container: 'desktopStudioContainer', id: 'dc_400x300_dt_right', height: 300, wide: true },
  ].map(slot => ({ ...slot, attempts: 0, retryAt: 0, state: 'unused' }))
  let eligible = false
  let configured = false
  let eligibilityReason = 'unconfigured'
  let nativeWindowVisible = false
  let sdkRequest = null
  let sdkAttempts = 0
  let sdkRetryAt = 0
  let sdkError = null
  let lastSdkAttemptAt = null
  let retryTimer = null
  let disposed = false

  const get = id => document.getElementById(id)

  function hideSlot(slot, reason) {
    const rail = get(slot.rail)
    const container = get(slot.container)
    if (container) container.hidden = true
    if (rail) rail.hidden = true
    slot.state = reason
  }

  function stopSlot(slot, reason = 'disabled') {
    hideSlot(slot, reason)
    if (!slot.ad) return
    try { slot.ad.shutdown() } catch (error) { console.warn('Overwolf ad shutdown failed', error) }
    slot.ad = null
    get(slot.container)?.replaceChildren()
  }

  function fits(parent, child) {
    return child.left >= parent.left && child.top >= parent.top
      && child.right <= parent.right && child.bottom <= parent.bottom
  }

  function fitSlot(slot) {
    const rail = get(slot.rail)
    const container = get(slot.container)
    const workspace = rail?.parentElement
    if (!rail || !container || !workspace) return false

    rail.hidden = false
    container.hidden = false
    const bounds = container.getBoundingClientRect()
    return bounds.width === WIDTH && bounds.height === slot.height
      && fits({ left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight }, bounds)
      && fits(rail.getBoundingClientRect(), bounds) && fits(workspace.getBoundingClientRect(), bounds)
      && (!slot.wide || (workspace.querySelector('.view.active')?.clientWidth || 0) >= MIN_VIEW_WIDTH)
  }

  function arrangeSlots(now) {
    const visible = eligible && document.visibilityState === 'visible'
    let nextRetry = Infinity
    let needsSdk = false
    for (const slot of slots) {
      if (!configured || !nativeWindowVisible) {
        stopSlot(slot, configured ? 'window-hidden' : 'disabled')
        continue
      }
      if (!visible || (slot.wide && !wideWindow.matches)) {
        const reason = !eligible ? eligibilityReason : !visible ? 'window-hidden' : 'narrow-window'
        hideSlot(slot, reason)
        continue
      }
      if (slot.attempts >= MAX_ATTEMPTS) {
        hideSlot(slot, 'slot-failed')
        continue
      }
      if (now < slot.retryAt) {
        hideSlot(slot, 'slot-retry')
        nextRetry = Math.min(nextRetry, slot.retryAt)
        continue
      }
      if (!fitSlot(slot)) {
        hideSlot(slot, 'insufficient-space')
        continue
      }
      if (slot.ad) {
        slot.state = 'visible'
        continue
      }
      if (typeof window.OwAd !== 'function') {
        needsSdk = true
        hideSlot(slot, 'waiting-sdk')
        continue
      }

      slot.lastAttemptAt = new Date(now).toISOString()
      const container = get(slot.container)
      try {
        slot.ad = new window.OwAd(container, {
          size: { width: WIDTH, height: slot.height },
          containerId: slot.id,
        })
        slot.attempts = 0
        slot.retryAt = 0
        slot.error = null
        slot.state = 'visible'
      } catch (error) {
        slot.attempts += 1
        slot.error = 'constructor-failed'
        container.replaceChildren()
        if (slot.attempts < MAX_ATTEMPTS) {
          slot.retryAt = now + RETRY_MS
          nextRetry = Math.min(nextRetry, slot.retryAt)
        }
        hideSlot(slot, 'slot-failed')
        console.warn('Overwolf ad slot unavailable', error)
      }
    }
    if (needsSdk && !sdkRequest && sdkAttempts < MAX_ATTEMPTS) {
      if (now >= sdkRetryAt) loadSdk(now)
      else nextRetry = Math.min(nextRetry, sdkRetryAt)
    }
    return nextRetry
  }

  function syncSlots() {
    clearTimeout(retryTimer)
    retryTimer = null
    if (disposed) return
    const nextRetry = arrangeSlots(Date.now())
    if (Number.isFinite(nextRetry)) retryTimer = setTimeout(syncSlots, Math.max(0, nextRetry - Date.now()))
  }

  function loadSdk(now) {
    const script = document.createElement('script')
    sdkAttempts += 1
    lastSdkAttemptAt = new Date(now).toISOString()
    script.src = SDK_URL
    script.async = true
    const timeout = setTimeout(() => failed('timeout'), 12000)
    sdkRequest = { script, timeout }
    function failed(reason) {
      if (sdkRequest?.script !== script) return
      clearTimeout(timeout)
      sdkRequest = null
      sdkError = reason
      sdkRetryAt = Date.now() + RETRY_MS
      script.remove()
      console.warn('Overwolf Ads SDK unavailable', reason)
      syncSlots()
    }
    script.onerror = () => failed('load-error')
    script.onload = () => {
      if (sdkRequest?.script !== script) return
      if (typeof window.OwAd !== 'function') return failed('sdk-unavailable')
      clearTimeout(timeout)
      sdkRequest = null
      sdkError = null
      syncSlots()
    }
    document.head.appendChild(script)
  }

  document.addEventListener('visibilitychange', syncSlots)
  window.addEventListener('resize', syncSlots)
  wideWindow.addEventListener('change', syncSlots)
  window.addEventListener('pagehide', () => {
    disposed = true
    clearTimeout(retryTimer)
    if (sdkRequest) {
      clearTimeout(sdkRequest.timeout)
      sdkRequest.script.remove()
      sdkRequest = null
    }
    for (const slot of slots) stopSlot(slot)
  })
  window.addEventListener('pageshow', event => {
    if (!event.persisted) return
    disposed = false
    syncSlots()
  })
  window.DCDesktopAds = {
    setEligible(canDisplay, enabled, reason) {
      const native = typeof overwolf !== 'undefined' && window.DCAdsQaReady !== false
      const nextEligible = native && canDisplay
      const nextConfigured = native && enabled
      const nextReason = reason || 'ineligible'
      if (eligible === nextEligible && configured === nextConfigured && eligibilityReason === nextReason) return
      eligible = nextEligible
      configured = nextConfigured
      eligibilityReason = nextReason
      syncSlots()
    },
    setWindowVisible(visible) {
      nativeWindowVisible = visible
      syncSlots()
    },
    diagnostics() {
      return {
        sdk: window.DCAdsQaReady === false ? 'qa-test-mode-unavailable'
          : typeof window.OwAd === 'function' ? 'ready' : sdkRequest ? 'loading' : sdkError || 'idle',
        sdkAttempts,
        lastSdkAttemptAt,
        slots: slots.map(({ id, state, error, lastAttemptAt }) => ({ id, state, error, lastAttemptAt })),
      }
    },
  }
})()
