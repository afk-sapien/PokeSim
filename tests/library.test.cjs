const assert = require('node:assert/strict')
const fs = require('node:fs')
const test = require('node:test')
const vm = require('node:vm')
const crypto = require('node:crypto').webcrypto
const html = fs.readFileSync('pokesim/web/static/library.html', 'utf8')
// The page's own scripts, in the order it loads them.
const source = [...html.matchAll(/<script src="\/static\/(library[\w-]*\.js)/g)]
  .map(([, name]) => fs.readFileSync(`pokesim/web/static/${name}`, 'utf8')).join(';\n')
const settle = async () => {
  for (const tick of [1, 2, 3, 4]) await new Promise(resolve => setImmediate(resolve))
}

function slot(version, romId = '', extra = {}) {
  const johto = ['gold', 'silver', 'crystal'].includes(version)
  return {version, title: `Pokémon ${version[0].toUpperCase()}${version.slice(1)}`, generation: johto ? 2 : 1, supported: true,
    starters: johto ? ['chikorita', 'cyndaquil', 'totodile'] : version === 'yellow' ? ['pikachu'] : ['bulbasaur', 'charmander', 'squirtle'], installed: Boolean(romId),
    adventures: [], rom: romId ? {id: romId, sha1: 'a'.repeat(40), short_hash: 'aaaaaaaa', size: 1048576, added_at: 1700000000, file_missing: false} : null, ...extra}
}
const SHELF = ['red', 'blue', 'yellow', 'gold', 'silver', 'crystal']

function library(options = {}) {
  const elements = new Map()
  const calls = []
  let poll
  const listeners = {}
  const clicks = []
  const element = selector => {
    if (!elements.has(selector)) elements.set(selector, {
      hidden: selector === '#workspace', value: '', checked: false, files: [], dataset: {}, textContent: '',
      innerHTML: '', classList: {toggle() {}}, setAttribute() {}, toggleAttribute() {}, hasAttribute: () => false, click() {},
      querySelectorAll: () => [], querySelector: () => null, insertAdjacentHTML() {},
      focus() {}, showModal() { this.open = true }, close() { this.open = false }, reset() {},
    })
    return elements.get(selector)
  }
  const location = {hash: options.hash || '', pathname: '/', search: options.search || '', replace() {}}
  const context = vm.createContext({
    document: {body: {dataset: {page: options.page || 'library', adventure: options.adventure || ''}}, querySelector: element,
      // Controls that need rights, as the real page lists them, when a test names them.
      querySelectorAll: selector => selector.endsWith('[data-owner]') ? (options.ownerControls || []).map(element)
        : selector === '[data-admin-hint]' ? ['#empty-add-cartridge', '#create-add-cartridge'].map(element) : [],
      addEventListener(name, callback) {
      listeners[name] = callback
      if (name === 'click') clicks.push(callback)
    }, hidden: false},
    setTimeout: callback => setImmediate(callback),
    location, history: {replaceState(_, __, path) { calls.push({path: 'history', next: path})
      location.hash = '' }, pushState(_, __, path) { calls.push({path: 'history', next: path})
      location.search = new URL(path, 'http://library').search }}, addEventListener() {}, crypto, Uint8Array, URLSearchParams, setInterval(callback) { poll = callback },
    fetch: async (path, opts = {}) => {
      calls.push({path, options: opts})
      if (options.respond) {
        const override = options.respond(path, opts)
        if (override) return override
      }
      const data = path === '/api/v1/session' ? {csrf_token: 'csrf', role: 'owner'}
        : path === '/api/v1/assets' ? {roms: [{id: 'rom', version: 'red'}]}
        : path === '/api/v1/cartridges' ? {slots: options.slots || [slot('red', 'rom')], supported: 'Red, Blue, Yellow, Gold, Silver or Crystal'}
        : path === '/api/v1/adventures' && opts.method === 'POST' ? {id: 'a'.repeat(32)}
        : {adventures: []}
      return {ok: true, json: async () => data}
    },
  })
  vm.runInContext(source, context)
  return {element, calls, context, poll, clicks, listeners, click(action, id) { listeners.click({target: {closest: () => ({dataset: {action, id}})}}) }}
}

test('library opens automatically with a GET session and never submits fragment credentials', async () => {
  const view = library({hash: '#token=secret-owner'})
  await settle()
  assert.equal(view.calls[0].path, '/api/v1/session')
  assert.equal(view.calls[0].options.method, undefined)
  assert.equal(view.calls.some(call => call.options?.body?.includes('secret-owner')), false)
  assert.equal(view.element('#workspace').hidden, false)
  assert.equal(view.element('#status').textContent, 'Connected')
  assert.doesNotMatch(fs.readFileSync('pokesim/web/static/library.html', 'utf8'), /owner.key|sign.in/i)
})

test('create can reuse a ROM without starting and sends a stable-format idempotency key', async () => {
  const view = library()
  await settle()
  view.element('#new-name').value = 'Second Red'
  await view.element('#new-adventure').onclick()
  await settle()
  view.element('#starter').value = 'charmander'
  view.element('#start-created').checked = false
  view.element('#create-form').onsubmit({preventDefault() {}})
  await settle()
  const request = view.calls.find(call => call.path === '/api/v1/adventures' && call.options.method === 'POST')
  const payload = JSON.parse(request.options.body)
  assert.equal(payload.name, 'Second Red')
  assert.match(payload.request_id, /^[a-f0-9]{32}$/)
  assert.equal(request.options.headers['X-PokeSim-CSRF'], 'csrf')
  assert.equal(view.calls.some(call => call.path.endsWith('/start')), false)
})

test('adventure cards show the hours played and CPU and memory, and no other reading', async () => {
  const collection = {registered: 219, dex_total: 251, league_wins: 3}
  const waiting = 'Will stop after the pending trade is resolved'
  const games = [
    // An adventure stored by an older version still has the lines the card no longer shows.
    {id: 'a'.repeat(32), name: 'Gold', version: 'gold', state: 'running',
      summary: {activity: 'Route 24', league_rewards: {wins: 3}, recent_activity: [{time: 1790700000, message: 'Route 24'}],
        collection: {...collection, played_hours: 9412, played_at_least: false}}},
    // A stopped adventure keeps the last hours its worker read, and a lower bound says so.
    {id: 'b'.repeat(32), name: 'Red', version: 'red', state: 'stopped',
      summary: {message: waiting, collection: {...collection, played_hours: 1234, played_at_least: true}}},
    {id: 'c'.repeat(32), name: 'Blue', version: 'blue', state: 'running', summary: {collection: {...collection, played_hours: 1}}},
    // No reading yet, so the hours are a dash. The one message a running card can carry stays.
    {id: 'd'.repeat(32), name: 'Yellow', version: 'yellow', state: 'running', summary: {message: waiting, collection}},
  ]
  const view = library({respond: path => path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: games})} : null})
  const cards = []
  view.element('#adventure-list').insertAdjacentHTML = (_, html) => { cards.push(html) }
  await settle()
  const hours = html => html.match(/<div class="card-played"><dt class="micro"><span title="Hours played">Hours<span class="vh"> played<\/span><\/span><\/dt><dd class="readout">([^<]*)<\/dd>/)?.[1]
  assert.deepEqual(cards.map(hours), ['9,412', '1,234+', '1', '—'])
  // A message covers part of the picture, so the readings below it stay where they are.
  assert.match(cards[3], new RegExp(`<div class="card-message"><p class="card-note">${waiting}</p></div></div><div class="card-body">`))
  assert.doesNotMatch(cards[1], new RegExp(waiting))
  assert.doesNotMatch(cards.join(''), /Recent activity|Route 24|registered|League win|Adventure in progress|waiting here/)
  // Speed, CPU and memory follow the hours on a running card and a stopped one alike. Speed has no full mark, so no meter.
  for (const html of cards) {
    assert.deepEqual([...html.matchAll(/data-(usage|meter)="(\w+)"/g)].map(match => `${match[1]} ${match[2]}`),
      ['usage speed', 'usage cpu', 'meter cpu', 'usage memory', 'meter memory'])
    assert.match(html, /<span title="Measured speed: game seconds played per real second\. The speed limit is in Settings\.">Speed<\/span>/)
  }
  assert.doesNotMatch(cards.join(''), /card-technical|<details/)
})

