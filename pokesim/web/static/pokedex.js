const $ = (selector) => document.querySelector(selector)
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[char]))
const num = (dex) => String(dex).padStart(3, '0')
const typeTags = (types) => PokemonTypes.badges(types)
let maxStat = 190
const STAT_CELLS = 19
const BANK_CELLS = 20
// "Registered" is the Pokédex state on every page. "Catches and gifts" is the counter of real arrivals.
const RECORD_LABELS = {caught: 'Registered', seen: 'Seen', unseen: 'Unseen'}
const RECORD_LAMPS = {caught: 'ok', seen: 'signal', unseen: ''}
const cells = (on, total) => Array.from({length: total}, (_, i) => i < on ? '<i class="on"></i>' : '<i></i>').join('')
const outOf = (n) => `${n}<span class="unit">/${dexTotal}</span>`
function paintBank(selector, value) {
  $(selector).innerHTML = cells(value > 0 ? Math.max(1, Math.round(value / dexTotal * BANK_CELLS)) : 0, BANK_CELLS)
}
const PLAN_LABELS = {available: 'Possible in this run', caught: 'Already registered', external: 'Needs another game', planned: 'Planned for this run', unavailable: 'Out of reach for now'}

let dexTotal = 151
let entries = []
let byDex = new Map()
let owned = new Set()
let seen = new Set()
let plan = new Map()
let held = new Map()
let shinySpecies = new Set()
// Species with a shiny seen in the wild but none acquired or held.
let shinySeen = new Set()
let catches = null
let maxed = new Set()
let perfectSpecies = new Set()
let highQualitySpecies = new Set()
let hunting = null
let openDex = null
let gridSignature = ''
let detailSignature = ''
let detailTrigger = null

const count = value => Number.isSafeInteger(value) && value >= 0 ? value : 0
const catchesAvailable = () => Boolean(catches) && catches.available !== false
const caughtCount = dex => catchesAvailable() ? count(catches.counts?.[dex]) : null
function trackingNote() {
  if (catches?.available === false) return 'Catch tracking is unavailable for this game.'
  if (catches?.complete_history) return 'Catches and gifts tracked from the start of this adventure.'
  if (Number.isFinite(catches?.started_at) && catches.started_at > 0) {
    return `Catches and gifts tracked since ${new Date(catches.started_at * 1000).toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'})}`
  }
  return 'Catch tracking has not started yet.'
}

function record(dex) {
  return owned.has(dex) ? 'caught' : seen.has(dex) ? 'seen' : 'unseen'
}

