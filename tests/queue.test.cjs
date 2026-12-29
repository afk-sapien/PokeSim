const assert = require('node:assert/strict')
const fs = require('node:fs')
const test = require('node:test')
const vm = require('node:vm')
const source = fs.readFileSync('pokesim/web/static/queue.js', 'utf8')
const HOUR = 60 * 3600

// The script on a page without a line or a popup. answers are what each POST gets, in order.
function load(answers = []) {
  const sent = []
  const context = vm.createContext({
    document: {querySelector: () => null},
    MonGrid: {esc: value => String(value)},
    PokeSim: {
      fetch: async (path, options) => {
        sent.push(JSON.parse(options.body))
        const {status = 200, body} = answers.shift()
        const response = {ok: status === 200, status, json: async () => body}
        return {...response, clone: () => response}
      },
      refusal: async response => new Error((await response.json()).detail),
    },
  })
  vm.runInContext(source, context)
  return {queue: context.RequestQueue, sent}
}
const view = (version, ...ids) => ({version, requests: ids.map(id => ({id})), ended: [], editable: true})

test('the expected time follows the measured speed', () => {
  const {expectation} = load().queue
  const hunt = {frames: 20 * HOUR, each: HOUR / 60, hours: 24, encounters: null, speed: 4}
  assert.equal(expectation(hunt), 'About 5 hours at the current speed on average. It can take much longer.')
  assert.equal(expectation({...hunt, speed: null}), 'About 20 hours of game time on average. It can take much longer.')
  assert.equal(expectation({...hunt, kind: 'train'}), 'About 5 hours at the current speed on average.')
})

test('unknown odds are not guessed', () => {
  const {expectation} = load().queue
  assert.equal(expectation({frames: null, hours: 24, speed: 1}), 'The odds are not known, so nobody can say how long it takes.')
  assert.equal(expectation({kind: 'evolve', hours: 24, speed: 1}), 'How long it takes is not known.')
  assert.equal(expectation({closed: true, hours: 24, speed: 1}), 'No place can be searched right now. The hunt waits until one can.')
})

test('a limit well under the expected time is said in the same line', () => {
  const {expectation} = load().queue
  const hunt = {frames: 100 * HOUR, each: HOUR / 60, hours: 24, encounters: null, speed: 4}
  assert.equal(expectation(hunt), 'About 25 hours at the current speed on average. The limit of 24 game hours, 6 hours at this speed, is well under that, so it will probably end without one.')
  assert.match(expectation({...hunt, hours: 50}), /much longer/)
  assert.match(expectation({...hunt, hours: 72, encounters: 100}), /The limit of 100 encounters is well under that, so it will probably end without one\.$/)
  assert.match(expectation({...hunt, hours: 72, encounters: 5000}), /much longer/)
  assert.match(expectation({...hunt, kind: 'train'}), /end before it is done\.$/)
})

test('without a limit only the average is said', () => {
  const {expectation} = load().queue
  const hunt = {frames: 4000 * HOUR, each: HOUR / 60, hours: null, encounters: null, speed: 1}
  assert.equal(expectation(hunt), 'About 167 days at the current speed on average. It can take much longer.')
  assert.match(expectation({...hunt, hours: 999}), /The limit of 999 game hours, 42 days at this speed, is well under that/)
  assert.match(expectation({...hunt, encounters: 100}), /The limit of 100 encounters is well under that/)
  assert.match(expectation({...hunt, encounters: 100, target: {success: 'shiny'}}), /average\. At its limit it goes behind your other requests and keeps its count\.$/)
  assert.match(expectation({...hunt, target: {success: 'shiny'}}), /much longer\.$/)
})

test('a limit that is not allowed is named in the words of the server', () => {
  const {expectation} = load().queue
  const hunt = {frames: HOUR, hours: 2, encounters: null, speed: 1}
  const server = fs.readFileSync('pokesim/web/queue_routes.py', 'utf8')
  assert.match(server, /'Choose from \{low\} to \{high\} game hours, or none'/)
  assert.match(server, /'Choose from 1 to 1,000,000 encounters, or none'/)
  for (const hours of [0, 1000, 1.5, -1]) assert.equal(expectation({...hunt, hours}), 'Choose from 1 to 999 game hours, or none.')
  for (const encounters of [0, 1.5, -1, 1000001]) assert.equal(expectation({...hunt, encounters}), 'Choose from 1 to 1,000,000 encounters, or none.')
  assert.match(expectation({...hunt, hours: 999, encounters: 1000000}), /^About/)
})

