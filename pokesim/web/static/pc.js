const $ = (selector) => document.querySelector(selector)
const params = new URLSearchParams(location.search)
// The copy at the Day Care is listed after the last box, so it takes the number after Gen II's fourteenth.
const DAY_CARE = 15
let selectedBox = params.get('box') === 'party' ? 0 : params.get('box') === 'daycare' ? DAY_CARE
  : Math.min(14, Math.max(1, Number(params.get('box')) || 1))
let followActive = !params.has('box')
// A link from another page can name one slot in the box. Its popup opens once the fresh PC has loaded.
let openSlot = Number(params.get('slot')) || 0
let storage = null
let party = []
// The copy at the Day Care, as a list of none or one.
let daycare = []
let busy = false
let refreshAgain = false
let signature = ''
// The drawn Pokémon by card number. A place keeps its number while the same view is open.
let residents = new Map()
let numbers = new Map()
let drawnView = ''
// True once the server has answered. Until then the page may show the last saved PC, and nothing that
// acts is offered from it.
let fresh = false
let latest = null
$('#pc-rating').value = ['1', '2', '3', '4', '3plus', 'unknown', 'shiny'].includes(params.get('rating')) ? params.get('rating') : 'all'
let viewQueries = {box: '', all: ''}
$('#pc-search').value = params.get('q') || ''
$('#pc-scope').value = params.get('scope') === 'all' ? 'all' : 'box'
viewQueries[$('#pc-scope').value] = $('#pc-search').value
const {sortDefaults, compare: comparePartners, card: monCard} = MonGrid
$('#pc-sort').value = Object.hasOwn(sortDefaults, params.get('sort')) ? params.get('sort') : 'battle_power'
$('#pc-order').value = ['asc', 'desc'].includes(params.get('order')) ? params.get('order') : sortDefaults[$('#pc-sort').value]

function fillMeter(count, size) {
  const level = count >= size ? 'warn' : 'signal'
  return `<span class="meter" data-level="${level}" aria-hidden="true">${Array.from({length: size}, (_, i) => `<i${i < count ? ' class="on"' : ''}></i>`).join('')}</span>`
}

const fitSprites = (root) => globalThis.Panel?.fitSprites?.(root)