test('a card opens by its name and shows its actions as labelled icon buttons, with no Stats, More or Delete', async () => {
  const games = [
    {id: 'a'.repeat(32), name: 'Gold', version: 'gold', state: 'running', summary: {}},
    {id: 'b'.repeat(32), name: 'Red', version: 'red', state: 'stopped', desired_state: 'stopped', summary: {}},
    {id: 'c'.repeat(32), name: 'Lost', version: 'blue', state: 'failed', desired_state: 'running', summary: {}},
    {id: 'd'.repeat(32), name: 'Early', version: 'blue', state: 'starting', desired_state: 'running', summary: {}},
    {id: 'e'.repeat(32), name: 'Late', version: 'blue', state: 'stopping', desired_state: 'stopped', summary: {}},
  ]
  const view = library({respond: path => path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: games})} : null})
  const cards = []
  view.element('#adventure-list').insertAdjacentHTML = (_, html) => { cards.push(html) }
  await settle()
  const all = cards.join('')
  // One link, on the name, opens the adventure: the live view or the status page of a stopped one.
  for (const [index, game] of games.entries()) {
    assert.match(cards[index], new RegExp(`<h2 id="card-name-${game.id}"><a class="card-link" href="/games/${game.id}/"><span class="card-name" title="${game.name}">${game.name}</span></a></h2>`))
    assert.equal(cards[index].match(/<a /g).length, 1)
  }
  assert.doesNotMatch(all, /card-stats|>Stats<|card-more|role="menu|More actions|Open adventure|View adventure|data-action="delete"/)
  // The same four icon buttons in the same order in every state, each named and with a tooltip.
  // Only the first one changes: Stop, Start or Retry, each with its own icon.
  const first = [['stop', 'Stop'], ['start', 'Start'], ['start', 'Retry'], ['stop', 'Stop'], ['stop', 'Stop']]
  const icons = []
  for (const [index, game] of games.entries()) {
    const actions = [...cards[index].matchAll(/<button [^>]*class="key card-icon[^"]*" data-action="([\w-]+)"[^>]*aria-label="([^"]+)"[^>]*title="([^"]+)"[^>]*><svg[^>]*aria-hidden="true">(.*?)<\/svg><\/button>/g)]
    const [action, label] = first[index]
    assert.deepEqual(actions.map(match => match[1]), [action, 'download-save', 'archive', 'settings'])
    assert.deepEqual(actions.map(match => match[2]), [`${label} ${game.name}`, `Download save for ${game.name}`, `Archive ${game.name}`, `Settings for ${game.name}`])
    for (const match of actions) assert.ok(match[3].length > 2)
    icons.push(actions[0][4])
    assert.equal(cards[index].match(/<button /g).length, 4)
    assert.doesNotMatch(cards[index], /key--primary/)
    // While it starts or stops, the four stay in place and none can be used.
    assert.equal((cards[index].match(/<button [^>]*disabled data-blocked/g) || []).length, index > 2 ? 4 : 0)
  }
  assert.equal(new Set(icons.slice(0, 3)).size, 3)
})

test('the Archived view, chosen in the address, lists only archived adventures with Restore and Delete', async () => {
  const games = [
    {id: 'a'.repeat(32), name: 'Gold', version: 'gold', state: 'running', summary: {}},
    {id: 'b'.repeat(32), name: 'Shelved', version: 'red', state: 'stopped', desired_state: 'stopped', archived: true, summary: {}},
    // A deletion that did not finish stays archived, so its retry is here.
    {id: 'c'.repeat(32), name: 'Halfway', version: 'blue', state: 'deleting', desired_state: 'stopped', archived: true, summary: {}},
  ]
  const respond = path => path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: games})} : null
  const archived = library({search: '?view=archived', respond})
  const cards = []
  archived.element('#adventure-list').insertAdjacentHTML = (_, html) => { cards.push(html) }
  await settle()
  assert.equal(cards.length, 2)
  assert.match(cards[0], /data-adventure-id="b{32}"/)
  assert.match(cards[0], /class="key key--primary" data-action="restore"[^>]*>Restore</)
  assert.match(cards[0], /data-action="delete"[^>]*aria-label="Delete Shelved"[^>]*>Delete</)
  assert.match(cards[0], /<a class="card-link" href="\/games\/b{32}\/"><span class="card-name" title="Shelved">Shelved<\/span><\/a>/)
  assert.doesNotMatch(cards[0], /data-action="(stop|archive|download-save)"/)
  assert.match(cards[1], /data-action="delete"[^>]*aria-label="Retry deletion of Halfway"[^>]*>Retry deletion</)
  assert.equal(archived.element('#empty').hidden, true)
  assert.equal(archived.element('#empty-archived').hidden, true)
  // The count line counts what the view shows.
  assert.equal(archived.element('#running-summary').textContent, '2 archived')
  // The main view never shows an archived card or a Delete key.
  const main = library({respond})
  const mainCards = []
  main.element('#adventure-list').insertAdjacentHTML = (_, html) => { mainCards.push(html) }
  await settle()
  assert.equal(mainCards.length, 1)
  assert.match(mainCards[0], /data-adventure-id="a{32}"/)
  assert.equal(main.element('#running-summary').textContent, '1 running, 1 adventure')
  assert.doesNotMatch(mainCards.join(''), /data-action="delete"/)
})

test('an empty Archived view says so in one line, and the selector keeps the pick in the address', async () => {
  const games = [{id: 'a'.repeat(32), name: 'Gold', version: 'gold', state: 'running', summary: {}}]
  const view = library({search: '?view=archived',
    respond: path => path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: games})} : null})
  await settle()
  assert.equal(view.element('#empty-archived').hidden, false)
  assert.equal(view.element('#empty').hidden, true)
  const html = fs.readFileSync('pokesim/web/static/library.html', 'utf8')
  assert.match(html, /<p class="section-note" id="empty-archived" hidden>No archived adventures\.<\/p>/)
  assert.match(html, /<nav class="filters" aria-label="Library view"><a href="\/" data-library-view="adventures">Adventures<\/a><a href="\/\?view=archived" data-library-view="archived">Archived<\/a><\/nav>/)
  assert.doesNotMatch(html, /show-archived/)
  // Picking Adventures puts it in the address without leaving the page, so back returns to Archived.
  let prevented = false
  const pick = {target: {closest: selector => selector === '[data-library-view]' ? {dataset: {libraryView: 'adventures'}, href: 'http://library/'} : null},
    preventDefault() { prevented = true }, button: 0}
  for (const listener of view.clicks) listener(pick)
  await settle()
  assert.equal(prevented, true)
  assert.deepEqual(view.calls.filter(call => call.path === 'history').map(call => call.next), ['/'])
  assert.equal(view.element('#empty-archived').hidden, true)
})

test('library cards omit the generic stall warning', async () => {
  const games = [{id: 'a'.repeat(32), name: 'Red', version: 'red', state: 'running', summary: {stalled: true}},
    {id: 'b'.repeat(32), name: 'Blue', version: 'blue', state: 'running', summary: {}},
    {id: 'c'.repeat(32), name: 'Old', version: 'red', state: 'stopped', summary: {stalled: true}}]
  const view = library({respond(path) {
    return path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: games})} : null
  }})
  const cards = []
  view.element('#adventure-list').insertAdjacentHTML = (_, html) => { cards.push(html) }
  await settle()
  assert.deepEqual(cards.map(html => /Stuck\?/.test(html)), [false, false, false])
})