test('times are read in the unit that fits', () => {
  const {lasting, spent} = load().queue
  assert.deepEqual([10, 60, 45 * 60, 100 * 60, 3600 * 71, 3600 * 24 * 9].map(lasting), ['1 minute', '1 minute', '45 minutes', '2 hours', '71 hours', '9 days'])
  assert.deepEqual([0, 3600 * 5, HOUR, HOUR * 3 + 3600 * 10].map(spent), ['0 m', '5 m', '1 h', '3 h 10 m'])
})

test('the meter fills in twenty cells and turns before the limit', () => {
  const {meter, used} = load().queue
  const shiny = {kind: 'hunt', state: 'ready', target: {success: 'shiny'}, spent: 0, seen: 0, hours: 2, encounters: 500}
  assert.equal(used(shiny), 'Up to 2 h or 500 encounters at a time')
  assert.equal(used({...shiny, spent: HOUR, seen: 12}), '1 h of 2 h, 12 of 500 seen')
  const back = {...shiny, spent: 5 * HOUR, seen: 1284, began: [4 * HOUR, 1000]}
  assert.deepEqual([meter(back), used(back)], ['', '5 h used, 1,284 seen'])
  const hunt = share => meter({kind: 'hunt', state: 'running', spent: share * 10 * HOUR, hours: 10})
  const cells = share => (hunt(share).match(/class="on"/g) || []).length
  assert.deepEqual([0, 0.001, 0.5, 0.99, 1, 3].map(cells), [0, 1, 10, 19, 20, 20])
  assert.match(hunt(0.9), /data-level="warn"/)
  assert.match(hunt(0.1), /data-level="ok".*aria-label="Time used, 1 h of 10 h"/)
})

test('a hunt with no hours limit shows what it used and no meter', () => {
  const {meter, used} = load().queue
  const row = {kind: 'hunt', spent: 3 * HOUR, hours: null, encounters: null, seen: 1284}
  assert.deepEqual([meter(row), used(row)], ['', '3 h used, 1,284 seen'])
  assert.equal(used({...row, encounters: 5000}), '3 h used, 1,284 of 5,000 seen')
  assert.equal(used({...row, hours: 24}), '3 h of 24 h, 1,284 seen')
  assert.equal(used({...row, spent: 0, seen: 0, state: 'running'}), '0 m used, 0 seen')
})

test('a hunt that has not started shows its limits and no meter', () => {
  const {meter, used} = load().queue
  const row = {kind: 'hunt', state: 'ready', spent: 0, hours: 2, encounters: null, seen: 0}
  assert.deepEqual([meter(row), used(row)], ['', 'Up to 2 h'])
  assert.equal(used({...row, encounters: 5000}), 'Up to 2 h or 5,000 encounters')
  assert.equal(used({...row, hours: null, encounters: 1}), 'Up to 1 encounter')
  assert.equal(used({...row, hours: null}), '')
  assert.equal(used({...row, state: 'running'}), '0 m of 2 h, 0 seen')
})

test('a training shows its level and then the time, and neither it nor an evolution has a meter', () => {
  const {meter, progressOf} = load().queue
  const train = {kind: 'train', spent: HOUR + 10 * 3600, hours: 72, seen: 0, level: 47, target: {level: 50}}
  assert.equal(progressOf(train), 'Level 47 of 50, 1 h 10 m used')
  assert.equal(progressOf({...train, spent: 0}), 'Level 47 of 50')
  assert.equal(progressOf({...train, level: null}), '1 h 10 m used')
  assert.equal(progressOf({...train, level: null, spent: 0}), '')
  const evolve = {...train, kind: 'evolve', target: {into: 134}}
  assert.equal(progressOf(evolve), '1 h 10 m used')
  assert.deepEqual([meter(train), meter(evolve)], ['', ''])
})

const place = (key, any, shiny = any * 80, why = null, blocked = {}) => ({key, why, blocked, frames: {any, shiny}})
const keysOf = rows => rows.map(row => row.key).join()