function render() {
  const counts = storage?.box_counts || Array(12).fill(0)
  const pokemon = [...party, ...(storage?.pokemon || []), ...daycare].map(PokemonTypes.asEgg)
  const search = $('#pc-search').value.trim().toLowerCase()
  const query = search.replace(/^#/, '')
  const all = $('#pc-scope').value === 'all'
  const rating = $('#pc-rating').value
  const sort = $('#pc-sort').value
  const order = $('#pc-order').value
  MonGrid.orderLabels($('#pc-order'), sort)
  const rows = pokemon.filter((mon) => MonGrid.matches(mon, search, rating) && (all || mon.box === selectedBox))
  rows.sort((a, b) => comparePartners(a, b, all ? sort : 'box', all ? order : 'asc'))
  const view = JSON.stringify([all, selectedBox, query, rating, sort, order])
  if (view !== drawnView) numbers = new Map()
  drawnView = view
  residents = new Map(rows.map(mon => {
    const place = `${mon.box}-${mon.position}`
    if (!numbers.has(place)) numbers.set(place, String(numbers.size))
    return [numbers.get(place), mon]
  }))
  const url = new URLSearchParams({box: selectedBox === 0 ? 'party' : selectedBox === DAY_CARE ? 'daycare' : String(selectedBox)})
  if (query) url.set('q', $('#pc-search').value)
  if (all) url.set('scope', 'all')
  if (rating !== 'all') url.set('rating', rating)
  url.set('sort', sort)
  url.set('order', order)
  history.replaceState(null, '', `${PokeSim.base}/pc?${url}`)
  $('#pc-total').textContent = `${counts.reduce((sum, count) => sum + count, 0)} / ${counts.length * 20}`
  $('#pc-active').textContent = `Box ${storage?.active_box || 1}`
  $('#pc-heading').textContent = all ? 'Party and all boxes' : selectedBox === 0 ? 'Party' : selectedBox === DAY_CARE ? 'Day Care' : `Box ${selectedBox}`
  $('#pc-note').textContent = all ? 'All partners' : selectedBox === 0 ? 'Traveling team' : selectedBox === DAY_CARE ? (daycare.length ? '' : 'Nothing left here')
    : selectedBox === storage?.active_box ? 'Taking new arrivals' : 'Stored partners'
  $('#pc-count').textContent = `${rows.length} Pokémon`
  $('#pc-sidebar').hidden = all
  $('#pc-sort-control').hidden = !all
  $('#pc-order-control').hidden = !all
  $('#pc-workspace').classList.toggle('pc-workspace-all', all)
  $('#pc-grid').classList.toggle('pc-all-grid', all)
  $('#pc-grid').classList.toggle('pc-box-grid', !all && selectedBox !== 0)
  $('#pc-grid').classList.toggle('pc-party-grid', !all && selectedBox === 0)
  $('#pc-boxes-view').setAttribute('aria-pressed', String(!all))
  $('#pc-all-view').setAttribute('aria-pressed', String(all))
  $('#pc-favor').value = latest?.pc_favor || ''
  // Viewers and players may not change the release order.
  $('#pc-favor-control').hidden = viewer()
  $('#pc-favor').disabled = viewer() || !fresh
  $('#pc-deadlock').hidden = !latest?.pc_deadlock
  $('#pc-deadlock').textContent = latest?.pc_deadlock || ''
  // Leaves out the party's HP, so a poll that only moves it leaves an open box alone.
  const key = JSON.stringify([rows, counts, party.length, daycare.length, storage?.active_box, selectedBox, query, all, sort, order, rating])
  if (key === signature) return
  signature = key
  // The Day Care is a place to pick only while it holds a copy or is open.
  const dayCare = daycare.length || selectedBox === DAY_CARE
  $('#mobile-box').innerHTML = `<option value="0">Party, ${party.length} / 6</option>` + counts.map((count, index) => `<option value="${index + 1}">Box ${index + 1}, ${count} / 20${index + 1 === storage?.active_box ? ', Receiving catches' : ''}</option>`).join('')
    + (dayCare ? `<option value="${DAY_CARE}">Day Care, ${daycare.length} / 1</option>` : '')
  $('#mobile-box').value = String(selectedBox)
  const focusedBox = document.activeElement?.dataset.box
  $('#box-picker').innerHTML = `<button data-box="0" aria-pressed="${selectedBox === 0}" class="${selectedBox === 0 ? 'selected' : ''}"><span class="bp-name">Party</span><small>${party.length} / 6</small>${fillMeter(party.length, 6)}</button>` + counts.map((count, index) => `<button data-box="${index + 1}" aria-pressed="${index + 1 === selectedBox}" class="${index + 1 === selectedBox ? 'selected' : ''}"><span class="bp-name">Box ${index + 1}${index + 1 === storage?.active_box ? '<i class="lamp" data-on="ok" title="Receiving new catches"></i><span class="vh">, receiving catches</span>' : ''}</span><small>${count} / 20</small>${fillMeter(count, 20)}</button>`).join('')
    + (dayCare ? `<button data-box="${DAY_CARE}" aria-pressed="${selectedBox === DAY_CARE}" class="${selectedBox === DAY_CARE ? 'selected' : ''}"><span class="bp-name">Day Care</span><small>${daycare.length} / 1</small></button>` : '')
  if (focusedBox) $(`[data-box="${focusedBox}"]`)?.focus()
  let cards = [...residents].map(([number, mon]) => [number, monCard(mon, number, {all, ...releaseMark(mon)})])
  if (!cards.length && all) {
    cards = [['none', '<p class="dex-empty">No Pokémon match these filters.</p>']]
  } else if (!cards.length && (query || rating !== 'all')) {
    cards = [['none', '<div class="dex-empty pc-no-match"><p>No partners match these filters here.</p><button class="key" id="pc-search-all" type="button">Search all Pokémon</button></div>']]
  } else if (!all) {
    const filled = new Map(rows.map((mon, index) => [mon.position, cards[index][1]]))
    cards = Array.from({length: selectedBox === 0 ? 6 : selectedBox === DAY_CARE ? 1 : 20}, (_, slot) => [`slot-${slot + 1}`, filled.get(slot + 1)
      || `<div class="pc-empty-slot"><span class="pc-slot">${selectedBox === DAY_CARE ? 'Empty' : `Slot ${slot + 1}`}</span></div>`])
  }
  MonGrid.paint($('#pc-grid'), cards, view)
}

// The open popup's Pokémon, by trade key so a refresh can redraw it with fresh data.
let shown = null
let shownMarkup = ['', '']
// A lock change in flight, and the message to show under the toggle.
let locking = {key: '', note: ''}
const viewer = () => String(PokeSim.base || '').startsWith('/view/') || latest?.viewer_only === true

function releaseMark(mon) {
  const next = mon.pc_value?.next
  if (mon.release_requested) return {tags: '<span class="tag pc-release-tag" title="Goes first at the next PC visit">Release asked</span>', label: 'release asked, goes first at the next PC visit'}
  if (!next) return {}
  return {tags: `<span class="tag pc-release-tag" title="Number ${next} in line when a catch needs a box slot">Next ${next}</span>`, label: `number ${next} in line for release`}
}

// A Release in flight, and the message to show under the button.
let releasing = {key: '', note: ''}

// By the value's reason, then its status.
const PLACES = {
  'For trade': 'Kept for a linked adventure. Goes only after every spare.',
  Family: 'Kept for a missing Pokédex entry. Goes only after every spare.',
  'Another letter': 'One more Unown letter. Goes only after every spare.',
  'Beside its shiny': 'Goes last of all, while its shiny trains toward level 100.',
  floor: 'Never released automatically.',
  kept: 'Goes only after every spare.',
}

function releasePanel(mon) {
  const value = mon.pc_value
  if (!value || mon.box === 0) return ''
  const esc = MonGrid.esc
  const place = mon.release_requested ? 'Goes first at the next PC visit.'
    : value.next ? `Number ${value.next} in line when a catch needs a box slot.`
      : PLACES[value.reason] || PLACES[value.status] || 'A spare.'
  const busy = releasing.key === mon.trade_key
  const note = releasing.key === `done:${mon.trade_key}` && releasing.note ? `<p class="lock-note" role="status">${esc(releasing.note)}</p>` : ''
  let control = ''
  if (!viewer() && fresh && mon.trade_key && !mon.trade_ambiguous) {
    if (mon.release_requested) {
      control = `<button type="button" class="key pc-release-cancel" data-release-key="${esc(mon.trade_key)}"${busy ? ' disabled' : ''}>Cancel release</button>`
    } else if (['Keep', 'Egg'].includes(value.reason)) {
      control = `<span class="micro">${value.reason === 'Keep' ? 'Set to Keep, so it cannot be released' : 'Eggs are never released'}</span>`
    } else {
      const last = value.reason === 'Only copy'
      const ask = last ? `<label class="field pc-release-confirm" for="pc-release-name"><span class="micro">Your only ${esc(mon.name)}. Type its name to release it</span><input id="pc-release-name" autocomplete="off" spellcheck="false"></label>` : ''
      control = `${ask}<button type="button" class="key pc-release-button" data-release-key="${esc(mon.trade_key)}"${busy ? ' disabled' : ''}>Release at next PC visit</button>`
    }
  }
  return `<section class="pc-value" aria-label="PC value"><h3 class="legend">PC value</h3><p class="pc-value-text">${esc(value.text)}</p><p class="micro">${esc(place)}</p><div class="pc-release-row">${control}</div>${note}</section>`
}

// The copy at the Day Care is never traded or released while it is there.
function dayCarePanel(mon) {
  if (!mon.day_care) return ''
  const fee = Number.isFinite(mon.fee) ? ` Taking it back now costs ₽${mon.fee.toLocaleString('en-US')}.` : ''
  return `<section class="pc-value" aria-label="Day Care"><h3 class="legend">Day Care</h3><p class="pc-value-text">It is taken back at level 100, and is never traded or released while it is here.</p><p class="micro">Left at the Day Care.${fee}</p></section>`
}

// Ask for one boxed Pokémon to go first at the next PC visit, or cancel that request.
async function requestRelease(button, cancel) {
  const key = button.dataset.releaseKey
  const mon = shown
  if (!key || !mon || mon.trade_key !== key || releasing.key === key) return
  releasing = {key, note: ''}
  button.disabled = true
  let note = cancel ? 'Release cancelled.' : 'Release asked. It goes at the next PC visit.'
  try {
    const confirm = $('#pc-detail-body #pc-release-name')?.value || ''
    const response = await PokeSim.fetch('/api/pc/release', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({key, box: mon.box, position: mon.position, confirm, cancel})})
    if (!response.ok) throw await PokeSim.refusal(response, 'Could not save the release.')
    for (const record of storage?.pokemon || []) {
      if (record.box === mon.box && record.position === mon.position) record.release_requested = !cancel
    }
  } catch (error) {
    note = error.message
  }
  releasing = {key: `done:${key}`, note}
  signature = ''
  render()
  if (shown?.trade_key === key && $('#pc-detail').open) redraw(current(key) || shown)
  await refresh()
}

