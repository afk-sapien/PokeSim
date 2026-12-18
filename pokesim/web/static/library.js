(() => {
  const $ = selector => document.querySelector(selector)
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&': '&amp', '<': '&lt', '>': '&gt', '"': '&quot', "'": '&#39'}[char] + String.fromCharCode(59)))
  const page = document.body.dataset.page
  const connection = (label, offline) => {
    $('#status').textContent = label
    $('#connection').classList.toggle('is-offline', offline)
  }
  const currentId = document.body.dataset.adventure
  // Trade portraits are cartridge art (56px and under) or 96px installed packs.
  // Scale each by the largest whole number that fits its plate so pixels stay square.
  document.addEventListener('load', event => {
    const img = event.target
    const frame = img?.tagName === 'IMG' ? img.closest('.plate') : null
    if (!frame || !img.naturalWidth) return
    const scale = Math.max(1, Math.floor(frame.clientWidth / Math.max(img.naturalWidth, img.naturalHeight)))
    img.style.width = `${img.naturalWidth * scale}px`
    img.style.height = `${img.naturalHeight * scale}px`
  }, true)
  let csrf = ''
  let owner = false
  let canCreate = false
  // Only accounts have control leases, so only they ask what happens after someone plays by hand.
  let accounts = false
  let leaseEnd = null
  let adventures = []
  let busy = false
  let refreshing = false
  let connecting = false
  let closing = false
  let sessionPending = null
  let notifyDirty = false
  let notifyData = {integrations: [], categories: [], integration_defaults: {}}
  let notifyIntegration = null
  let notifySecretChanged = false
  let notifySecretCleared = false
  let notifyAdventuresSignature = ''
  // Checkbox choices on the Notifications page, kept apart from the markup that shows them.
  const notify = {categories: {}, adventures: {}}
  const cardSignatures = new Map()
  let stoppedSignature = ''
  const requests = new Map()
  const dateLabel = value => typeof value === 'number' ? new Date(value * 1000).toLocaleString() : String(value || '')
  const gameUrl = id => `/games/${encodeURIComponent(id)}/`
  const running = game => ['running', 'paused', 'held', 'waiting_for_trade'].includes(game.state)
  const capital = text => text ? text[0].toUpperCase() + text.slice(1) : ''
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
  const gameName = game => `Pokémon ${capital(game.version)}`
  const transitionalStates = ['starting', 'stopping', 'preparing', 'setting_up', 'recovering', 'deleting']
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
    return `PokeSim will also try again by itself in about ${minutes} ${minutes === 1 ? 'minute' : 'minutes'}.`
  }
  function notice(message, error = false) {
    $('#notice').textContent = message
    $('#notice').hidden = !message
    $('#notice').classList.toggle('error', error)
  }
  // An admin runs the whole Library. A member runs the adventures they own and, when allowed,
  // creates new ones. The server checks every request either way.
  function allowed(element) {
    if (owner) return true
    const id = element.dataset.id
    if (id) return adventures.find(game => game.id === id)?.access === 'owner'
    return element.hasAttribute('data-create') && canCreate
  }
  // A dialog for one adventure: its controls belong to that adventure, so a member who owns it can use them.
  function openFor(dialog, game) {
    document.querySelectorAll(`${dialog} [data-owner]`).forEach(element => { element.dataset.id = game.id })
    permissions()
    $(dialog).showModal()
  }
  function permissions() {
    document.querySelectorAll('[data-owner]').forEach(element => { element.disabled = !allowed(element) || busy || element.hasAttribute('data-blocked') })
    if (notifyIntegration) renderNotifyProvider()
  }
  function showAccount(session) {
    $('#accounts-banner').hidden = !session.setup_recommended
    $('#account').hidden = session.auth !== 'accounts' || !session.user
    if (session.user) $('#account-name').textContent = session.user.display_name || session.user.username
  }
  async function initializeSession() {
    if (!sessionPending) sessionPending = api('/api/v1/session').then(session => {
      if (session.auth === 'accounts' && !session.authenticated) {
        location.replace(session.setup ? '/setup' : `/login?next=${encodeURIComponent(location.pathname)}`)
        return new Promise(() => {})
      }
      csrf = session.csrf_token || ''
      owner = session.role === 'owner' || session.role === 'admin'
      canCreate = owner || Boolean(session.user?.can_create)
      accounts = session.auth === 'accounts'
      showAccount(session)
      permissions()
      // Settings for accounts reuse this session, since a second first request would make
      // another anonymous session and leave one of the two CSRF tokens stale. The session can
      // arrive before the deferred accounts.js and inbox.js have run, so it also stays on the
      // document for a script that loads after the event.
      document.pokesimSession = session
      if (typeof CustomEvent === 'function') document.dispatchEvent?.(new CustomEvent('pokesim:session', {detail: session}))
    }).finally(() => { sessionPending = null })
    return sessionPending
  }
  $('#logout').onclick = async () => {
    try { await api('/api/v1/auth/logout', {method: 'POST'}) } finally { location.replace('/login') }
  }
  $('#accounts-banner-dismiss').onclick = async () => {
    try { $('#accounts-banner').hidden = !(await write('/api/v1/open-notice/dismiss')).setup_recommended } catch (error) { notice(error.message, true) }
  }
  async function api(path, options = {}, retried = false) {
    const {download, ...fetchOptions} = options
    const response = await fetch(path, {cache: 'no-store', credentials: 'same-origin', ...fetchOptions,
      headers: {...options.headers, ...(options.method && options.method !== 'GET' ? {'X-PokeSim-CSRF': csrf} : {})}})
    if (response.ok && download) return response
    let data
    try { data = await response.json() } catch (_) { data = {} }
    if (!response.ok) {
      const detail = data.detail || data.error || `Request failed (${response.status})`
      const expired = response.status === 401 || (response.status === 403 && (data.code === 'csrf_expired' || detail === 'Reload this page before making changes'))
      if (expired && path !== '/api/v1/session' && !retried) {
        await initializeSession()
        return api(path, options, true)
      }
      throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
    }
    return data
  }
  async function write(path, body = {}, method = 'POST') {
    const signature = `${method}:${path}:${JSON.stringify(body)}`
    if (!requests.has(signature)) requests.set(signature, Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join(''))
    const data = await api(path, {method, headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(method === 'PATCH' ? body : {...body, request_id: requests.get(signature)})})
    requests.delete(signature)
    return data
  }
  async function stopBeforeRemoval(id, action, confirmation) {
    const path = `/api/v1/adventures/${encodeURIComponent(id)}`
    let game = await api(path)
    if (action === 'delete' && confirmation !== game.name) throw new Error('Type the adventure name to confirm permanent deletion')
    if (game.state === 'deleting' && action === 'delete') return
    if (['stopped', 'failed'].includes(game.state) && game.desired_state === 'stopped') return
    const message = `Saving and stopping before ${action === 'archive' ? 'archiving' : 'deleting'}… Waiting for any current trade to finish. Keep this page open.`
    notice(message)
    const feedback = document.querySelector('dialog[open] .dialog-feedback')
    if (feedback) feedback.textContent = message
    await write(`${path}/stop`)
    const deadline = Date.now() + 180000
    while (Date.now() < deadline) {
      game = await api(path)
      if (game.state === 'failed') throw new Error(`The adventure could not stop safely. Nothing was ${action === 'archive' ? 'archived' : 'deleted'}. ${game.error || 'Check the adventure and try again.'}`)
      if (game.desired_state !== 'stopped') throw new Error('The adventure was restarted. Nothing was archived or deleted.')
      if (game.state === 'stopped') return
      await new Promise(resolve => setTimeout(resolve, 1000))
    }
    throw new Error('The adventure is still stopping or finishing a trade. Nothing was archived or deleted. Try again once it has stopped.')
  }
  async function downloadSave(game) {
    notice(`Preparing ${game.name}'s save…`)
    const response = await api(`${gameUrl(game.id)}api/export-save`, {method: 'POST', download: true})
    const url = URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = url
    link.download = response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1] || 'pokesim.sav'
    document.body.append(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 60000)
    notice('Save downloaded. Load it with the matching game ROM in your emulator.')
  }
  async function act(operation) {
    if (busy) return
    busy = true
    permissions()
    try { notice('')
      document.querySelectorAll('.dialog-feedback').forEach(element => { element.textContent = '' })
      await operation()
      await refresh() } catch (error) { notice(error.message, true)
      const feedback = document.querySelector('dialog[open] .dialog-feedback')
      if (feedback) feedback.textContent = error.message }
    finally { busy = false
      permissions() }
  }
  function resourceLabels(game) {
    const usage = game.resources
    const off = !running(game) && ['stopped', 'archived', 'failed'].includes(game.state)
    // A worker held for a trade or a pause runs no frames, so its measured speed is a true 0.0×; say why instead.
    const paused = liveState(game)
    return {
      cpu: Number.isFinite(usage?.cpu_percent) ? `${usage.cpu_percent.toFixed(1)}%` : off ? 'Not running' : usage?.cpu_percent === null ? 'Measuring…' : 'Unavailable',
      speed: off ? 'Not running' : paused ? (paused === 'Manual control' ? 'Manual' : paused) : Number.isFinite(usage?.observed_speed) ? `${usage.observed_speed.toFixed(1)}×` : usage?.speed_status === 'measuring' ? 'Measuring…' : 'Unavailable',
      memory: Number.isFinite(usage?.memory_bytes) ? `${Math.round(usage.memory_bytes / 1048576).toLocaleString()} MiB` : off ? 'Not running' : 'Unavailable'
    }
  }
  function updateResources(container, game) {
    if (!container) return
    for (const [key, value] of Object.entries(resourceLabels(game))) {
      const node = container.querySelector(`[data-usage="${key}"]`)
      if (node) {
        if (node.textContent !== value) node.textContent = value
        node.classList.toggle('is-pending', ['Measuring…', 'Unavailable', 'Not running', 'Paused', 'Trading', 'Manual'].includes(value))
      }
    }
  }
  // The CPU and memory readings wait behind Technical on each card. One opened stays open when
  // a refresh redraws its card. Toggle does not bubble, so the listener catches it on the way down.
  const technicalOpen = new Set()
  document.addEventListener('toggle', event => {
    if (!event.target.matches?.('.card-technical')) return
    const id = event.target.closest('[data-adventure-id]')?.dataset.adventureId
    if (id) event.target.open ? technicalOpen.add(id) : technicalOpen.delete(id)
  }, true)
  // The More menu on each card: a button that opens a short list of actions. Arrow keys move
  // between them, Escape or a click elsewhere closes the list and focus goes back to the button.
  let openMenu = null
  function closeMenu(focus = false) {
    if (!openMenu) return
    const toggle = document.querySelector(`[aria-controls="${openMenu}"]`)
    const menu = document.getElementById(openMenu)
    if (menu) menu.hidden = true
    toggle?.setAttribute('aria-expanded', 'false')
    openMenu = null
    if (focus) toggle?.focus()
  }
  function showMenu(toggle, focusFirst = false) {
    closeMenu()
    const menu = document.getElementById(toggle.getAttribute('aria-controls'))
    if (!menu) return
    menu.hidden = false
    toggle.setAttribute('aria-expanded', 'true')
    openMenu = menu.id
    if (focusFirst) menuItems(menu)[0]?.focus()
  }
  const menuItems = menu => [...menu.querySelectorAll('[role="menuitem"]')].filter(item => !item.disabled)
  document.addEventListener('click', event => {
    const toggle = event.target.closest('.card-more-toggle')
    if (toggle) {
      if (toggle.getAttribute('aria-expanded') === 'true') closeMenu()
      else showMenu(toggle, event.detail === 0)
      return
    }
    if (openMenu && !event.target.closest('.card-menu')) closeMenu()
  })
  document.addEventListener('keydown', event => {
    const toggle = event.target.closest?.('.card-more-toggle')
    if (toggle && ['ArrowDown', 'ArrowUp'].includes(event.key)) {
      event.preventDefault()
      showMenu(toggle)
      const items = menuItems(document.getElementById(openMenu))
      const target = event.key === 'ArrowUp' ? items.at(-1) : items[0]
      target?.focus()
      return
    }
    if (!openMenu) return
    const menu = document.getElementById(openMenu)
    if (event.key === 'Escape') {
      event.preventDefault()
      closeMenu(true)
      return
    }
    if (!menu?.contains(event.target)) return
    const items = menuItems(menu)
    const index = items.indexOf(event.target)
    const step = {ArrowDown: 1, ArrowUp: -1}[event.key]
    if (step) {
      event.preventDefault()
      items[(index + step + items.length) % items.length]?.focus()
    } else if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault()
      const target = event.key === 'Home' ? items[0] : items.at(-1)
      target?.focus()
    } else if (event.key === 'Tab') closeMenu()
  })
  // The card controls a redraw can hand focus back to, each found again by its role on the card.
  const CARD_CONTROLS = ['.key--primary', '.card-stats', '.card-technical > summary', '.card-settings', '.card-more-toggle']
  function card(game) {
    const active = running(game)
    const transitional = transitionalStates.includes(game.state)
    const summary = game.summary || {}
    const activity = summary.message || summary.activity || summary.game?.location || summary.map || (active ? 'Adventure in progress' : 'Your saves are waiting here')
    // The collection reading the Statistics table also shows. A stopped adventure keeps its last one.
    const collection = summary.collection || {}
    const wins = summary.league_rewards?.wins ?? collection.league_wins
    const reading = [
      Number.isInteger(collection.registered) && collection.dex_total > 0 ? `${collection.registered.toLocaleString()}/${collection.dex_total.toLocaleString()} registered` : '',
      Number.isInteger(wins) ? `${wins.toLocaleString()} League ${wins === 1 ? 'win' : 'wins'}` : '',
    ].filter(Boolean)
    const league = reading.length ? `<p class="card-stat micro">${reading.join(' · ')}</p>` : ''
    // Stats opens straight from the card. A stopped adventure shows it read only from its newest save.
    const stats = game.archived ? '' : `<a class="card-stats" href="${gameUrl(game.id)}stats" aria-label="Stats for ${esc(game.name)}">Stats</a>`
    const recent = (summary.recent_activity || []).slice(0, 3)
    const log = recent.length ? `<section class="card-log" aria-label="Recent activity, ${esc(game.name)}"><h3 class="micro">Recent activity</h3><ol>${recent.map(row => `<li><time datetime="${esc(new Date(row.time * 1000).toISOString())}">${esc(new Date(row.time * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}))}</time><span>${esc(row.message)}</span></li>`).join('')}</ol></section>` : ''
    const resources = `<details class="card-technical"><summary>Technical</summary><dl class="card-resources" aria-label="Resource usage" aria-live="off"><div><dt title="100% CPU means one fully used processor core">CPU (1 core)</dt><dd data-usage="cpu">Measuring…</dd></div><div><dt title="Resident memory for this simulation, excluding the shared library process">Memory</dt><dd data-usage="memory">Measuring…</dd></div><div><dt title="Simulated seconds per real second, measured over the latest health-check interval">Actual speed</dt><dd data-usage="speed">Measuring…</dd></div></dl></details>`
    const provenance = game.provenance?.trading_blocked ? `<p class="card-error">${esc(game.provenance.reason || 'Legacy trade history needs reconciliation before trading.')}</p>` : ''
    const failure = game.error ? `<p class="card-error">${esc(explainError(game))}</p>` : ''
    const lamp = game.archived ? '' : failure || game.state === 'error' ? 'crit' : transitional || (active && summary.stalled) || liveState(game) ? 'warn' : active ? 'ok' : ''
    const name = esc(game.name)
    const id = esc(game.id)
    const screen = active
      ? `<div class="card-screen"><img src="${gameUrl(game.id)}frame.jpg" alt="${name} game screen" loading="lazy" width="160" height="144"></div>`
      : `<div class="card-screen card-screen--off"><span class="micro">${game.archived ? 'Archived' : game.state === 'failed' ? 'Failed to start. Saves kept' : transitional ? esc(stateLabel(game)) + '…' : 'Stopped. Saves kept'}</span></div>`
    const blocked = transitional ? 'disabled data-blocked' : ''
    const settings = `<button class="key card-settings" data-action="settings" data-id="${id}" data-owner ${blocked} aria-label="Settings for ${name}" title="Adventure settings"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M9 3h6l1 3 3-1 3 5-2 2 2 2-3 5-3-1-1 3H9l-1-3-3 1-3-5 2-2-2-2 3-5 3 1Z"/><circle cx="12" cy="12" r="3"/></svg></button>`
    // One main key per card. A stopped adventure has no live view, so its key starts it right here.
    const startable = !active && !transitional && !game.archived
    const main = game.archived
      ? `<button class="key key--primary" data-action="restore" data-id="${id}" data-owner ${blocked} aria-describedby="card-name-${id}">Restore</button>`
      : startable
        ? `<button class="key key--primary" data-action="start" data-id="${id}" data-owner aria-describedby="card-name-${id}">${game.state === 'failed' ? 'Retry' : 'Start'}</button>`
        : `<a class="key key--primary" href="${gameUrl(game.id)}" aria-describedby="card-name-${id}">${active ? 'Open adventure' : 'View adventure'}</a>`
    // Everything else, including the two that cannot be undone, waits behind More.
    const item = (action, label, extra = '') => `<button type="button" role="menuitem" class="menu-item${action === 'delete' ? ' menu-item--danger' : ''}" data-action="${action}" data-id="${id}" data-owner aria-label="${label} ${action === 'download-save' ? 'for ' : ''}${name}" ${extra}>${label}</button>`
    const items = [
      startable ? '' : active ? item('stop', 'Stop', `${blocked} title="Save progress and stop this adventure"`) : '',
      startable ? `<a role="menuitem" class="menu-item" href="${gameUrl(game.id)}" aria-label="Details for ${name}">Details</a>` : '',
      item('download-save', 'Download save', !active ? 'disabled data-blocked title="Start this adventure to download its save"' : 'title="Download a .sav file for another emulator"'),
      game.archived ? '' : item('archive', 'Archive', `${blocked} title="Save, stop, and archive this adventure"`),
      item('delete', game.state === 'deleting' ? 'Retry deletion' : 'Delete', transitional && game.state !== 'deleting' ? blocked : ''),
    ].join('')
    const menuId = `card-menu-${id}`
    const more = `<div class="card-more"><button type="button" class="key card-more-toggle" aria-haspopup="menu" aria-expanded="false" aria-controls="${menuId}" aria-label="More actions for ${name}">More</button><div class="card-menu" id="${menuId}" role="menu" aria-label="More actions for ${name}" hidden>${items}</div></div>`
    return `<article class="adventure-card ${esc(game.version)}" data-adventure-id="${id}"><header class="card-banner"><span class="micro">${esc(gameName(game))}</span><span class="tag state-pill"><i class="lamp"${lamp ? ` data-on="${lamp}"` : ''} aria-hidden="true"></i>${esc(stateLabel(game))}</span></header>${screen}<div class="card-body"><h2 id="card-name-${id}">${name}</h2><p class="card-activity">${esc(activity)}</p>${league}${stats}${resources}${log}${failure}${provenance}${game.state === 'deleting' ? '<p class="card-note">Deletion is incomplete. Retry to finish removing this adventure.</p>' : game.archived ? '<p class="card-note">Archived adventures keep all their saves.</p>' : ''}</div><div class="card-actions"><div class="card-open">${main}${settings}${more}</div></div></article>`
  }
  function stoppedLede(game) {
    if (game.archived) return 'Archived adventures keep all their saves. Restore it from the library to play again.'
    if (game.state === 'failed') return 'It could not start. Your saves are untouched.'
    if (transitionalStates.includes(game.state)) return 'Getting ready. This page opens the live view when it is running.'
    return 'Stopped. Your saves are kept. Start it to return to the live view, PC, and journal.'
  }
  // The page for an adventure that is not running: what happened, why, and one big key to fix it.
  function stoppedPage(game) {
    const failed = game.state === 'failed'
    const busyState = transitionalStates.includes(game.state)
    const lamp = failed ? 'crit' : busyState ? 'warn' : ''
    const headline = game.archived ? 'Archived' : failed ? 'Failed to start' : busyState ? `${stateLabel(game)}…` : 'Stopped'
    const setup = busyState && game.summary?.setup ? `<p class="status-detail">${esc(game.summary.setup)}…</p>` : ''
    // A stopped adventure can say why too, such as one a running cap kept from starting with PokeSim.
    const reason = game.error && !game.archived ? explainError(game) : ''
    const raw = typeof game.error === 'string' ? game.error : ''
    const technical = reason && raw && raw !== reason ? `<details class="status-technical"><summary>Technical details</summary><p>${esc(raw)}</p></details>` : ''
    const again = failed ? retryNote(game) : ''
    const action = game.archived ? `<button class="key key--primary key--large" data-action="restore" data-id="${esc(game.id)}" data-owner>Restore adventure</button>`
      : busyState ? `<button class="key key--primary key--large" disabled>${esc(stateLabel(game))}…</button>`
      : `<button class="key key--primary key--large" data-action="start" data-id="${esc(game.id)}" data-owner>${failed ? 'Retry' : 'Start adventure'}</button>`
    const links = `<a class="key" href="${gameUrl(game.id)}trading">Cable Club trading</a><a class="key" href="/">Back to the library</a>`
    return `<article class="adventure-status ${esc(game.version)}" data-state="${esc(game.state || 'stopped')}" data-adventure-id="${esc(game.id)}"><header class="card-banner"><span class="micro">${esc(gameName(game).toUpperCase())}</span><span class="tag state-pill"><i class="lamp"${lamp ? ` data-on="${lamp}"` : ''} aria-hidden="true"></i>${esc(stateLabel(game))}</span></header><div class="status-body"><h2 class="status-headline">${esc(headline)}</h2>${reason ? `<p class="card-error" role="alert">${esc(reason)}</p>` : ''}${setup}${technical}${again ? `<p class="note">${esc(again)}</p>` : ''}<div class="status-actions">${action}</div><p class="note">Your saves are safe while it is not running. The live view, PC, Pokédex, and journal open once it is running.</p><nav class="status-links" aria-label="Adventure">${links}</nav></div></article>`
  }
  let attentionSignature = ''
  function renderAttention(attention) {
    const problems = attention?.enabled ? attention.problems || [] : []
    const markup = problems.map(row => `<li>${esc(row.message)}</li>`).join('')
    if (markup === attentionSignature) return
    attentionSignature = markup
    $('#attention-list').innerHTML = markup
    $('#attention').hidden = !problems.length
  }
  function renderAdventures() {
    const visible = adventures.filter(game => $('#show-archived').checked || !game.archived)
    const container = $('#adventure-list')
    const ids = new Set(visible.map(game => game.id))
    container.querySelectorAll('[data-adventure-id]').forEach(element => {
      if (!ids.has(element.dataset.adventureId)) { cardSignatures.delete(element.dataset.adventureId)
        element.remove() }
    })
    for (const game of visible) {
      const markup = card(game)
      if (cardSignatures.get(game.id) === markup) {
        updateResources(container.querySelector(`[data-adventure-id="${game.id}"]`), game)
        continue
      }
      const previous = container.querySelector(`[data-adventure-id="${game.id}"]`)
      // A refresh redraws a card whose summary changed. Keep its More menu open through that.
      const reopen = openMenu && previous?.querySelector(`#${CSS.escape(openMenu)}`) ? openMenu : null
      const focused = reopen && previous.contains(document.activeElement) ? document.activeElement.dataset.action || 'toggle' : null
      // Any other card control with focus gets it back on its redrawn copy.
      const control = !reopen && previous?.contains?.(document.activeElement) ? CARD_CONTROLS.find(selector => document.activeElement.matches(selector)) : null
      // A redraw keeps the picture already on the card. A new one would show the frame the page
      // first loaded, since the browser reuses an image it already has for the same address.
      const picture = previous?.querySelector('.card-screen img')
      if (previous) previous.outerHTML = markup
      else container.insertAdjacentHTML('beforeend', markup)
      if (picture) container.querySelector(`[data-adventure-id="${game.id}"] .card-screen img`)?.replaceWith(picture)
      // Opened after drawing, so an open Technical area never counts as a change to the card.
      if (technicalOpen.has(game.id)) container.querySelector(`[data-adventure-id="${game.id}"] .card-technical`)?.setAttribute('open', '')
      if (reopen) {
        openMenu = null
        const toggle = container.querySelector(`[aria-controls="${CSS.escape(reopen)}"]`)
        if (toggle) {
          showMenu(toggle)
          const target = focused === 'toggle' ? toggle : document.getElementById(reopen)?.querySelector(`[data-action="${focused}"]`)
          target?.focus()
        }
      }
      if (control) {
        // A Start key that became Open adventure, or a key now disabled, hands focus to the main key.
        const redrawn = container.querySelector(`[data-adventure-id="${game.id}"]`)
        const target = redrawn?.querySelector(control)
        const usable = target && !target.disabled ? target : redrawn?.querySelector('.key--primary')
        usable?.focus({preventScroll: true})
      }
      cardSignatures.set(game.id, markup)
      updateResources(container.querySelector(`[data-adventure-id="${game.id}"]`), game)
    }
    $('#empty').hidden = Boolean(visible.length)
    const kept = adventures.filter(game => !game.archived).length
    $('#running-summary').textContent = `${adventures.filter(running).length} running, ${kept} ${kept === 1 ? 'adventure' : 'adventures'}`
    if (page === 'stopped') {
      const game = adventures.find(item => item.id === currentId)
      $('#stopped-title').textContent = game?.name || 'Adventure unavailable'
      const stoppedMarkup = game ? stoppedPage(game) : '<p class="stopped-missing">This adventure is not in the current library. <a href="/">Back to the library</a></p>'
      if (stoppedSignature !== stoppedMarkup) { $('#stopped-card').innerHTML = stoppedMarkup
        stoppedSignature = stoppedMarkup }
      if (game) $('#stopped-lede').textContent = stoppedLede(game)
      if (game && running(game)) location.replace(gameUrl(game.id))
    }
    permissions()
  }
  let savedBackups = []
  let backupPage = 0
  let backupToDelete = null
  const backupPageSize = 5
  function renderBackups() {
    backupPage = Math.max(0, Math.min(backupPage, Math.ceil(savedBackups.length / backupPageSize) - 1))
    const start = backupPage * backupPageSize
    const visible = savedBackups.slice(start, start + backupPageSize)
    $('#backups').innerHTML = visible.length ? visible.map(backup => `<div class="backup-row"><div><strong>${esc(dateLabel(backup.created_at))}</strong><p class="note">${(backup.size_bytes / 1048576).toFixed(1)} MiB</p></div><div class="backup-row-actions"><a class="key" href="/api/v1/backups/${encodeURIComponent(backup.id)}/download" download aria-label="Download the backup from ${esc(dateLabel(backup.created_at))}">Download</a><button type="button" class="key" data-load-backup="${esc(backup.id)}" data-owner aria-label="Load the backup from ${esc(dateLabel(backup.created_at))}">Load</button><button type="button" class="key key--danger" data-delete-backup="${esc(backup.id)}" data-owner aria-label="Delete the backup from ${esc(dateLabel(backup.created_at))}">Delete</button></div></div>`).join('') : '<p class="section-note">No backups yet. Create one here or load a backup ZIP.</p>'
    $('#backup-summary').textContent = savedBackups.length ? `${savedBackups.length} ${savedBackups.length === 1 ? 'backup' : 'backups'}, ${(savedBackups.reduce((total, backup) => total + backup.size_bytes, 0) / 1048576).toFixed(1)} MiB stored` : ''
    $('#backup-pagination').hidden = savedBackups.length <= backupPageSize
    $('#backup-page-label').textContent = `${start + 1}–${start + visible.length} of ${savedBackups.length}`
    $('#backup-previous').disabled = backupPage === 0
    $('#backup-next').disabled = start + backupPageSize >= savedBackups.length
    $('#backups').querySelectorAll('[data-load-backup]').forEach(button => { button.onclick = () => act(() => openBackup(button.dataset.loadBackup)) })
    $('#backups').querySelectorAll('[data-delete-backup]').forEach(button => { button.onclick = () => {
      backupToDelete = savedBackups.find(backup => backup.id === button.dataset.deleteBackup)
      $('#backup-delete-description').textContent = `Delete the backup from ${dateLabel(backupToDelete.created_at)} (${(backupToDelete.size_bytes / 1048576).toFixed(1)} MiB)?`
      $('#backup-delete-dialog .dialog-feedback').textContent = ''
      $('#backup-delete-dialog').showModal()
      $('#backup-delete-cancel').focus()
    } })
    permissions()
  }
  async function refreshBackups() {
    const data = await api('/api/v1/backups')
    savedBackups = Array.isArray(data) ? data : data.backups || []
    renderBackups()
  }
  $('#backup-previous').onclick = () => { backupPage -= 1
    renderBackups() }
  $('#backup-next').onclick = () => { backupPage += 1
    renderBackups() }
  $('#backup-delete-form').onsubmit = event => {
    event.preventDefault()
    act(async () => {
      await write(`/api/v1/backups/${encodeURIComponent(backupToDelete.id)}`, {}, 'DELETE')
      $('#backup-delete-dialog').close()
      backupToDelete = null
      await refreshBackups()
      notice('Backup deleted. Your adventures are unchanged.')
      $('#create-backup').focus()
    })
  }
  function randomTopic() {
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
    return 'pokesim-' + Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => alphabet[byte % alphabet.length]).join('')
  }
  function notifyChoice(kind, key, label, detail, checked) {
    return `<label class="inline-label"><input type="checkbox" data-notify="${kind}" data-key="${esc(key)}" ${checked ? 'checked' : ''} data-owner><span>${esc(label)}${detail ? `<small>${esc(detail)}</small>` : ''}</span></label>`
  }
  function renderSubscribe() {
    const server = $('#notify-server').value.trim().replace(/\/+$/, '')
    const topic = $('#notify-topic').value.trim()
    const valid = /^https?:\/\/[^\s/]+/.test(server) && /^[A-Za-z0-9_-]{1,64}$/.test(topic)
    $('#notify-subscribe').innerHTML = valid ? `<a class="text-link" href="${esc(`${server}/${topic}`)}" target="_blank" rel="noreferrer">${esc(`${server}/${topic}`)}</a>`
      : 'Choose a topic to see its address.'
  }
  function renderNotifyAdventures() {
    if (!notifyIntegration) return
    // New adventures notify until they are turned off, so a missing choice counts as on.
    const markup = adventures.filter(game => !game.archived).map(game => notifyChoice('adventures', game.id, game.name, '', notify.adventures[game.id] ?? $('#notify-include-new').checked)).join('')
      || '<p class="section-note">Adventures appear here once you create them.</p>'
    if (markup === notifyAdventuresSignature) return
    notifyAdventuresSignature = markup
    $('#notify-adventures').innerHTML = markup
    permissions()
  }
  const providerLabel = provider => ({ntfy: 'ntfy', discord: 'Discord', telegram: 'Telegram'}[provider] || provider)
  const integrationUrl = id => '/api/v1/notifications/integrations' + (id ? '/' + encodeURIComponent(id) : '')
  function renderNotifications(data) {
    notifyData = data
    $('#notify-enabled').checked = Boolean(data.enabled)
    $('#notify-delivery-state').textContent = data.enabled ? 'Delivery is on for enabled integrations.' : 'Delivery is paused for all integrations.'
    $('#notify-integrations').innerHTML = (data.integrations || []).map(row => {
      const categories = Object.values(row.categories || {}).filter(Boolean).length
      const games = Object.values(row.adventures || {}).filter(Boolean).length
      const scope = row.include_new_adventures ? `${games} adventure${games === 1 ? '' : 's'}, plus new adventures` : `${games} selected adventure${games === 1 ? '' : 's'}`
      return `<article class="panel integration-card"><div><p class="micro">${esc(providerLabel(row.provider))}, ${row.enabled ? 'Enabled' : 'Disabled'}</p><h2 class="legend legend--ink">${esc(row.name)}</h2><p class="note">${categories} event type${categories === 1 ? '' : 's'}, ${esc(scope)}</p></div><div class="integration-card-actions"><button type="button" class="key" data-integration-action="edit" data-id="${esc(row.id)}" data-owner>Edit</button><button type="button" class="key" data-integration-action="test" data-id="${esc(row.id)}" data-owner>Test</button><button type="button" class="key" data-integration-action="toggle" data-id="${esc(row.id)}" data-owner>${row.enabled ? 'Disable' : 'Enable'}</button></div><p class="form-result" data-integration-result="${esc(row.id)}" role="status"></p></article>`
    }).join('') || '<div class="panel empty-state"><h2 class="legend legend--ink">No integrations yet</h2><p>Add a Discord channel, Telegram chat or ntfy topic. You can add several of each.</p></div>'
    permissions()
  }
  function renderNotifyProvider() {
    const provider = $('#notify-provider').value
    $('#notify-provider').disabled = Boolean(notifyIntegration?.id) || !owner || busy
    for (const name of ['ntfy', 'discord', 'telegram']) {
      const panel = $('#notify-' + name)
      panel.hidden = name !== provider
      for (const input of panel.querySelectorAll('input, button')) input.disabled = name !== provider || !owner || busy
    }
    const field = {ntfy: 'notify-token', discord: 'notify-discord-webhook', telegram: 'notify-telegram-token'}[provider]
    const saved = notifyIntegration?.[{ntfy: 'token_set', discord: 'discord_webhook_set', telegram: 'telegram_token_set'}[provider]]
    const kept = saved && !notifySecretChanged && !notifySecretCleared
    $('#' + field).closest('label').hidden = Boolean(kept)
    $('#notify-change-secret').hidden = !kept
    $('#notify-remove-token').hidden = provider !== 'ntfy' || !kept
    $('#notify-credential-note').textContent = kept ? 'Credential saved. Replacing it is optional.'
      : notifySecretCleared ? 'The saved access token will be removed when you save.' : ''
    $('#notify-change-secret').textContent = provider === 'discord' ? 'Replace webhook URL' : 'Replace token'
  }
  function openIntegration(row = null) {
    notifyIntegration = row || {provider: 'discord', name: '', enabled: true, include_new_adventures: true,
      categories: notifyData.integration_defaults || {}, adventures: {}}
    notifyDirty = true
    notifySecretChanged = false
    notifySecretCleared = false
    $('#integration-heading').textContent = row ? 'Edit integration' : 'Add integration'
    $('#notify-name').value = notifyIntegration.name
    $('#notify-provider').value = notifyIntegration.provider
    $('#notify-integration-enabled').checked = notifyIntegration.enabled
    $('#notify-include-new').checked = notifyIntegration.include_new_adventures
    $('#notify-server').value = notifyIntegration.server || 'https://ntfy.sh'
    $('#notify-topic').value = notifyIntegration.topic || ''
    $('#notify-telegram-chat').value = notifyIntegration.telegram_chat_id || ''
    for (const id of ['notify-token', 'notify-discord-webhook', 'notify-telegram-token']) $('#' + id).value = ''
    $('#notify-priority').value = String(notifyIntegration.min_priority ?? 2)
    notify.categories = {...notifyIntegration.categories}
    notify.adventures = {...notifyIntegration.adventures}
    $('#notify-categories').innerHTML = (notifyData.categories || []).map(row => notifyChoice('categories', row.key, row.label, row.detail, notify.categories[row.key])).join('')
    notifyAdventuresSignature = ''
    renderNotifyAdventures()
    renderSubscribe()
    $('#notify-delete').hidden = !row
    $('#notify-delete-confirm').hidden = true
    $('#notify-result').textContent = ''
    permissions()
    $('#integration-dialog').showModal()
  }
  function notifyDestination() {
    const provider = $('#notify-provider').value
    if (provider === 'discord') {
      const value = $('#notify-discord-webhook').value.trim()
      return {provider, ...(value || !notifyIntegration?.id ? {discord_webhook: value} : {})}
    }
    if (provider === 'telegram') {
      const value = $('#notify-telegram-token').value.trim()
      return {provider, telegram_chat_id: $('#notify-telegram-chat').value.trim(),
        ...(value || !notifyIntegration?.id ? {telegram_token: value} : {})}
    }
    const token = notifySecretCleared || (!notifyIntegration?.id && !$('#notify-token').value) ? {token: ''} : $('#notify-token').value ? {token: $('#notify-token').value} : {}
    return {provider, server: $('#notify-server').value.trim(), topic: $('#notify-topic').value.trim(), ...token}
  }
  async function refresh() {
    if (refreshing || $('#workspace').hidden) return
    refreshing = true
    try {
      const shelf = page === 'library' || page === 'settings'
      // The first read asks for the adventures and the shelf together, so the page draws after one round trip.
      const both = shelf && !cartridgesLoaded
      const [data] = await Promise.all([api('/api/v1/adventures'), both ? refreshCartridges() : null])
      adventures = data.adventures || []
      // The inbox badge reads its unread count from this poll instead of polling on its own.
      if (data.inbox && typeof CustomEvent === 'function') document.dispatchEvent?.(new CustomEvent('pokesim:inbox', {detail: data.inbox}))
      renderAttention(data.attention)
      const users = shelfUsers(adventures)
      if (shelf && !both && (users !== shelfFor || Date.now() - shelfAt > SLOW_POLL)) await refreshCartridges()
      if (shelf) shelfFor = users
      renderAdventures()
      if (page === 'notifications') renderNotifyAdventures()
      connection('Connected', false)
    } catch (error) { connection('Reconnecting…', true)
      notice(error.message, true) }
    finally { refreshing = false }
  }
  function randomizeAdventure() {
    const starts = ['Sleepy', 'Cozy', 'Chaotic', 'Lucky', 'Wobbly', 'Daring', 'Mighty', 'Tiny',
      'Sneaky', 'Sunny', 'Moonlit', 'Wandering', 'Bouncy', 'Curious', 'Mischievous', 'Snacktime',
      'Weekend', 'Midnight', 'Daydream', 'Unexpected']
    const endings = ['Safari', 'Expedition', 'Detour', 'Victory Lap', 'Gym Tour', 'Road Trip',
      'Adventure', 'Quest', 'Marathon', 'Ramble', 'Rivalry', 'Field Trip', 'Badge Hunt',
      'Grand Tour', 'Training Camp', 'Cave Club', 'Picnic', 'Escape', 'Homecoming', 'Stroll']
    const reserved = new Set(adventures.map(game => game.name.trim().toLowerCase()))
    reserved.add($('#new-name').value.trim().toLowerCase())
    const choices = starts.flatMap(start => endings.map(ending => `${start} ${ending}`))
      .filter(name => !reserved.has(name.toLowerCase()))
    let name = choices[Math.floor(Math.random() * choices.length)]
    if (!name) {
      let number = 1
      while (reserved.has(`kanto adventure ${number}`)) number += 1
      name = `Kanto Adventure ${number}`
    }
    $('#new-name').value = name
  }
  $('#random-adventure').onclick = randomizeAdventure
  function randomizeTrainer(field, other) {
    const names = (document.body.dataset.trainerNames || '').split(',').filter(Boolean)
    const current = $(field).value.toUpperCase()
    const reserved = $(other).value.toUpperCase()
    const choices = names.filter(name => name !== current && name !== reserved)
    if (choices.length) $(field).value = choices[Math.floor(Math.random() * choices.length)]
  }
  $('#random-trainer').onclick = () => randomizeTrainer('#new-trainer', '#new-rival')
  $('#random-rival').onclick = () => randomizeTrainer('#new-rival', '#new-trainer')
  const KANTO = ['bulbasaur', 'charmander', 'squirtle']
  const JOHTO = ['chikorita', 'cyndaquil', 'totodile']
  // Randomizer share codes are PSR1-<GAME>-<W, S, T in that order>-<seed>, the same as pokecore writes.
  const MAX_SEED = (1n << 64n) - 1n
  const RANDOMIZED = [['wild', 'W'], ['starters', 'S'], ['trainers', 'T']]
  const RANDOMIZER_GAMES = ['red', 'blue', 'yellow', 'gold', 'silver', 'crystal']
  const validSeed = text => /^(0|[1-9][0-9]*)$/.test(text) && BigInt(text) <= MAX_SEED
  const shareCode = (version, choices, seed) => `PSR1-${version.toUpperCase()}-${RANDOMIZED.filter(([name]) => choices[name]).map(([, letter]) => letter).join('')}-${seed}`
  function parseShareCode(text) {
    const match = /^PSR1-([A-Z]+)-([WST]+)-([0-9]+)$/.exec(String(text).trim().toUpperCase())
    if (!match || !RANDOMIZER_GAMES.includes(match[1].toLowerCase()) || !validSeed(match[3])) return null
    const choices = Object.fromEntries(RANDOMIZED.map(([name, letter]) => [name, match[2].includes(letter)]))
    if (shareCode(match[1].toLowerCase(), choices, match[3]) !== match[0]) return null
    return {version: match[1].toLowerCase(), seed: match[3], ...choices}
  }
  function randomSeed() {
    return Array.from(crypto.getRandomValues(new Uint8Array(8))).reduce((seed, byte) => (seed << 8n) | BigInt(byte), 0n).toString()
  }
  // The cartridge shelf: one slot per game, filled from GET /api/v1/cartridges.
  let cartridges = []
  let cartridgesLoaded = false
  // The shelf changes only with an upload or a removal, or when an adventure that uses a
  // cartridge is added, renamed, archived or deleted. It is read again then, when the tab comes
  // back into view, and once a minute for changes made in another tab.
  const SLOW_POLL = 60000
  let shelfAt = 0
  let shelfFor = null
  const shelfUsers = list => list.map(game => [game.id, game.rom_id, game.name, game.archived].join('\u0001')).join('\u0002')
  let supportedGames = 'Red, Blue, Yellow, Gold, Silver or Crystal'
  // The server's BATTLE_ANIMATIONS, which a new adventure starts with.
  let animationsDefault = true
  // Each play setting's switch in the adventure settings, and its name in a pending notice.
  const PLAY_SWITCHES = [['nicknames', '#settings-nicknames', 'nickname setting'],
    ['battle_animations', '#settings-battle-animations', 'battle animations setting']]
  let shelfSignature = ''
  let pickerSignature = ''
  let uploadSlot = ''
  let shelfTargeted = false
  const cartridgeFeedback = {}
  const installed = () => cartridges.filter(slot => slot.installed)
  const versionName = version => capital(String(version || ''))
  function sizeLabel(bytes) {
    if (!Number.isFinite(bytes)) return 'Unknown'
    return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MiB` : `${Math.max(1, Math.round(bytes / 1024))} KiB`
  }
  function startersFor(version) {
    const slot = cartridges.find(item => item.version === version)
    if (slot?.starters?.length) return slot.starters
    if (!version) return [...KANTO, ...JOHTO]
    return ['gold', 'silver', 'crystal'].includes(version) ? JOHTO : KANTO
  }
  function cartridgeSlot(slot) {
    const id = esc(slot.version)
    const rom = slot.rom
    const state = !slot.supported ? 'coming' : slot.installed ? 'installed' : 'empty'
    const users = slot.adventures || []
    const facts = rom ? `<dl class="cartridge-facts"><div><dt>Hash</dt><dd><code title="SHA-1 ${esc(rom.sha1)}">${esc(rom.short_hash)}</code></dd></div><div><dt>Size</dt><dd>${esc(sizeLabel(rom.size))}</dd></div><div><dt>Added</dt><dd>${rom.added_at ? esc(new Date(rom.added_at * 1000).toLocaleDateString()) : 'Unknown'}</dd></div></dl>` : ''
    const status = state === 'coming' ? 'Coming in this release'
      : rom?.file_missing ? '! File missing. Upload it again' : state === 'installed' ? '✓ Installed' : 'Empty slot'
    const hint = state === 'coming' ? `<p class="note">PokeSim cannot play ${esc(slot.title)} yet.</p>`
      : state === 'empty' ? '<p class="note">Drop a ROM file here or choose Upload.</p>'
      : `<p class="note">${users.length ? `Used by ${users.length} ${users.length === 1 ? 'adventure' : 'adventures'}` : 'Not used by any adventure yet'}</p>`
    // Every slot reserves the same two button places so the keys line up across a row.
    const spacer = '<span class="cartridge-action-spacer" aria-hidden="true"></span>'
    const actions = state === 'coming' ? `<div class="cartridge-actions">${spacer}${spacer}</div>`
      : `<div class="cartridge-actions"><button type="button" class="key${state === 'empty' || rom?.file_missing ? ' key--primary' : ''}" data-cartridge-upload="${id}" data-owner aria-label="${state === 'installed' ? 'Replace' : 'Upload'} ${esc(slot.title)}">${state === 'installed' ? 'Replace' : 'Upload'}</button>${state === 'installed' ? `<button type="button" class="key" data-cartridge-remove="${id}" data-owner aria-label="Remove ${esc(slot.title)}">Remove</button>` : spacer}</div>`
    const feedback = cartridgeFeedback[slot.version]
    return `<article class="cartridge-slot" id="cartridge-${id}" data-slot="${id}" data-state="${state}" aria-labelledby="cartridge-${id}-name"><div class="cartridge-face" aria-hidden="true"><span></span></div><div class="cartridge-info"><h3 class="cartridge-name" id="cartridge-${id}-name">${esc(slot.title)}</h3><p class="cartridge-state micro">${esc(status)}</p>${facts}${hint}</div><p class="cartridge-feedback${feedback?.error ? ' is-error' : ''}" role="status">${esc(feedback?.text || '')}</p>${actions}</article>`
  }
  function renderCartridges(slots) {
    if (slots) {
      cartridges = slots
      cartridgesLoaded = true
    }
    const markup = cartridges.map(cartridgeSlot).join('')
    if (page === 'settings' && markup !== shelfSignature) {
      shelfSignature = markup
      $('#cartridge-grid').innerHTML = markup
    }
    const none = cartridgesLoaded && !installed().length
    $('#empty-needs-cartridge').hidden = !none
    adminHints()
    $('#empty-ready').hidden = none
    $('#empty-supported').textContent = supportedGames
    if (page === 'settings' && cartridgesLoaded && !shelfTargeted && /^#cartridge/.test(location.hash)) {
      shelfTargeted = true
      const target = document.getElementById?.(location.hash.slice(1))
      target?.classList.add('is-target')
      target?.scrollIntoView({block: 'center'})
      target?.querySelector('[data-cartridge-upload]')?.focus({preventScroll: true})
    }
    permissions()
  }
  // Admins fill the Library shelf. A member is told to ask one instead of being sent to Settings.
  function adminHints() {
    document.querySelectorAll('[data-admin-hint]').forEach(element => { element.hidden = !owner })
    document.querySelectorAll('[data-member-hint]').forEach(element => { element.hidden = owner })
  }
  async function refreshCartridges() {
    const data = await api('/api/v1/cartridges')
    shelfAt = Date.now()
    supportedGames = data.supported || supportedGames
    animationsDefault = data.battle_animations !== false
    renderCartridges(data.slots || [])
  }
  async function uploadCartridge(file, slot) {
    if (!file) return
    const target = slot || ''
    if (target) cartridgeFeedback[target] = {text: `Checking ${file.name}…`}
    renderCartridges()
    await act(async () => {
      let result
      try {
        result = await api(`/api/v1/cartridges${target ? `?slot=${encodeURIComponent(target)}` : ''}`,
          {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: file})
      } catch (error) {
        // The slot shows the error, so the page banner stays quiet.
        if (!target) throw error
        cartridgeFeedback[target] = {text: error.message, error: true}
        renderCartridges()
        return
      }
      if (target) delete cartridgeFeedback[target]
      if (result.moved) cartridgeFeedback[target] = {text: `That file was ${result.title}. It went into the ${versionName(result.version)} slot.`}
      cartridgeFeedback[result.version] = {text: result.message}
      renderCartridges(result.slots)
      document.getElementById?.(`cartridge-${result.version}`)?.scrollIntoView({block: 'nearest'})
    })
  }
  $('#cartridge-file').onchange = () => {
    const file = $('#cartridge-file').files[0]
    $('#cartridge-file').value = ''
    uploadCartridge(file, uploadSlot)
  }
  $('#cartridge-grid').onclick = event => {
    const upload = event.target.closest?.('[data-cartridge-upload]')
    if (upload && !upload.disabled) {
      uploadSlot = upload.dataset.cartridgeUpload
      $('#cartridge-file').click()
      return
    }
    const remove = event.target.closest?.('[data-cartridge-remove]')
    if (remove && !remove.disabled) openCartridgeRemoval(remove.dataset.cartridgeRemove)
  }
  // Dropping a file anywhere on the shelf uploads it. The slot only says where the owner aimed.
  const dropSlot = event => event.target.closest?.('[data-slot]')
  $('#cartridge-grid').ondragover = event => {
    if (!owner || busy || !event.dataTransfer?.types?.includes('Files')) return
    event.preventDefault()
    event.dataTransfer.dropEffect = 'copy'
    document.querySelectorAll('.cartridge-slot.is-dragging').forEach(item => { if (item !== dropSlot(event)) item.classList.remove('is-dragging') })
    dropSlot(event)?.classList.add('is-dragging')
  }
  $('#cartridge-grid').ondragleave = event => {
    const slot = dropSlot(event)
    if (slot && !slot.contains(event.relatedTarget)) slot.classList.remove('is-dragging')
  }
  $('#cartridge-grid').ondrop = event => {
    event.preventDefault()
    document.querySelectorAll('.cartridge-slot.is-dragging').forEach(item => item.classList.remove('is-dragging'))
    if (!owner || busy) return
    const slot = dropSlot(event)
    uploadCartridge(event.dataTransfer?.files?.[0], slot?.dataset.state === 'coming' ? '' : slot?.dataset.slot || '')
  }
  function openCartridgeRemoval(version) {
    const slot = cartridges.find(item => item.version === version)
    if (!slot) return
    const users = slot.adventures || []
    $('#cartridge-remove-version').value = version
    $('#cartridge-remove-heading').textContent = users.length ? `${slot.title} is in use` : `Remove ${slot.title}?`
    $('#cartridge-remove-description').textContent = users.length
      ? `${slot.title} cannot be removed while ${users.length === 1 ? 'this adventure uses' : `these ${users.length} adventures use`} it: ${users.map(game => game.name + (game.archived ? ' (archived)' : '')).join(', ')}. Delete ${users.length === 1 ? 'that adventure' : 'those adventures'} first. Archived adventures count, since they can be restored.`
      : `This deletes the stored ${slot.title} file from PokeSim. You can add it again at any time. Backups are not changed.`
    const confirm = $('#cartridge-remove-confirm')
    confirm.hidden = Boolean(users.length)
    confirm.toggleAttribute('data-blocked', Boolean(users.length))
    $('#cartridge-remove-dialog .dialog-feedback').textContent = ''
    permissions()
    $('#cartridge-remove-dialog').showModal()
  }
  $('#cartridge-remove-form').onsubmit = event => {
    event.preventDefault()
    act(async () => {
      const version = $('#cartridge-remove-version').value
      const result = await api(`/api/v1/cartridges/${encodeURIComponent(version)}`, {method: 'DELETE'})
      $('#cartridge-remove-dialog').close()
      delete cartridgeFeedback[version]
      cartridgeFeedback[version] = {text: result.message}
      renderCartridges(result.slots)
    })
  }
  function gameCard(slot, selected) {
    const id = esc(slot.version)
    if (!slot.installed) {
      // Only admins add cartridges, so a member sees what is missing without a link to add it.
      const action = !slot.supported ? '<span class="game-card-add">Coming in this release</span>'
        : owner ? `<a class="game-card-add" href="/settings#cartridge-${id}">Add cartridge</a>` : '<span class="game-card-add">Not in the Library</span>'
      return `<div class="game-card is-missing" data-version="${id}"><span class="game-card-name">${esc(slot.title)}</span><span class="game-card-meta">${slot.supported ? 'Not installed' : 'Not playable yet'}</span>${action}</div>`
    }
    return `<label class="game-card" data-version="${id}"><input type="radio" name="game" value="${esc(slot.rom.id)}" data-version="${id}"${selected ? ' checked' : ''}><span class="game-card-name">${esc(slot.title)}</span><span class="game-card-meta">Generation ${slot.generation === 2 ? 'II' : 'I'}</span></label>`
  }
  function renderGamePicker() {
    const ready = installed()
    const chosen = ready.find(slot => slot.rom.id === $('#rom-id').value)
    if (!chosen) $('#rom-id').value = ready.length === 1 ? ready[0].rom.id : ''
    const selected = $('#rom-id').value
    const markup = [...ready, ...cartridges.filter(slot => !slot.installed)]
      .map(slot => gameCard(slot, slot.installed && slot.rom.id === selected)).join('')
    if (markup !== pickerSignature) {
      pickerSignature = markup
      $('#game-choices').innerHTML = markup
    }
    const none = !ready.length
    $('#create-form').classList.toggle('needs-cartridge', none)
    $('#create-needs-cartridge').hidden = !none
    adminHints()
    $('#create-submit').hidden = none
    $('#create-supported').textContent = supportedGames
    updateStarters()
  }
  function selectedVersion() {
    return installed().find(slot => slot.rom.id === $('#rom-id').value)?.version || ''
  }
  function fairDvsOffered() {
    return ['red', 'blue', 'yellow'].includes(selectedVersion())
  }
  function updateStarters() {
    $('#new-fair-dvs').hidden = !fairDvsOffered()
    const choices = startersFor(selectedVersion())
    const previous = $('#starter').value
    $('#starter').innerHTML = '<option value="random">Surprise me</option>' + choices.map(name => `<option value="${esc(name)}">${esc(name[0].toUpperCase() + name.slice(1))}</option>`).join('')
    $('#starter').value = choices.includes(previous) ? previous : 'random'
  }
  $('#game-choices').onchange = event => {
    if (event.target?.name !== 'game') return
    $('#rom-id').value = event.target.value
    updateStarters()
  }
  $('#randomize').onchange = () => { $('#randomizer-options').hidden = !$('#randomize').checked }
  // A pasted share code fills in the options it names. Changing an option afterwards drops the code.
  $('#randomizer-share').oninput = () => {
    const parsed = parseShareCode($('#randomizer-share').value)
    if (!parsed) return
    for (const name of ['wild', 'starters', 'trainers']) $(`#randomize-${name}`).checked = parsed[name]
    $('#randomizer-seed').value = parsed.seed
  }
  for (const id of ['#randomize-wild', '#randomize-starters', '#randomize-trainers', '#randomizer-seed']) {
    $(id).oninput = () => { $('#randomizer-share').value = '' }
  }
  function randomizerCode(version) {
    if (!$('#randomize').checked) return ''
    const pasted = $('#randomizer-share').value.trim()
    if (pasted) {
      const parsed = parseShareCode(pasted)
      if (!parsed) throw new Error('That share code is not valid. It looks like PSR1-RED-WS-12345.')
      if (parsed.version !== version) throw new Error(`That share code is for Pokémon ${versionName(parsed.version)}. Choose that game or clear the code.`)
      return shareCode(version, parsed, parsed.seed)
    }
    const typed = $('#randomizer-seed').value.trim()
    if (typed && !validSeed(typed)) throw new Error(`The seed must be a whole number from 0 to ${MAX_SEED}.`)
    const choices = {wild: $('#randomize-wild').checked, starters: $('#randomize-starters').checked, trainers: $('#randomize-trainers').checked}
    if (!choices.wild && !choices.starters && !choices.trainers) throw new Error('Choose at least one thing to randomize.')
    return shareCode(version, choices, typed ? BigInt(typed).toString() : randomSeed())
  }
  async function openCreate() {
    await act(async () => {
      await refreshCartridges()
      renderGamePicker()
      $('#new-battle-animations').checked = animationsDefault
      if (!$('#new-name').value.trim()) randomizeAdventure()
      if (!$('#new-trainer').value) randomizeTrainer('#new-trainer', '#new-rival')
      if (!$('#new-rival').value) randomizeTrainer('#new-rival', '#new-trainer')
      $('#create-progress').textContent = ''
      $('#create-dialog').showModal()
      if (installed().length) $('#new-name').focus()
      else if (owner) $('#create-add-cartridge').focus()
      else $('#create-dialog [data-close]').focus()
    })
  }
  $('#new-adventure').onclick = openCreate
  $('#empty-create').onclick = openCreate
  $('#show-archived').onchange = renderAdventures
  $('#adventure-delete-form').onsubmit = event => {
    event.preventDefault()
    act(async () => {
      const id = $('#delete-id').value
      const confirmation = $('#delete-confirmation').value
      await stopBeforeRemoval(id, 'delete', confirmation)
      await write(`/api/v1/adventures/${encodeURIComponent(id)}`, {confirmation}, 'DELETE')
      $('#adventure-delete-dialog').close()
      notice('Adventure deleted. Existing backups are kept.')
    })
  }

  document.querySelectorAll('[data-close]').forEach(button => { button.onclick = () => $(`#${button.dataset.close}`).close() })
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-action]')
    if (!button || button.disabled) return
    const game = adventures.find(item => item.id === button.dataset.id)
    if (!game) return
    if (button.closest?.('.card-menu')) closeMenu(true)
    if (button.dataset.action === 'delete') {
      $('#delete-id').value = game.id
      $('#delete-name').textContent = game.name
      $('#delete-confirmation').value = ''
      $('#adventure-delete-dialog .dialog-feedback').textContent = ''
      openFor('#adventure-delete-dialog', game)
      return
    }
    if (button.dataset.action === 'settings') {
      $('#settings-id').value = game.id
      $('#settings-name').value = game.name
      const speed = String(game.settings?.speed ?? 1)
      const speedInput = $('#settings-speed')
      speedInput.value = speed
      if (!speedInput.value) {
        speedInput.add(new Option(`${speed}×`, speed))
        speedInput.value = speed
      }
      const johto = ['gold', 'silver', 'crystal'].includes(game.version)
      const colour = johto || game.version === 'yellow'
      $('#settings-palette').value = game.settings?.palette || 'original'
      // Yellow, Gold, Silver and Crystal already render in colour, so only Red and Blue offer a palette.
      $('#settings-palette-label').hidden = colour
      $('#settings-palette-note').hidden = colour
      const refused = game.summary?.settings_errors?.palette
      $('#settings-palette-note').textContent = refused ? `This adventure has not accepted the palette yet: ${refused}` : 'GBC-inspired colors applied to the whole screen. Changes apply immediately, including while paused.'
      $('#settings-palette').disabled = colour
      $('#settings-autostart').checked = Boolean(game.settings?.auto_start)
      // Play settings save through the play route, so they stay editable while the adventure runs.
      for (const [name, id] of PLAY_SWITCHES) $(id).checked = game.settings?.[name] !== false
      leaseEnd = null
      const handsOn = accounts && game.access === 'owner'
      $('#settings-lease-end-label').hidden = !handsOn
      $('#settings-lease-end-note').hidden = !handsOn
      $('#settings-lease-end').value = 'resume'
      if (handsOn) api(`${gameUrl(game.id)}api/lease`).then(status => {
        if ($('#settings-id').value !== game.id) return
        leaseEnd = status.end || 'resume'
        $('#settings-lease-end').value = leaseEnd
      }).catch(() => { $('#settings-lease-end-label').hidden = $('#settings-lease-end-note').hidden = true })
      $('#settings-randomizer').hidden = !game.settings?.randomizer
      $('#settings-randomizer-code').textContent = game.settings?.randomizer || ''
      const randomized = parseShareCode(game.settings?.randomizer || '')
      $('#settings-randomizer-options').textContent = randomized ? `${[['wild', 'wild Pokémon'], ['starters', 'starters'], ['trainers', 'trainer parties']].filter(([name]) => randomized[name]).map(([, label]) => label).join(', ')}, seed ${randomized.seed}` : ''
      for (const [field, setting] of [['league-rewards', 'league_rewards'], ['mew-event', 'mew_event']]) {
        const input = $(`#settings-${field}`)
        input.checked = Boolean(game.settings?.[setting])
        input.toggleAttribute('data-blocked', running(game))
        input.disabled = running(game)
      }
      $('#settings-celebi-label').hidden = game.version !== 'crystal'
      $('#settings-celebi-note').hidden = game.version !== 'crystal'
      $('#settings-celebi-event').checked = Boolean(game.settings?.celebi_event)
      $('#settings-celebi-event').disabled = running(game) || game.version !== 'crystal'
      $('#settings-celebi-event').toggleAttribute('data-blocked', running(game) || game.version !== 'crystal')
      $('#settings-fair-dvs-label').hidden = johto
      $('#settings-fair-dvs-note').hidden = johto
      $('#settings-fair-wild-dvs').checked = Boolean(game.settings?.fair_wild_dvs)
      // Fair wild DVs only changes the next wild encounter, so it applies while the adventure runs.
      $('#settings-fair-wild-dvs').disabled = johto
      $('#settings-fair-wild-dvs').toggleAttribute('data-blocked', johto)
      $('#settings-store-label').hidden = !johto
      $('#settings-extra-store-items').checked = Boolean(game.settings?.extra_store_items)
      $('#settings-extra-store-items').disabled = running(game) || !johto
      $('#settings-extra-store-items').toggleAttribute('data-blocked', running(game) || !johto)
      $('#settings-legendary-steps').value = game.settings?.legendary_return_steps ?? 1000000
      $('#settings-legendary-steps').disabled = running(game)
      for (const [field, setting, fallback] of [['event-steps', 'event_return_steps', 100000], ['mew-steps', 'mew_return_steps', 1000000], ['fossil-preference', 'fossil_preference', 'auto'], ['dojo-preference', 'dojo_preference', 'auto']]) {
        const input = $(`#settings-${field}`)
        input.value = game.settings?.[setting] ?? fallback
        input.disabled = running(game)
      }
      // Gold, Silver and Crystal return legendaries, Sudowoodo, Snorlax, gifts and a trade. They have no fossil or Dojo choice.
      for (const field of ['fossil-preference', 'dojo-preference']) {
        const input = $(`#settings-${field}`)
        input.closest('label').hidden = johto
        input.disabled = johto || running(game)
      }
      $('#settings-event-steps-label').textContent = johto ? 'Steps between gift, trade, Sudowoodo and Snorlax returns' : 'Steps between gift, trade and Snorlax returns'
      openFor('#adventure-settings', game)
      return
    }
    if (button.dataset.action === 'download-save') {
      act(() => downloadSave(game))
      return
    }
    act(async () => {
      if (button.dataset.action === 'archive') await stopBeforeRemoval(game.id, 'archive')
      if (button.dataset.action === 'restore') await write(`/api/v1/adventures/${encodeURIComponent(game.id)}`, {archived: false}, 'PATCH')
      else await write(`/api/v1/adventures/${encodeURIComponent(game.id)}/${button.dataset.action}`)
      notice(button.dataset.action === 'stop' ? 'Saving and stopping this adventure.' : 'Adventure updated.')
    })
  })
  $('#create-form').onsubmit = event => { event.preventDefault()
    act(async () => {
      const romId = $('#rom-id').value
      if (!romId) throw new Error(installed().length ? 'Choose the game for this adventure.' : 'Add a game cartridge in Settings first.')
      const starter = $('#starter').value
      if (starter !== 'random' && !startersFor(selectedVersion()).includes(starter)) throw new Error('That starter belongs to a different game. Pick one from the list.')
      const randomizer = randomizerCode(selectedVersion())
      $('#create-progress').textContent = 'Creating your adventure…'
      const startNow = $('#start-created').checked
      const result = await write('/api/v1/adventures', {name: $('#new-name').value.trim(), rom_id: romId, starter,
        trainer_name: $('#new-trainer').value.trim().toUpperCase(), rival_name: $('#new-rival').value.trim().toUpperCase(),
        battle_animations: $('#new-battle-animations').checked, ...(randomizer ? {randomizer} : {}), ...(fairDvsOffered() && $('#new-fair-wild-dvs').checked ? {fair_wild_dvs: true} : {})})
      const game = result.adventure || result
      $('#create-dialog').close()
      $('#create-form').reset()
      $('#randomizer-options').hidden = true
      $('#new-fair-dvs').hidden = true
      $('#rom-id').value = ''
      if (startNow) await write(`/api/v1/adventures/${encodeURIComponent(game.id)}/start`)
      notice('Adventure created. Its status will update as it gets ready.')
    }) }
  $('#adventure-settings-form').onsubmit = event => { event.preventDefault()
    act(async () => {
      const game = adventures.find(item => item.id === $('#settings-id').value)
      const rewards = game && !running(game) ? {league_rewards: $('#settings-league-rewards').checked, mew_event: $('#settings-mew-event').checked, celebi_event: $('#settings-celebi-event').checked, extra_store_items: $('#settings-extra-store-items').checked, legendary_return_steps: Number($('#settings-legendary-steps').value), event_return_steps: Number($('#settings-event-steps').value), mew_return_steps: Number($('#settings-mew-steps').value), fossil_preference: $('#settings-fossil-preference').value, dojo_preference: $('#settings-dojo-preference').value} : {}
      if (game && !['gold', 'silver', 'crystal'].includes(game.version)) rewards.fair_wild_dvs = $('#settings-fair-wild-dvs').checked
      if (['gold', 'silver', 'crystal'].includes(game?.version)) {
        for (const field of ['fossil_preference', 'dojo_preference']) delete rewards[field]
      }
      const result = await write(`/api/v1/adventures/${encodeURIComponent($('#settings-id').value)}`, {name: $('#settings-name').value.trim(),
        settings: {auto_start: $('#settings-autostart').checked, speed: Number($('#settings-speed').value), ...($('#settings-palette').disabled ? {} : {palette: $('#settings-palette').value || 'original'}), ...rewards}}, 'PATCH')
      // Only a switch that differs from the saved setting goes to the play route.
      const changed = {}
      for (const [name, id] of PLAY_SWITCHES) if (game && $(id).checked !== (game.settings?.[name] !== false)) changed[name] = $(id).checked
      const play = Object.keys(changed).length ? await write(`/api/v1/adventures/${encodeURIComponent($('#settings-id').value)}/play`, changed, 'PATCH') : {}
      const end = $('#settings-lease-end').value
      // The lease route takes only its own fields, so this skips write and its request id.
      if (game && leaseEnd && end !== leaseEnd) await api(`${gameUrl(game.id)}api/lease`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'setting', end})})
      $('#adventure-settings').close()
      const pending = [result.pace_pending && 'speed', result.palette_pending && 'palette', result.fair_wild_dvs_pending && 'fair wild DVs setting', ...(play.play_pending ? PLAY_SWITCHES.filter(([name]) => name in changed).map(([, , label]) => label) : [])].filter(Boolean).join(' and ')
      notice(pending ? `Settings saved. The ${pending} will apply when this adventure reconnects.` : 'Adventure settings saved.')
    }) }
  $('#notify-add').onclick = () => openIntegration()
  $('#notify-enabled').onchange = () => act(async () => {
    try {
      renderNotifications(await write('/api/v1/notifications', {enabled: $('#notify-enabled').checked}, 'PATCH'))
    } catch (error) {
      $('#notify-enabled').checked = Boolean(notifyData.enabled)
      throw error
    }
  })
  $('#notify-integrations').onclick = event => {
    const button = event.target.closest('[data-integration-action]')
    if (!button || busy) return
    const row = notifyData.integrations.find(row => row.id === button.dataset.id)
    if (!row) return
    if (button.dataset.integrationAction === 'edit') return openIntegration(row)
    act(async () => {
      if (button.dataset.integrationAction === 'toggle') {
        renderNotifications(await write(integrationUrl(row.id), {enabled: !row.enabled}, 'PATCH'))
      } else {
        const result = await write(integrationUrl(row.id) + '/test', {})
        $(`[data-integration-result="${row.id}"]`).textContent = result.ok ? 'Test accepted. Check your destination.' : `Test failed: ${result.error}`
      }
    })
  }
  $('#notify-form').oninput = event => {
    if (event.target?.id === 'notify-token' && event.target.value) {
      notifySecretCleared = false
      notifySecretChanged = true
      renderNotifyProvider()
    }
    renderSubscribe()
  }
  $('#notify-form').onchange = event => {
    const input = event?.target
    if (input?.dataset?.notify) notify[input.dataset.notify][input.dataset.key] = Boolean(input.checked)
  }
  $('#notify-provider').onchange = () => {
    notifySecretChanged = false
    notifySecretCleared = false
    for (const id of ['notify-token', 'notify-discord-webhook', 'notify-telegram-token']) $('#' + id).value = ''
    renderNotifyProvider()
  }
  $('#notify-include-new').onchange = () => {
    for (const input of $('#notify-adventures').querySelectorAll('input[data-notify="adventures"]')) notify.adventures[input.dataset.key] = input.checked
    notifyAdventuresSignature = ''
    renderNotifyAdventures() }
  $('#notify-change-secret').onclick = () => { notifySecretChanged = true
    renderNotifyProvider() }
  $('#notify-remove-token').onclick = () => { notifySecretCleared = true
    $('#notify-token').value = ''
    renderNotifyProvider() }
  $('#notify-generate').onclick = () => { $('#notify-topic').value = randomTopic()
    renderSubscribe() }
  $('#notify-form').onsubmit = event => { event.preventDefault()
    act(async () => {
      const known = new Set(adventures.map(game => game.id))
      const choices = Object.fromEntries(adventures.filter(game => !game.archived).map(game => [game.id, notify.adventures[game.id] ?? $('#notify-include-new').checked]))
      for (const [id, on] of Object.entries(notify.adventures)) if (known.has(id)) choices[id] = on
      const result = await write(integrationUrl(notifyIntegration.id), {
        name: $('#notify-name').value.trim(), enabled: $('#notify-integration-enabled').checked,
        ...notifyDestination(), min_priority: Number($('#notify-priority').value), categories: notify.categories,
        include_new_adventures: $('#notify-include-new').checked, adventures: choices,
      }, notifyIntegration.id ? 'PATCH' : 'POST')
      $('#integration-dialog').close()
      renderNotifications(result)
      notice(result.pending?.length ? 'Integration saved. Reconnecting adventures will pick it up automatically.' : 'Integration saved.')
    })
  }
  $('#notify-test').onclick = () => act(async () => {
    $('#notify-result').textContent = 'Sending…'
    const url = notifyIntegration.id ? integrationUrl(notifyIntegration.id) + '/test' : '/api/v1/notifications/test'
    const result = await write(url, notifyDestination())
    $('#notify-result').textContent = result.ok ? 'Test accepted. Check your destination.' : `Test failed: ${result.error}`
  })
  $('#notify-delete').onclick = () => { $('#notify-delete-confirm').hidden = false }
  $('#notify-delete-cancel').onclick = () => { $('#notify-delete-confirm').hidden = true }
  $('#notify-delete-yes').onclick = () => act(async () => {
    const result = await write(integrationUrl(notifyIntegration.id), {}, 'DELETE')
    $('#integration-dialog').close()
    renderNotifications(result)
    notice('Integration deleted.')
  })
  $('#integration-dialog').onclose = () => {
    for (const id of ['notify-token', 'notify-discord-webhook', 'notify-telegram-token']) $('#' + id).value = ''
    notifyIntegration = null
    notifyDirty = false
    permissions()
  }
  $('#create-backup').onclick = () => act(async () => {
    notice('Saving adventures and creating a backup…')
    backupPage = 0
    await write('/api/v1/backups')
    await refreshBackups()
    notice('Backup ready to download.')
  })
  $('#import-form').onsubmit = event => { event.preventDefault()
    act(async () => { notice('Checking and importing the archive…')
      await api('/api/v1/imports', {method: 'POST', headers: {'Content-Type': 'application/zip'}, body: $('#import-file').files[0]})
      $('#import-form').reset()
      notice('Import complete. Open the Library to see the adventure.') }) }
  const nicknameKinds = ['prefixes', 'suffixes', 'names']
  const nicknameFields = [...nicknameKinds, ...nicknameKinds.map(kind => 'excluded-' + kind)]
  const nicknameParts = id => [...new Set($(id).value.split(/[,\n]/).map(word => word.trim().toUpperCase()).filter(Boolean))]
  let nicknameSettings = {}
  function nicknamePreview() {
    const catalog = nicknameSettings.nickname_catalog || {}
    const read = kind => nicknameParts('#nickname-' + kind)
    const excluded = kind => new Set(read('excluded-' + kind))
    const names = new Set([...(catalog.names || []), ...read('names')])
    for (const prefix of [...(catalog.prefixes || []), ...read('prefixes')].filter(word => !excluded('prefixes').has(word))) {
      for (const suffix of [...(catalog.suffixes || []), ...read('suffixes')].filter(word => !excluded('suffixes').has(word))) {
        if ((prefix + suffix).length <= 10) names.add(prefix + suffix)
      }
    }
    for (const name of excluded('names')) names.delete(name)
    $('#nickname-preview').textContent = `${names.size.toLocaleString()} available names with these choices.`
    nicknameKinds.forEach(kind => {
      const blocked = excluded(kind)
      const choices = $('#nickname-default-' + kind).querySelectorAll('input')
      choices.forEach(input => { input.checked = !blocked.has(input.value) })
      $('#nickname-count-' + kind).textContent = `(${[...choices].filter(input => input.checked).length}/${choices.length})`
    })
  }
  function renderNicknameSettings(settings) {
    nicknameSettings = settings
    nicknameFields.forEach(field => { $('#nickname-' + field).value = (settings['nickname_' + field.replace('-', '_')] || []).join('\n') })
    const catalog = settings.nickname_catalog || {}
    $('#nickname-summary').textContent = `${Number(catalog.available || 0).toLocaleString()} available names. Applies to all adventures.`
    nicknameKinds.forEach(kind => {
      $('#nickname-default-' + kind).innerHTML = (catalog[kind] || []).map(word => `<label class="check"><input type="checkbox" value="${esc(word)}" data-owner>${esc(word)}</label>`).join('')
      $('#nickname-default-' + kind).querySelectorAll('input').forEach(input => { input.onchange = () => {
        const excluded = new Set(nicknameParts('#nickname-excluded-' + kind))
        if (input.checked) excluded.delete(input.value)
        else excluded.add(input.value)
        $('#nickname-excluded-' + kind).value = [...excluded].join('\n')
        nicknamePreview()
      } })
    })
    nicknamePreview()
    permissions()
  }
  $('#nickname-edit').onclick = () => {
    renderNicknameSettings(nicknameSettings)
    $('#nickname-dialog .dialog-feedback').textContent = ''
    $('#nickname-dialog').showModal()
  }
  nicknameFields.forEach(field => { $('#nickname-' + field).oninput = nicknamePreview })
  $('#nickname-form').onsubmit = event => {
    event.preventDefault()
    act(async () => {
      const values = Object.fromEntries(nicknameFields.map(field => ['nickname_' + field.replace('-', '_'), nicknameParts('#nickname-' + field)]))
      const result = await write('/api/v1/settings', values, 'PATCH')
      renderNicknameSettings(result)
      $('#nickname-dialog').close()
      notice(result.pending?.length ? 'Nicknames saved. Reconnecting games will receive them shortly.' : 'Nickname settings saved for all adventures.')
    })
  }
  $('#nickname-reset').onclick = () => {
    nicknameFields.forEach(field => { $('#nickname-' + field).value = '' })
    nicknamePreview()
    $('#nickname-dialog .dialog-feedback').textContent = 'Defaults loaded in the editor. Save to apply them.'
  }
  let backupSelection = null
  async function openBackup(id, inspected) {
    notice('Checking backup…')
    const data = inspected || await api(`/api/v1/backups/${encodeURIComponent(id)}/inspect`)
    backupSelection = {id, adventures: data.adventures}
    $('#backup-date').textContent = `Backup from ${dateLabel(data.created_at)}`
    const usable = data.adventures.filter(game => game.restorable)
    $('#backup-adventure').innerHTML = usable.map(game => `<option value="${esc(game.id)}">${esc(game.name)}, ${esc(game.version)}</option>`).join('')
    $('#backup-load').toggleAttribute('data-blocked', !usable.length)
    $('#backup-adventure').onchange()
    $('#backup-dialog .dialog-feedback').textContent = usable.length ? '' : 'This backup has no saved adventures to load.'
    $('#backup-dialog').showModal()
    notice('')
  }
  $('#backup-adventure').onchange = () => {
    const game = backupSelection?.adventures.find(game => game.id === $('#backup-adventure').value)
    $('#backup-name').value = game ? game.name.slice(0, 109) + ' (restored)' : ''
  }
  $('#upload-backup').onclick = () => $('#backup-file').click()
  $('#backup-file').onchange = () => act(async () => {
    const file = $('#backup-file').files[0]
    if (!file) return
    notice('Uploading and checking backup…')
    try {
      const result = await api('/api/v1/backups/upload', {method: 'POST', headers: {'Content-Type': 'application/zip'}, body: file})
      await refreshBackups()
      await openBackup(result.id, result)
    } finally { $('#backup-file').value = '' }
  })
  $('#backup-load-form').onsubmit = event => {
    event.preventDefault()
    act(async () => {
      $('#backup-dialog .dialog-feedback').textContent = 'Checking and loading the adventure…'
      await write(`/api/v1/backups/${encodeURIComponent(backupSelection.id)}/load`, {adventure_id: $('#backup-adventure').value, name: $('#backup-name').value})
      $('#backup-dialog').close()
      notice('Adventure loaded as a stopped copy. Open the Library when you are ready to start it.')
    })
  }
  $('#quit').onclick = () => act(async () => {
    await write('/api/v1/shutdown')
    closing = true
    notice('PokeSim is saving and closing. You can close this tab.')
    $('#workspace').hidden = true
  })
  // Artwork changes only while a pack downloads, so Settings reads it every refresh only then.
  // Otherwise it is read when the tab comes back into view and once a minute.
  const artwork = {portraits: {busy: false, at: 0}, items: {busy: false, at: 0}}
  const artworkDue = kind => artwork[kind].busy || Date.now() - artwork[kind].at > SLOW_POLL
  function renderPortraits(data) {
    artwork.portraits = {busy: Boolean(data.busy), at: Date.now()}
    $('#portrait-state').textContent = data.busy ? `Downloading ${data.completed} / ${data.total}` : data.active === 'community' ? 'Community sprites active' : 'Default sprites active'
    const install = $('#portrait-install')
    const partial = !data.installed && Object.values(data.sets || {}).some(Boolean)
    install.textContent = data.busy ? 'Downloading…' : data.installed ? 'Use community sprites' : partial ? 'Download artwork for all games' : 'Install community sprite pack'
    install.hidden = data.active === 'community' && data.installed && !data.busy
    install.toggleAttribute('data-blocked', data.busy)
    const restore = $('#portrait-default')
    restore.hidden = data.active !== 'community'
    restore.toggleAttribute('data-blocked', data.busy)
    $('#portrait-source').href = data.source
    $('#portrait-license').href = data.license
    $('#portrait-progress').hidden = !data.busy
    $('#portrait-progress').max = data.total
    $('#portrait-progress').value = data.completed
    $('#portrait-feedback').textContent = data.error || (data.busy ? `Your current artwork stays in place until all ${data.total} sprites for every game are ready.` : data.installed ? 'Reopen adventure pages after switching artwork.' : partial ? 'This older pack only covers Red and Blue. Download the rest to cover every game.' : '')
    $('#portrait-feedback').classList.toggle('is-error', Boolean(data.error))
    const preview = $('#portrait-preview')
    preview.hidden = !data.installed && !partial
    if (!preview.hidden && preview.dataset.revision !== data.revision) {
      preview.dataset.revision = data.revision
      preview.innerHTML = [[1, 'Bulbasaur'], [6, 'Charizard'], [25, 'Pikachu']].map(([dex, name]) => `<div class="plate"><img src="/api/v1/portraits/preview/${dex}.png?v=${encodeURIComponent(data.revision)}" alt="${name}"></div>`).join('') + '<p class="note portrait-preview-caption">Community pack preview</p>'
    }
    permissions()
  }
  async function refreshPortraits() {
    renderPortraits(await api('/api/v1/portraits'))
  }
  $('#portrait-install').onclick = () => act(async () => {
    renderPortraits(await write('/api/v1/portraits/community'))
  })
  $('#portrait-default').onclick = () => act(async () => {
    renderPortraits(await write('/api/v1/portraits/default'))
    notice('Default sprites restored. Reopen an adventure page to see them.')
  })
  function renderItemArtwork(data) {
    artwork.items = {busy: Boolean(data.busy), at: Date.now()}
    $('#item-artwork-state').textContent = data.busy ? `Downloading ${data.completed} / ${data.total}` : data.active === 'community' ? 'Item icons active' : 'Item icons hidden'
    const install = $('#item-artwork-install')
    // An older pack covers only Red and Blue, so the button stays to fetch the other games.
    const partial = !data.installed && Object.values(data.sets || {}).some(Boolean)
    install.textContent = data.busy ? 'Downloading…' : data.installed ? 'Show item icons' : partial ? 'Download icons for all games' : 'Install item icons'
    install.hidden = data.active === 'community' && data.installed && !data.busy
    install.toggleAttribute('data-blocked', data.busy)
    $('#item-artwork-default').hidden = data.active !== 'community'
    $('#item-artwork-default').toggleAttribute('data-blocked', data.busy)
    $('#item-artwork-source').href = data.source
    $('#item-artwork-license').href = data.license
    $('#item-artwork-progress').hidden = !data.busy
    $('#item-artwork-progress').max = data.total
    $('#item-artwork-progress').value = data.completed
    $('#item-artwork-feedback').textContent = data.error || (data.busy ? 'Icons appear once the complete pack is ready.' : 'Stats → Items updates automatically. No simulation restart is needed.')
    $('#item-artwork-feedback').classList.toggle('is-error', Boolean(data.error))
    permissions()
  }
  async function refreshItemArtwork() {
    renderItemArtwork(await api('/api/v1/item-artwork'))
  }
  $('#item-artwork-install').onclick = () => act(async () => {
    renderItemArtwork(await write('/api/v1/item-artwork/install'))
  })
  $('#item-artwork-default').onclick = () => act(async () => {
    renderItemArtwork(await write('/api/v1/item-artwork/default'))
  })
  function renderCaps(data) {
    $('#caps-panel').hidden = !data.can_change
    const limit = value => value === null ? 'no limit' : `a limit of ${value}`
    $('#caps-summary').textContent = `${data.running} running now. The server has ${limit(data.server)}, each member ${limit(data.member)}. ${data.suggested_member} per member suits this machine.`
    if (document.activeElement !== $('#caps-server')) $('#caps-server').value = data.server ?? ''
    if (document.activeElement !== $('#caps-member')) $('#caps-member').value = data.member ?? ''
  }
  $('#caps-save').onclick = () => act(async () => {
    const read = id => $(id).value.trim() === '' ? null : Number($(id).value)
    renderCaps(await api('/api/v1/running-caps', {method: 'PUT', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({server: read('#caps-server'), member: read('#caps-member')})}))
    $('#caps-result').textContent = 'Limits saved.'
  })
  async function enter() {
    await initializeSession()
    $('#workspace').hidden = false
    document.querySelectorAll('[data-view]').forEach(section => { section.hidden = section.dataset.view !== page })
    document.querySelector(`[data-nav="${page === 'stopped' ? 'library' : page}"]`)?.setAttribute('aria-current', 'page')
    // Each page asks for all its panels and the adventures at once, so it draws after one round
    // trip. Settings used to wait for seven in a row.
    const panels = page === 'settings' && owner ? [
      api('/api/v1/settings').then(renderNicknameSettings),
      api('/api/v1/running-caps').then(renderCaps),
      refreshBackups(), refreshPortraits(), refreshItemArtwork(),
    ] : []
    if (page === 'notifications' && owner && !notifyDirty) panels.push(api('/api/v1/notifications').then(renderNotifications))
    await Promise.all([...panels, refresh()])
    permissions()
  }
  async function boot() {
    if (connecting || closing) return
    connecting = true
    try {
      notice('')
      await enter()
    } catch (error) { $('#workspace').hidden = true
      connection('Reconnecting…', true)
      notice(error.message, true) }
    finally { connecting = false }
  }
  // Running cards on screen show a new frame every few seconds. The next frame loads and decodes
  // off screen, then takes the old picture's place, so a card never shows a blank picture.
  const FRAME_MS = 5000
  let framesAt = 0
  const framing = new WeakSet()
  function refreshFrames() {
    if (page !== 'library' || Date.now() - framesAt < FRAME_MS) return
    framesAt = Date.now()
    document.querySelectorAll('#adventure-list .card-screen img').forEach(picture => {
      const box = picture.getBoundingClientRect()
      if (framing.has(picture) || box.bottom < 0 || box.top > innerHeight) return
      framing.add(picture)
      const next = picture.cloneNode()
      next.removeAttribute('loading')
      // A new address each time, so the browser fetches the frame instead of reusing the last one.
      next.src = `${picture.src.replace(/\?.*$/, '')}?at=${Date.now()}`
      next.decode().then(() => { if (picture.isConnected) picture.replaceWith(next) }, () => {})
        .finally(() => framing.delete(picture))
    })
  }
  boot()
  function tick() {
    if (document.hidden || busy || closing) return
    if ($('#workspace').hidden) return boot()
    refresh()
    refreshFrames()
    if (page === 'settings' && owner) {
      if (artworkDue('portraits')) refreshPortraits().catch(error => { $('#portrait-feedback').textContent = error.message })
      if (artworkDue('items')) refreshItemArtwork().catch(error => { $('#item-artwork-feedback').textContent = error.message })
    }
  }
  setInterval(tick, 3000)
  // Back in view, the page catches up at once and reads the shelf and artwork again, since
  // another tab may have changed them.
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return
    shelfAt = 0
    artwork.portraits.at = artwork.items.at = 0
    tick()
  })
})()
