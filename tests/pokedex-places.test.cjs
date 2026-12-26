// The Pokédex popup lists each place once, with its times, methods and rods merged and no fact lost.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const test = require('node:test')
const vm = require('node:vm')
const source = ['types', 'mon-grid', 'pokedex'].map(name => fs.readFileSync(`pokesim/web/static/${name}.js`, 'utf8')).join('\n{}\n')
const settle = async () => {
  for (const tick of [1, 2, 3]) await new Promise(resolve => setImmediate(resolve))
}

const entry = extra => ({dex: 25, name: 'Pikachu', types: ['Electric'], stats: {HP: 35, 'Special Attack': 50, 'Special Defense': 40},
  total: 320, catch_rate: 190, growth: 'Medium Fast', moves: [], evolves_from: [], evolves_to: [], locations: [], hms: ['Strength', 'Flash'],
  links: {bulbapedia: 'https://example.com/b', serebii: 'https://example.com/s', wikipedia: 'https://example.com/w'}, ...extra})

async function popup(extra, status = {}) {
  const elements = new Map()
  const element = selector => {
    if (!elements.has(selector)) elements.set(selector, {
      value: ['#type-filter', '#status-filter'].includes(selector) ? 'all' : '',
      innerHTML: '', textContent: '', hidden: false, scrollTop: 0, focus() {}, showModal() { this.open = true },
      classList: {add() {}, remove() {}}, querySelectorAll: () => [],
    })
    return elements.get(selector)
  }
  const context = vm.createContext({
    document: {querySelector: element, activeElement: element('#search'), hidden: false, addEventListener() {}},
    window: {addEventListener() {}}, location: {hash: '', pathname: '/pokedex'},
    history: {replaceState() {}}, setInterval() {},
    PokeSim: {base: '', sprite: dex => `/sprites/${dex}.png`, fetch: async path => ({ok: true,
      json: async () => path === '/api/pokedex' ? {entries: [entry(extra)], generation: 2, count: 251}
        : {started: true, owned: [], seen: [], ...status}})},
  })
  vm.runInContext(source, context)
  await settle()
  context.renderDetail(25)
  return element('#detail-body').innerHTML
}

const wild = (map_name, method_label, time, chance, levels, rod = null) => ({map: map_name.length, map_name,
  method: method_label.toLowerCase(), method_label, rod, time, chance, level_range: `${levels}, ${time}, ${chance}%`})
const text = html => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
const section = (html, name) => html.match(new RegExp(`<section class="pc-card pc-card-${name}[^]*?</section>`))?.[0] || ''
const rows = (html, name) => [...section(html, name).matchAll(/<li[^>]*>([^]*?)<\/li>/g)].map(match => text(match[1]))

test('one place with the same levels and chance all day is one entry without a time', async () => {
  const html = await popup({locations: ['morning', 'day', 'night'].map(time => wild('Route 2', 'Grass', time, 5, 'Lv. 4'))})
  assert.deepEqual(rows(html, 'places'), ['Route 2 Grass Lv. 4, 5%'])
})

test('part of the day is named, and "any" is no time text', async () => {
  const html = await popup({locations: [
    wild('Route 1', 'Grass', 'day', 30, 'Lv. 3'), wild('Route 1', 'Grass', 'morning', 30, 'Lv. 3'),
    wild('Lake', 'Surf', 'any', 20, 'Lv. 10 to 15')]})
  assert.deepEqual(rows(html, 'places'), ['Route 1 Grass Lv. 3, 30%, morning, day', 'Lake Surf Lv. 10 to 15, 20%'])
})

test('different levels or chances at one place stay apart, each with its own times', async () => {
  const html = await popup({locations: [
    wild('Route 1', 'Grass', 'morning', 30, 'Lv. 3'), wild('Route 1', 'Grass', 'day', 10, 'Lv. 3'),
    wild('Route 1', 'Grass', 'night', 30, 'Lv. 3 to 5')]})
  assert.deepEqual(rows(html, 'places'), ['Route 1 Grass Lv. 3, 30%, morning Lv. 3, 10%, day Lv. 3 to 5, 30%, night'])
})

