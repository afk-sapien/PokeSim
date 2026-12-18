const assert = require('node:assert/strict')
const fs = require('node:fs')
const test = require('node:test')
const vm = require('node:vm')
const source = fs.readFileSync('pokesim/web/static/types.js', 'utf8') + '\n{}\n' + fs.readFileSync('pokesim/web/static/pokedex.js', 'utf8')

const entry = (dex, name) => ({dex, name, types: ['Electric'], stats: {HP: 35}, total: 320,
  catch_rate: 190, growth: 'Medium', moves: [], evolves_from: [], evolves_to: [], locations: [],
  hms: [], links: {bulbapedia: 'https://example.com', serebii: 'https://example.com', wikipedia: 'https://example.com'}})
const reference = [entry(1, 'Bulbasaur'), entry(25, 'Pikachu'), entry(150, 'Mewtwo')]
const settle = async () => {
  for (const tick of [1, 2, 3]) await new Promise(resolve => setImmediate(resolve))
}

function page(status) {
  const elements = new Map()
  const element = selector => {
    if (!elements.has(selector)) elements.set(selector, {
      value: ['#type-filter', '#status-filter'].includes(selector) ? 'all' : '',
      innerHTML: '', textContent: '', hidden: false, scrollTop: 0, focus() {},
      classList: {add() {}, remove() {}}, querySelectorAll: () => [],
    })
    return elements.get(selector)
  }
  const context = vm.createContext({
    document: {querySelector: element, activeElement: element('#search'), hidden: false, addEventListener() {}},
    window: {addEventListener() {}}, location: {hash: '', pathname: '/games/red/pokedex'},
    history: {replaceState() {}}, setInterval() {},
    PokeSim: {base: '/games/red', sprite: dex => `/games/red/sprites/${dex}.png?v=rom-portraits-1`, fetch: async path => ({ok: true,
      json: async () => path === '/api/pokedex' ? {entries: reference} : status()})},
  })
  vm.runInContext(source, context)
  return {element, context}
}

function status() {
  return {started: true, owned: [25, 150], seen: [1, 25, 150],
    catches: {counts: {'25': 12}, total: 42, started_at: 1789603200, complete_history: false, available: true},
    party: [{dex: 25, nick: 'SPARK', level: 15, slot: 1}],
    storage: {pokemon: [{dex: 25, nick: 'LIGHT', level: 12, box: 1},
      {dex: 25, nick: 'BOLT', level: 14, box: 2}]}}
}

test('cards show caught and current counts even when a species has zero or no remaining copies', async () => {
  const view = page(status)
  await settle()
  const grid = view.element('#grid').innerHTML
  assert.match(grid, /Catches and gifts 12, Held 3/)
  assert.equal((grid.match(/class="card-counts">Catches and gifts 0, Held 0/g) || []).length, 2)
  assert.match(grid, /aria-label="Pikachu, number 025, Registered, Catches and gifts 12, Held 3"/)
  assert.match(grid, /aria-describedby="catch-tracking-note"/)
  assert.match(view.element('#catch-tracking-note').textContent, /^Catches and gifts tracked since .*2026/)
})

test('details show counts, party and PC split, locations, and the same partial-history date', async () => {
  const view = page(status)
  await settle()
  view.context.renderDetail(25)
  const detail = view.element('#detail-body').innerHTML
  assert.match(detail, /<dt>Catches and gifts<\/dt><dd>12<\/dd>/)
  assert.match(detail, /<dt>Held<\/dt><dd>3<\/dd>/)
  assert.match(detail, /Party 1, PC 2/)
  assert.ok(detail.includes(view.element('#catch-tracking-note').textContent))
  assert.match(detail, /Party slot 1/)
  assert.match(detail, /Box 1/)
  assert.match(detail, /Box 2/)
  view.context.renderDetail(150)
  assert.match(view.element('#detail-body').innerHTML, /<dt>Catches and gifts<\/dt><dd>0<\/dd>/)
  assert.match(view.element('#detail-body').innerHTML, /<dt>Held<\/dt><dd>0<\/dd>/)
  assert.match(view.element('#detail-body').innerHTML, /Party 0, PC 0/)
})