test('stopped and failed cards say so and start in one click, translating raw network errors', async () => {
  const games = [{id: 'a'.repeat(32), name: 'Cozy Escape', version: 'silver', state: 'failed', desired_state: 'running',
    error: '<urlopen error [Errno -5] No address associated with hostname>'},
    {id: 'b'.repeat(32), name: 'Quiet Cove', version: 'red', state: 'stopped', desired_state: 'stopped'}]
  const view = library({respond(path) {
    return path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: games})} : null
  }})
  const cards = []
  view.element('#adventure-list').insertAdjacentHTML = (_, html) => { cards.push(html) }
  await settle()
  assert.match(cards[0], /state-pill"><i[^>]*><\/i>Failed</)
  assert.match(cards[0], /data-action="start"[^>]*aria-label="Retry Cozy Escape"/)
  assert.match(cards[0], /Couldn&#39;t download the Pokémon Silver game data \(no network\)\. Retry\./)
  assert.doesNotMatch(cards[0], /urlopen/)
  assert.match(cards[1], />Stopped</)
  assert.match(cards[1], /data-action="start"[^>]*aria-label="Start Quiet Cove"/)
  assert.doesNotMatch(cards[1], />View adventure</)
})

test('the page for a failed adventure explains the failure and is not a library', async () => {
  const id = 'a'.repeat(32)
  const view = library({page: 'stopped', adventure: id, respond(path) {
    return path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: [{id, name: 'Cozy Escape', version: 'silver',
      state: 'failed', error: '<urlopen error timed out>', summary: {next_retry: Date.now() / 1000 + 120}}]})} : null
  }})
  await settle()
  const page = view.element('#stopped-card').innerHTML
  assert.match(page, /Failed to start/)
  assert.match(page, /\(no network\)\. Retry\./)
  assert.match(page, /Technical details/)
  assert.match(page, /try again by itself in about 2 minutes/)
  assert.match(page, /data-action="start"[^>]*>Retry</)
  assert.doesNotMatch(page, /No adventures yet|Create an adventure/)
  assert.match(view.element('#stopped-lede').textContent, /could not start/)
})

test('the page for an adventure a cap kept stopped says why, without the failure lamp or retry note', async () => {
  const id = 'b'.repeat(32)
  const error = 'Ann has 1 of 1 adventures running. Stop one before starting another'
  const view = library({page: 'stopped', adventure: id, respond(path) {
    return path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: [{id, name: 'Capped', version: 'red',
      state: 'stopped', error, summary: {next_retry: Date.now() / 1000 + 120}}]})} : null
  }})
  await settle()
  const page = view.element('#stopped-card').innerHTML
  assert.match(page, /<h2 class="status-headline">Stopped</)
  assert.match(page, /role="alert">Ann has 1 of 1 adventures running/)
  assert.doesNotMatch(page, /data-on="crit"|try again by itself|>Retry</)
  const archived = library({page: 'stopped', adventure: id, respond(path) {
    return path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: [{id, name: 'Capped', version: 'red',
      state: 'stopped', archived: true, error}]})} : null
  }})
  await settle()
  assert.doesNotMatch(archived.element('#stopped-card').innerHTML, /role="alert"/)
})

test('settings mutations send only fields accepted by the manager', async () => {
  const view = library()
  await settle()
  view.element('#settings-id').value = 'a'.repeat(32)
  view.element('#settings-name').value = 'Renamed adventure'
  view.element('#settings-autostart').checked = true
  view.element('#settings-speed').value = '4'
  view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
  await settle()
  const request = view.calls.find(call => call.options?.method === 'PATCH')
  assert.deepEqual(JSON.parse(request.options.body), {name: 'Renamed adventure', settings: {auto_start: true, speed: 4, palette: 'original'}})
})

test('speed lives in adventure settings and global limits are absent', async () => {
  const html = fs.readFileSync('pokesim/web/static/library.html', 'utf8')
  assert.match(html, /id="settings-speed"/)
  assert.match(html, /value="0">Max/)
  assert.doesNotMatch(html, /id="simulation-speed"|id="max-running"|id="settings-form"/)
})

test('an individual unlimited speed is saved and reconnecting workers are explained', async () => {
  for (const pace_pending of [false, true]) {
    const view = library({respond: (path, options) => {
      if (options.method === 'PATCH') return {ok: true, json: async () => ({pace_pending})}
    }})
    await settle()
    view.element('#settings-id').value = 'a'.repeat(32)
    view.element('#settings-name').value = 'Red'
    view.element('#settings-speed').value = '0'
    view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
    await settle()
    const request = view.calls.find(call => call.options.method === 'PATCH')
    assert.equal(request.path, '/api/v1/adventures/' + 'a'.repeat(32))
    assert.equal(JSON.parse(request.options.body).settings.speed, 0)
    assert.equal(view.element('#notice').textContent, pace_pending
      ? 'Settings saved. The speed will apply when this adventure reconnects.'
      : 'Adventure settings saved.')
  }
})

test('failed creation retains idempotency key for an identical retry and exposes the error in the dialog', async () => {
  let attempts = 0
  const view = library({respond: (path, options) => {
    if (path === '/api/v1/adventures' && options.method === 'POST') {
      attempts += 1
      if (attempts === 1) return {ok: false, status: 503, json: async () => ({detail: 'Retry this request'})}
    }
  }})
  await settle()
  view.element('#new-name').value = 'Red'
  await view.element('#new-adventure').onclick()
  await settle()
  view.element('#starter').value = 'random'
  view.element('#create-form').onsubmit({preventDefault() {}})
  await settle()
  assert.equal(view.element('dialog[open] .dialog-feedback').textContent, 'Retry this request')
  view.element('#create-form').onsubmit({preventDefault() {}})
  await settle()
  const requests = view.calls.filter(call => call.path === '/api/v1/adventures' && call.options.method === 'POST')
  assert.equal(requests.length, 2)
  assert.equal(JSON.parse(requests[0].options.body).request_id, JSON.parse(requests[1].options.body).request_id)
})

test('expired CSRF renews the session and retries the exact creation once', async () => {
  let sessions = 0
  let attempts = 0
  const view = library({respond: (path, options) => {
    if (path === '/api/v1/session') return {ok: true, json: async () => ({csrf_token: `csrf-${++sessions}`, role: 'owner'})}
    if (path === '/api/v1/adventures' && options.method === 'POST' && ++attempts === 1) {
      return {ok: false, status: 403, json: async () => ({detail: 'Reload this page before making changes'})}
    }
  }})
  await settle()
  view.element('#new-name').value = 'Red'
  await view.element('#new-adventure').onclick()
  await settle()
  view.element('#starter').value = 'random'
  view.element('#create-form').onsubmit({preventDefault() {}})
  await settle()
  const requests = view.calls.filter(call => call.path === '/api/v1/adventures' && call.options.method === 'POST')
  assert.equal(sessions, 2)
  assert.equal(requests.length, 2)
  assert.equal(requests[0].options.body, requests[1].options.body)
  assert.equal(requests[0].options.headers['X-PokeSim-CSRF'], 'csrf-1')
  assert.equal(requests[1].options.headers['X-PokeSim-CSRF'], 'csrf-2')
})

test('CSRF renewal is bounded and unrelated permission failures are not retried', async () => {
  for (const detail of ['Reload this page before making changes', 'Origin is not allowed']) {
    const view = library({respond: (path, options) => {
      if (options.method === 'PATCH') return {ok: false, status: 403, json: async () => ({detail})}
    }})
    await settle()
    view.element('#settings-speed').value = '4'
    view.element('#settings-id').value = 'a'.repeat(32)
    view.element('#settings-name').value = 'Red'
    view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
    await settle()
    assert.equal(view.calls.filter(call => call.options.method === 'PATCH').length, detail.startsWith('Reload') ? 2 : 1)
    assert.equal(view.element('#notice').textContent, detail)
  }
})

test('startup connection failure recovers automatically but shutdown stays closed', async () => {
  let attempts = 0
  const view = library({respond: path => {
    if (path === '/api/v1/session' && ++attempts === 1) return {ok: false, status: 503, json: async () => ({detail: 'Starting up'})}
  }})
  await settle()
  assert.equal(view.element('#workspace').hidden, true)
  assert.equal(view.element('#status').textContent, 'Reconnecting…')
  view.poll()
  await settle()
  assert.equal(view.element('#workspace').hidden, false)
  assert.equal(view.element('#status').textContent, 'Connected')
  view.element('#quit').onclick()
  await settle()
  const count = view.calls.length
  view.poll()
  await settle()
  assert.equal(view.calls.length, count)
  assert.equal(view.element('#workspace').hidden, true)
})

