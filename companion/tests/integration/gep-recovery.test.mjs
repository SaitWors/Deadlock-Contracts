import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'

const root = new URL('../../', import.meta.url)
const background = fs.readFileSync(new URL('background.html', root), 'utf8')
const scripts = [...background.matchAll(/<script src="([^"]+)"/g)]
  .map(([, file]) => [file, fs.readFileSync(new URL(file, root), 'utf8')])
const allFeatures = ['gep_internal', 'game_info', 'match_info']

function nativeEvent() {
  const listeners = new Set()
  return {
    listeners,
    addListener: listener => listeners.add(listener),
    removeListener: listener => { assert.equal(listeners.delete(listener), true) },
    emit: data => { for (const listener of [...listeners]) listener(data) },
  }
}

function matchInfo(matchId, { kills = 2, phase = 'GameInProgress' } = {}) {
  return {
    success: true,
    res: {
      'game_info ': { 'phase ': phase, 'game_mode ': '{"game_mode":"Normal","match_mode":"Ranked"}' },
      'match_info ': { 'match_id ': String(matchId), 'roster_11 ': JSON.stringify({ is_local: true, kills, team_name: 'SAPPHIRE' }) },
    },
  }
}

function harness({ features = allFeatures, info = matchInfo(101), offline = false } = {}) {
  let time = Date.parse('2026-01-01T00:00:00Z')
  let timerId = 0
  const timers = new Map()
  const values = new Map()
  const requests = { registrations: 0, info: 0, network: 0 }
  const replies = { features, info, blockInfo: false, blockedInfo: [] }
  const events = {
    onInfoUpdates2: nativeEvent(), onNewEvents: nativeEvent(), onError: nativeEvent(),
    setRequiredFeatures: (required, callback) => {
      assert.deepEqual([...required], allFeatures)
      requests.registrations += 1
      callback({ success: true, supportedFeatures: replies.features })
    },
    getInfo: callback => {
      requests.info += 1
      if (replies.blockInfo) replies.blockedInfo.push(callback)
      else callback(replies.info)
    },
  }
  const addInfoListener = events.onInfoUpdates2.addListener
  events.onInfoUpdates2.addListener = listener => {
    addInfoListener(listener)
    if (replies.replay) listener(replies.replay)
  }
  class Clock extends Date {
    constructor(...args) { super(...(args.length ? args : [time])) }
    static now() { return time }
  }
  const context = vm.createContext({
    Date: Clock, URL, addEventListener() {}, document: { getElementById: () => null },
    navigator: { onLine: !offline },
    setTimeout: (callback, delay = 0) => { timers.set(++timerId, { callback, at: time + delay }); return timerId },
    clearTimeout: id => timers.delete(id),
    fetch: async url => {
      assert.match(url, /^https:\/\/game-events-status\.overwolf\.com\//)
      requests.network += 1
      return { ok: true, json: async () => ({ state: 1 }) }
    },
    localStorage: {
      getItem: key => values.get(key) ?? null,
      setItem: (key, value) => values.set(key, value),
      removeItem: key => values.delete(key),
    },
    overwolf: { version: '0.311.0.6', games: { events } },
  })
  context.window = context
  for (const [file, source] of scripts) vm.runInContext(source, context, { filename: file })
  const run = script => vm.runInContext(script, context)
  const settle = () => new Promise(resolve => setImmediate(resolve))
  const start = async processId => {
    run(`handleRunningGameInfo({ isRunning: true, classId: 24482, processId: ${processId} })`)
    await settle()
  }
  async function advance(ms) {
    time += ms
    for (const [id, timer] of [...timers]) {
      if (timer.at > time || !timers.delete(id)) continue
      timer.callback()
    }
    await settle()
  }
  return { run, events, requests, replies, start, settle, advance, api: context.dcCompanion }
}

test('one debounced GEP recovery checks the snapshot and rebinds its own listeners', async () => {
  const app = harness()
  await app.start(1)
  const oldInfo = [...app.events.onInfoUpdates2.listeners][0]
  const sessionId = app.api.getSnapshot().lifecycle.session.session_id
  app.events.onError.emit({ reason: 'transient' })
  app.events.onError.emit({ reason: 'repeated' })
  await app.run('inspectGepHealth()')
  assert.notEqual(app.run('gepRecovery.timer'), null)
  assert.equal(app.requests.registrations, 1)
  assert.equal(app.api.getSnapshot().health.gep.status, 'DEGRADED')
  await app.advance(6000)
  assert.equal(app.requests.registrations, 1)
  assert.equal(app.requests.info, 2)
  assert.equal(app.requests.network, 1)
  assert.equal(app.events.onInfoUpdates2.listeners.size, 1)
  assert.equal(app.events.onNewEvents.listeners.size, 1)
  assert.equal(app.events.onError.listeners.size, 1)
  assert.equal(app.events.onInfoUpdates2.listeners.has(oldInfo), false)
  oldInfo({ feature: 'match_info', key: 'roster_11', value: { is_local: true, kills: 12 } })
  assert.equal(app.api.getSnapshot().evidence.kills, 2)
  assert.equal(app.api.getSnapshot().lifecycle.session.session_id, sessionId)
})

test('a silent live match rearms once and a resumed clock cancels the next retry offline', async () => {
  const app = harness({ offline: true })
  await app.start(1)
  await app.advance(30000)
  await Promise.all([app.run('inspectGepHealth()'), app.run('inspectGepHealth()')])
  assert.equal(app.run('gepRecovery.cause'), 'GEP_EVENT_SILENCE')
  await app.advance(6000)
  assert.equal(app.requests.registrations, 2)
  assert.equal(app.requests.network, 0)
  app.events.onNewEvents.emit({ events: [{ name: 'match_clock ', data: '10:00' }] })
  assert.equal(app.api.getSnapshot().match_clock_s, 600)
  assert.equal(app.api.getSnapshot().health.gep.status, 'LIVE')
  await app.advance(10000)
  assert.equal(app.requests.registrations, 2)
  assert.equal(app.api.getSnapshot().queue.items, 0)
})

test('a paused match and a menu do not recover for silence', async () => {
  const app = harness()
  await app.start(1)
  for (const phase of ['Paused', 'Init']) {
    app.replies.info = matchInfo(101, { phase })
    app.events.onInfoUpdates2.emit({ feature: 'game_info', key: 'phase ', value: phase })
    await app.advance(45000)
    await app.run('inspectGepHealth()')
    assert.equal(app.run('gepRecovery.timer'), null)
    assert.equal(app.requests.registrations, 1)
  }
})

test('empty or partial supported feature lists remain partial until bounded recovery succeeds', async () => {
  const app = harness({ features: [] })
  await app.start(1)
  assert.deepEqual([...app.api.getSnapshot().features], [])
  assert.equal(app.requests.info, 0)
  app.replies.features = ['game_info']
  await app.advance(6000)
  assert.deepEqual([...app.api.getSnapshot().features], ['game_info'])
  assert.equal(app.requests.info, 0)
  await app.advance(11000)
  await app.advance(21000)
  assert.equal(app.requests.registrations, 4)
  assert.equal(app.api.getSnapshot().health.gep.status, 'DEGRADED')
  await app.advance(120000)
  await app.run('inspectGepHealth()')
  assert.equal(app.requests.registrations, 4)
  assert.equal(app.run('gepRecovery.timer'), null)
  app.replies.features = allFeatures
  app.api.retryGep()
  await app.settle()
  assert.equal(app.requests.registrations, 5)
  assert.deepEqual([...app.api.getSnapshot().features], allFeatures)
})

test('stale callback and listeners from a stopped game cannot modify the next game', async () => {
  const app = harness()
  await app.start(1)
  const oldInfo = [...app.events.onInfoUpdates2.listeners][0]
  app.replies.blockInfo = true
  const stale = app.run('getInfoSnapshot()')
  const rejected = assert.rejects(stale, { code: 'GEP_GAME_CHANGED' })
  app.run('handleRunningGameInfo(null)')
  await rejected
  assert.equal(app.events.onInfoUpdates2.listeners.size, 0)
  app.replies.blockInfo = false
  app.replies.info = matchInfo(202, { kills: 4 })
  await app.start(2)
  app.replies.blockedInfo[0](matchInfo(101, { kills: 12 }))
  oldInfo({ feature: 'match_info', key: 'roster_11', value: { is_local: true, kills: 17 } })
  assert.equal(app.api.getSnapshot().match_id, 202)
  assert.equal(app.api.getSnapshot().evidence.kills, 4)
  assert.equal(app.api.getSnapshot().queue.items, 0)
})

test('keyed and nested whitespace fields use exact names before aliases and reject wrong-match evidence', async () => {
  const app = harness()
  await app.start(1)
  const id = app.api.getSnapshot().lifecycle.session.session_id
  app.events.onInfoUpdates2.emit({ category: 'match_info ', feature: 'roster', key: 'roster_11 ', value: { is_local: true, kills: 5 } })
  app.events.onInfoUpdates2.emit({ feature: 'match_info ', key: 'roster_other ', value: { is_local: true, kills: 90 } })
  const conflicting = matchInfo(101, { kills: 100, phase: 'PostGame' })
  conflicting.res['match_info '].match_id = '202'
  conflicting.res['match_info ']['match_outcome '] = 'AMBER'
  app.replies.info = conflicting
  await app.run('inspectGepHealth()')
  assert.equal(app.api.getSnapshot().match_id, 101)
  assert.equal(app.api.getSnapshot().phase, 'GameInProgress')
  assert.equal(app.api.getSnapshot().evidence.kills, 5)
  assert.equal(app.api.getSnapshot().result_label, '—')
  assert.equal(app.api.getSnapshot().lifecycle.session.session_id, id)
  assert.equal(app.api.getSnapshot().lifecycle.terminal_candidate, null)
  assert.equal(app.api.getSnapshot().queue.items, 0)
  assert.equal(app.run('gepRecovery.cause'), 'GEP_SNAPSHOT_MATCH_MISMATCH')
})

test('padded history, outcome, match id and roster remain valid in both Native callback shapes', async () => {
  const data = matchInfo(101)
  data.res['game_info ']['match_history '] = '[{"match_id":"99"}]'
  data.res['match_info ']['match_outcome '] = 'SAPPHIRE'
  data.res['match_info ']['roster '] = '{"is_local":true,"kills":7,"team_name":"SAPPHIRE"}'
  const app = harness({ info: data })
  await app.start(1)
  assert.equal(app.api.getSnapshot().match_id, 101)
  assert.equal(app.api.getSnapshot().evidence.kills, 7)
  assert.equal(app.api.getSnapshot().result_label, 'VICTORY')
  assert.equal(app.run('state.matchHistory[0].match_id'), '99')
  assert.equal(app.run('state.matchOutcomeEventAt'), null)
  const info = app.events.onInfoUpdates2
  info.emit({ feature: 'game_info ', key: 'match_history ', value: '[{"match_id":"100"}]' })
  info.emit({ feature: 'match_info ', key: 'match_id ', value: '101' })
  info.emit({ feature: 'match_info ', key: 'roster ', value: { is_local: true, kills: 9, team_name: 'SAPPHIRE' } })
  info.emit({ feature: 'match_info ', key: 'match_outcome ', value: 'AMBER' })
  assert.equal(app.run('state.matchHistory[0].match_id'), '100')
  assert.equal(app.api.getSnapshot().evidence.kills, 9)
  assert.equal(app.api.getSnapshot().result_label, 'DEFEAT')
  assert.equal(app.run('state.matchOutcomeEventMatchId'), 101)
  assert.equal(app.api.getSnapshot().lifecycle.terminal_candidate, null)
})

test('a subscription replay of PostGame cannot manufacture a terminal event', async () => {
  const app = harness()
  await app.start(1)
  app.events.onNewEvents.emit({ events: [{ name: 'match_clock', data: '10:00' }] })
  app.replies.replay = { feature: 'game_info', info: matchInfo(101, { phase: 'PostGame' }).res }
  app.events.onError.emit({ reason: 'transient' })
  await app.advance(6000)
  assert.equal(app.api.getSnapshot().phase, 'PostGame')
  assert.equal(app.api.getSnapshot().lifecycle.state, 'MATCH_CONFIRMED')
  assert.equal(app.api.getSnapshot().lifecycle.terminal_candidate, null)
  assert.equal(app.api.getSnapshot().queue.items, 0)
})

test('Street Brawl recovery after a pause does not count the same round twice', async () => {
  const data = matchInfo(101, { kills: 5 })
  data.res['game_info ']['game_mode '] = '{"game_mode":"StreetBrawl","match_mode":"Unranked"}'
  const app = harness({ info: data })
  await app.start(1)
  assert.equal(app.api.getSnapshot().mode_display, 'STREET_BRAWL')
  const round = app.api.getSnapshot().street_brawl_round_epoch
  app.events.onInfoUpdates2.emit({ feature: 'game_info', key: 'phase', value: 'Paused' })
  app.events.onError.emit({ reason: 'transient' })
  await app.advance(6000)
  assert.equal(app.api.getSnapshot().phase, 'GameInProgress')
  assert.equal(app.api.getSnapshot().street_brawl_round_epoch, round)
  assert.equal(app.api.getSnapshot().evidence.kills, 5)
  assert.equal(app.api.getSnapshot().lifecycle.terminal_candidate, null)
})

test('same-match recovery reuses an acknowledged attempt without consuming a second one', async () => {
  const data = matchInfo(101)
  data.res['game_info ']['steam_id '] = '76561198000000000'
  const app = harness({ info: data })
  await app.start(1)
  const sessionId = app.api.getSnapshot().lifecycle.session.session_id
  app.run(`
    state.token = 'test-device-token'
    state.gepSettlement = GepSettlement.applyStartResponse(state.gepSettlement, {
      session_id: ${JSON.stringify(sessionId)}, status: 'ISSUED_ACTIVE', eligible: true,
      match_id: 101, lease_id: 'existing-lease', attempt_nonce: 'existing-attempt',
    }, { sessionId: ${JSON.stringify(sessionId)} })
  `)
  app.events.onError.emit({ reason: 'transient' })
  await app.advance(6000)
  assert.equal(app.requests.network, 1)
  assert.equal(app.api.getSnapshot().lifecycle.session.session_id, sessionId)
  assert.equal(app.run('state.gepSettlement.current.lease_id'), 'existing-lease')
  assert.equal(app.api.getSnapshot().lifecycle.terminal_candidate, null)
  assert.equal(app.api.getSnapshot().queue.items, 0)
})