test('catch-only updates refresh open details and cards without losing scroll position', async () => {
  const current = status()
  const view = page(() => current)
  await settle()
  view.context.renderDetail(25)
  view.element('#detail').scrollTop = 480
  current.catches = {...current.catches, counts: {'25': 13}, total: 43}
  await view.context.refreshStatus()
  assert.match(view.element('#grid').innerHTML, /Catches and gifts 13, Held 3/)
  assert.match(view.element('#detail-body').innerHTML, /<dt>Catches and gifts<\/dt><dd>13<\/dd>/)
  assert.equal(view.element('#detail').scrollTop, 480)
  current.storage.pokemon.pop()
  await view.context.refreshStatus()
  assert.match(view.element('#grid').innerHTML, /Catches and gifts 13, Held 2/)
  assert.match(view.element('#detail-body').innerHTML, /Party 1, PC 1/)
})

test('new adventures with complete history identify the total as tracked from the start', async () => {
  const current = status()
  current.catches.complete_history = true
  const view = page(() => current)
  await settle()
  assert.equal(view.element('#catch-tracking-note').textContent, 'Catches and gifts tracked from the start of this adventure.')
  view.context.renderDetail(25)
  assert.match(view.element('#detail-body').innerHTML, /Catches and gifts tracked from the start of this adventure/)
  assert.doesNotMatch(view.element('#detail-body').innerHTML, /Catches and gifts tracked since/)
})

test('missing catch history is not inferred from the registered species or held copies', async () => {
  const current = status()
  delete current.catches
  const view = page(() => current)
  await settle()
  assert.match(view.element('#grid').innerHTML, /Catches and gifts unavailable, Held 3/)
  assert.equal(view.element('#catch-tracking-note').textContent, 'Catch tracking has not started yet.')
})

test('unsupported games display unavailable catch counts while retaining current ownership', async () => {
  const current = status()
  current.catches = {...current.catches, counts: {}, total: 0, available: false}
  const view = page(() => current)
  await settle()
  assert.match(view.element('#grid').innerHTML, /Catches and gifts unavailable, Held 3/)
  assert.doesNotMatch(view.element('#grid').innerHTML, /Catches and gifts 0/)
  assert.equal(view.element('#catch-tracking-note').textContent, 'Catch tracking is unavailable for this game.')
  view.context.renderDetail(25)
  assert.match(view.element('#detail-body').innerHTML, /<dt>Catches and gifts<\/dt><dd class="count-unavailable">Unavailable<\/dd>/)
  assert.match(view.element('#detail-body').innerHTML, /<dt>Held<\/dt><dd>3<\/dd>/)
  assert.match(view.element('#detail-body').innerHTML, /Party 1, PC 2/)
})

test('a Gen II Pokédex never paints counts against the Gen I total while its reference loads', async () => {
  const painted = []
  const elements = new Map()
  const element = selector => {
    if (!elements.has(selector)) {
      const node = {value: ['#type-filter', '#status-filter'].includes(selector) ? 'all' : '',
        textContent: '', hidden: false, scrollTop: 0, focus() {},
        classList: {add() {}, remove() {}}, querySelectorAll: () => []}
      let html = ''
      Object.defineProperty(node, 'innerHTML', {get: () => html, set: value => {
        html = value
        if (selector === '#sum-owned') painted.push(value)
      }})
      elements.set(selector, node)
    }
    return elements.get(selector)
  }
  let release
  const gate = new Promise(resolve => { release = resolve })
  const context = vm.createContext({
    document: {querySelector: element, activeElement: element('#search'), hidden: false, addEventListener() {}},
    window: {addEventListener() {}}, location: {hash: '', pathname: '/games/gold/pokedex'},
    history: {replaceState() {}}, setInterval() {},
    PokeSim: {base: '/games/gold', sprite: dex => `/games/gold/sprites/${dex}.png?v=rom-portraits-1`, fetch: async path => {
      if (path === '/api/pokedex') await gate
      return {ok: true, json: async () => path === '/api/pokedex'
        ? {entries: reference, count: 251, generation: 2} : status()}
    }},
  })
  vm.runInContext(source, context)
  await settle()
  assert.deepEqual(painted, [])
  release()
  await settle()
  assert.ok(painted.length)
  assert.ok(painted.every(html => html.includes('/251<')), painted.join(' | '))
})

