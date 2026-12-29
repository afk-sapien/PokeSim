// The Queue page: the story, the requests and the bot's own jobs in their order, and what ended last.
(() => {
  const {edit, take, listen, current, begun, used, progressOf, meter, status, ENDINGS} = globalThis.RequestQueue
  const $ = selector => document.querySelector(selector)
  const {esc} = MonGrid
  const LIMIT = 20
  // How close to the edge of the window a drag scrolls the page.
  const EDGE = 72

  const panel = $('#up-next')
  const list = $('#queue-list')
  const done = $('#queue-done')
  // What the list shows, which is ahead of the server while an edit is on its way.
  let queue = null
  // The story and the bot's own jobs, which only play changes.
  let plan = {story: null, jobs: []}
  let drag = null
  // Edits on their way. The list shows what a person did until they are answered.
  let waiting = 0
  // How many edits of the bot's own jobs were answered.
  let steered = 0

  // The page draws every 2 seconds, and writing unchanged markup would build its nodes again.
  const drawn = new WeakMap()
  function put(element, markup) {
    if (drawn.get(element) === markup) return
    element.innerHTML = markup
    drawn.set(element, markup)
  }
  function mark(element, name, value) {
    if (element.getAttribute(name) !== value) element.setAttribute(name, value)
  }
  const hide = (element, hidden) => { if (element.hidden !== hidden) element.hidden = hidden }

  // Keeps each row's node, so a redraw never takes the key under a finger or the focus.
  function keep(parent, rows, key, make, draw) {
    const nodes = new Map([...parent.children].map(node => [node.dataset.id, node]))
    const wanted = rows.map(row => {
      const node = nodes.get(key(row)) || make(row)
      mark(node, 'data-id', key(row))
      draw(node, row, rows)
      return node
    })
    for (const node of parent.children) if (!wanted.includes(node)) hold(node)
    const focused = document.activeElement
    if (wanted.length !== parent.children.length || wanted.some((node, index) => parent.children[index] !== node)) parent.replaceChildren(...wanted)
    if (focused !== document.activeElement && focused.isConnected) focused.focus({preventScroll: true})
  }
  // A row that leaves with the focus hands it to the panel's heading, so the keyboard is not sent to the top.
  function hold(node) {
    if (node.contains(document.activeElement)) $('#up-next-heading').focus({preventScroll: true})
  }

  const icon = path => `<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false"><path d="${path}" fill="currentColor"/></svg>`
  const UP = '<button type="button" class="key" data-move="-1">' + icon('M8 4L14 12H2z') + '</button>'
  const SKIP = '<button type="button" class="key" data-skip title="Skip">' + icon('M2 3L10 8 2 13zM11 3H14V13H11z') + '</button>'
  function makeRow() {
    const node = document.createElement('li')
    node.className = 'queue-row'
    node.innerHTML = '<span class="queue-grip" aria-hidden="true" title="Drag to reorder"><i></i></span><span class="queue-place" aria-hidden="true"></span>'
      + '<div class="queue-what"><p class="queue-label"></p><p class="queue-status"></p></div><div class="queue-time"><div class="queue-meter"></div><p class="queue-note"></p></div>'
      + '<div class="queue-moves">' + UP + '<button type="button" class="key" data-move="1">' + icon('M8 12L2 4H14z') + '</button>' + SKIP + '<button type="button" class="key" data-remove>' + icon('M3.4 2L8 6.6 12.6 2 14 3.4 9.4 8 14 12.6 12.6 14 8 9.4 3.4 14 2 12.6 6.6 8 2 3.4z') + '</button></div>'
    return node
  }

  // A narrow row breaks between two readings and never inside one.
  const unbroken = readings => esc(readings).replace(/(?<!,) /g, '&nbsp;')
  // The story takes the first number while it goes first.
  const number = (node, index) => put(node.querySelector('.queue-place'), String(index + 1 + (plan.story ? 1 : 0)))
  // The running request stays where it is, and one that waits for something cannot pass it.
  const running = rows => rows.findIndex(row => row.state === 'running')
  const top = (row, rows) => row.state === 'waiting' ? running(rows) + 1 : 0
  function drawRow(node, row, rows) {
    const index = rows.indexOf(row)
    const fixed = row.state === 'running'
    const [up, down, skip, remove] = node.querySelectorAll('button')
    number(node, index)
    put(node.querySelector('.queue-label'), esc(row.label))
    put(node.querySelector('.queue-status'), status(row))
    put(node.querySelector('.queue-meter'), meter(row))
    put(node.querySelector('.queue-note'), unbroken(progressOf(row)))
    mark(node, 'data-state', row.state)
    mark(up, 'aria-label', `Move ${row.label} up`)
    mark(down, 'aria-label', `Move ${row.label} down`)
    mark(skip, 'aria-label', `Skip ${row.label}`)
    mark(remove, 'aria-label', `Remove ${row.label}`)
    hide(up, fixed)
    hide(down, fixed)
    hide(skip, !fixed)
    // A key at the end of its way keeps the focus, so it is only marked.
    mark(up, 'aria-disabled', String(index <= top(row, rows)))
    mark(down, 'aria-disabled', String(index === rows.length - 1))
  }

  function makeJob() {
    const node = document.createElement('li')
    node.className = 'queue-row job-row'
    node.innerHTML = '<span class="queue-place" aria-hidden="true"></span><div class="queue-what"><p class="queue-label"></p><p class="queue-status"></p></div><span class="queue-by">Bot</span><div class="queue-moves">' + UP + SKIP + '</div>'
    return node
  }
  function drawJob(node, row, place) {
    number(node, place)
    put(node.querySelector('.queue-label'), esc(row.title))
    hide(node.querySelector('.queue-by'), row.id === 'story')
    const next = row.state === 'next'
    put(node.querySelector('.queue-status'), next ? '' : status({state: row.state, why: row.note}))
    mark(node, 'data-state', row.state)
    const [up, skip] = node.querySelectorAll('button')
    mark(up, 'aria-label', `Move ${row.title} up`)
    mark(skip, 'aria-label', `Skip ${row.title}`)
    hide(up, !next)
    mark(up, 'aria-disabled', String(!row.up))
    hide(skip, !row.skip)
    hide(node.querySelector('.queue-moves'), !next && !row.skip)
  }
  function drawPlan() {
    const {story, jobs} = plan
    keep($('#story-list'), story ? [{id: 'story', state: 'running', ...story}] : [], row => row.id, makeJob, (node, row) => drawJob(node, row, -1))
    hide($('#story-list'), !story)
    keep($('#job-list'), jobs, row => row.id, makeJob, (node, row, rows) => drawJob(node, row, queue.requests.length + rows.indexOf(row)))
    hide($('#job-list'), !jobs.length)
  }
  async function readPlan() {
    const before = steered
    try {
      const response = await PokeSim.fetch('/api/queue/jobs', {cache: 'no-store'})
      if (!response.ok) return
      const found = await response.json()
      // A list asked for before an edit does not hold it.
      if (before !== steered) return
      plan = found
      draw()
    } catch (_) {}
  }

  // What came of a request. A training names its level, and what was reached needs no count of time.
  function result({request, how}) {
    if (how === 'done' && request.kind === 'train') return `Reached level ${request.target.level}`
    if (how === 'done' && request.kind === 'evolve') return 'Evolved'
    return [ENDINGS[how], begun(request) && unbroken(used(request))].filter(Boolean).join(', ')
  }
  function makeDone() {
    const node = document.createElement('li')
    node.className = 'queue-ended'
    node.innerHTML = '<div class="queue-what"><p class="queue-label"></p><p class="queue-status"></p></div><button type="button" class="key" data-again>Add again</button>'
    return node
  }
  function drawDone(node, {request, how}) {
    put(node.querySelector('.queue-label'), esc(request.label))
    put(node.querySelector('.queue-status'), `<i class="lamp"${how === 'done' ? ' data-on="ok"' : how === 'limit' ? ' data-on="warn"' : ''} aria-hidden="true"></i><span>${result({request, how})}</span>`)
    const again = node.querySelector('button')
    mark(again, 'aria-label', `Add again: ${request.label}`)
    hide(again, how === 'done')
  }

  function draw() {
    if (drag || waiting || !current()) return
    queue = current()
    const {requests, ended, editable} = queue
    panel.classList.toggle('is-fixed', !editable)
    put($('#queue-count'), `${requests.length} of ${LIMIT} requests`)
    keep(list, requests, row => row.id, makeRow, drawRow)
    hide(list, !requests.length)
    drawPlan()
    const listed = Boolean(requests.length || plan.jobs.length || plan.story)
    hide($('#queue-empty'), listed)
    hide($('#queue-add'), !editable)
    hide($('#queue-more'), !editable || !listed)
    for (const button of panel.querySelectorAll('[data-marathon]')) hide(button, requests.some(row => row.kind === 'marathon'))
    keep(done, ended, row => row.request.id, makeDone, drawDone)
    hide($('#queue-ended'), !ended.length)
  }

  const say = text => { $('#queue-said').textContent = text }
  function refuse(message) {
    const line = $('#queue-problem')
    line.textContent = message
    line.hidden = !message
  }

  const send = (change, said) => answered(() => edit(change), said)
  // One of the bot's own jobs, which only the game orders, so the page waits for the new list.
  const steer = (op, id, said) => answered(async () => {
    const response = await PokeSim.fetch('/api/queue/jobs', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({op, id})})
    if (!response.ok) throw await PokeSim.refusal(response, 'Could not change the list.')
    steered++
    plan = await response.json()
  }, said)
  async function answered(ask, said) {
    refuse('')
    waiting++
    try {
      await ask()
      say(said)
    } catch (error) {
      refuse(error.message)
    } finally {
      waiting--
      draw()
    }
  }

  // The new order shows at once. The server's answer has the last word.
  function move(id, place) {
    const rows = [...queue.requests]
    const from = rows.findIndex(row => row.id === id)
    const [row] = rows.splice(from, 1)
    if (from < 0 || place === from || place < 0 || place > rows.length) return
    rows.splice(place, 0, row)
    queue = {...queue, requests: rows}
    keep(list, rows, each => each.id, makeRow, drawRow)
    send({op: 'move', id, place}, `${row.label} moved to ${place + 1} of ${rows.length}`)
  }

  function press(button) {
    if ('marathon' in button.dataset) return send({op: 'add', kind: 'marathon', target: {}}, 'The marathon is in the queue')
    const id = button.closest('li').dataset.id
    if (button.getAttribute('aria-disabled') === 'true') return
    const {requests, ended} = queue
    const job = button.closest('#job-list') && plan.jobs.find(row => row.id === id)
    if (job) return 'skip' in button.dataset ? steer('skip', id, `${job.title} skipped`) : steer('up', id, `${job.title} moved up`)
    if ('skip' in button.dataset) return send({op: 'skip', id}, `${requests.find(row => row.id === id).label} skipped`)
    if (button.dataset.move) return move(id, requests.findIndex(row => row.id === id) + Number(button.dataset.move))
    if ('remove' in button.dataset) return send({op: 'cancel', id}, `${requests.find(row => row.id === id).label} removed`)
    const {request} = ended.find(row => row.request.id === id)
    const {kind, target, hours, encounters, label} = request
    return send({op: 'add', kind, target, hours, encounters}, `${label} added again`)
  }

  // ---- drag ----

  // Where the row would land, from the rows' places at the start. Its leading edge passes a row at the middle
  // of that row, since rows differ in height.
  const landing = ({from, boxes, offset}) => {
    const top = boxes[from].top + offset
    const bottom = top + boxes[from].height
    return boxes.filter((box, index) => index !== from && box.top + box.height / 2 < (index > from ? bottom : top)).length
  }

  function start(event) {
    const node = event.target.closest('.queue-grip')?.closest('.queue-row:not([data-state="running"])')
    if (!node || drag || waiting || event.button || !queue.editable) return
    event.preventDefault()
    const rows = [...list.children]
    const from = rows.indexOf(node)
    drag = {node, rows, from, least: top(queue.requests[from], queue.requests), id: node.dataset.id, pointer: event.pointerId, startY: event.clientY + scrollY, y: event.clientY, offset: 0,
      boxes: rows.map(row => ({top: row.offsetTop, height: row.offsetHeight}))}
    drag.to = drag.from
    list.setPointerCapture(event.pointerId)
    list.classList.add('is-dragging')
    node.classList.add('is-dragged')
    requestAnimationFrame(scrollEdges)
  }

  function follow() {
    const {rows, from, least, boxes} = drag
    const last = boxes.at(-1)
    drag.offset = Math.min(last.top + last.height - boxes[from].top - boxes[from].height, Math.max(boxes[least].top - boxes[from].top, drag.y + scrollY - drag.startY))
    drag.to = landing(drag)
    const height = boxes[from].height
    rows.forEach((row, index) => {
      const shift = index === from ? drag.offset : index > from && index <= drag.to ? -height : index < from && index >= drag.to ? height : 0
      row.style.transform = shift ? `translateY(${shift}px)` : ''
      number(row, index === from ? drag.to : index + Math.sign(shift))
    })
  }

  function scrollEdges() {
    if (!drag) return
    const by = drag.y < EDGE * 2 ? -8 : drag.y > innerHeight - EDGE ? 8 : 0
    const {top, bottom} = list.getBoundingClientRect()
    if (by < 0 && top < EDGE * 2 || by > 0 && bottom > innerHeight - EDGE) {
      scrollBy(0, by)
      follow()
    }
    requestAnimationFrame(scrollEdges)
  }

  function stop(keepPlace) {
    if (!drag) return
    const {node, rows, from, to, id, pointer} = drag
    drag = null
    if (list.hasPointerCapture(pointer)) list.releasePointerCapture(pointer)
    list.classList.remove('is-dragging')
    node.classList.remove('is-dragged')
    rows.forEach((row, index) => {
      row.style.transform = ''
      number(row, index)
    })
    if (keepPlace && to !== from) move(id, to)
    else draw()
  }

  panel.addEventListener('click', event => {
    const button = event.target.closest('li button, [data-marathon]')
    if (button) press(button)
  })
  list.addEventListener('pointerdown', start)
  list.addEventListener('pointermove', event => {
    if (!drag || event.pointerId !== drag.pointer) return
    drag.y = event.clientY
    follow()
  })
  list.addEventListener('pointerup', event => { if (event.pointerId === drag?.pointer) stop(true) })
  list.addEventListener('pointercancel', () => stop(false))
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && drag) stop(false) })

  listen(draw)

  // app.js sends each state it reads. asked is when it asked for it.
  document.addEventListener('pokesim:state', ({detail: {state, asked}}) => {
    const view = state.strategy?.queue
    hide(panel, !view)
    const opening = $('#queue-opening')
    hide(opening, Boolean(view))
    if (view) take(view, asked)
    else put(opening, 'This adventure takes no requests right now.')
  })
  readPlan()
  setInterval(() => { if (!document.hidden) readPlan() }, 5000)
})()