test('the library has three tabs and no trading view of its own', () => {
  const html = fs.readFileSync('pokesim/web/static/library.html', 'utf8')
  const nav = html.match(/<nav aria-label="Application">(.*?)<\/nav>/)[1]
  assert.deepEqual([...nav.matchAll(/data-nav="([a-z]+)"/g)].map(match => match[1]), ['library', 'notifications', 'settings'])
  assert.doesNotMatch(html, /data-view="trading"|trade-progress\.js|href="\/trading"/)
  assert.doesNotMatch(source, /\/api\/v1\/interactions['`?]|refreshTrades|data-cancel-trade/)
})

function notificationsView(overrides = {}, extra = () => null) {
  const saved = {enabled: true, categories: [], integrations: [
    {id: 'one', name: '<League chat>', provider: 'discord', enabled: true,
      categories: {league: true}, adventures: {red: true}, include_new_adventures: false},
    {id: 'two', name: 'Phone', provider: 'telegram', enabled: false,
      categories: {badges: true}, adventures: {}, include_new_adventures: true}
  ], ...overrides}
  const view = library({page: 'notifications', respond(path, options) {
    const override = extra(path, options)
    if (override) return override
    if (path === '/api/v1/notifications') return {ok: true, json: async () => ({...saved, pending: []})}
    return null
  }})
  return view
}

test('notification list escapes names and shows independent subscriptions', async () => {
  const view = notificationsView()
  await settle()
  const html = view.element('#notify-integrations').innerHTML
  assert.match(html, /&lt.*League chat&gt/)
  assert.doesNotMatch(html, /<League chat>/)
  assert.match(html, /1 event type/)
  assert.match(html, /1 selected adventure/)
  assert.match(html, /plus new adventures/)
  assert.match(html, /data-id="one"/)
  assert.match(html, /data-id="two"/)
  assert.equal(view.element('#notify-enabled').checked, true)
})

test('empty notification list explains adding multiple destinations', async () => {
  const view = notificationsView({enabled: false, integrations: []})
  await settle()
  assert.match(view.element('#notify-integrations').innerHTML, /No integrations yet/)
  assert.match(view.element('#notify-delivery-state').textContent, /paused/)
})

test('global pause sends only the master switch', async () => {
  const view = notificationsView()
  await settle()
  view.element('#notify-enabled').checked = false
  await view.element('#notify-enabled').onchange()
  const request = view.calls.find(call => call.path === '/api/v1/notifications' && call.options.method === 'PATCH')
  assert.deepEqual(JSON.parse(request.options.body), {enabled: false})
})

test('failed master switch update restores the saved state', async () => {
  const view = notificationsView({}, (path, options) => path === '/api/v1/notifications' && options.method === 'PATCH'
    ? {ok: false, status: 409, json: async () => ({detail: 'Try again'})} : null)
  await settle()
  view.element('#notify-enabled').checked = false
  await view.element('#notify-enabled').onchange()
  assert.equal(view.element('#notify-enabled').checked, true)
  assert.equal(view.element('#notice').textContent, 'Try again')
})

function removalView(action, states) {
  const id = 'a'.repeat(32)
  // Delete is offered only in the archive, so a delete's states are archived unless a test says not.
  if (action === 'delete') states = states.map(state => ({archived: true, ...state}))
  let state = states[0]
  let stopping = false
  let reads = 0
  const view = library({respond(path, options) {
    if (path.endsWith('/stop')) {
      stopping = true
      return {ok: true, json: async () => ({})}
    }
    if (path === `/api/v1/adventures/${id}` && !options.method) {
      if (stopping) state = states[Math.min(++reads, states.length - 1)]
      return {ok: true, json: async () => ({id, name: 'Red', ...state})}
    }
    if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [{id, name: 'Red', version: 'red', ...state}]})}
  }})
  return {view, id, async submit(confirmation = 'Red') {
    await settle()
    if (action === 'archive') view.click('archive', id)
    else {
      view.element('#delete-id').value = id
      view.element('#delete-confirmation').value = confirmation
      view.element('#adventure-delete-form').onsubmit({preventDefault() {}})
    }
    await settle()
    await settle()
    return view.calls.filter(call => call.options.method).map(call => [call.path, call.options.method])
  }}
}

for (const action of ['archive', 'delete']) {
  test(`${action} waits for the running adventure to stop before removal`, async () => {
    const {view, id, submit} = removalView(action, [
      {state: 'running', desired_state: 'running'},
      {state: 'waiting_for_trade', desired_state: 'stopped'},
      {state: 'stopping', desired_state: 'stopped'},
      {state: 'stopped', desired_state: 'stopped'}
    ])
    assert.deepEqual(await submit(), [
      [`/api/v1/adventures/${id}/stop`, 'POST'],
      [action === 'archive' ? `/api/v1/adventures/${id}/archive` : `/api/v1/adventures/${id}`, action === 'archive' ? 'POST' : 'DELETE']
    ])
    assert.equal(view.calls.filter(call => call.path === `/api/v1/adventures/${id}` && !call.options.method).length, 4)
  })

  test(`${action} preserves the adventure when saving or stopping fails`, async () => {
    const {view, submit} = removalView(action, [
      {state: 'running', desired_state: 'running'},
      {state: 'failed', desired_state: 'stopped', error: 'Save failed'}
    ])
    assert.equal((await submit()).length, 1)
    assert.match(view.element('#notice').textContent, /could not stop safely/)
  })

  test(`${action} does not stop an adventure that is already stopped`, async () => {
    const {submit} = removalView(action, [{state: 'stopped', desired_state: 'stopped'}])
    const requests = await submit()
    assert.equal(requests.length, 1)
    assert.equal(requests.some(([path]) => path.endsWith('/stop')), false)
  })
}

test('incorrect deletion confirmation cannot stop a running adventure', async () => {
  const {view, submit} = removalView('delete', [{state: 'running', desired_state: 'running'}])
  assert.deepEqual(await submit('Wrong name'), [])
  assert.match(view.element('#notice').textContent, /Type the adventure name/)
})

for (const [label, state] of [['running after a restore', {state: 'running', desired_state: 'running'}],
  ['restored and stopped', {state: 'stopped', desired_state: 'stopped'}]]) {
  test(`delete of an adventure ${label} stops nothing and asks to archive it first`, async () => {
    const {view, submit} = removalView('delete', [{...state, archived: false}])
    assert.deepEqual(await submit(), [])
    assert.equal(view.element('#notice').textContent, 'Archive this adventure before deleting it')
  })
}

test('a concurrent restart cancels removal', async () => {
  const {view, submit} = removalView('archive', [{state: 'running', desired_state: 'running'}])
  assert.equal((await submit()).length, 1)
  assert.match(view.element('#notice').textContent, /was restarted/)
})

test('running adventure settings allow palettes and explain deferred application', async () => {
  const game = {id: 'a'.repeat(32), name: 'Red', state: 'running', settings: {palette: 'blue'}}
  const view = library({respond(path, options) {
    if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
    if (options.method === 'PATCH') return {ok: true, json: async () => ({palette_pending: true})}
  }})
  await settle()
  for (const name of ['league-rewards', 'mew-event', 'celebi-event', 'extra-store-items']) view.element(`#settings-${name}`).toggleAttribute = () => {}
  for (const name of ['legendary-steps', 'event-steps', 'fossil-preference', 'dojo-preference']) view.element(`#settings-${name}`).closest = () => ({})
  view.click('settings', game.id)
  assert.equal(view.element('#settings-palette').value, 'blue')
  assert.notEqual(view.element('#settings-palette').disabled, true)
  view.element('#settings-palette').value = 'green'
  view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
  await settle()
  const settings = JSON.parse(view.calls.find(call => call.options.method === 'PATCH').options.body).settings
  assert.equal(settings.palette, 'green')
  assert.equal(settings.league_rewards, undefined)
  assert.equal(view.element('#notice').textContent, 'Settings saved. The palette will apply when this adventure reconnects.')
})