test('rods and methods share their place, and one method is stamped once', async () => {
  const html = await popup({locations: [
    wild('Route 42', 'Fishing', 'any', 85, 'Lv. 10', 'Old Rod'),
    wild('Route 42', 'Fishing', 'morning/day', 35, 'Lv. 20', 'Good Rod'), wild('Route 42', 'Fishing', 'night', 35, 'Lv. 20', 'Good Rod'),
    wild('Route 42', 'Surf', 'any', 10, 'Lv. 15')]})
  assert.deepEqual(rows(html, 'places'), ['Route 42 Fishing Old Rod, Lv. 10, 85% Good Rod, Lv. 20, 35% Surf Lv. 15, 10%'])
})

test('two chances for the same rod, levels and times share a line that shows both', async () => {
  const html = await popup({locations: [
    wild('Route 42', 'Fishing', 'any', 55, 'Lv. 20', 'Good Rod'),
    wild('Route 42', 'Fishing', 'morning/day', 10, 'Lv. 20', 'Good Rod'), wild('Route 42', 'Fishing', 'night', 10, 'Lv. 20', 'Good Rod')]})
  assert.deepEqual(rows(html, 'places'), ['Route 42 Fishing Good Rod, Lv. 20, 55% and 10%'])
})

test('places with many lines each open with fewer places', async () => {
  const html = await popup({locations: Array.from({length: 12}, (_, i) => ['Old Rod', 'Good Rod', 'Super Rod', 'Any Rod']
    .map(rod => wild(`Route ${i}`, 'Fishing', 'any', 50, 'Lv. 10', rod))).flat()})
  const [first, rest] = section(html, 'places').split(/<button[^]*?<\/button>/)
  assert.equal(first.match(/<li/g).length, 6)
  assert.equal(rest.match(/<li/g).length, 6)
  assert.match(html, /Show all 12 places/)
})

test('a condition that is not a time of day is kept', async () => {
  const html = await popup({locations: [
    wild('Route 26', 'Headbutt', 'any', 50, 'Lv. 10'), wild('Route 26', 'Headbutt', 'rare trees', 50, 'Lv. 10')]})
  assert.deepEqual(rows(html, 'places'), ['Route 26 Headbutt Lv. 10, 50% Lv. 10, 50%, rare trees'])
})

test('a Generation I row, a gift, a trade and a fossil keep every fact', async () => {
  const html = await popup({locations: [
    {map: 7, map_name: 'Fuchsia City', method: 'fish', method_label: 'Fishing', rod: 'Super Rod', gives: null, item: null, level_range: 'Lv. 15'},
    {map: 7, map_name: 'Fuchsia City', method: 'fish', method_label: 'Fishing', rod: 'Good Rod', gives: null, item: null, level_range: 'Lv. 10'},
    {map: 1, map_name: 'Lab', method: 'fossil', method_label: 'Fossil revival', rod: null, gives: null, item: 'Dome Fossil', level_range: 'Lv. 30'},
    {map: 2, map_name: 'House', method: 'trade', method_label: 'In-game trade', rod: null, gives: 'Abra', item: null, level_range: null},
    {map: null, map_name: 'Corner', method: 'prize', method_label: 'Game Corner prize', level_range: null, detail: '100 coins'}]})
  assert.deepEqual(rows(html, 'places'), ['Fuchsia City Fishing Super Rod, Lv. 15 Good Rod, Lv. 10',
    'Lab Fossil revival Lv. 30, From the Dome Fossil', 'House In-game trade Trade a Abra', 'Corner Game Corner prize 100 coins'])
})

test('a long list opens with its best eight places and a key that counts them all', async () => {
  const html = await popup({locations: Array.from({length: 30}, (_, i) => wild(`Route ${'x'.repeat(i)}`, 'Surf', 'any', i + 1, 'Lv. 5'))})
  const places = section(html, 'places')
  const [first, rest] = places.split(/<button[^]*?<\/button>/)
  assert.equal(first.match(/<li/g).length, 8)
  assert.match(text(first), /30%.*29%.*28%/)
  assert.equal(rest.match(/<li/g).length, 22)
  assert.match(rest, /^\s*<\/div>\s*<ul[^>]*\bhidden\b/)
  assert.match(places, /<button[^>]*aria-expanded="false"[^>]*>Show all 30 places<\/button>/)
  assert.doesNotMatch(await popup({locations: [wild('Route 1', 'Surf', 'any', 5, 'Lv. 5')]}), /Show all/)
})