async function setFavor(favor) {
  try {
    const response = await PokeSim.fetch('/api/pc/favor', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({favor: favor || null})})
    if (!response.ok) throw new Error('Could not save the release order.')
    if (latest) latest.pc_favor = favor || null
  } catch (_) {}
  signature = ''
  await refresh()
}

const requests = globalThis.RequestQueue?.popup({dialog: '#pc-detail', page: '#pc-request', entry: '#pc-entry', heading: 'pc-detail-name', close: '#pc-close'})

// What the queue's keys ask about, or null for one that no request can name.
function requestSubject(mon) {
  if (!fresh || !mon.trade_key || mon.egg || mon.day_care) return null
  const line = `${mon.name}, level ${mon.level}, ${mon.box === 0 ? 'party' : `box ${mon.box}`}, slot ${mon.position}`
  const place = mon.box === 0 ? {position: mon.position} : {box: mon.box, position: mon.position}
  return {id: mon.trade_key, kinds: mon.level < 100 ? ['evolve', 'train'] : ['evolve'], asks: {key: mon.trade_key, ...place},
    target: {key: mon.trade_key, ...place}, name: mon.nick || mon.name, level: mon.level, lines: {train: line, evolve: line}}
}

function detail(mon) {
  shown = mon
  const top = MonGrid.lockControl(mon, {viewer: viewer(), stale: !fresh, busy: locking.key && locking.key === mon.trade_key,
    note: locking.note && locking.key === `done:${mon.trade_key}` ? locking.note : ''})
  const markup = [MonGrid.detail(mon, {links: false, top, trade: false}) + releasePanel(mon) + dayCarePanel(mon), `${MonGrid.detailLinks(mon)}${tradeLink(mon)}`]
  const open = $('#pc-detail').open
  const [body, action] = markup
  // The footer holds the queue's keys, so it is written only when its own links change.
  if (action !== shownMarkup[1]) {
    $('#pc-trade-action').innerHTML = action
    if (requests) $('#pc-trade-action').insertBefore(requests.keys, $('#pc-trade-action .pc-trade-link'))
  }
  requests?.show(requestSubject(mon))
  if (open && markup.join() === shownMarkup.join()) return
  shownMarkup = markup
  $('#pc-detail-body').innerHTML = body
  if (!open) $('#pc-detail').showModal()
  fitSprites($('#pc-detail-body'))
}