test('Gold, Silver and Crystal adventures hide the palette and never send one', async () => {
  const game = {id: 'c'.repeat(32), name: 'Johto', version: 'gold', state: 'stopped', settings: {}}
  const view = library({respond(path, options) {
    if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
    if (options.method === 'PATCH') return {ok: true, json: async () => ({})}
  }})
  await settle()
  for (const name of ['league-rewards', 'mew-event', 'celebi-event', 'extra-store-items']) view.element(`#settings-${name}`).toggleAttribute = () => {}
  for (const name of ['legendary-steps', 'event-steps', 'fossil-preference', 'dojo-preference']) view.element(`#settings-${name}`).closest = () => ({})
  view.click('settings', game.id)
  assert.equal(view.element('#settings-palette-label').hidden, true)
  assert.equal(view.element('#settings-palette-note').hidden, true)
  assert.equal(view.element('#settings-event-steps-label').textContent, 'Steps between gift, trade, Sudowoodo and Snorlax returns')
  view.element('#settings-legendary-steps').value = '500'
  view.element('#settings-event-steps').value = '200'
  view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
  await settle()
  const settings = JSON.parse(view.calls.find(call => call.options.method === 'PATCH').options.body).settings
  assert.equal('palette' in settings, false)
  assert.equal(settings.legendary_return_steps, 500)
  assert.equal(settings.event_return_steps, 200)
  assert.equal('fossil_preference' in settings, false)
})

test('fair wild DVs is offered for Generation I only and is off until chosen', async () => {
  for (const [version, offered] of [['red', true], ['yellow', true], ['crystal', false]]) {
    const game = {id: 'd'.repeat(32), name: 'Game', version, state: 'stopped', settings: {}}
    const view = library({respond(path, options) {
      if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
      if (options.method === 'PATCH') return {ok: true, json: async () => ({})}
    }})
    await settle()
    for (const name of ['legendary-steps', 'event-steps', 'fossil-preference', 'dojo-preference']) view.element(`#settings-${name}`).closest = () => ({})
    view.click('settings', game.id)
    assert.equal(view.element('#settings-fair-dvs-label').hidden, !offered)
    assert.equal(view.element('#settings-fair-wild-dvs').checked, false)
    view.element('#settings-fair-wild-dvs').checked = offered
    view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
    await settle()
    const settings = JSON.parse(view.calls.find(call => call.options.method === 'PATCH').options.body).settings
    assert.equal(settings.fair_wild_dvs, offered ? true : undefined)
  }
})

test('fair wild DVs can be chosen on the new adventure form for Generation I only', async () => {
  async function create(version, checked) {
    const view = library({slots: SHELF.map(name => slot(name, name === version ? `${name}-rom` : ''))})
    await settle()
    view.element('#new-name').value = 'Fair'
    await view.element('#new-adventure').onclick()
    await settle()
    const offered = !view.element('#new-fair-dvs').hidden
    assert.equal(view.element('#new-fair-wild-dvs').checked, false)
    view.element('#new-fair-wild-dvs').checked = checked
    view.element('#create-form').onsubmit({preventDefault() {}})
    await settle()
    const request = view.calls.find(call => call.path === '/api/v1/adventures' && call.options.method === 'POST')
    return {offered, payload: JSON.parse(request.options.body)}
  }
  assert.equal((await create('red', false)).payload.fair_wild_dvs, undefined)
  const red = await create('red', true)
  assert.equal(red.offered, true)
  assert.equal(red.payload.fair_wild_dvs, true)
  assert.equal((await create('yellow', true)).payload.fair_wild_dvs, true)
  const gold = await create('gold', true)
  assert.equal(gold.offered, false)
  assert.equal('fair_wild_dvs' in gold.payload, false)
})

test('a running Generation I adventure can change fair wild DVs and shows its randomizer read-only', async () => {
  const game = {id: 'e'.repeat(32), name: 'Game', version: 'red', state: 'running', settings: {randomizer: 'PSR1-RED-WT-42'}}
  const view = library({respond(path, options) {
    if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
    if (options.method === 'PATCH') return {ok: true, json: async () => ({})}
  }})
  await settle()
  for (const name of ['legendary-steps', 'event-steps', 'fossil-preference', 'dojo-preference']) view.element(`#settings-${name}`).closest = () => ({})
  view.click('settings', game.id)
  assert.equal(view.element('#settings-fair-wild-dvs').disabled, false)
  assert.equal(view.element('#settings-league-rewards').disabled, true)
  assert.equal(view.element('#settings-randomizer').hidden, false)
  assert.equal(view.element('#settings-randomizer-options').textContent, 'wild Pokémon, trainer parties, seed 42')
  view.element('#settings-fair-wild-dvs').checked = true
  view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
  await settle()
  const settings = JSON.parse(view.calls.find(call => call.options.method === 'PATCH').options.body).settings
  assert.equal(settings.fair_wild_dvs, true)
  assert.equal('league_rewards' in settings, false)
  assert.equal('randomizer' in settings, false)
})

test('the nicknames switch saves through the play route for both generations, running or stopped', async () => {
  for (const [version, state, play_pending] of [['red', 'running', false], ['crystal', 'stopped', false], ['blue', 'running', true]]) {
    const game = {id: 'f'.repeat(32), name: 'Game', version, state, settings: {}}
    const view = library({respond(path, options) {
      if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
      if (path.endsWith('/play')) return {ok: true, json: async () => ({play_pending})}
      if (options.method === 'PATCH') return {ok: true, json: async () => ({})}
    }})
    await settle()
    for (const name of ['legendary-steps', 'event-steps', 'fossil-preference', 'dojo-preference']) view.element(`#settings-${name}`).closest = () => ({})
    view.click('settings', game.id)
    assert.equal(view.element('#settings-nicknames').checked, true)
    assert.notEqual(view.element('#settings-nicknames').disabled, true)
    assert.notEqual(view.element('#settings-nicknames-label').hidden, true)
    view.element('#settings-nicknames').checked = false
    view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
    await settle()
    const patches = view.calls.filter(call => call.options.method === 'PATCH')
    assert.equal('nicknames' in JSON.parse(patches[0].options.body).settings, false)
    assert.equal(patches[1].path, `/api/v1/adventures/${game.id}/play`)
    assert.deepEqual(JSON.parse(patches[1].options.body), {nicknames: false})
    assert.equal(view.element('#notice').textContent, play_pending
      ? 'Settings saved. The nickname setting will apply when this adventure reconnects.' : 'Adventure settings saved.')
  }
  // An unchanged switch sends nothing to the play route.
  const game = {id: 'f'.repeat(32), name: 'Game', version: 'red', state: 'stopped', settings: {nicknames: false}}
  const view = library({respond(path, options) {
    if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
    if (options.method === 'PATCH') return {ok: true, json: async () => ({})}
  }})
  await settle()
  for (const name of ['legendary-steps', 'event-steps', 'fossil-preference', 'dojo-preference']) view.element(`#settings-${name}`).closest = () => ({})
  view.click('settings', game.id)
  assert.equal(view.element('#settings-nicknames').checked, false)
  view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
  await settle()
  assert.equal(view.calls.some(call => call.path.endsWith('/play')), false)
})