const spot = (detail, planned = false) => ({kind: 'wild', label: 'Wild encounter', detail, planned, external: false})
test('wild places are one line with their number, before the other ways', async () => {
  const sources = [spot('Route 2, grass (day, morning, night)'), spot('Route 2, old rod'), spot('Lake, three at once, surf'),
    {kind: 'evolve', label: 'Evolution', detail: 'Pichu with high friendship', planned: false, external: false},
    {kind: 'wild', label: 'Unown hunt', detail: 'After the puzzles', planned: false, external: false},
    {kind: 'time_capsule', label: 'Time Capsule', detail: 'Trade from Red', planned: false, external: true}]
  const html = await popup({}, {plan: [{dex: 25, status: 'available', sources}]})
  assert.deepEqual(rows(html, 'sources'), ['wild Wild encounter 2 places', 'evolve Evolution Pichu with high friendship',
    'wild Unown hunt After the puzzles', 'time capsule Time Capsule Outside this cartridge Trade from Red'])
})

test('a planned wild place is named, with its flag', async () => {
  const sources = [spot('Route 2, grass (night)', true), spot('Route 4, grass (day)')]
  const html = await popup({}, {plan: [{dex: 25, status: 'planned', sources}]})
  assert.deepEqual(rows(html, 'sources'), ['wild Wild encounter Planned Route 2, grass (night)', 'wild Wild encounter 1 place'])
})

test('stat labels are short, the facts have labels, and the generation notes are gone', async () => {
  const base = section(await popup({}), 'base')
  assert.match(base, />Sp\. Atk</)
  assert.match(base, />Sp\. Def</)
  assert.deepEqual([...base.matchAll(/<dt>([^<]+)<\/dt><dd>([^<]+)<\/dd>/g)].map(match => match.slice(1)),
    [['Catch rate', '190 of 255'], ['Level curve', 'Medium Fast'], ['Field moves', 'Strength, Flash']])
  assert.doesNotMatch(base, /Separate Special|shares one Special|detail-meta/)
})

test('a move without an accuracy never reads as a percentage', async () => {
  const move = {level: 5, name: 'Swift', type: 'Normal', power: 60, accuracy: null, pp: 20}
  const html = await popup({moves: [move, {...move, accuracy: 95}]})
  assert.doesNotMatch(html, /N\/A%/)
  assert.match(html, /<td>95%<\/td>/)
})

test('the tracking note shows only when tracking began after the adventure', async () => {
  const counts = {counts: {}, total: 0, available: true}
  assert.doesNotMatch(await popup({}, {catches: {...counts, complete_history: true}}), /dex-tracking/)
  assert.match(await popup({}, {catches: {...counts, complete_history: false, started_at: 1789603200}}), /dex-tracking[^<]*>Catches and gifts tracked since/)
  assert.match(await popup({}, {catches: {available: false}}), /dex-tracking[^<]*>Catch tracking is unavailable/)
})

test('cards settle into columns that end close together, with base stats on the right by default', async () => {
  const context = vm.createContext({document: {querySelector: () => ({}), addEventListener() {}}, window: {addEventListener() {}},
    location: {hash: ''}, setInterval() {}, PokeSim: {fetch: () => new Promise(() => {})}})
  vm.runInContext(source.split("document.addEventListener('click'")[0], context)
  const card = (name, height, home, items = 2) => ({name, height, home, items})
  const plan = cards => JSON.parse(JSON.stringify(context.arrange(cards)))
  const spots = cards => Object.fromEntries(cards.map((each, i) => [each.name, ['left', 'right', 'wide'][plan(cards)[i]]]))
  assert.deepEqual(spots([card('sources', 180, 0), card('family', 130, 0), card('base', 300, 1)]),
    {sources: 'left', family: 'left', base: 'right'})
  // Two short cards would end far above the stats, so the stats go below them.
  assert.deepEqual(spots([card('copies', 80, 0, 1), card('base', 300, 1), card('places', 84, 0, 1)]),
    {copies: 'left', base: 'wide', places: 'right'})
  // Nothing beside it: a card alone is never half a row.
  assert.deepEqual(spots([card('base', 300, 1)]), {base: 'wide'})
  // A cut list opens to any length, so it never sits in a column.
  assert.equal(spots([card('base', 300, 1), card('family', 290, 0), {...card('places', 10, 0), wide: true}]).places, 'wide')
})