test('each copy is a key naming where it is, and finds its own full record by party slot or box and slot', async () => {
  const view = page(status)
  await settle()
  view.context.renderDetail(25)
  const detail = view.element('#detail-body').innerHTML
  assert.equal((detail.match(/<button type="button" class="copy-open" data-copy="\d"/g) || []).length, 3)
  assert.match(detail, /aria-label="Open SPARK, level 15, Party slot 1, DVs unknown"/)
  const run = code => vm.runInContext(code, view.context)
  const copies = JSON.parse(run('JSON.stringify(held.get(25))'))
  assert.deepEqual(copies.map(copy => [copy.box, copy.slot]), [[0, 1], [1, undefined], [2, undefined]])
  assert.equal(run(`pcLink(${JSON.stringify(copies[0])})`), '/games/red/pc?box=party&slot=1')
  const full = {party: [{dex: 25, nick: 'SPARK', slot: 1, level: 15}],
    storage: {pokemon: [{dex: 25, nick: 'LIGHT', box: 1, position: 4, level: 12}, {dex: 25, nick: 'OTHER', box: 2, position: 4}]}}
  const find = (copy, dex = 25) => JSON.parse(run(`JSON.stringify(findPartner(${JSON.stringify(full)}, ${JSON.stringify(copy)}, ${dex}))`))
  assert.deepEqual([find(copies[0]).box, find(copies[0]).position, find(copies[0]).nick], [0, 1, 'SPARK'])
  assert.equal(find({...copies[1], slot: 4}).nick, 'LIGHT')
  // Another Pokémon in the same slot, or the same one under another species, is not a match.
  assert.equal(find({...copies[2], slot: 4}), null)
  assert.equal(find(copies[0], 26), null)
  assert.equal(run('findPartner(null, {box: 0, slot: 1}, 25)'), null)
})

test('a copy at the Day Care counts as held and opens its record from the Day Care', async () => {
  const current = status()
  current.daycare = {dex: 25, nick: 'WALKER', level: 62}
  const view = page(() => current)
  await settle()
  assert.match(view.element('#grid').innerHTML, /Catches and gifts 12, Held 4/)
  view.context.renderDetail(25)
  const detail = view.element('#detail-body').innerHTML
  assert.match(detail, /Party 1, PC 2, Day Care 1/)
  assert.match(detail, /Lv\. 62, At the Day Care/)
  const run = code => vm.runInContext(code, view.context)
  const copy = JSON.parse(run('JSON.stringify(held.get(25)[3])'))
  assert.equal(run(`pcLink(${JSON.stringify(copy)})`), '/games/red/pc?box=daycare&slot=1')
  const full = {party: [], storage: {pokemon: []}, daycare: {dex: 25, nick: 'WALKER', level: 62}}
  const found = JSON.parse(run(`JSON.stringify(findPartner(${JSON.stringify(full)}, ${JSON.stringify(copy)}, 25))`))
  assert.deepEqual([found.nick, found.day_care], ['WALKER', true])
  // Taken back since the Pokédex last updated: no match, so Show in PC finds where it is now.
  assert.equal(run(`findPartner({party: [], storage: {pokemon: []}, daycare: null}, ${JSON.stringify(copy)}, 25)`), null)
  delete current.daycare
  await view.context.refreshStatus()
  assert.match(view.element('#grid').innerHTML, /Catches and gifts 12, Held 3/)
})
