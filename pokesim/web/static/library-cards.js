// The adventure cards of the Library, its archive, and the page of an adventure that is not running.
(() => {
  const {$, esc, page, state, gameUrl, running, capital, permissions} = Library
  const currentId = document.body.dataset.adventure
  const cardSignatures = new Map()
  let stoppedSignature = ''
  let attentionSignature = ''
  const transitional = game => ['starting', 'stopping', 'preparing', 'setting_up', 'recovering', 'deleting'].includes(game.state)
  const gameName = game => `Pokémon ${capital(game.version)}`
  // A running worker can be held for a cable trade, driven by hand or paused, and its card says so,
  // so the chip never reads Running beside a speed that reads Paused.
  function liveState(game) {
    if (game.archived || !running(game)) return ''
    const summary = game.summary || {}
    if (summary.trading || ['held', 'waiting_for_trade'].includes(game.state)) return 'Trading'
    if (summary.manual_mode) return 'Manual control'
    if (summary.paused || game.state === 'paused') return 'Paused'
    return ''
  }
  const stateLabel = game => game.archived ? 'Archived' : liveState(game) || capital((game.state || 'stopped').replaceAll('_', ' '))
  const offline = /urlopen error|No address associated|Name or service not known|Temporary failure in name resolution|Network is unreachable|timed out|Connection (refused|reset|aborted)|getaddrinfo/i
  // The server words most failures already. Raw network errors from older starts are translated here.
  function explainError(game) {
    const raw = typeof game.error === 'string' ? game.error : game.error ? JSON.stringify(game.error) : ''
    if (!raw) return ''
    if (offline.test(raw)) return `Couldn't download the ${gameName(game)} game data (no network). Retry.`
    return raw
  }
  function retryNote(game) {
    const due = game.summary?.next_retry
    if (!due || game.state !== 'failed') return ''
    const minutes = Math.max(1, Math.round((due * 1000 - Date.now()) / 60000))
    return `PokeSim will also try again by itself in about ${Library.plural(minutes, 'minute')}.`
  }

  // A meter is full at one processor core or 1 GiB on every card, so cards can be compared.
  // Speed has no meter, since a game without a speed limit has no full mark.
  const METER_CELLS = 10
  const RESOURCES = {
    speed: {label: 'Speed', field: 'observed_speed', text: value => [value < 9.95 ? value.toFixed(1) : Math.round(value).toLocaleString(), '×'],
      title: 'Measured speed: game seconds played per real second. The speed limit is in Settings.'},
    cpu: {label: 'CPU', field: 'cpu_percent', full: 100, text: value => [value.toFixed(1), '%'],
      title: '100% CPU is one full processor core, where the meter is full.'},
    memory: {label: 'Memory', field: 'memory_bytes', full: 1024 ** 3,
      text: value => value < 999.5 * 1024 ** 2 ? [Math.round(value / 1024 ** 2), ' MiB'] : [(value / 1024 ** 3).toFixed(1), ' GiB'],
      title: "The meter is full at 1 GiB. Memory is this simulation's own, without the shared library process."},
  }
  // The readings each card on the page shows. A redrawn card is a new element, so it is filled in again.
  const shownResources = new WeakMap()
  // Only a worker has a reading. Without one the value is a dash and the meter is unlit. A game that is
  // paused, trading or driven by hand has no speed either, since its worker would report one near 0.
  function updateResources(container, game) {
    if (!container) return
    const measured = running(game) || transitional(game)
    const values = Object.entries(RESOURCES).map(([key, {field}]) =>
      measured && !(key === 'speed' && liveState(game)) ? game.resources?.[field] : null)
    const reading = values.join()
    if (shownResources.get(container) === reading) return
    shownResources.set(container, reading)
    for (const [index, [key, resource]] of Object.entries(RESOURCES).entries()) showResource(container, key, resource, values[index])
  }
  function showResource(container, key, {full, text}, value) {
    const node = container.querySelector(`[data-usage="${key}"]`)
    if (!node) return
    const known = Number.isFinite(value)
    const [number, unit] = known ? text(value) : []
    node.innerHTML = known ? `${number}<span class="unit">${unit}</span>` : '—'
    // Any use at all lights the first cell.
    const lit = known && value > 0 ? Math.max(1, Math.round(value / full * METER_CELLS)) : 0
    container.querySelectorAll(`[data-meter="${key}"] i`).forEach((cell, place) => cell.classList.toggle('on', place < lit))
  }
  const resourceCell = ([key, {label, full, title}]) => `<div class="card-usage"><dt class="micro"><span title="${title}">${label}</span></dt><dd class="readout" data-usage="${key}">—</dd>${full ? `<dd class="meter" data-level="signal" data-meter="${key}" aria-hidden="true">${'<i></i>'.repeat(METER_CELLS)}</dd>` : ''}</div>`

  // The icons on each card's action row, drawn in the text colour.
  const ICON = {
    stop: '<rect x="6" y="6" width="12" height="12" rx="1"/>',
    start: '<path d="M8 5v14l11-7Z"/>',
    retry: '<path d="M20 12a8 8 0 1 1-2.4-5.7L20 8.5M20 3.5v5h-5"/>',
    'download-save': '<path d="M12 4v11m-5-5 5 5 5-5M5 20h14"/>',
    archive: '<path d="M3 4h18v4H3zM5 8v12h14V8M10 12h4"/>',
    settings: '<path d="M9 3h6l1 3 3-1 3 5-2 2 2 2-3 5-3-1-1 3H9l-1-3-3 1-3-5 2-2-2-2 3-5 3 1Z"/><circle cx="12" cy="12" r="3"/>',
  }
  const svg = name => `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true">${ICON[name]}</svg>`
  const failureNote = game => game.error ? `<p class="card-error">${esc(explainError(game))}</p>` : ''
  // The lamp and the name of the state, on a card and on the page of a stopped adventure.
  const stateChip = (game, lamp) => `<span class="tag state-pill"><i class="lamp"${lamp ? ` data-on="${lamp}"` : ''} aria-hidden="true"></i>${esc(stateLabel(game))}</span>`
  function cardLamp(game) {
    if (game.archived) return ''
    if (game.error || game.state === 'error') return 'crit'
    if (transitional(game) || (running(game) && game.summary?.stalled) || liveState(game)) return 'warn'
    return running(game) ? 'ok' : ''
  }
  // The Stats page's play clock in whole hours, then speed, CPU and memory. A stopped adventure keeps its
  // last hours. The strip has the same cells in every state, so the keys never move. The card list
  // announces its changes, and a reading that moves every few seconds must not be one of them.
  function cardStrip(game) {
    const {played_hours: hours, played_at_least: atLeast} = game.summary?.collection || {}
    const known = Number.isInteger(hours)
    if (game.archived && !known) return ''
    return `<dl class="card-strip" aria-live="off"><div class="card-played"><dt class="micro"><span title="Hours played">Hours<span class="vh"> played</span></span></dt><dd class="readout">${known ? `${hours.toLocaleString()}${atLeast ? '+' : ''}` : '—'}</dd></div>${game.archived ? '' : Object.entries(RESOURCES).map(resourceCell).join('')}</dl>`
  }
  function offScreenLabel(game) {
    if (game.archived) return 'Archived'
    if (game.state === 'failed') return 'Failed to start. Saves kept'
    return transitional(game) ? `${esc(stateLabel(game))}…` : 'Stopped. Saves kept'
  }
  function cardScreen(game) {
    // A running card's one message says that a stop is waiting for a trade.
    const waiting = running(game) && game.summary?.message ? `<p class="card-note">${esc(game.summary.message)}</p>` : ''
    // A message that comes and goes lies over the foot of the picture, so the card keeps its height.
    const message = !game.archived && (game.error || waiting) ? `<div class="card-message">${failureNote(game)}${waiting}</div>` : ''
    return running(game)
      ? `<div class="card-screen"><img src="${gameUrl(game.id)}frame.jpg" alt="${esc(game.name)} game screen" loading="lazy" width="160" height="144">${message}</div>`
      : `<div class="card-screen card-screen--off"><span class="micro">${offScreenLabel(game)}</span>${message}</div>`
  }
  // Every card in play has the same four keys in the same places. Only the first one changes. While the
  // adventure starts or stops they all stay, disabled.
  function cardActions(game, blocked) {
    const name = esc(game.name)
    const icon = (action, label, title, drawing = action) => `<button type="button" class="key card-icon card-${action}" data-action="${action}" data-id="${esc(game.id)}" data-owner ${blocked} aria-label="${label} ${name}" title="${title}">${svg(drawing)}</button>`
    const first = running(game) || transitional(game) ? icon('stop', 'Stop', 'Save progress and stop this adventure')
      : game.state === 'failed' ? icon('start', 'Retry', 'Try to start this adventure again', 'retry')
        : icon('start', 'Start', 'Start this adventure')
    return first + icon('download-save', 'Download save for', 'Download a .sav file for another emulator')
      + icon('archive', 'Archive', 'Save, stop, and archive this adventure')
      + icon('settings', 'Settings for', 'Adventure settings')
  }
  // Archived cards restore or delete, and nothing else. Delete lives only here.
  // A deletion that did not finish stays archived, so its retry is here too.
  function archivedActions(game, blocked) {
    const [name, id] = [esc(game.name), esc(game.id)]
    const remove = (label, spoken, title, rest) => `<button type="button" class="key key--danger card-delete" data-action="delete" data-id="${id}" data-owner ${rest} aria-label="${spoken} ${name}" title="${title}">${label}</button>`
    return `<button type="button" class="key key--primary" data-action="restore" data-id="${id}" data-owner ${blocked} aria-describedby="card-name-${id}">Restore</button>`
      + (game.state === 'deleting' ? remove('Retry deletion', 'Retry deletion of', 'Finish removing this adventure', '')
        : remove('Delete', 'Delete', 'Delete this adventure and its saves for good', blocked))
  }
  function cardNote(game) {
    if (game.state === 'deleting') return '<p class="card-note">Deletion is incomplete. Retry to finish removing this adventure.</p>'
    return game.archived ? '<p class="card-note">Archived adventures keep all their saves.</p>' : ''
  }
  function card(game) {
    const [name, id] = [esc(game.name), esc(game.id)]
    const provenance = game.provenance?.trading_blocked ? `<p class="card-error">${esc(game.provenance.reason || 'Legacy trade history needs reconciliation before trading.')}</p>` : ''
    const actions = (game.archived ? archivedActions : cardActions)(game, transitional(game) ? 'disabled data-blocked' : '')
    // The name is the card's one link. It covers the whole card, and the action row sits above it.
    return `<article class="adventure-card ${esc(game.version)}" data-adventure-id="${id}"><header class="card-banner"><span class="micro">${esc(gameName(game))}</span>${stateChip(game, cardLamp(game))}</header>${cardScreen(game)}<div class="card-body"><h2 id="card-name-${id}"><a class="card-link" href="${gameUrl(game.id)}"><span class="card-name" title="${name}">${name}</span></a></h2>${game.archived ? failureNote(game) : ''}${provenance}${cardNote(game)}${cardStrip(game)}</div><div class="card-actions"><div class="card-open${game.archived ? ' card-open--archived' : ''}">${actions}</div></div></article>`
  }

  function stoppedLede(game) {
    if (game.state === 'deleting') return 'Deletion is incomplete. Retry to finish removing this adventure.'
    if (game.archived) return 'Archived adventures keep all their saves. Restore it to play again, or delete it from the Archived view.'
    if (game.state === 'failed') return 'It could not start. Your saves are untouched.'
    if (transitional(game)) return 'Getting ready. This page opens the live view when it is running.'
    return 'Stopped. Your saves are kept. Start it to return to the live view, PC, and journal.'
  }
  function stoppedAction(game) {
    const key = (action, style, label) => `<button class="key key--${style} key--large" data-action="${action}" data-id="${esc(game.id)}" data-owner>${label}</button>`
    // A deletion that did not finish offers its retry here too, so it is never out of reach.
    if (game.state === 'deleting') return key('delete', 'danger', 'Retry deletion')
    if (game.archived) return key('restore', 'primary', 'Restore adventure')
    if (transitional(game)) return `<button class="key key--primary key--large" disabled>${esc(stateLabel(game))}…</button>`
    return key('start', 'primary', game.state === 'failed' ? 'Retry' : 'Start adventure')
  }
  // A stopped adventure can say why too, such as one a running cap kept from starting with PokeSim.
  function stoppedReason(game) {
    const reason = game.error && !game.archived ? explainError(game) : ''
    const raw = typeof game.error === 'string' ? game.error : ''
    const setup = transitional(game) && game.summary?.setup ? `<p class="status-detail">${esc(game.summary.setup)}…</p>` : ''
    return (reason ? `<p class="card-error" role="alert">${esc(reason)}</p>` : '') + setup
      + (reason && raw && raw !== reason ? `<details class="status-technical"><summary>Technical details</summary><p>${esc(raw)}</p></details>` : '')
  }
  // The page for an adventure that is not running: what happened, why, and one big key to fix it.
  function stoppedPage(game) {
    const [lamp, headline] = game.state === 'failed' ? ['crit', 'Failed to start']
      : transitional(game) ? ['warn', `${stateLabel(game)}…`] : ['', 'Stopped']
    const again = retryNote(game)
    const links = `<a class="key" href="${gameUrl(game.id)}trading">Cable Club trading</a><a class="key" href="/">Back to the library</a>`
    return `<article class="adventure-status ${esc(game.version)}" data-state="${esc(game.state || 'stopped')}" data-adventure-id="${esc(game.id)}"><header class="card-banner"><span class="micro">${esc(gameName(game).toUpperCase())}</span>${stateChip(game, lamp)}</header><div class="status-body"><h2 class="status-headline">${esc(game.archived ? 'Archived' : headline)}</h2>${stoppedReason(game)}${again ? `<p class="note">${esc(again)}</p>` : ''}<div class="status-actions">${stoppedAction(game)}</div><p class="note">Your saves are safe while it is not running. The live view, PC, Pokédex, and journal open once it is running.</p><nav class="status-links" aria-label="Adventure">${links}</nav></div></article>`
  }
  function renderStopped() {
    const game = state.adventures.find(item => item.id === currentId)
    $('#stopped-title').textContent = game?.name || 'Adventure unavailable'
    const markup = game ? stoppedPage(game) : '<p class="stopped-missing">This adventure is not in the current library. <a href="/">Back to the library</a></p>'
    if (stoppedSignature !== markup) {
      $('#stopped-card').innerHTML = markup
      stoppedSignature = markup
    }
    if (!game) return
    $('#stopped-lede').textContent = stoppedLede(game)
    if (running(game)) location.replace(gameUrl(game.id))
  }

  function renderAttention(attention) {
    // A help request is often a slip the bot fixes itself, and what needs a person has a kind of its own.
    const problems = (attention?.enabled ? attention.problems || [] : []).filter(row => row.kind !== 'help_request')
    const markup = problems.map(row => `<li>${esc(row.message)}</li>`).join('')
    if (markup === attentionSignature) return
    attentionSignature = markup
    $('#attention-list').innerHTML = markup
    $('#attention').hidden = !problems.length
  }
  // The control on the card that has the focus, so its redrawn copy can get it back.
  function focusedControl(element) {
    const focused = element?.contains?.(document.activeElement) ? document.activeElement : null
    if (focused?.dataset?.action) return `[data-action="${focused.dataset.action}"]`
    return focused?.matches?.('.card-link') ? '.card-link' : null
  }
  function restoreFocus(redrawn, control) {
    if (!control || !redrawn) return
    // A Start key that went away once running, or a key now disabled, hands focus to the main key or the name.
    const target = redrawn.querySelector(control)
    const usable = target && !target.disabled ? target : redrawn.querySelector('.key--primary:not(:disabled)') || redrawn.querySelector('.card-link')
    usable?.focus({preventScroll: true})
  }
  function drawCard(container, game) {
    const find = () => container.querySelector(`[data-adventure-id="${game.id}"]`)
    const markup = card(game)
    if (cardSignatures.get(game.id) !== markup) {
      const previous = find()
      const control = focusedControl(previous)
      // A redraw keeps the picture already on the card. A new one would show the frame the page
      // first loaded, since the browser reuses an image it already has for the same address.
      const picture = previous?.querySelector('.card-screen img')
      if (previous) previous.outerHTML = markup
      else container.insertAdjacentHTML('beforeend', markup)
      if (picture) find()?.querySelector('.card-screen img')?.replaceWith(picture)
      restoreFocus(find(), control)
      cardSignatures.set(game.id, markup)
    }
    updateResources(find(), game)
  }
  // The Library shows either the adventures in play or the archive, picked in the address.
  const archivedView = () => new URLSearchParams(location.search).get('view') === 'archived'
  function renderAdventures() {
    const archive = archivedView()
    const visible = state.adventures.filter(game => Boolean(game.archived) === archive)
    document.querySelectorAll('[data-library-view]').forEach(key => {
      if ((key.dataset.libraryView === 'archived') === archive) key.setAttribute('aria-current', 'page')
      else key.removeAttribute('aria-current')
    })
    const container = $('#adventure-list')
    const ids = new Set(visible.map(game => game.id))
    container.querySelectorAll('[data-adventure-id]').forEach(element => {
      if (ids.has(element.dataset.adventureId)) return
      cardSignatures.delete(element.dataset.adventureId)
      element.remove()
    })
    for (const game of visible) drawCard(container, game)
    // The first-adventure welcome belongs to Adventures. An empty archive says so in one line.
    $('#empty').hidden = Boolean(visible.length) || archive
    $('#empty-archived').hidden = !archive || Boolean(visible.length)
    // The count line counts what the view shows.
    const kept = state.adventures.filter(game => !game.archived).length
    $('#running-summary').textContent = archive ? `${visible.length} archived`
      : `${state.adventures.filter(running).length} running, ${Library.plural(kept, 'adventure')}`
    if (page === 'stopped') renderStopped()
    permissions()
  }
  // Adventures or Archived: the pick goes in the address, so reload and back keep it.
  document.addEventListener('click', event => {
    const key = event.target.closest?.('[data-library-view]')
    if (!key || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    const next = key.dataset.libraryView === 'archived' ? '/?view=archived' : '/'
    if (location.pathname + location.search !== next) history.pushState(null, '', next)
    renderAdventures()
  })
  addEventListener('popstate', renderAdventures)

  Object.assign(Library, {renderAttention, renderAdventures})
})()
