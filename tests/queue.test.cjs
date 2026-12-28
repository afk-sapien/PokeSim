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

test('hours that are not allowed are named', () => {
  const {expectation} = load().queue
  for (const hours of [0, 73, 1.5, NaN]) assert.equal(expectation({frames: HOUR, hours, speed: 1}), 'Choose from 1 to 72 game hours.')
})

test('times are read in the unit that fits', () => {
  const {lasting, spent} = load().queue
  assert.deepEqual([10, 60, 45 * 60, 100 * 60, 3600 * 71, 3600 * 24 * 9].map(lasting), ['1 minute', '1 minute', '45 minutes', '2 hours', '71 hours', '9 days'])
  assert.deepEqual([0, 3600 * 5, HOUR, HOUR * 3 + 3600 * 10].map(spent), ['0 m', '5 m', '1 h', '3 h 10 m'])
})

test('the meter fills in twenty cells and turns before the limit', () => {
  const {meter} = load().queue
  const hunt = share => meter({kind: 'hunt', spent: share * 10 * HOUR, hours: 10})
  const cells = share => (hunt(share).match(/class="on"/g) || []).length
  assert.deepEqual([0, 0.001, 0.5, 0.99, 1, 3].map(cells), [0, 1, 10, 19, 20, 20])
  assert.match(hunt(0.9), /data-level="warn"/)
  assert.match(hunt(0.1), /data-level="ok".*aria-label="Time used, 1 h of 10 h"/)
})

test('a training has no limit to fill a meter with', () => {
  const {meter, timeUsed, seenSoFar} = load().queue
  const row = {kind: 'train', spent: 3 * HOUR, hours: 72, seen: 0}
  assert.deepEqual([meter(row), timeUsed(row), seenSoFar(row)], ['', '3 h used', ''])
  assert.equal(timeUsed({...row, spent: 0}), '')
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
