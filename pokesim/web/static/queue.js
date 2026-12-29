// The request queue on every page: the newest queue and its edits, the form and the state of a request in a
// Pokémon popup, and the line on Live, the Pokédex and the PC that leads to the Queue page.
(() => {
  const $ = selector => document.querySelector(selector)
  const esc = value => globalThis.MonGrid.esc(value)
  const HOUR = 60 * 3600
  const [MOST_HOURS, MOST_ENCOUNTERS] = [999, 1000000]
  // The game hours a training or an evolution gets, which nobody chooses.
  const HELD_HOURS = 72
  const PLACES_SHOWN = 20
  const METER_CELLS = 20
  const LAMPS = {running: 'ok', waiting: 'warn', ready: '', leaving: 'warn'}
  const STATES = {running: 'Running', waiting: 'Waiting', ready: 'Waiting its turn', leaving: 'Stopping'}
  const ENDINGS = {done: 'Done', limit: 'Stopped at its limit', cancel: 'Cancelled'}
  const KEYS = {hunt: 'Hunt', train: 'Train', evolve: 'Evolve'}
  const DOING = {hunt: 'Hunting', train: 'Training', evolve: 'Evolving', marathon: 'Running'}

  // ---- words ----

  const plural = (count, word) => `${count.toLocaleString('en-US')} ${word}${count === 1 ? '' : 's'}`
  // An expected time, in the one unit that fits.
  function lasting(seconds) {
    const minutes = Math.max(1, Math.round(seconds / 60))
    if (minutes < 90) return plural(minutes, 'minute')
    const hours = Math.round(minutes / 60)
    return hours < 72 ? plural(hours, 'hour') : plural(Math.round(hours / 24), 'day')
  }
  // Game time a request spent, such as "3 h 10 m".
  function spent(frames) {
    const minutes = Math.floor(frames / 3600)
    const hours = Math.floor(minutes / 60)
    return [hours ? `${hours} h` : '', minutes % 60 || !hours ? `${minutes % 60} m` : ''].filter(Boolean).join(' ')
  }
  // Only a hunt has a limit a person chose, and it may have none.
  const timed = row => row.kind === 'hunt' && row.hours !== null && !back(row)
  // A limit only ends the turn of a shiny hunt. Back from one it shows all it counted and no limit.
  const turns = row => row.kind === 'hunt' && row.target?.success === 'shiny'
  const back = row => Boolean(row.began?.some(Boolean))
  const timeUsed = row => timed(row) ? `${spent(row.spent)} of ${row.hours} h` : row.kind === 'hunt' || row.spent ? `${spent(row.spent)} used` : ''
  const seenSoFar = row => row.kind !== 'hunt' ? '' : `${row.seen.toLocaleString('en-US')}${row.encounters && !back(row) ? ` of ${row.encounters.toLocaleString('en-US')}` : ''} seen`
  const together = parts => parts.filter(Boolean).join(', ')
  const begun = row => row.state === 'running' || row.spent > 0 || row.seen > 0
  // What a hunt may take before it starts, or nothing when a person set no limit.
  function most(row) {
    const limits = row.kind !== 'hunt' ? [] : [row.hours && `${row.hours} h`, row.encounters && plural(row.encounters, 'encounter')].filter(Boolean)
    return limits.length ? `Up to ${limits.join(' or ')}${turns(row) ? ' at a time' : ''}` : ''
  }
  const used = row => begun(row) ? together([timeUsed(row), seenSoFar(row)]) : most(row)
  // How far a request in the queue is. The level is known once the bot looked at the Pokémon.
  const progressOf = row => together([row.kind === 'train' && row.level ? `Level ${row.level} of ${row.target.level}` : '', used(row)])

  function unknown(hunting, closed) {
    if (closed) return 'No place can be searched right now. The hunt waits until one can.'
    return hunting ? 'The odds are not known, so nobody can say how long it takes.' : 'How long it takes is not known.'
  }
  // Null is no limit.
  const allowed = (limit, most) => limit === null || Number.isInteger(limit) && limit >= 1 && limit <= most
  // The limit that ends a request well before the game time it takes on average.
  function tooShort({frames, each, hours, encounters, speed}, time) {
    if (hours && hours * HOUR * 2 < frames) return `${plural(hours, 'game hour')}${speed ? `, ${time(hours * HOUR)} at this speed,` : ''}`
    return encounters && each && encounters * each * 2 < frames ? plural(encounters, 'encounter') : ''
  }
  // The line before the button. frames is the game time it takes on average, or null, each is the game time to
  // one wild encounter, and closed says that no place can be searched now.
  function expectation(asks) {
    const {kind = 'hunt', frames, hours, encounters = null, speed, closed} = asks
    if (!allowed(hours, MOST_HOURS)) return `Choose from 1 to ${MOST_HOURS} game hours, or none.`
    if (!allowed(encounters, MOST_ENCOUNTERS)) return `Choose from 1 to ${MOST_ENCOUNTERS.toLocaleString('en-US')} encounters, or none.`
    const hunting = kind === 'hunt'
    if (!frames) return unknown(hunting, closed)
    const time = game => lasting(game / 60 / (speed || 1))
    const about = speed ? `About ${time(frames)} at the current speed on average.` : `About ${time(frames)} of game time on average.`
    if (turns({...asks, kind}) && (hours || encounters)) return `${about} At its limit it goes behind your other requests and keeps its count.`
    const limit = tooShort(asks, time)
    if (limit) return `${about} The limit of ${limit} is well under that, so it will probably end ${hunting ? 'without one' : 'before it is done'}.`
    return hunting ? `${about} It can take much longer.` : about
  }

  const meter = row => {
    if (!timed(row) || !begun(row)) return ''
    const share = Math.min(1, row.spent / (row.hours * HOUR))
    const on = share > 0 ? Math.max(1, Math.floor(share * METER_CELLS)) : 0
    return `<span class="meter" data-level="${share >= 0.9 ? 'warn' : 'ok'}" aria-hidden="true">${Array.from({length: METER_CELLS}, (_, i) => i < on ? '<i class="on"></i>' : '<i></i>').join('')}</span>`
      + `<progress class="vh" max="1" value="${share.toFixed(3)}" aria-label="Time used, ${esc(timeUsed(row))}"></progress>`
  }
  const lamp = state => `<i class="lamp"${LAMPS[state] ? ` data-on="${LAMPS[state]}"` : ''} aria-hidden="true"></i>`
  const status = row => `${lamp(row.state)}<span>${STATES[row.state] || ''}${row.why ? `: ${esc(row.why)}` : ''}</span>`

  // ---- the queue ----

  let queue = null
  // The move that puts the running request where the page shows it, or null when it stands there.
  let lift = null
  // True once the server said that this adventure has no queue.
  let missing = false
  let edited = 0
  let edits = Promise.resolve()
  const listeners = new Set()

  // The running request comes before those that wait for something. One above it that can run stays there, since
  // the bot takes it up next.
  function inOrder(requests) {
    const at = requests.findIndex(row => row.state === 'running')
    const [stuck, able] = [true, false].map(waits => requests.slice(0, Math.max(at, 0)).filter(row => (row.state === 'waiting') === waits))
    return stuck.length ? [...able, requests[at], ...stuck, ...requests.slice(at + 1)] : requests
  }

  // asked is when the answer was asked for. One from before the last edit may show the queue as it was.
  function take(view, asked = Infinity) {
    if (!view || queue && asked <= edited && view.version < queue.version) return
    const requests = inOrder(view.requests)
    const place = requests.findIndex(row => row.state === 'running')
    lift = requests === view.requests ? null : {op: 'move', id: requests[place].id, place}
    queue = {...view, requests}
    tell()
  }
  const tell = () => { for (const listener of listeners) listener(queue) }

  async function refresh() {
    const asked = Date.now()
    try {
      const response = await PokeSim.fetch('/api/queue', {cache: 'no-store'})
      missing = !response.ok && !queue
      if (response.ok) take(await response.json(), asked)
      else tell()
    } catch (_) {}
  }

  // An add or a cancel means the same in a newer queue, so it is sent once more. A move does not.
  async function send(change, again = change.op !== 'move') {
    const response = await PokeSim.fetch('/api/queue', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...change, version: queue ? queue.version : 0})})
    if (response.ok) {
      edited = Date.now()
      take(await response.json())
      return queue
    }
    const newer = response.status === 409 ? (await response.clone().json().catch(() => ({}))).queue : null
    if (newer) take(newer)
    if (newer && again) return send(change, false)
    throw await PokeSim.refusal(response, 'Could not change the queue.')
  }
  // One edit at a time, so each names the version the one before it made. A place counts in the order the page
  // shows, so the server gets that order first.
  function edit(change) {
    const sent = edits.then(async () => {
      if (change.op === 'move' && lift) await send(lift)
      return send(change)
    })
    edits = sent.catch(() => {})
    return sent
  }

  // ---- the form ----

  const field = (label, control, extra = '') => `<label class="field"${extra}><span class="micro">${label}</span>${control}</label>`
  const select = (name, options) => `<span class="select"><select name="${name}">${options}</select></span>`
  const option = (value, text, off = false) => `<option value="${esc(value)}"${off ? ' disabled' : ''}>${esc(text)}</option>`
  const press = (name, value, text, on, off) => `<button type="button" data-${name}="${value}" aria-pressed="${on}"${off ? ' disabled' : ''}>${text}</button>`
  const group = (name, label, keys, extra = '') => `<div class="field" data-part="${name}"${extra}><span class="micro" id="queue-${name}-label">${label}</span><div class="segmented" role="group" aria-labelledby="queue-${name}-label">${keys}</div></div>`
  const RATINGS = [[2, '2★ or better'], [3, '3★ or better'], [4, '4★ perfect']]
  const NAMES = {shiny: 'Shiny', dvs2: '2★', dvs3: '3★', dvs4: '4★'}

  const noRating = success => RATINGS.every(([rating]) => success[`dvs${rating}`])
  // One line per reason, with every choice it blocks. A single rating is named once a person looks at the
  // ratings. The setting is not on this page, so say where it is.
  function reasons(success, wanted) {
    const by = new Map()
    const rated = wanted.startsWith('dvs') || noRating(success)
    for (const [name, why] of Object.entries(success)) if (why && (rated || !name.startsWith('dvs'))) by.set(why, [...(by.get(why) || []), NAMES[name] || name])
    return [...by].map(([why, names]) => `<p class="queue-reason"><strong>${esc(names.join(', '))}</strong> ${esc(why.replace(/\.$/, ''))}.${/fair wild dvs/i.test(why) ? ' Change it in this adventure’s settings in the Library.' : ''}</p>`).join('')
  }

  const shut = (row, wanted) => row.why || row.blocked?.[wanted]
  // The places the form lists, quickest to what counts first. A rare Pokémon has hundreds, so the ones that
  // cannot be searched show only when none can, and a chosen one stays as long as it can be.
  function listed(places, wanted, chosen) {
    const open = places.filter(row => !shut(row, wanted))
    const time = row => row.frames?.[wanted] ?? Number.MAX_VALUE
    const rows = (open.length ? open : [...places]).sort((a, b) => time(a) - time(b))
    const top = rows.slice(0, PLACES_SHOWN)
    const kept = open.find(row => row.key === chosen)
    if (kept && !top.includes(kept)) top[PLACES_SHOWN - 1] = kept
    return top
  }
  const placeOptions = (places, wanted, chosen) => option('', 'Best place') + listed(places, wanted, chosen).map(row => {
    const why = shut(row, wanted)
    return option(row.key, why ? `${row.label} (${why})` : row.label, Boolean(why))
  }).join('')

  const limit = (label, name, most, unit) => field(label, `<span class="queue-unit"><input name="${name}" type="number" inputmode="numeric" min="1" max="${most}" step="1" placeholder="No limit"><span aria-hidden="true">${unit}</span></span>`)
  const LIMITS = `<div class="queue-pair">${limit('Stop after', 'hours', MOST_HOURS, 'game hours')}${limit('Or after', 'encounters', MOST_ENCOUNTERS, 'encounters')}</div>`

  const FIELDS = {
    hunt(options) {
      const blocked = options.success || {}
      const first = RATINGS.find(([rating]) => !blocked[`dvs${rating}`])?.[0]
      return group('success', 'What counts', press('success', 'any', 'Any catch', true) + press('success', 'shiny', 'Shiny', false, blocked.shiny) + press('success', 'dvs', 'DV rating', false, !first))
        + group('rating', 'DV rating', RATINGS.map(([rating, text]) => press('rating', rating, text, rating === first, blocked[`dvs${rating}`])).join(''), ' hidden')
        + '<div class="queue-reasons"></div>'
        + field('Place', select('place', placeOptions(options.places || [], 'any')))
        + LIMITS
    },
    train(options) {
      return field('Train to', select('level', options.levels.map(level => option(level, `Level ${level}`)).join('')))
        + (options.evolves ? '<label class="queue-check"><input type="checkbox" name="stay"><span>Don’t evolve</span></label>' : '')
    },
    evolve(options) {
      const open = options.choices.find(row => !row.why)
      const rows = options.choices.map(row => `<label class="queue-choice"><input type="radio" name="into" value="${row.into}"${row.why ? ' disabled' : ''}${row === open ? ' checked' : ''}><span><strong>${esc(row.name)}</strong><small>${esc([row.item_name, row.why].filter(Boolean).join('. '))}</small></span></label>`)
      const trades = (options.trade || []).map(name => `<p class="queue-reason"><strong>${esc(name)}</strong> needs a trade. Trades are on the <a href="${PokeSim.url('/trading')}">Trading page</a>.</p>`)
      return (rows.length ? `<fieldset class="queue-choices"><legend class="micro">Evolve into</legend>${rows.join('')}</fieldset>` : '') + trades.join('')
    },
  }

  const pressed = (form, name) => form.querySelector(`[data-${name}][aria-pressed="true"]`)?.dataset[name]
  const wantedOf = form => {
    const success = pressed(form, 'success')
    return success === 'dvs' ? `dvs${pressed(form, 'rating')}` : success
  }
  const best = (places, wanted) => listed(places, wanted).find(row => !shut(row, wanted))

  // The target of the form as the server takes it, with the game time it takes on average.
  const READ = {
    hunt(form, options) {
      const wanted = wantedOf(form)
      const place = form.elements.place.value
      const row = place ? options.places.find(each => each.key === place) : best(options.places || [], wanted)
      const target = {success: wanted.startsWith('dvs') ? 'dvs' : wanted, place: place || null}
      if (target.success === 'dvs') target.rating = Number(pressed(form, 'rating'))
      return {target, frames: row?.frames?.[wanted], each: row?.frames?.any, closed: !row}
    },
    train(form, options) {
      const level = Number(form.elements.level.value)
      return {target: {level, evolve: !form.elements.stay?.checked}, frames: options.frames?.[level]}
    },
    evolve(form, options) {
      const row = options.choices.find(each => String(each.into) === form.elements.into?.value)
      return {target: {into: row?.into}, frames: row?.frames}
    },
  }

  // The browser reads what is no number, such as "1e", as an empty field, which would mean no limit. Zero is refused.
  const limitOf = input => input.validity.badInput ? 0 : input.value === '' ? null : Number(input.value)
  function read(kind, form, options) {
    const limits = kind === 'hunt' ? {hours: limitOf(form.elements.hours), encounters: limitOf(form.elements.encounters)}
      : {hours: HELD_HOURS, encounters: null}
    return {kind, ...READ[kind](form, options), ...limits}
  }

  // ---- a popup's keys, form and state ----

  // dialog is the popup, entry its first view and page the one for a request. heading labels the first view,
  // and shown runs once that shows again.
  function popup({dialog, page, entry, heading, close, shown = () => {}}) {
    const box = $(dialog)
    const view = $(page)
    const keys = document.createElement('span')
    keys.className = 'queue-keys'
    let subject = null
    let found = {}
    let asked = null
    let open = null
    let run = 0
    let busy = false

    const requestOf = kind => queue?.requests.find(row => row.id === found[kind]?.queued)

    async function load(kind, ticket) {
      let options
      try {
        const response = await PokeSim.fetch(`/api/queue/options?${new URLSearchParams({kind, ...subject.asks})}`, {cache: 'no-store'})
        if (!response.ok) throw await PokeSim.refusal(response, 'The game is busy. Try again in a moment.')
        options = await response.json()
      } catch (error) {
        options = {...found[kind], offered: true, why: error.message, failed: true}
      }
      if (ticket !== run) return
      found[kind] = options
      drawKeys()
    }

    // The entry view calls this on every draw. The options are asked for again only when they can differ.
    function show(next) {
      if (next?.id !== subject?.id) {
        run++
        found = {}
        asked = null
        // Stepping to the next species keeps the key, and the focus on it.
        const kinds = next?.kinds || []
        if (kinds.join() !== [...keys.children].map(holder => holder.dataset.kind).join()) keys.replaceChildren(...kinds.map(makeKey))
      }
      subject = next
      if (!next) return
      // An edit, a failure and a request that play ended each call for new options.
      const outdated = Object.values(found).some(options => options.failed || options.queued && !queue.requests.some(row => row.id === options.queued))
      if (queue && (asked !== queue.version || outdated)) {
        asked = queue.version
        for (const kind of next.kinds) load(kind, run)
      }
      drawKeys()
      if (open?.id) drawState()
    }

    function makeKey(kind) {
      const holder = document.createElement('span')
      holder.className = 'queue-key'
      holder.dataset.kind = kind
      holder.innerHTML = `<button type="button" class="key"><i class="lamp" hidden aria-hidden="true"></i><span>${KEYS[kind]}</span><span class="vh"></span></button><span class="queue-why" id="queue-why-${kind}" hidden></span>`
      holder.querySelector('button').onclick = () => openView(kind)
      return holder
    }

    function drawKeys() {
      for (const holder of [...keys.children]) drawKey(holder, found[holder.dataset.kind], requestOf(holder.dataset.kind))
    }

    function drawKey(holder, options, request) {
      const button = holder.querySelector('button')
      const [light, , note] = button.children
      // Its place is kept while the options load, so the keys beside it stay where they are.
      holder.classList.toggle('is-loading', !options)
      holder.hidden = missing || Boolean(options) && !request && (!options.offered || !queue.editable)
      const why = request ? '' : options?.why || ''
      button.setAttribute('aria-disabled', String(Boolean(why)))
      if (why) button.setAttribute('aria-describedby', `queue-why-${holder.dataset.kind}`)
      else button.removeAttribute('aria-describedby')
      holder.lastElementChild.hidden = !why
      holder.lastElementChild.textContent = why
      light.hidden = !request
      light.dataset.on = request ? LAMPS[request.state] : ''
      note.textContent = request ? ', in the queue' : ''
    }

    const head = (kind, line) => `<div class="pc-detail-head queue-head">${$(entry).querySelector('.plate')?.outerHTML || ''}<div class="pc-detail-id"><p class="micro">${kind[0].toUpperCase()}${kind.slice(1)}</p><h2 id="queue-name">${esc(subject.name)}</h2><p class="pc-detail-line">${esc(line)}</p></div></div>`
    const foot = keysHtml => `<div class="pc-trade-action queue-foot"><button type="button" class="key" data-act="back" aria-label="Back to ${esc(subject.name)}">◀ Back</button>${keysHtml}</div>`

    function openView(kind) {
      const options = found[kind]
      const request = requestOf(kind)
      if (!options || !request && options.why) return
      open = {kind, options, scroll: box.scrollTop, id: request?.id || null, drawn: ''}
      if (request) drawState()
      else drawForm()
      swap(true)
      box.scrollTop = 0
      view.querySelector('[data-act="back"]').focus()
    }

    function swap(on) {
      view.hidden = !on
      $(entry).hidden = on
      box.setAttribute('aria-labelledby', on ? 'queue-name' : heading)
    }

    function back() {
      if (!open) return
      const {kind, scroll} = open
      open = null
      swap(false)
      view.replaceChildren()
      shown()
      box.scrollTop = scroll
      const key = keys.querySelector(`[data-kind="${kind}"]:not([hidden]) button`);
      (key || $(close)).focus({preventScroll: true})
    }

    function drawForm() {
      const {kind, options} = open
      const possible = kind !== 'evolve' || options.choices.some(row => !row.why)
      view.innerHTML = head(kind, subject.lines[kind]) + `<form class="queue-form" id="queue-form" novalidate>${FIELDS[kind](options)}`
        + `${possible ? '<p class="queue-expect" id="queue-expect" aria-live="polite"></p>' : ''}<p class="queue-error" role="alert" hidden></p></form>`
        + foot(possible ? '<button type="submit" form="queue-form" class="key key--primary" data-act="add">Add to queue</button>' : '')
      globalThis.Panel?.fitSprites?.(view)
      if (possible) changed()
    }

    // Any choice in the form changes what to expect. A person's own hours stay as they are.
    function changed(event) {
      const form = view.querySelector('form')
      const {kind, options} = open
      if (event?.target.name === 'hours') open.ownHours = true
      if (kind === 'hunt') {
        const wanted = wantedOf(form)
        form.querySelector('[data-part="rating"]').hidden = !wanted.startsWith('dvs')
        form.querySelector('.queue-reasons').innerHTML = reasons(options.success || {}, wanted)
        const place = form.elements.place
        const kept = place.value
        if (event?.target !== place) {
          place.innerHTML = placeOptions(options.places || [], wanted, kept)
          place.value = kept
          if (!place.value || place.selectedOptions[0]?.disabled) place.value = ''
        }
        // A shiny takes far longer than any number a person would guess.
        if (!open.ownHours) form.elements.hours.value = wanted === 'shiny' ? '' : 2
        form.elements.hours.closest('.field').querySelector('.micro').textContent = wanted === 'shiny' ? 'Give way after' : 'Stop after'
      }
      const asks = read(kind, form, options)
      form.querySelector('.queue-expect').textContent = expectation({...asks, speed: options.speed})
    }

    function choose(button) {
      for (const other of button.parentElement.children) other.setAttribute('aria-pressed', String(other === button))
      changed({target: button})
    }

    function refuse(message) {
      const line = view.querySelector('.queue-error')
      if (!line) return
      line.textContent = message
      line.hidden = !message
      const expect = view.querySelector('.queue-expect')
      if (message && expect?.textContent === `${message}.`) expect.textContent = ''
      if (message) line.scrollIntoView({block: 'nearest'})
    }

    // Runs one edit with its key held down. A popup that moved on meanwhile is left alone.
    async function working(button, change, then) {
      if (busy) return
      busy = true
      const at = open
      button.disabled = true
      button.setAttribute('aria-busy', 'true')
      refuse('')
      try {
        const answer = await edit(change)
        if (at === open) then(answer)
      } catch (error) {
        if (at === open) refuse(error.message)
      } finally {
        busy = false
        button.disabled = false
        button.removeAttribute('aria-busy')
      }
    }

    function addRequest(button) {
      const {kind, options} = open
      const {target, hours, encounters} = read(kind, view.querySelector('form'), options)
      working(button, {op: 'add', kind, target: {...subject.target, ...target}, hours, encounters}, answer => {
        open.id = answer.requests.at(-1).id
        found[kind] = {...options, queued: open.id}
        drawState()
        drawKeys()
        box.scrollTop = 0
        view.querySelector('[data-act="back"]').focus()
      })
    }

    const reading = (label, value) => value ? `<div class="pc-sum pc-readout"><dt class="micro">${label}</dt><dd>${esc(value)}</dd></div>` : ''
    // How far the request is: a hunt by its limits, the others by the level and what it has to become.
    const progress = {
      hunt: request => reading('Seen so far', seenSoFar(request).replace(/ seen$/, '')) + reading('Time used', timeUsed(request).replace(/ used$/, '')),
      train: ({target}) => reading('Level reached', subject.level) + reading('Target', `Level ${target.level}`),
      evolve: ({target}) => reading('Level reached', subject.level) + reading('Target', open.options.choices?.find(row => row.into === target.into)?.name),
    }

    // The state of the request, and how it ended once it has.
    function drawState() {
      const row = queue.requests.find(each => each.id === open.id)
      const ended = queue.ended.find(each => each.request.id === open.id)
      const request = row || ended?.request
      if (!request) return back()
      const line = row ? status(row) : `<i class="lamp" aria-hidden="true"></i><span>${ENDINGS[ended.how]}</span>`
      const body = `<div class="queue-state"><p class="queue-status" role="status">${line}</p><p class="queue-label">${esc(request.label)}</p></div>`
        + `<div class="pc-detail-summary queue-readouts"><dl class="pc-readouts">${row ? reading('In the queue', `${queue.requests.indexOf(row) + 1} of ${queue.requests.length}`) : ''}`
        + `${progress[request.kind](request)}</dl></div><div class="queue-used">${meter(request)}</div>`
      if (!open.drawn) {
        view.innerHTML = head(open.kind, subject.lines[open.kind]) + '<div class="queue-live"></div><p class="queue-error" role="alert" hidden></p>'
          + foot(`<a class="key" href="${PokeSim.url('/queue')}">Open queue</a>${!queue.editable ? '' : '<button type="button" class="key key--danger" data-act="cancel" aria-label="Cancel this request">Cancel</button>'}`)
        globalThis.Panel?.fitSprites?.(view)
      }
      if (body !== open.drawn) view.querySelector('.queue-live').innerHTML = body
      open.drawn = body
      const cancel = view.querySelector('[data-act="cancel"]')
      if (cancel) cancel.hidden = !row
    }

    function cancelRequest(button) {
      const {kind, id} = open
      working(button, {op: 'cancel', id}, () => {
        found[kind] = {...found[kind], queued: null}
        drawKeys()
        back()
      })
    }

    // The browser lets a page hold back only one close request per click, so Escape is taken before it is one.
    box.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || !open) return
      event.preventDefault()
      back()
    })
    view.addEventListener('click', event => {
      const button = event.target.closest('button')
      if (!button || !open) return
      if (button.dataset.act === 'back') back()
      else if (button.dataset.act === 'cancel') cancelRequest(button)
      else if (button.parentElement.classList.contains('segmented')) choose(button)
    })
    view.addEventListener('input', event => { if (open && event.target.form) changed(event) })
    view.addEventListener('submit', event => {
      event.preventDefault()
      addRequest(view.querySelector('[data-act="add"]'))
    })
    // The poll draws the state. The form is a person's, so it stays.
    listeners.add(() => {
      if (subject) show(subject)
    })

    function closed() {
      if (open) {
        open = null
        swap(false)
        view.replaceChildren()
      }
      show(null)
    }
    return {keys, show, back, closed, isOpen: () => Boolean(open)}
  }

  // ---- the line under the header ----

  function lineText({requests}) {
    const running = requests.find(row => row.state === 'running')
    const row = running || requests[0]
    const others = requests.length - 1
    const does = running ? row.label.replace(/^\w+/, DOING[row.kind]) : `Waiting: ${row.label}`
    return `${lamp(running ? 'running' : 'waiting')}<span class="queue-line-text">${esc(does)}${others ? `, ${others} more in the queue` : ''}</span><span class="queue-line-go"><span class="queue-line-name">Queue </span><span aria-hidden="true">›</span></span>`
  }
  function drawLine(line) {
    const text = queue?.requests.length ? lineText(queue) : ''
    if ((line.dataset.text || '') === text) return
    line.innerHTML = line.dataset.text = text
    line.hidden = !text
  }
  const line = $('#queue-line')
  if (line) {
    listeners.add(() => drawLine(line))
    // The Live page reads the queue with its state every 2 seconds.
    if (document.body.dataset.page === 'index') {
      document.addEventListener('pokesim:state', ({detail: {state, asked}}) => take(state.strategy?.queue, asked))
    } else {
      refresh()
      setInterval(() => { if (!document.hidden) refresh() }, 5000)
    }
  }

  globalThis.RequestQueue = {popup, edit, take, inOrder, listen: listener => listeners.add(listener), current: () => queue,
    expectation, listed, lasting, spent, begun, used, progressOf, meter, status, ENDINGS}
})()
