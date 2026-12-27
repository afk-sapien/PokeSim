// What every Library script shares: the page's state, requests to the server, notices and who may do what.
(() => {
  const $ = selector => document.querySelector(selector)
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&': '&amp', '<': '&lt', '>': '&gt', '"': '&quot', "'": '&#39'}[char] + String.fromCharCode(59)))
  const page = document.body.dataset.page
  const state = {
    csrf: '', owner: false, canCreate: false,
    // Only accounts have control leases, so only they ask what happens after someone plays by hand.
    accounts: false,
    adventures: [], cartridges: [], supportedGames: 'Red, Blue, Yellow, Gold, Silver or Crystal',
    // The server's BATTLE_ANIMATIONS, which a new adventure starts with.
    animationsDefault: true,
    busy: false, closing: false,
  }
  const requests = new Map()
  let sessionPending = null

  const dateLabel = value => typeof value === 'number' ? new Date(value * 1000).toLocaleString() : String(value || '')
  const gameUrl = id => `/games/${encodeURIComponent(id)}/`
  const adventureUrl = id => `/api/v1/adventures/${encodeURIComponent(id)}`
  const running = game => ['running', 'paused', 'held', 'waiting_for_trade'].includes(game.state)
  const johto = version => ['gold', 'silver', 'crystal'].includes(version)
  const capital = text => text ? text[0].toUpperCase() + text.slice(1) : ''
  const plural = (count, word) => `${count} ${word}${count === 1 ? '' : 's'}`
  const inMiB = bytes => `${(bytes / 1048576).toFixed(1)} MiB`

  function connection(label, offline) {
    $('#status').textContent = label
    $('#connection').classList.toggle('is-offline', offline)
  }
  function notice(message, error = false) {
    $('#notice').textContent = message
    $('#notice').hidden = !message
    $('#notice').classList.toggle('error', error)
  }
  // An admin runs the whole Library. A member runs the adventures they own and, when allowed,
  // creates new ones. The server checks every request either way.
  function allowed(element) {
    if (state.owner) return true
    const id = element.dataset.id
    if (id) return state.adventures.find(game => game.id === id)?.access === 'owner'
    return element.hasAttribute('data-create') && state.canCreate
  }
  function permissions() {
    document.querySelectorAll('[data-owner]').forEach(element => { element.disabled = !allowed(element) || state.busy || element.hasAttribute('data-blocked') })
    Library.integrationPermissions()
  }
  // A dialog for one adventure: its controls belong to that adventure, so a member who owns it can use them.
  function openFor(dialog, game) {
    document.querySelectorAll(`${dialog} [data-owner]`).forEach(element => { element.dataset.id = game.id })
    permissions()
    $(dialog).showModal()
  }
  // Admins fill the Library shelf. A member is told to ask one instead of being sent to Settings.
  function adminHints() {
    document.querySelectorAll('[data-admin-hint]').forEach(element => { element.hidden = !state.owner })
    document.querySelectorAll('[data-member-hint]').forEach(element => { element.hidden = state.owner })
  }

  function showAccount(session) {
    $('#accounts-banner').hidden = !session.setup_recommended
    $('#account').hidden = session.auth !== 'accounts' || !session.user
    if (session.user) $('#account-name').textContent = session.user.display_name || session.user.username
  }
  function startSession(session) {
    if (session.auth === 'accounts' && !session.authenticated) {
      location.replace(session.setup ? '/setup' : `/login?next=${encodeURIComponent(location.pathname)}`)
      return new Promise(() => {})
    }
    state.csrf = session.csrf_token || ''
    state.owner = session.role === 'owner' || session.role === 'admin'
    state.canCreate = state.owner || Boolean(session.user?.can_create)
    state.accounts = session.auth === 'accounts'
    showAccount(session)
    permissions()
    // Settings for accounts reuse this session, since a second first request would make
    // another anonymous session and leave one of the two CSRF tokens stale. The session can
    // arrive before the deferred accounts.js and inbox.js have run, so it also stays on the
    // document for a script that loads after the event.
    document.pokesimSession = session
    announce('pokesim:session', session)
  }
  function announce(name, detail) {
    if (typeof CustomEvent === 'function') document.dispatchEvent?.(new CustomEvent(name, {detail}))
  }
  async function initializeSession() {
    if (!sessionPending) sessionPending = api('/api/v1/session').then(startSession).finally(() => { sessionPending = null })
    return sessionPending
  }
  const sessionExpired = (response, data, detail) => response.status === 401
    || (response.status === 403 && (data.code === 'csrf_expired' || detail === 'Reload this page before making changes'))
  async function api(path, options = {}, retried = false) {
    const {download, ...fetchOptions} = options
    const response = await fetch(path, {cache: 'no-store', credentials: 'same-origin', ...fetchOptions,
      headers: {...options.headers, ...(options.method && options.method !== 'GET' ? {'X-PokeSim-CSRF': state.csrf} : {})}})
    if (response.ok && download) return response
    let data
    try { data = await response.json() } catch (_) { data = {} }
    if (response.ok) return data
    const detail = data.detail || data.error || `Request failed (${response.status})`
    if (path !== '/api/v1/session' && !retried && sessionExpired(response, data, detail)) {
      await initializeSession()
      return api(path, options, true)
    }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  async function write(path, body = {}, method = 'POST') {
    const signature = `${method}:${path}:${JSON.stringify(body)}`
    if (!requests.has(signature)) requests.set(signature, Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join(''))
    const data = await api(path, {method, headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(method === 'PATCH' ? body : {...body, request_id: requests.get(signature)})})
    requests.delete(signature)
    return data
  }
  // One change at a time: the page's keys rest until it is done, and an error shows in the open dialog too.
  async function act(operation) {
    if (state.busy) return
    state.busy = true
    permissions()
    try {
      notice('')
      document.querySelectorAll('.dialog-feedback').forEach(element => { element.textContent = '' })
      await operation()
      await Library.refresh()
    } catch (error) {
      notice(error.message, true)
      dialogFeedback(error.message)
    } finally {
      state.busy = false
      permissions()
    }
  }
  function dialogFeedback(message) {
    const feedback = document.querySelector('dialog[open] .dialog-feedback')
    if (feedback) feedback.textContent = message
  }
  // A form that saves through act instead of leaving the page.
  function onSubmit(form, operation) {
    $(form).onsubmit = event => {
      event.preventDefault()
      act(operation)
    }
  }

  $('#logout').onclick = async () => {
    try { await api('/api/v1/auth/logout', {method: 'POST'}) } finally { location.replace('/login') }
  }
  $('#accounts-banner-dismiss').onclick = async () => {
    try { $('#accounts-banner').hidden = !(await write('/api/v1/open-notice/dismiss')).setup_recommended } catch (error) { notice(error.message, true) }
  }
  document.querySelectorAll('[data-close]').forEach(button => { button.onclick = () => $(`#${button.dataset.close}`).close() })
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

  globalThis.Library = {
    $, esc, page, state, dateLabel, gameUrl, adventureUrl, running, johto, capital, plural, inMiB, connection, notice,
    permissions, openFor, adminHints, announce, initializeSession, api, write, act, dialogFeedback, onSubmit,
    // How often a list that rarely changes is read again.
    SLOW_POLL: 60000,
  }
})()