test('the places that can be searched come best first for what counts, twenty at most', () => {
  const {listed} = load().queue
  const places = [place('a', 1, 900), place('b', 2, 100), place('c', 3, null), place('d', 4, 50, 'Needs a Super Rod'), place('e', 5, 10, null, {shiny: 'Never'})]
  assert.equal(keysOf(listed(places, 'any')), 'a,b,c,e')
  // One whose time is not known comes after those with one.
  assert.equal(keysOf(listed(places, 'shiny')), 'b,a,c')
  const many = Array.from({length: 30}, (_, i) => place(`p${i}`, i + 1))
  assert.equal(listed(many, 'any').length, 20)
  // A place a person chose stays, as long as it can be used.
  assert.equal(keysOf(listed(many, 'any', 'p25').slice(-2)), 'p18,p25')
  assert.equal(keysOf(listed(places, 'shiny', 'e')), 'b,a,c')
})

test('the places that cannot be searched are listed only when none can', () => {
  const {listed} = load().queue
  const shut = Array.from({length: 30}, (_, i) => place(`p${i}`, i + 1, null, 'Needs a Super Rod'))
  assert.equal(listed(shut, 'any').length, 20)
  assert.equal(keysOf(listed([...shut, place('open', 99)], 'any')), 'open')
  assert.equal(keysOf(listed([place('a', 1, 1, null, {shiny: 'Never'})], 'shiny')), 'a')
})

test('an edit names the version seen and an add is sent again to a newer queue', async () => {
  const {queue, sent} = load([{status: 409, body: {detail: 'The queue changed.', queue: view(6, 'x')}}, {body: view(7, 'x', 'y')}])
  queue.take(view(5))
  const seen = []
  queue.listen(now => seen.push(now.version))
  const answer = await queue.edit({op: 'add', kind: 'hunt'})
  assert.deepEqual(sent.map(change => change.version), [5, 6])
  assert.equal(answer.requests.at(-1).id, 'y')
  assert.deepEqual(seen, [6, 7])
})

test('a move of an older queue is refused once and shows the newer one', async () => {
  const {queue, sent} = load([{status: 409, body: {detail: 'The queue changed.', queue: view(6, 'x')}}])
  queue.take(view(5, 'x', 'y'))
  await assert.rejects(queue.edit({op: 'move', id: 'y', place: 0}), /The queue changed/)
  assert.equal(sent.length, 1)
  assert.equal(queue.current().version, 6)
})

test('edits run one after the other, each on the version before it', async () => {
  const {queue, sent} = load([{status: 400, body: {detail: 'No'}}, {body: view(6, 'y', 'x')}, {body: view(7, 'x', 'y')}])
  queue.take(view(5, 'x', 'y'))
  const first = queue.edit({op: 'move', id: 'z', place: 0})
  const later = [queue.edit({op: 'move', id: 'y', place: 0}), queue.edit({op: 'move', id: 'x', place: 0})]
  await assert.rejects(first, /No/)
  await Promise.all(later)
  assert.deepEqual(sent.map(change => change.version), [5, 5, 6])
})

const states = (...rows) => ({version: 5, ended: [], editable: true, requests: rows.map(([id, state]) => ({id, state}))})
const names = queue => queue.current().requests.map(row => row.id).join('')

test('the running request comes before those that wait for something', () => {
  const {queue} = load()
  queue.take(states(['a', 'waiting'], ['b', 'running'], ['c', 'waiting'], ['d', 'ready']))
  assert.equal(names(queue), 'bacd')
  // The bot takes up one that can run next, so it stays first.
  queue.take(states(['a', 'waiting'], ['b', 'ready'], ['c', 'running']))
  assert.equal(names(queue), 'bca')
  queue.take(states(['a', 'waiting'], ['b', 'ready']))
  assert.equal(names(queue), 'ab')
})

test('a place counts in the order the page shows', async () => {
  const after = states(['b', 'running'], ['a', 'waiting'], ['c', 'ready'])
  const {queue, sent} = load([{body: after}, {body: after}])
  queue.take(states(['a', 'waiting'], ['b', 'running'], ['c', 'ready']))
  await queue.edit({op: 'move', id: 'c', place: 1})
  assert.deepEqual(sent.map(({id, place}) => [id, place]), [['b', 0], ['c', 1]])
})

test('a poll asked for before the last edit does not bring the old queue back', async () => {
  const {queue} = load([{body: view(6, 'y')}])
  queue.take(view(5, 'x'))
  const asked = Date.now()
  await queue.edit({op: 'cancel', id: 'x'})
  queue.take(view(5, 'x'), asked)
  assert.equal(queue.current().version, 6)
  // A new game can start its queue over, so a later poll with a lower version counts.
  queue.take(view(0), Date.now() + 1000)
  assert.equal(queue.current().version, 0)
})
