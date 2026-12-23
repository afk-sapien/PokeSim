const assert = require('node:assert/strict')
const fs = require('node:fs')
const test = require('node:test')
const vm = require('node:vm')
const source = fs.readFileSync('pokesim/web/static/app.js', 'utf8')
const settle = async () => {
  for (const tick of [1, 2, 3, 4, 5, 6]) await new Promise(resolve => setImmediate(resolve))
}

function element() {
  return {innerHTML: '', textContent: '', hidden: false, title: '', dataset: {}, style: {},
    classList: {toggle() {}, add() {}, remove() {}, contains: () => false},
    setAttribute() {}, removeAttribute() {}, addEventListener() {}}
}

// The Stats page has the rail and none of the Live page's controls, so most lookups find nothing.
function statsPage(state) {
  const elements = {'#connection': element(), '#status': element(), '#app-version': element()}
  const events = []
  const context = vm.createContext({
    PokeSim: {fetch: async url => url.startsWith('/api/state') ? {ok: true, json: async () => state} : {ok: false, json: async () => ({})},
      url: path => path, base: '', sprite: () => '', setSpeed() {}},
    location: {pathname: '/stats', hash: ''},
    document: {hidden: false, addEventListener() {}, querySelectorAll: () => [],
      querySelector: selector => elements[selector] ?? null, dispatchEvent: event => events.push(event)},
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init?.detail } },
    window: {addEventListener() {}},
    setInterval() {}, setTimeout, clearTimeout, URLSearchParams, console,
  })
  vm.runInContext(source, context)
  return {elements, events, refresh: () => context.refreshState()}
}

const game = {map_name: 'Pallet Town', x: 1, y: 2, playtime: '1:02:03', owned: 4, seen: 9, badges: ['Boulder'], party: [], money: 3000}

test('a randomized adventure stays connected on a page without the share code', async () => {
  const page = statsPage({version: '1', game, randomizer: {code: 'ABCD'}, paused: false})
  await settle()
  assert.equal(page.elements['#status'].textContent, 'Running')
})

test('a walk between expeditions shows its own goal and its count, and a planning gap keeps the last goal', async () => {
  const strategy = (title, steps) => ({objective: {id: 'collect_plan', title, steps}, goal: {key: 'collect_plan', title}, reason: 'Nothing else is due'})
  const answer = {version: '1', game, paused: false, strategy: strategy('Walk until the next Eevee gift, 12 steps to go', 12)}
  const page = statsPage(answer)
  await settle()
  const shown = () => page.events.filter(event => event.type === 'pokesim:state').at(-1).detail
  assert.equal(shown().planning, false)
  assert.equal(shown().reason, 'Nothing else is due')
  answer.strategy = strategy('Walk until the next Eevee gift, 5 steps to go', 5)
  await page.refresh()
  assert.equal(shown().objective.title, 'Walk until the next Eevee gift, 5 steps to go')
  answer.strategy = strategy('Plan the next adventure project', null)
  await page.refresh()
  assert.equal(shown().planning, true)
  assert.equal(shown().objective.title, 'Walk until the next Eevee gift, 5 steps to go')
})

test('each live answer reaches the page with the goal the Live page shows', async () => {
  const page = statsPage({version: '1', game, paused: false,
    strategy: {goal: {key: 'train', title: 'Train to level 30'}, reason: 'Train to level 30 before the Cerulean Gym'}})
  await settle()
  const [event] = page.events.filter(event => event.type === 'pokesim:state')
  assert.equal(event?.detail.objective.title, 'Train to level 30')
  assert.equal(event.detail.reason, 'Train to level 30 before the Cerulean Gym')
  assert.equal(event.detail.state.game.owned, 4)
})