function matches(entry) {
  const query = $('#search').value.trim().toLowerCase()
  const type = $('#type-filter').value
  const filter = $('#status-filter').value
  if (query && !entry.name.toLowerCase().includes(query) && !num(entry.dex).includes(query.replace(/^#/, ''))) return false
  if (type !== 'all' && !entry.types.includes(type)) return false
  if (filter === 'available') return plan.get(entry.dex)?.status === 'available'
  if (filter === 'planned') return plan.get(entry.dex)?.status === 'planned'
  if (filter === 'maxed') return maxed.has(entry.dex)
  if (filter === 'unmastered') return !maxed.has(entry.dex)
  if (filter === 'quality') return highQualitySpecies.has(entry.dex)
  if (filter === 'three-held') return (held.get(entry.dex) || []).some(copy => copy.stars === 3)
  if (filter === 'perfect') return perfectSpecies.has(entry.dex)
  if (filter === 'shiny') return shinySpecies.has(entry.dex)
  if (filter === 'held') return held.has(entry.dex)
  if (filter !== 'all') return record(entry.dex) === filter
  return true
}

function sorted(rows) {
  const order = $('#sort').value
  const copy = [...rows]
  if (order === 'name') copy.sort((a, b) => a.name.localeCompare(b.name))
  if (order === 'total') copy.sort((a, b) => b.total - a.total)
  if (order === 'catch') copy.sort((a, b) => b.catch_rate - a.catch_rate || a.dex - b.dex)
  return copy
}

// The view a visitor picked. A change of it draws the grid afresh, and a poll does not.
const gridView = () => JSON.stringify(['#search', '#type-filter', '#status-filter', '#sort'].map(id => $(id).value))

function milestoneBadges(dex) {
  const seenOnly = !shinySpecies.has(dex) && shinySeen.has(dex)
    ? '<span class="tag shiny-badge shiny-seen-badge" title="A shiny one was seen in the wild, but none has been acquired.">★ Shiny seen</span>' : ''
  return `${PokemonTypes.shinyBadge({shiny: shinySpecies.has(dex)})}${seenOnly}${maxed.has(dex) ? '<span class="tag tag--warn mastery-badge"><span aria-hidden="true">⚑</span> Lv. 100</span>' : ''}${perfectSpecies.has(dex) ? '<span class="tag tag--signal perfect-badge"><span aria-hidden="true">★★★★</span> Perfect DV</span>' : highQualitySpecies.has(dex) ? '<span class="tag tag--ok dv-badge dv-stars-3" aria-label="3-star or better DVs found"><span aria-hidden="true">★★★</span> DV found</span>' : ''}`
}

function renderGrid() {
  if (!entries.length) return
  const rows = sorted(entries.filter(matches))
  $('#result-count').textContent = `${rows.length} Pokémon`
  const signature = JSON.stringify([rows, [...owned], [...seen], [...held], [...plan], hunting, catches, [...maxed], [...perfectSpecies], [...highQualitySpecies], [...shinySpecies], [...shinySeen]])
  if (signature === gridSignature) return
  gridSignature = signature
  const cards = rows.map((entry) => {
    const state = record(entry.dex)
    const copies = held.get(entry.dex)
    const note = RECORD_LABELS[state]
    const caught = caughtCount(entry.dex)
    const counts = `${caught === null ? 'Catches and gifts unavailable' : `Catches and gifts ${caught}`}, Held ${copies?.length || 0}`
    return [entry.dex, `<button class="dex-card ${state}${perfectSpecies.has(entry.dex) ? ' perfect-entry' : ''}" data-dex="${entry.dex}" aria-label="${esc(entry.name)}, number ${num(entry.dex)}, ${RECORD_LABELS[state]}${shinySpecies.has(entry.dex) ? ', shiny species found' : shinySeen.has(entry.dex) ? ', shiny seen' : ''}${maxed.has(entry.dex) ? ', level 100 reached' : ''}${perfectSpecies.has(entry.dex) ? ', perfect DV species found' : highQualitySpecies.has(entry.dex) ? ', 3-star or better DV species found' : ''}, ${counts}" aria-describedby="catch-tracking-note">
      <span class="dex-top"><span class="dex-num">${num(entry.dex)}</span>${entry.dex === hunting
        // The hunt flag takes the note's place, so the head stays one line.
        ? '<span class="tag tag--crit hunt-flag" title="The current expedition">Hunting</span>'
        : `<span class="card-note"><i class="lamp"${RECORD_LAMPS[state] ? ` data-on="${RECORD_LAMPS[state]}"` : ''} aria-hidden="true"></i>${esc(note)}</span>`}</span>
      <span class="plate plate--card ${PokemonTypes.portraitClass(entry.types)}"><img loading="lazy" src="${PokeSim.sprite(entry.dex)}" alt="" width="56" height="56"></span>
      <span class="dex-body"><strong class="dex-name">${esc(entry.name)}</strong><span class="card-types">${typeTags(entry.types)}</span><span class="milestone-badges">${milestoneBadges(entry.dex)}</span></span>
      <span class="card-counts">${counts}</span>
    </button>`]
  })
  if (!cards.length) cards.push(['none', '<p class="dex-empty">Nobody matches that search. Try another name, type, or filter.</p>'])
  MonGrid.paint($('#grid'), cards, gridView())
}

function statRow(label, value) {
  const on = Math.max(1, Math.min(STAT_CELLS, Math.round(value / maxStat * STAT_CELLS)))
  return `<div class="stat-row"><span class="micro">${esc(label)}</span><span class="meter" data-level="signal" aria-hidden="true">${cells(on, STAT_CELLS)}</span><b>${value}</b></div>`
}

function chip(step, direction) {
  return `<button class="evo-chip" data-dex="${step.dex}">
    <span class="plate plate--chip ${PokemonTypes.portraitClass(byDex.get(step.dex)?.types)}"><img loading="lazy" src="${PokeSim.sprite(step.dex)}" alt="" width="56" height="56"></span>
    <span><span class="micro">${direction}</span><strong>${esc(step.name)}</strong><small>${esc(step.label)}</small></span></button>`
}

const STAT_LABELS = {'Special Attack': 'Sp. Atk', 'Special Defense': 'Sp. Def'}
const DAY_TIMES = ['morning', 'day', 'night']
// A long list opens with this many places, or fewer when they pass this many lines.
const PLACES_SHOWN = 8
const PLACE_LINES = 24

// The server sends one row for each place, method and time. A place is one entry here: under each
// method, rows that say the same share a line and only their times add up.
function placesOf(locations) {
  const places = new Map()
  for (const row of locations) {
    const key = JSON.stringify([row.map ?? null, row.map_name])
    // A gift or a trade has no chance, because it is certain, so it goes first.
    if (!places.has(key)) places.set(key, {name: row.map_name, best: 0, methods: new Map()})
    const place = places.get(key)
    place.best = Math.max(place.best, row.chance ?? 101)
    if (!place.methods.has(row.method_label)) place.methods.set(row.method_label, {method: row.method, label: row.method_label, lines: new Map()})
    const lines = place.methods.get(row.method_label).lines
    const named = (row.time || 'any').split('/')
    const times = named[0] === 'any' ? DAY_TIMES : named.filter(time => DAY_TIMES.includes(time))
    // Gen II levels end with the time and the chance, which have fields of their own.
    const ending = row.time ? `, ${row.time}, ${row.chance}%` : ''
    const levels = ending && row.level_range?.endsWith(ending) ? row.level_range.slice(0, -ending.length) : row.level_range
    // "rare trees" is a condition, not a time of day, so it stays a fact of its own.
    const before = [row.rod, levels].filter(Boolean)
    const after = [times.length ? null : row.time, row.gives ? `Trade a ${row.gives}` : null, row.item ? `From the ${row.item}` : null, row.detail].filter(Boolean)
    const facts = JSON.stringify([before, row.chance, after])
    if (!lines.has(facts)) lines.set(facts, {before, chance: row.chance, after, times: new Set()})
    times.forEach(time => lines.get(facts).times.add(time))
  }
  for (const place of places.values()) for (const method of place.methods.values()) method.lines = lineTexts(method.lines.values())
  return [...places.values()].sort((a, b) => b.best - a.best)
}

// Two chances at the same levels and times are two slots of one place, so they share a line.
function lineTexts(lines) {
  const merged = new Map()
  for (const {before, chance, after, times} of lines) {
    const ending = [...after, ...(times.size < DAY_TIMES.length ? DAY_TIMES.filter(time => times.has(time)) : [])]
    const key = JSON.stringify([before, ending])
    if (!merged.has(key)) merged.set(key, {before, chances: [], ending})
    if (Number.isFinite(chance)) merged.get(key).chances.push(`${chance}%`)
  }
  return [...merged.values()].map(({before, chances, ending}) => [...before, chances.join(' and '), ...ending].filter(Boolean).join(', ')).filter(Boolean)
}

function placeEntry(place) {
  return `<li><strong>${esc(place.name)}</strong>${[...place.methods.values()].map(({method, label, lines}) =>
    `<span class="tag place-method ${esc(method)}">${esc(label)}</span><span class="place-facts">${lines.map(text => `<small>${esc(text)}</small>`).join('')}</span>`).join('')}</li>`
}

// Whether the long list of places is open. It lasts until another species or the popup's end.
let placesOpen = false
const placesKeyText = total => placesOpen ? 'Show fewer places' : `Show all ${total} places`
function placesList(places) {
  const list = (rows, extra = '') => `<ul class="place-list"${extra}>${rows.map(placeEntry).join('')}</ul>`
  const lines = shown => places.slice(0, shown).reduce((sum, {methods}) => [...methods.values()].reduce((total, method) => total + method.lines.length, sum), 0)
  // Pairs, because a wide list sets them two abreast.
  let shown = PLACES_SHOWN
  while (shown > 4 && lines(shown) > PLACE_LINES) shown -= 2
  if (places.length <= shown) return list(places)
  // The key sits above what it opens, so it never moves under the pointer or out of view.
  return `${list(places.slice(0, shown))}<div class="places-more"><button type="button" class="key" id="show-places" data-total="${places.length}" aria-expanded="${placesOpen}" aria-controls="more-places">${placesKeyText(places.length)}</button></div>${list(places.slice(shown),` id="more-places"${placesOpen ? '' : ' hidden'}`)}`
}

function togglePlaces(key) {
  placesOpen = !placesOpen
  key.setAttribute('aria-expanded', String(placesOpen))
  key.textContent = placesKeyText(key.dataset.total)
  $('#more-places').hidden = !placesOpen
}

// "Where to look" lists the wild places, so here they are one line with their number. A planned one keeps its name.
function sourceRows(sources) {
  const counted = source => source.kind === 'wild' && source.label === 'Wild encounter' && !source.planned
  // The detail reads "Place, method (times)", and a place can hold a comma itself.
  const names = new Set(sources.filter(counted).map(({detail}) => String(detail || '').replace(/ \([^)]*\)$/, '').replace(/, [^,]*$/, '')))
  const first = sources.find(counted)
  return sources.filter(source => source === first || !counted(source))
    .map(source => source === first ? {...source, detail: `${names.size} place${names.size === 1 ? '' : 's'}`} : source)
}

function sourceLine(source) {
  const flag = source.planned ? '<span class="tag tag--signal">Planned</span>' : source.external ? '<span class="tag">Outside this cartridge</span>' : ''
  return `<li><span class="tag place-method ${esc(source.kind)}">${esc(source.kind.replace(/_/g, ' '))}</span>
    <span class="place-facts"><strong>${esc(source.label)} ${flag}</strong><small>${esc(source.detail || '')}</small></span></li>`
}

// Where each card goes: 0 left, 1 right, 2 the whole row below. It takes the two columns that end
// closest together, and a card leaves its usual side or its column only when that helps.
function arrange(cards) {
  let best = null
  for (let code = 0; code < 3 ** cards.length; code++) {
    const spots = cards.map((_, i) => Math.floor(code / 3 ** i) % 3)
    if (cards.some((card, i) => card.wide && spots[i] !== 2)) continue
    if (spots.includes(0) !== spots.includes(1)) continue
    const end = side => cards.reduce((sum, card, i) => sum + (spots[i] === side ? card.height : 0), 0)
    // One item across the whole row leaves half of it bare. Of two equal swaps, the later card moves.
    const cost = Math.abs(end(0) - end(1)) + cards.reduce((sum, card, i) => sum + (card.wide || spots[i] === card.home ? 0
      : spots[i] < 2 ? 20 - i : card.items > 1 ? 40 : 90), 0)
    if (!best || cost < best.cost) best = {cost, spots}
  }
  return best.spots
}

const CARD_SIDES = {copies: 0, sources: 0, family: 0, base: 1, places: 0}
const twoColumns = globalThis.matchMedia?.('(min-width: 641px)')
function layOutCards() {
  const grid = $('#detail-body .pc-detail-grid')
  const found = new Map([...(grid?.querySelectorAll('.pc-card') || [])].map(card => [card.className.match(/pc-card-(\w+)/)[1], card]))
  if (!found.size) return
  // Moving a card takes the focus from a key inside it.
  const focused = document.activeElement
  const names = Object.keys(CARD_SIDES).filter(name => found.has(name))
  // One flat list in reading order first: the whole layout on a phone, and what the heights are read from.
  grid.replaceChildren(...names.map(name => found.get(name)), found.get('learns'))
  for (const name of names) found.get(name).classList.remove('pc-card--wide')
  if (twoColumns?.matches) {
    const spots = arrange(names.map(name => {
      const card = found.get(name)
      return {name, height: card.offsetHeight, home: CARD_SIDES[name], wide: Boolean(card.querySelector('#show-places')),
        items: name === 'base' ? 2 : card.querySelectorAll('li, .evo-chip').length}
    }))
    const columns = [0, 1].map(side => names.filter((_, i) => spots[i] === side)).filter(column => column.length).map(column => {
      const node = document.createElement('div')
      node.className = 'dex-column'
      node.append(...column.map(name => found.get(name)))
      return node
    })
    const wide = names.filter((_, i) => spots[i] === 2)
    for (const name of wide) found.get(name).classList.add('pc-card--wide')
    const cards = list => list.map(name => found.get(name))
    grid.replaceChildren(...cards(wide.filter(name => name === 'copies')), ...columns, ...cards(wide.filter(name => name !== 'copies')), found.get('learns'))
  }
  if (focused !== document.activeElement && grid.contains(focused)) focused.focus({preventScroll: true})
}
twoColumns?.addEventListener('change', layOutCards)

function renderDetail(dex, refresh = false) {
  const entry = byDex.get(dex)
  if (!entry) return
  if (openDex === null) detailTrigger = document.activeElement
  const dialog = $('#detail')
  const previousScroll = dialog.scrollTop
  const onPlacesKey = document.activeElement?.id === 'show-places'
  if (openDex !== dex) placesOpen = false
  openDex = dex
  const state = record(dex)
  const project = plan.get(dex)
  const copies = held.get(dex) || []
  const signature = JSON.stringify([entry, state, project, copies, hunting, catches, maxed.has(dex), perfectSpecies.has(dex), highQualitySpecies.has(dex), shinySpecies.has(dex), shinySeen.has(dex)])
  if (refresh && signature === detailSignature) return
  detailSignature = signature
  const partyCount = copies.filter(copy => copy.where.startsWith('Party slot ')).length
  const pcCount = copies.filter(copy => copy.where.startsWith('Box ')).length
  const dayCareCount = copies.filter(copy => copy.box === 'daycare').length
  const moves = entry.moves.map((move) => `<tr><td>${move.level ? `Lv. ${move.level}` : 'Start'}</td><td>${esc(move.name)}</td>
    <td>${typeTags([move.type])}</td><td>${move.power || 'N/A'}</td><td>${move.accuracy ? `${move.accuracy}%` : 'N/A'}</td><td>${move.pp ?? 'N/A'}</td></tr>`).join('')
  const card = MonGrid.detailCard
  const cell = (label, value) => `<div class="pc-sum pc-readout"><dt class="micro">${label}</dt><dd>${value}</dd></div>`
  const fact = (label, value) => `<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`
  // In reading order. layOutCards puts them side by side on a wide screen.
  const cards = [
    copies.length ? card('copies', 'With you right now', '', `<ul class="copy-list">${copies.map((copy, index) => copyRow(copy, index, entry)).join('')}</ul>`) : '',
    project?.sources?.length ? card('sources', 'How the sim gets it', '', `<ul class="place-list source-list">${sourceRows(project.sources).map(sourceLine).join('')}</ul>`) : '',
    entry.evolves_from.length || entry.evolves_to.length ? card('family', 'Family', '', `<div class="dex-card-body evo-row">${entry.evolves_from.map((step) => chip(step, 'Evolves from')).join('')}${entry.evolves_to.map((step) => chip(step, 'Evolves into')).join('')}</div>`) : '',
    card('base', 'Base stats', `<span class="pc-card-note">Total ${entry.total}</span>`, `<div class="dex-card-body"><div class="stat-rows">${Object.entries(entry.stats).map(([label, value]) => statRow(STAT_LABELS[label] || label, value)).join('')}</div>
      <dl class="pc-facts">${fact('Catch rate', `${entry.catch_rate} of 255`)}${fact('Level curve', entry.growth)}${entry.hms.length ? fact('Field moves', entry.hms.join(', ')) : ''}</dl></div>`),
    card('places', 'Where to look', '', entry.locations.length ? placesList(placesOf(entry.locations))
      : '<p class="detail-meta pc-card-empty">No encounters in this version. Evolution, a trade, or another cartridge is the way in.</p>'),
    card('learns', 'Moves it learns on its own', '', `<div class="move-scroll" tabindex="0" role="region" aria-label="Moves it learns on its own"><table class="move-table"><thead><tr><th>When</th><th>Move</th><th>Type</th><th>Power</th><th>Acc.</th><th>PP</th></tr></thead><tbody>${moves}</tbody></table></div>`),
  ]
  const links = Object.keys(entry.links).length ? `<nav class="pc-detail-links dex-links" aria-label="Read more"><span class="micro" aria-hidden="true">Read more</span>
    <a class="key" href="${esc(entry.links.bulbapedia)}" target="_blank" rel="noreferrer">Bulbapedia</a>
    <a class="key" href="${esc(entry.links.serebii)}" target="_blank" rel="noreferrer">Serebii</a>
    <a class="key" href="${esc(entry.links.wikipedia)}" target="_blank" rel="noreferrer">Wikipedia</a></nav>` : ''
  $('#detail-body').innerHTML = `
    <div class="pc-detail-head"><div class="plate plate--bay ${PokemonTypes.portraitClass(entry.types)}"><img src="${PokeSim.sprite(dex)}" alt="${esc(entry.name)}" width="56" height="56"></div>
      <div class="pc-detail-id"><p class="micro">No. ${num(dex)}</p><h2 id="detail-name">${esc(entry.name)}</h2>
        <p class="pc-detail-line"><i class="lamp"${RECORD_LAMPS[state] ? ` data-on="${RECORD_LAMPS[state]}"` : ''} aria-hidden="true"></i> ${RECORD_LABELS[state]}${entry.dex === hunting ? ', current expedition' : ''}</p></div>
      <div class="pc-tags pc-detail-tags"><span class="type-tags">${typeTags(entry.types)}</span>${milestoneBadges(dex)}</div></div>
    <div class="pc-detail-summary"><dl class="pc-readouts">${cell('Catches and gifts', caughtCount(dex) ?? 'Unavailable')}${cell('Held', copies.length)}${cell('Party', partyCount)}${cell('PC', pcCount)}${dayCareCount ? cell('Day Care', dayCareCount) : ''}</dl></div>
    ${catches?.complete_history && catchesAvailable() ? '' : `<p class="detail-meta dex-tracking">${esc(trackingNote())}</p>`}
    ${project && state !== 'caught' ? `<p class="plan-note"><b>${esc(PLAN_LABELS[project.status] || 'Status')}</b> ${esc(project.reason || '')}</p>` : ''}
    <div class="pc-detail-grid">${cards.join('')}</div>${links}`
  $('#dex-in-pc').href = `${PokeSim.base}/pc?scope=all&q=%23${num(dex)}&sort=power&order=desc`
  if (!refresh && !dialog.open) dialog.showModal()
  layOutCards()
  fitSprites($('#detail-body'))
  dialog.scrollTop = refresh ? previousScroll : 0
  if (onPlacesKey && refresh) $('#show-places')?.focus({preventScroll: true})
  // Drawing again can take away the key that had focus, such as a family member's.
  if (document.activeElement === document.body) $('#close-detail').focus({preventScroll: true})
  history.replaceState(null, '', `#${num(dex)}`)
}

// One Pokémon with you, as a key that shows its full record in place of the entry.
function copyRow(copy, index, entry) {
  const name = copy.nick || entry.name
  const rating = copy.stars ? `${copy.stars}★ DVs` : 'DVs unknown'
  const label = `Open ${name}, level ${copy.level}, ${copy.where}, ${copy.stars ? `${copy.stars}-star DVs` : 'DVs unknown'}${copy.shiny ? ', shiny' : ''}`
  return `<li><button type="button" class="copy-open" data-copy="${index}" aria-label="${esc(label)}"><span class="copy-text"><strong>${esc(name)}</strong>${PokemonTypes.shinyBadge(copy)}<span>Lv. ${copy.level}, ${esc(copy.where)}, ${rating}</span></span><span class="copy-go" aria-hidden="true">›</span></button></li>`
}

// The Pokédex only knows who holds a species. The full record comes from the PC's own data:
// its saved copy paints at once, then the server's answer replaces it. A copy is matched by
// where it sits (party slot, or box and slot) and checked against its species and nickname.
let copyOpen = null
let copyRun = 0
const pcLink = copy => `${PokeSim.base}/pc?box=${copy.box === 0 ? 'party' : copy.box}&slot=${copy.slot}`
function findPartner(full, copy, dex) {
  // The Day Care holds one copy, with no box or slot of its own.
  if (copy.box === 'daycare') {
    const found = full?.daycare
    return found?.dex === dex && (found.nick || '') === (copy.nick || '')
      ? PokemonTypes.asEgg({...found, box: copy.box, position: copy.slot, day_care: true}) : null
  }
  const list = copy.box === 0 ? full?.party : full?.storage?.pokemon
  const found = (list || []).find(partner => partner?.dex === dex && (partner.nick || '') === (copy.nick || '')
    && (copy.box === 0 ? partner.slot === copy.slot : partner.box === copy.box && partner.position === copy.slot))
  return found ? PokemonTypes.asEgg({...found, box: copy.box, position: copy.slot}) : null
}

function showPartner(partner, copy, note = '') {
  const where = copy.box === 'daycare' ? 'At the Day Care' : copy.box === 0 ? `Party, slot ${copy.slot}` : `Box ${copy.box}, slot ${copy.slot}`
  $('#copy-body').innerHTML = partner ? MonGrid.detail(partner, {links: false})
    : `<div class="pc-detail-head"><div class="pc-detail-id"><p class="micro">${where}</p><h2 id="pc-detail-name">${esc(copy.nick || byDex.get(openDex)?.name || '')}</h2><p class="pc-detail-line">${esc(note)}</p></div></div>`
  $('#copy-links').innerHTML = `${partner ? MonGrid.detailLinks(partner, {dex: false}) : ''}<a class="key pc-show-link" aria-label="Show in PC" href="${pcLink(copy)}"><span class="key-long">Show in PC</span><span class="key-short">In PC</span></a>`
  fitSprites($('#copy-body'))
}

// The popup shows either the entry or one copy, never two boxes.
function swapView(copy) {
  $('#dex-entry').hidden = copy
  $('#dex-copy').hidden = !copy
  $('#detail').setAttribute('aria-labelledby', copy ? 'pc-detail-name' : 'detail-name')
}

async function openCopy(index) {
  const dex = openDex
  const copy = (held.get(dex) || [])[index]
  if (!copy) return
  const run = ++copyRun
  const current = () => run === copyRun
  copyOpen = {index, scroll: $('#detail').scrollTop}
  showPartner(null, copy, 'Loading…')
  swapView(true)
  $('#detail').scrollTop = 0
  $('#copy-back').focus()
  let shown = false
  try {
    const saved = findPartner(await PokeSim.recall?.('pc'), copy, dex)
    if (saved && current()) { showPartner(saved, copy)
      shown = true }
  } catch (_) {}
  try {
    // The popup never shows the PC values, which wait on the game, so it asks without them.
    const response = await PokeSim.fetch('/api/pokedex/status?view=pc&values=0', {cache: 'no-store'})
    if (!response.ok) throw new Error('Unavailable')
    const full = await response.json()
    PokeSim.remember?.('pc', full)
    if (!current()) return
    const partner = findPartner(full, copy, dex)
    showPartner(partner, copy, partner ? '' : 'It has moved since the Pokédex last updated. Show in PC finds where it is now.')
  } catch (_) {
    if (current() && !shown) showPartner(null, copy, 'Its full record could not be loaded. Try again in a moment.')
  }
}

// Back shows the entry where it was scrolled to, with focus on the row that opened the copy.
function closeCopy() {
  if (!copyOpen) return
  const {index, scroll} = copyOpen
  copyOpen = null
  copyRun++
  swapView(false)
  $('#detail').scrollTop = scroll;
  ($(`#detail-body [data-copy="${index}"]`) || $('#close-detail')).focus({preventScroll: true})
}

// Portrait scaling is shared; see panel.js.
const fitSprites = (root) => globalThis.Panel?.fitSprites?.(root)

// A live repaint may have replaced the card that opened the popup, so find its new copy by number.
function detailClosed() {
  closeCopy()
  // An address with a number opens an entry that no card did.
  const dex = detailTrigger?.closest?.('.dex-card')?.dataset.dex || openDex
  openDex = null
  const kept = detailTrigger?.isConnected && detailTrigger !== document.body
  const trigger = kept ? detailTrigger : $(`#grid [data-dex="${dex}"]`)
  trigger?.focus()
  history.replaceState(null, '', location.pathname)
}

function step(offset) {
  if (openDex === null) return
  const next = Math.min(dexTotal, Math.max(1, openDex + offset))
  renderDetail(next)
}

function renderHolders(status) {
  const party = status.party || []
  const storage = status.storage
  const stored = storage?.pokemon || []
  held = new Map()
  const add = (dex, copy) => {
    if (!dex) return
    held.set(dex, [...(held.get(dex) || []), copy])
  }
  party.forEach((mon) => add(mon.dex, {nick: mon.nick, level: mon.level, stars: mon.dv_stars, shiny: mon.shiny, where: `Party slot ${mon.slot}`, box: 0, slot: mon.slot}))
  stored.forEach((mon) => add(mon.dex, {nick: mon.nick, level: mon.level, stars: mon.dv_stars, shiny: mon.shiny, where: `Box ${mon.box}`, box: mon.box, slot: mon.position}))
  // The copy at the Day Care is still held. The PC opens it from its own place.
  for (const mon of [status.daycare].filter(Boolean)) add(mon.dex, {nick: mon.nick, level: mon.level, stars: mon.dv_stars, shiny: mon.shiny, where: 'At the Day Care', box: 'daycare', slot: 1})

}

async function loadReference() {
  const response = await PokeSim.fetch('/api/pokedex')
  if (!response.ok) throw new Error('The Pokédex could not be opened.')
  const data = await response.json()
  fresh = true
  showReference(data)
  // The reference only changes with the cartridge; its ETag says whether the saved copy is current.
  const etag = response.headers?.get?.('etag') || ''
  if (!etag || etag !== savedReference) PokeSim.remember?.('dex-reference', {etag, data})
}

function showReference(data) {
  entries = data.entries
  dexTotal = data.count || entries.length
  const regions = data.generation === 2 ? 'Johto and Kanto' : 'Kanto'
  document.title = `The ${regions} Pokédex. · pokesim`
  $('.skip-link').textContent = 'Skip to the Pokédex.'
  $('.who .micro').textContent = `${regions}, ${dexTotal} entries`
  $('.dex-lede').textContent = `Pick any species for its stats, family, where to find it in ${regions}, and the moves it learns.`
  for (const id of ['#owned-meter', '#seen-meter', '#maxed-meter']) $(id).max = dexTotal
  maxStat = data.generation === 2 ? 255 : 190
  byDex = new Map(entries.map((entry) => [entry.dex, entry]))
  const types = [...new Set(entries.flatMap((entry) => entry.types))].sort()
  $('#type-filter').innerHTML = '<option value="all">Every type</option>' + types.map((type) => `<option value="${esc(type)}">${esc(type)}</option>`).join('')
}

async function fetchStatus() {
  const response = await PokeSim.fetch('/api/pokedex/status?view=dex', {cache: 'no-store'})
  if (!response.ok) throw new Error('Unavailable')
  return response.json()
}

async function refreshStatus(pending = fetchStatus(), saved = false) {
  try {
    const status = await pending
    if (saved && fresh) return
    if (!saved) latest = status
    const shiny = status.shiny || {}
    shinySpecies = new Set(shiny.collection_species || [])
    shinySeen = new Set(shiny.seen_species || [])
    catches = status.catches || null
    const goals = status.milestones || {}
    maxed = new Set(goals.level_100 || [])
    perfectSpecies = new Set(goals.perfect_collection || goals.perfect_species || [])
    highQualitySpecies = new Set([...(goals.high_quality_species || []), ...(goals.perfect_species || [])])
    $('#sum-maxed').innerHTML = outOf(maxed.size)
    $('#maxed-meter').value = maxed.size
    paintBank('#maxed-cells', maxed.size)
    $('#sum-perfect').innerHTML = outOf(perfectSpecies.size)
    $('#perfect-meter').value = perfectSpecies.size
    paintBank('#perfect-cells', perfectSpecies.size)
    $('#sum-shiny').innerHTML = outOf(shinySpecies.size)
    $('#shiny-meter').value = shinySpecies.size
    paintBank('#shiny-cells', shinySpecies.size)
    owned = new Set(status.owned || [])
    seen = new Set(status.seen || [])
    plan = new Map((status.plan || []).map((row) => [row.dex, row]))
    hunting = (status.plan || []).find((row) => row.species === status.hunting)?.dex ?? null
    $('#connection').classList.remove('is-offline')
    $('#status').textContent = saved ? 'Updating…' : status.started ? 'Running' : 'Waiting'
    $('#connection').title = saved ? 'Showing the Pokédex as last seen while it updates'
      : status.started ? 'Adventure in progress' : 'Waiting for the adventure'
    $('#sum-owned').innerHTML = outOf(owned.size)
    $('#sum-seen').innerHTML = outOf(seen.size)
    $('#catch-tracking-note').textContent = trackingNote()
    $('#owned-meter').value = owned.size
    $('#seen-meter').value = seen.size
    paintBank('#owned-cells', owned.size)
    paintBank('#seen-cells', seen.size)
    renderHolders(status)
    renderGrid()
    if (openDex !== null) renderDetail(openDex, true)
  } catch (_) {
    if (saved) return
    $('#connection').classList.add('is-offline')
    $('#status').textContent = 'Reconnecting…'
    $('#connection').title = ''
  }
}

document.addEventListener('click', (event) => {
  const row = event.target.closest('[data-copy]')
  if (row) return openCopy(Number(row.dataset.copy))
  const places = event.target.closest('#show-places')
  if (places) return togglePlaces(places)
  const card = event.target.closest('[data-dex]')
  if (card && card.dataset.dex) renderDetail(Number(card.dataset.dex))
})
$('#close-detail').onclick = () => $('#detail').close()
$('#prev-mon').onclick = () => step(-1)
$('#next-mon').onclick = () => step(1)
$('#copy-back').onclick = closeCopy
$('#detail').onclose = detailClosed
// Escape steps back from a copy to the entry first.
$('#detail').oncancel = (event) => {
  if (!copyOpen) return
  event.preventDefault()
  closeCopy()
}
$('#detail').onclick = (event) => {
  if (event.target !== $('#detail')) return
  const rect = event.target.getBoundingClientRect()
  if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) $('#detail').close()
}
for (const control of ['#search', '#type-filter', '#status-filter', '#sort']) {
  $(control).oninput = renderGrid
}
window.addEventListener('keydown', (event) => {
  if (openDex === null || copyOpen) return
  if (event.key === 'ArrowLeft') step(-1)
  if (event.key === 'ArrowRight') step(1)
})

// Paint the Pokédex as it was last seen while the fresh one loads. It is only looked at:
// the page offers nothing that acts.
let fresh = false
let latest = null
let savedReference = ''
async function showSaved() {
  const [reference, status] = await Promise.all([PokeSim.recall?.('dex-reference'), PokeSim.recall?.('dex-status')])
  if (reference?.etag) savedReference = reference.etag
  if (!reference?.data || !status || fresh) return
  try {
    showReference(reference.data)
    await refreshStatus(Promise.resolve(status), true)
    const requested = Number(location.hash.replace('#', ''))
    if (openDex === null && requested >= 1 && requested <= dexTotal) renderDetail(requested)
  } catch (_) {}
}
showSaved()
document.addEventListener('visibilitychange', () => {
  if (document.hidden && latest) PokeSim.remember?.('dex-status', latest)
})

// The status request starts at once, but counts paint only after the reference sets
// dexTotal, so a Gen II Pokédex never flashes the Gen I total of 151.
const firstStatus = fetchStatus()
firstStatus.catch(() => {})
loadReference().then(async () => {
  renderGrid()
  await refreshStatus(firstStatus)
  if (latest) PokeSim.remember?.('dex-status', latest)
  const requested = Number(location.hash.replace('#', ''))
  if (openDex === null && requested >= 1 && requested <= dexTotal) renderDetail(requested)
}).catch(() => {
  $('#grid').innerHTML = '<p class="dex-empty">The Pokédex data could not be loaded. Refresh to try again.</p>'
  refreshStatus(firstStatus)
})
setInterval(() => { if (!document.hidden) refreshStatus() }, 12000)