function current(key) {
  return key && [...party, ...(storage?.pokemon || [])].find(mon => mon.trade_key === key)
}

// Keeps the popup's scroll, the typed name and focus on the lock.
function redraw(mon) {
  const focused = document.activeElement?.classList?.contains('lock-toggle')
  const typed = $('#pc-detail-body #pc-release-name')?.value
  const top = $('#pc-detail').scrollTop
  detail(mon)
  if (typed && $('#pc-detail-body #pc-release-name')) $('#pc-detail-body #pc-release-name').value = typed
  $('#pc-detail').scrollTop = top
  if (focused) $('#pc-detail-body .lock-toggle')?.focus()
}

async function toggleLock(button) {
  const key = button.dataset.lockKey
  const mon = shown
  if (!key || !mon || mon.trade_key !== key || locking.key === key || button.disabled) return
  const locked = MonGrid.isLocked(mon)
  const state = locked ? 'auto' : 'keep'
  locking = {key, note: ''}
  const apply = setting => {
    for (const record of [...party, ...(storage?.pokemon || [])]) if (record.trade_key === key) {
      record.trade_setting = setting
      record.trade_locked = setting === 'keep'
    }
  }
  // What the popup showed, which may come from trade_locked alone.
  const before = locked ? 'keep' : mon.trade_setting || 'auto'
  apply(state)
  redraw(current(key) || mon)
  let note = ''
  try {
    await MonGrid.saveLock(key, state)
  } catch (error) {
    apply(before)
    note = error.message
  }
  locking = {key: `done:${key}`, note}
  signature = ''
  render()
  if (shown?.trade_key === key && $('#pc-detail').open) redraw(current(key) || shown)
  await refresh()
}