test('the battle animations switch saves through the play route, running or stopped', async () => {
  for (const [version, state, play_pending] of [['red', 'running', false], ['gold', 'running', true], ['yellow', 'stopped', false]]) {
    const game = {id: 'f'.repeat(32), name: 'Game', version, state, settings: {}}
    const view = library({respond(path, options) {
      if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
      if (path.endsWith('/play')) return {ok: true, json: async () => ({play_pending})}
      if (options.method === 'PATCH') return {ok: true, json: async () => ({})}
    }})
    await settle()
    for (const name of ['legendary-steps', 'event-steps', 'fossil-preference', 'dojo-preference']) view.element(`#settings-${name}`).closest = () => ({})
    view.click('settings', game.id)
    assert.equal(view.element('#settings-battle-animations').checked, true)
    assert.notEqual(view.element('#settings-battle-animations').disabled, true)
    view.element('#settings-battle-animations').checked = false
    view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
    await settle()
    const patches = view.calls.filter(call => call.options.method === 'PATCH')
    assert.equal('battle_animations' in JSON.parse(patches[0].options.body).settings, false)
    assert.equal(patches[1].path, `/api/v1/adventures/${game.id}/play`)
    assert.deepEqual(JSON.parse(patches[1].options.body), {battle_animations: false})
    assert.equal(view.element('#notice').textContent, play_pending
      ? 'Settings saved. The battle animations setting will apply when this adventure reconnects.' : 'Adventure settings saved.')
  }
  // A saved Off shows as off, and both switches go in one request.
  const game = {id: 'f'.repeat(32), name: 'Game', version: 'crystal', state: 'running', settings: {battle_animations: false}}
  const view = library({respond(path, options) {
    if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
    if (path.endsWith('/play')) return {ok: true, json: async () => ({play_pending: true})}
    if (options.method === 'PATCH') return {ok: true, json: async () => ({})}
  }})
  await settle()
  for (const name of ['legendary-steps', 'event-steps', 'fossil-preference', 'dojo-preference']) view.element(`#settings-${name}`).closest = () => ({})
  view.click('settings', game.id)
  assert.equal(view.element('#settings-battle-animations').checked, false)
  view.element('#settings-battle-animations').checked = true
  view.element('#settings-nicknames').checked = false
  view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
  await settle()
  const plays = view.calls.filter(call => call.path.endsWith('/play'))
  assert.equal(plays.length, 1)
  assert.deepEqual(JSON.parse(plays[0].options.body), {nicknames: false, battle_animations: true})
  assert.equal(view.element('#notice').textContent,
    'Settings saved. The nickname setting and battle animations setting will apply when this adventure reconnects.')
})

test('the new adventure form starts battle animations from the server default and sends the choice', async () => {
  async function create(served, change) {
    const view = library({respond(path) {
      if (path === '/api/v1/cartridges') return {ok: true, json: async () => ({slots: [slot('red', 'rom')], ...served})}
    }})
    await settle()
    view.element('#new-name').value = 'Animated'
    await view.element('#new-adventure').onclick()
    await settle()
    const shown = view.element('#new-battle-animations').checked
    change(view.element('#new-battle-animations'))
    view.element('#create-form').onsubmit({preventDefault() {}})
    await settle()
    const request = view.calls.find(call => call.path === '/api/v1/adventures' && call.options.method === 'POST')
    return {shown, sent: JSON.parse(request.options.body).battle_animations}
  }
  assert.deepEqual(await create({battle_animations: false}, () => {}), {shown: false, sent: false})
  assert.deepEqual(await create({battle_animations: true}, () => {}), {shown: true, sent: true})
  // A server from before the setting says nothing, and animations stay on.
  assert.deepEqual(await create({}, () => {}), {shown: true, sent: true})
  assert.deepEqual(await create({battle_animations: true}, box => { box.checked = false }), {shown: true, sent: false})
  const html = fs.readFileSync('pokesim/web/static/library.html', 'utf8')
  assert.match(html, /id="settings-battle-animations" type="checkbox" role="switch" data-owner/)
  assert.match(html, /id="new-battle-animations" type="checkbox" checked/)
})

test('the adventure settings have no play style, and a stored one sends nothing', async () => {
  const html = fs.readFileSync('pokesim/web/static/library.html', 'utf8')
  assert.doesNotMatch(html, /play-style|Play style|Story first|Collector/)
  // An adventure an earlier release saved with a play style still sends only the nicknames switch.
  const game = {id: 'f'.repeat(32), name: 'Game', version: 'red', state: 'running', settings: {play_style: 'story'}}
  const view = library({respond(path, options) {
    if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
    if (path.endsWith('/play')) return {ok: true, json: async () => ({play_pending: false})}
    if (options.method === 'PATCH') return {ok: true, json: async () => ({})}
  }})
  await settle()
  for (const name of ['legendary-steps', 'event-steps', 'fossil-preference', 'dojo-preference']) view.element(`#settings-${name}`).closest = () => ({})
  view.click('settings', game.id)
  view.element('#settings-nicknames').checked = false
  view.element('#adventure-settings-form').onsubmit({preventDefault() {}})
  await settle()
  const patches = view.calls.filter(call => call.options.method === 'PATCH')
  assert.equal('play_style' in JSON.parse(patches[0].options.body).settings, false)
  assert.deepEqual(JSON.parse(patches[1].options.body), {nicknames: false})
})

test('a member who owns an adventure can change its play settings and rewards', async () => {
  const controls = ['#settings-nicknames', '#settings-battle-animations', '#settings-league-rewards', '#settings-mew-event']
  const game = {id: 'f'.repeat(32), name: 'Game', version: 'red', state: 'stopped', access: 'owner', settings: {}}
  const view = library({ownerControls: controls, respond(path) {
    if (path === '/api/v1/session') return {ok: true, json: async () => ({csrf_token: 'csrf', role: 'member', auth: 'accounts', authenticated: true, user: {id: 'm'}})}
    if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
  }})
  await settle()
  for (const name of ['legendary-steps', 'event-steps', 'fossil-preference', 'dojo-preference']) view.element(`#settings-${name}`).closest = () => ({})
  view.click('settings', game.id)
  for (const control of controls) {
    assert.equal(view.element(control).dataset.id, game.id, control)
    assert.equal(view.element(control).disabled, false, control)
  }
})

test('a member who owns an adventure can delete it from the library', async () => {
  const controls = ['#delete-confirmation', '#adventure-delete-form [type=submit]']
  const game = {id: 'f'.repeat(32), name: 'Game', version: 'red', state: 'stopped', access: 'owner', settings: {}}
  const view = library({ownerControls: controls, respond(path) {
    if (path === '/api/v1/session') return {ok: true, json: async () => ({csrf_token: 'csrf', role: 'member', auth: 'accounts', authenticated: true, user: {id: 'm'}})}
    if (path === '/api/v1/adventures') return {ok: true, json: async () => ({adventures: [game]})}
  }})
  await settle()
  view.click('delete', game.id)
  assert.equal(view.element('#adventure-delete-dialog').open, true)
  for (const control of controls) {
    assert.equal(view.element(control).dataset.id, game.id, control)
    assert.equal(view.element(control).disabled, false, control)
  }
})

test('the nickname pool editor says an empty pool means no nicknames', () => {
  const html = fs.readFileSync('pokesim/web/static/library.html', 'utf8')
  assert.match(html, /<p id="nickname-empty-hint" class="note">Empty pool = no nicknames<\/p>/)
  assert.match(html, /id="settings-nicknames" type="checkbox" role="switch"/)
})