function openRequested() {
  const slot = openSlot
  openSlot = 0
  if (!slot || $('#pc-scope').value === 'all') return
  const number = numbers.get(`${selectedBox}-${slot}`)
  if (!residents.has(number)) return
  const target = $(`[data-mon="${number}"]`)
  target?.classList.add('is-target')
  target?.scrollIntoView?.({block: 'center'})
  target?.focus?.()
  detail(residents.get(number))
}

function tradeLink(mon) {
  if (!fresh || !mon?.trade_key || mon.egg || mon.day_care) return ''
  return `<a class="key pc-trade-link" href="${PokeSim.base}/trading?tab=trade&mon=${encodeURIComponent(mon.trade_key)}">Trade</a>`
}


function show(status) {
  storage = status.storage
  MonGrid.generation('pc', status.generation)
  party = (status.party || []).map((mon) => ({...mon, box: 0, position: mon.slot}))
  daycare = status.daycare ? [{...status.daycare, box: DAY_CARE, position: 1, day_care: true}] : []
}

async function showSaved() {
  const status = await PokeSim.recall?.('pc')
  if (!status || fresh) return
  try {
    show(status)
    if (followActive && storage) selectedBox = storage.active_box
    $('#status').textContent = 'Updating…'
    $('#connection').title = 'Showing the PC as last seen while it updates'
    render()
  } catch (_) { storage = null
    party = []
    daycare = [] }
}

// The first answer also opens the slot the address names.
function apply(status) {
  const first = !fresh
  fresh = true
  latest = status
  show(status)
  if (followActive && storage) { selectedBox = storage.active_box
    followActive = false }
  if (first) PokeSim.remember?.('pc', status)
  $('#status').textContent = status.started ? 'Running' : 'Waiting'
  $('#connection').title = status.started ? 'Adventure in progress' : 'Waiting for the adventure'
  $('#connection').classList.remove('is-offline')
  render()
  const again = shown && $('#pc-detail').open && locking.key !== shown.trade_key && releasing.key !== shown.trade_key
    && document.activeElement?.id !== 'pc-release-name' && current(shown.trade_key)
  if (again) redraw(again)
  if (first) openRequested()
}