test('the randomizer is off until chosen and sends a canonical share code', async () => {
  async function create(fill) {
    const view = library()
    await settle()
    view.element('#new-name').value = 'Shuffled'
    await view.element('#new-adventure').onclick()
    await settle()
    view.element('#starter').value = 'random'
    view.element('#randomize-wild').checked = true
    view.element('#randomize-starters').checked = true
    fill(view)
    view.element('#create-form').onsubmit({preventDefault() {}})
    await settle()
    const request = view.calls.find(call => call.path === '/api/v1/adventures' && call.options.method === 'POST')
    return {view, payload: request && JSON.parse(request.options.body)}
  }
  assert.equal('randomizer' in (await create(() => {})).payload, false)
  const typed = await create(view => {
    view.element('#randomize').checked = true
    view.element('#randomize-trainers').checked = true
    view.element('#randomizer-seed').value = '18446744073709551615'
  })
  assert.equal(typed.payload.randomizer, 'PSR1-RED-WST-18446744073709551615')
  const blank = await create(view => { view.element('#randomize').checked = true })
  assert.match(blank.payload.randomizer, /^PSR1-RED-WS-(0|[1-9][0-9]*)$/)
  assert.ok(BigInt(blank.payload.randomizer.split('-')[3]) < 1n << 64n)
  const pasted = await create(view => {
    view.element('#randomize').checked = true
    view.element('#randomizer-share').value = ' psr1-red-t-7 '
    view.element('#randomizer-share').oninput()
  })
  assert.equal(pasted.payload.randomizer, 'PSR1-RED-T-7')
  assert.equal(pasted.view.element('#randomize-wild').checked, false)
  assert.equal(pasted.view.element('#randomizer-seed').value, '7')
  for (const [field, value, message] of [['#randomizer-share', 'PSR1-GOLD-W-1', /Pokémon Gold/], ['#randomizer-share', 'PSR1-RED-SW-1', /not valid/],
    ['#randomizer-seed', '18446744073709551616', /whole number/], ['#randomizer-seed', '012', /whole number/]]) {
    const refused = await create(view => {
      view.element('#randomize').checked = true
      view.element(field).value = value
    })
    assert.equal(refused.payload, undefined)
    assert.match(refused.view.element('dialog[open] .dialog-feedback').textContent, message)
  }
  const none = await create(view => {
    view.element('#randomize').checked = true
    view.element('#randomize-wild').checked = false
    view.element('#randomize-starters').checked = false
  })
  assert.equal(none.payload, undefined)
})

test('settings render existing backups without an adventure variable', async () => {
  const view = library({page: 'settings', respond(path) {
    if (path === '/api/v1/backups') return {ok: true, json: async () => ({backups: [
      {id: 'b'.repeat(32), created_at: 1700000000, size_bytes: 1024},
    ]})}
  }})
  await settle()
  assert.match(view.element('#backups').innerHTML, /data-delete-backup="b{32}" data-owner aria-label="Delete the backup from [^"]+">Delete/)
  assert.match(view.element('#backup-summary').textContent, /1 backup/)
})

test('one installed cartridge is preselected and narrows the starters', async () => {
  const view = library({slots: SHELF.map(version => slot(version, version === 'gold' ? 'gold-rom' : ''))})
  await settle()
  await view.element('#new-adventure').onclick()
  await settle()
  assert.equal(view.element('#rom-id').value, 'gold-rom')
  const cards = view.element('#game-choices').innerHTML
  assert.match(cards, /value="gold-rom" data-version="gold" checked/)
  assert.match(cards, /href="\/settings#cartridge-red">Add cartridge/)
  assert.match(cards, /href="\/settings#cartridge-yellow">Add cartridge/)
  assert.doesNotMatch(cards, /Coming in this release/)
  assert.ok(cards.indexOf('gold-rom') < cards.indexOf('cartridge-red'))
  const html = view.element('#starter').innerHTML
  assert.ok(html.includes('value="chikorita"') && !html.includes('value="squirtle"'))
  assert.equal(view.element('#create-needs-cartridge').hidden, true)
  assert.equal(view.element('#create-submit').hidden, false)
})

test('starter names are escaped in the starter list', async () => {
  const view = library({slots: [slot('gold', 'gold-rom', {starters: ['x"><img src=x onerror=alert(1)>']})]})
  await settle()
  await view.element('#new-adventure').onclick()
  await settle()
  const html = view.element('#starter').innerHTML
  assert.doesNotMatch(html, /<img/)
  assert.match(html, /value="x&quot;&gt;&lt;img src=x onerror=alert\(1\)&gt;">X&quot;&gt;&lt;img/)
})

test('several cartridges need a choice and the choice sets the game and starters', async () => {
  const view = library({slots: SHELF.map(version => slot(version, ['red', 'crystal'].includes(version) ? `${version}-rom` : ''))})
  await settle()
  await view.element('#new-adventure').onclick()
  await settle()
  assert.equal(view.element('#rom-id').value, '')
  assert.doesNotMatch(view.element('#game-choices').innerHTML, /checked/)
  view.element('#new-name').value = 'Undecided'
  view.element('#create-form').onsubmit({preventDefault() {}})
  await settle()
  assert.equal(view.calls.some(call => call.path === '/api/v1/adventures' && call.options.method === 'POST'), false)
  assert.match(view.element('dialog[open] .dialog-feedback').textContent, /Choose the game/)
  view.element('#game-choices').onchange({target: {name: 'game', value: 'crystal-rom'}})
  assert.equal(view.element('#rom-id').value, 'crystal-rom')
  assert.ok(view.element('#starter').innerHTML.includes('value="totodile"'))
  view.element('#starter').value = 'totodile'
  view.element('#create-form').onsubmit({preventDefault() {}})
  await settle()
  const request = view.calls.find(call => call.path === '/api/v1/adventures' && call.options.method === 'POST')
  assert.deepEqual([JSON.parse(request.options.body).rom_id, JSON.parse(request.options.body).starter], ['crystal-rom', 'totodile'])
})

test('with no cartridges the library and the dialog both point to Settings', async () => {
  const view = library({slots: SHELF.map(version => slot(version))})
  await settle()
  assert.equal(view.element('#empty-needs-cartridge').hidden, false)
  assert.equal(view.element('#empty-ready').hidden, true)
  await view.element('#new-adventure').onclick()
  await settle()
  assert.equal(view.element('#create-needs-cartridge').hidden, false)
  assert.equal(view.element('#create-submit').hidden, true)
  assert.equal(view.element('#rom-id').value, '')
  assert.equal(view.element('#create-supported').textContent, 'Red, Blue, Yellow, Gold, Silver or Crystal')
})