// The PC values wait on the game, so until the first full answer the boxes are also asked for without
// them. Whichever answer comes first is drawn.
async function quick() {
  try {
    const response = await PokeSim.fetch('/api/pokedex/status?view=pc&values=0', {cache: 'no-store'})
    const status = response.ok ? await response.json() : null
    if (status && !fresh) apply(status)
  } catch (_) {}
}

async function refresh() {
  // A fetch already in flight may carry an older state, so one more runs after it.
  if (busy) { refreshAgain = true
    return }
  busy = true
  refreshAgain = false
  if (!fresh) quick()
  try {
    const response = await PokeSim.fetch('/api/pokedex/status?view=pc', {cache: 'no-store'})
    if (!response.ok) throw new Error('Unavailable')
    apply(await response.json())
  } catch (_) {
    $('#status').textContent = 'Reconnecting…'
    $('#connection').title = ''
    $('#connection').classList.add('is-offline')
  } finally { busy = false }
  if (refreshAgain) await refresh()
}

$('#box-picker').onclick = (event) => {
  const button = event.target.closest('[data-box]')
  if (!button) return
  selectedBox = Number(button.dataset.box)
  followActive = false
  $('#pc-scope').value = 'box'
  render()
}
$('#mobile-box').onchange = (event) => {
  selectedBox = Number(event.target.value)
  followActive = false
  $('#pc-scope').value = 'box'
  render()
}
$('#pc-grid').onclick = (event) => {
  const button = event.target.closest('[data-mon]')
  if (button) return detail(residents.get(button.dataset.mon))
  if (event.target.closest('#pc-search-all')) searchAll()
}
if ($('#pc-strongest')) $('#pc-strongest').onclick = () => {
  switchView('all')
  $('#pc-search').value = ''
  $('#pc-rating').value = 'all'
  $('#pc-sort').value = 'battle_power'
  $('#pc-sort').onchange()
}
function switchView(view) {
  const previous = $('#pc-scope').value
  if (previous !== view) {
    viewQueries[previous] = $('#pc-search').value
    $('#pc-scope').value = view
    $('#pc-search').value = viewQueries[view]
  }
  render()
}
function searchAll() {
  viewQueries.all = $('#pc-search').value
  switchView('all')
  $('#pc-search').focus()
}
$('#pc-boxes-view').onclick = () => switchView('box')
$('#pc-all-view').onclick = () => switchView('all')
$('#pc-sort').onchange = () => {
  $('#pc-order').value = sortDefaults[$('#pc-sort').value]
  render()
}
$('#pc-order').onchange = render
for (const selector of ['#pc-search', '#pc-scope', '#pc-rating']) {
  $(selector).oninput = render
}
$('#pc-close').onclick = () => $('#pc-detail').close()
// Escape steps back from a request to the Pokémon first.
$('#pc-detail').oncancel = (event) => {
  if (!requests?.isOpen()) return
  event.preventDefault()
  requests.back()
}
$('#pc-detail').onclose = () => {
  shown = null
  requests?.closed()
  if (!locking.key || locking.key.startsWith('done:')) locking = {key: '', note: ''}
  if (!releasing.key || releasing.key.startsWith('done:')) releasing = {key: '', note: ''}
}
$('#pc-detail-body').onclick = (event) => {
  const button = event.target.closest?.('.lock-toggle')
  if (button) return toggleLock(button)
  const release = event.target.closest?.('.pc-release-button, .pc-release-cancel')
  if (release) return requestRelease(release, release.classList.contains('pc-release-cancel'))
}
$('#pc-favor').onchange = (event) => setFavor(event.target.value)
$('#pc-detail').onclick = (event) => {
  if (event.target !== $('#pc-detail')) return
  const rect = event.target.getBoundingClientRect()
  if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) event.target.close()
}
showSaved()
refresh()
setInterval(() => { if (!document.hidden) refresh() }, 5000)
document.addEventListener('visibilitychange', () => {
  if (document.hidden && latest) PokeSim.remember?.('pc', latest)
})