test('a member with no cartridges is told to ask an admin, not sent to Settings', async () => {
  const view = library({slots: SHELF.map(version => slot(version, version === 'red' ? 'red-rom' : '')), respond: path => path === '/api/v1/session'
    ? {ok: true, json: async () => ({csrf_token: 'csrf', role: 'member', auth: 'accounts', authenticated: true, user: {id: 'm', can_create: true}})} : null})
  await settle()
  await view.element('#new-adventure').onclick()
  await settle()
  const cards = view.element('#game-choices').innerHTML
  assert.doesNotMatch(cards, /href="\/settings/)
  assert.match(cards, /Not in the Library/)
  assert.equal(view.element('#empty-add-cartridge').hidden, true)
  assert.equal(view.element('#create-add-cartridge').hidden, true)
})

test('a starter from the wrong game is refused before the adventure is created', async () => {
  const view = library()
  await settle()
  await view.element('#new-adventure').onclick()
  await settle()
  view.element('#new-name').value = 'Mismatch'
  view.element('#starter').value = 'cyndaquil'
  view.element('#create-form').onsubmit({preventDefault() {}})
  await settle()
  assert.equal(view.calls.some(call => call.path === '/api/v1/adventures' && call.options.method === 'POST'), false)
  assert.match(view.element('dialog[open] .dialog-feedback').textContent, /different game/)
})

test('settings shows every slot and a wrong-slot upload reports where it went', async () => {
  let shelf = SHELF.map(version => slot(version))
  const view = library({page: 'settings', respond(path, opts) {
    if (path === '/api/v1/cartridges') return {ok: true, json: async () => ({slots: shelf, supported: 'Red, Blue, Yellow, Gold, Silver or Crystal'})}
    if (path.startsWith('/api/v1/cartridges?slot=')) shelf = SHELF.map(version => slot(version, version === 'blue' ? 'blue-rom' : ''))
    if (path.startsWith('/api/v1/cartridges?slot=') && opts.method === 'POST') return {ok: true, json: async () => ({
      version: 'blue', title: 'Pokémon Blue', moved: true, message: 'That file is Pokémon Blue, not Pokémon Red, so it went into the Blue slot.',
      rom: {id: 'blue-rom'}, slots: shelf})}
  }})
  await settle()
  const grid = view.element('#cartridge-grid')
  for (const version of SHELF) assert.match(grid.innerHTML, new RegExp(`id="cartridge-${version}"`))
  assert.match(grid.innerHTML, /data-slot="yellow" data-state="empty"/)
  view.element('#cartridge-grid').onclick({target: {closest: selector => selector === '[data-cartridge-upload]' ? {dataset: {cartridgeUpload: 'red'}} : null}})
  view.element('#cartridge-file').files = [{name: 'blue.gb', size: 1024}]
  view.element('#cartridge-file').onchange()
  await settle()
  const upload = view.calls.find(call => call.path === '/api/v1/cartridges?slot=red')
  assert.equal(upload.options.method, 'POST')
  assert.match(grid.innerHTML, /data-slot="blue" data-state="installed"/)
  assert.match(grid.innerHTML, /went into the Blue slot/)
})

test('a playing card reads its measured speed, and a card that is not playing reads a dash', async () => {
  const resources = {cpu_percent: 2.1, memory_bytes: 160 * 1048576, observed_speed: 0, speed_status: 'ready'}
  const playing = speed => ({state: 'running', resources: {...resources, observed_speed: speed}, summary: {paused: false}})
  const cases = [
    // Paused, held for a trade or driven by hand, the worker reports a speed near 0 that says nothing.
    [{state: 'running', resources, summary: {paused: true}}, '—'],
    [{state: 'paused', resources, summary: {}}, '—'],
    [{state: 'waiting_for_trade', resources, summary: {}}, '—'],
    [{state: 'held', resources, summary: {}}, '—'],
    [{state: 'running', resources, summary: {trading: true}}, '—'],
    [{state: 'running', resources, summary: {manual_mode: true}}, '—'],
    [{state: 'stopped', resources: {...resources, observed_speed: 4}, summary: {}}, '—'],
    [playing(null), '—'],
    [playing(undefined), '—'],
    [playing(2.3), '2.3×'],
    [playing(4), '4.0×'],
    [playing(9.9), '9.9×'],
    [playing(9.96), '10×'],
    [playing(10.4), '10×'],
    [playing(293.4), '293×'],
    [playing(1234.4), '1,234×'],
  ]
  cases[9][0].resources.memory_bytes = 999.4 * 1048576
  cases[10][0].resources.memory_bytes = 999.6 * 1048576
  cases[11][0].resources.memory_bytes = 1244 * 1048576
  const games = cases.map(([game], index) => ({...game, id: index.toString(16).repeat(32), name: `Game ${index}`, version: 'red'}))
  const view = library({respond: path => path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: games})} : null})
  const labels = {}
  view.element('#adventure-list').querySelector = selector => {
    const id = selector.match(/data-adventure-id="(\w+)"/)?.[1]
    return id && {querySelector: usage => {
      const key = usage.match(/data-usage="(\w+)"/)?.[1]
      if (!key) return null
      return {set innerHTML(value) { labels[`${id[0]}-${key}`] = value.replace(/<[^>]*>/g, '') }, get innerHTML() { return labels[`${id[0]}-${key}`] }}
    }, querySelectorAll: () => []}
  }
  await settle()
  view.poll()
  await settle()
  assert.deepEqual(games.map(game => labels[`${game.id[0]}-speed`]), cases.map(([, speed]) => speed))
  // A paused or trading worker still has its CPU and memory.
  assert.equal(labels['0-cpu'], '2.1%')
  assert.equal(labels['2-memory'], '160 MiB')
  // A fourth digit would not fit, so memory goes over to GiB.
  assert.deepEqual(['9', 'a', 'b'].map(id => labels[`${id}-memory`]), ['999 MiB', '1.0 GiB', '1.2 GiB'])
})


test('the library lists watchdog problems and hides the list when there are none', async () => {
  let attention = {enabled: true, problems: [{kind: 'stuck', adventure_id: 'a'.repeat(32),
    message: 'Mischievous Badge Hunt has been stuck in <Violet City> for 18 minutes.', since: 1}]}
  const view = library({respond(path) {
    return path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: [], attention})} : null
  }})
  await settle()
  assert.equal(view.element('#attention').hidden, false)
  assert.equal(view.element('#attention-list').innerHTML,
    '<li>Mischievous Badge Hunt has been stuck in &lt;Violet City&gt; for 18 minutes.</li>')
  attention = {enabled: true, problems: []}
  await view.poll()
  await settle()
  assert.equal(view.element('#attention').hidden, true)
  assert.equal(view.element('#attention-list').innerHTML, '')
})

test('the library leaves out a help request and keeps the problem beside it', async () => {
  const help = {kind: 'help_request', adventure_id: 'a'.repeat(32), message: 'Badge Hunt asked for help. It backed out.', since: 1}
  const stuck = {kind: 'stuck', adventure_id: 'a'.repeat(32), message: 'Badge Hunt has been stuck for 18 minutes.', since: 1}
  let problems = [stuck]
  const view = library({respond(path) {
    return path === '/api/v1/adventures' ? {ok: true, json: async () => ({adventures: [], attention: {enabled: true, problems}})} : null
  }})
  await settle()
  problems = [help]
  await view.poll()
  await settle()
  assert.equal(view.element('#attention').hidden, true)
  assert.equal(view.element('#attention-list').innerHTML, '')
  problems = [help, stuck]
  await view.poll()
  await settle()
  assert.equal(view.element('#attention').hidden, false)
  assert.equal(view.element('#attention-list').innerHTML, '<li>Badge Hunt has been stuck for 18 minutes.</li>')
})

const asked = (view, path) => view.calls.filter(call => call.path === path && !call.options.method).length

test('the library reads the cartridge shelf once, and again only when it may have changed', async () => {
  let games = [{id: 'a'.repeat(32), name: 'Red', version: 'red', rom_id: 'rom', state: 'running', summary: {}}]
  const view = library({respond(path, opts) {
    return path === '/api/v1/adventures' && !opts.method ? {ok: true, json: async () => ({adventures: games})} : null
  }})
  await settle()
  assert.equal(asked(view, '/api/v1/cartridges'), 1)
  for (const _ of [1, 2, 3]) {
    view.poll()
    await settle()
  }
  assert.equal(asked(view, '/api/v1/adventures'), 4)
  assert.equal(asked(view, '/api/v1/cartridges'), 1)
  // A renamed adventure changes who the shelf lists as using the Red cartridge.
  games = [{...games[0], name: 'Renamed'}]
  view.poll()
  await settle()
  assert.equal(asked(view, '/api/v1/cartridges'), 2)
  // Back in view, the page catches up at once and reads the shelf again, in case another tab changed it.
  view.listeners.visibilitychange()
  await settle()
  assert.equal(asked(view, '/api/v1/adventures'), 6)
  assert.equal(asked(view, '/api/v1/cartridges'), 3)
})

test('settings reads the artwork every refresh only while a pack downloads', async () => {
  let downloading = true
  const view = library({page: 'settings', respond(path) {
    return path === '/api/v1/portraits' ? {ok: true, json: async () => ({busy: downloading, completed: 3, total: 10, sets: {}})} : null
  }})
  await settle()
  view.poll()
  await settle()
  assert.equal(asked(view, '/api/v1/portraits'), 2)
  assert.equal(view.element('#portrait-state').textContent, 'Downloading 3 / 10')
  downloading = false
  for (const _ of [1, 2, 3]) {
    view.poll()
    await settle()
  }
  assert.equal(asked(view, '/api/v1/portraits'), 3)
  assert.equal(view.element('#portrait-state').textContent, 'Default sprites active')
  assert.equal(asked(view, '/api/v1/item-artwork'), 1)
})

test('settings asks for every panel at once instead of one after another', async () => {
  let release
  const held = new Promise(resolve => { release = resolve })
  const view = library({page: 'settings', respond(path) {
    return path === '/api/v1/settings' ? held.then(() => ({ok: true, json: async () => ({})})) : null
  }})
  await settle()
  for (const path of ['/api/v1/running-caps', '/api/v1/backups', '/api/v1/portraits', '/api/v1/item-artwork', '/api/v1/adventures', '/api/v1/cartridges']) {
    assert.equal(asked(view, path), 1, path)
  }
  release()
  await settle()
  assert.equal(view.element('#status').textContent, 'Connected')
})
