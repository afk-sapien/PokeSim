// Starts the page the other Library scripts draw, and keeps it up to date.
(() => {
  const {$, page, state, notice, connection, permissions, api, write, act} = Library
  let refreshing = false
  let connecting = false

  async function refresh() {
    if (refreshing || $('#workspace').hidden) return
    refreshing = true
    try {
      const shelf = page === 'library' || page === 'settings'
      const both = shelf && !Library.shelfLoaded()
      const [data] = await Promise.all([api('/api/v1/adventures'), both ? Library.refreshCartridges() : null])
      state.adventures = data.adventures || []
      if (data.inbox) Library.announce('pokesim:inbox', data.inbox)
      Library.renderAttention(data.attention)
      if (shelf) await Library.followShelf(state.adventures, both)
      Library.renderAdventures()
      if (page === 'notifications') Library.renderNotifyAdventures()
      connection('Connected', false)
    } catch (error) {
      connection('Reconnecting…', true)
      notice(error.message, true)
    } finally { refreshing = false }
  }
  Library.refresh = refresh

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
  $('#quit').onclick = () => act(async () => {
    await write('/api/v1/shutdown')
    state.closing = true
    notice('PokeSim is saving and closing. You can close this tab.')
    $('#workspace').hidden = true
  })

  // Each page asks for all its panels at once, so it draws after one round trip.
  function panels() {
    if (!state.owner) return []
    if (page === 'notifications' && !Library.integrationOpen()) return [api('/api/v1/notifications').then(Library.renderNotifications)]
    return page !== 'settings' ? [] : [
      api('/api/v1/settings').then(Library.renderNicknameSettings),
      api('/api/v1/running-caps').then(renderCaps),
      Library.refreshBackups(), Library.refreshPortraits(), Library.refreshItemArtwork(),
    ]
  }
  async function enter() {
    await Library.initializeSession()
    $('#workspace').hidden = false
    document.querySelectorAll('[data-view]').forEach(section => { section.hidden = section.dataset.view !== page })
    document.querySelector(`[data-nav="${page === 'stopped' ? 'library' : page}"]`)?.setAttribute('aria-current', 'page')
    await Promise.all([...panels(), refresh()])
    permissions()
  }
  async function boot() {
    if (connecting || state.closing) return
    connecting = true
    try {
      notice('')
      await enter()
    } catch (error) {
      $('#workspace').hidden = true
      connection('Reconnecting…', true)
      notice(error.message, true)
    } finally { connecting = false }
  }

  // The next frame loads and decodes off screen first, so a card never shows a blank picture.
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
      // The browser reuses the last picture for an unchanged address.
      next.src = `${picture.src.replace(/\?.*$/, '')}?at=${Date.now()}`
      next.decode().then(() => { if (picture.isConnected) picture.replaceWith(next) }, () => {})
        .finally(() => framing.delete(picture))
    })
  }
  function tick() {
    if (document.hidden || state.busy || state.closing) return
    if ($('#workspace').hidden) return boot()
    refresh()
    refreshFrames()
    if (page === 'settings' && state.owner) Library.refreshDueArtwork()
  }
  boot()
  setInterval(tick, 3000)
  // Another tab may have changed the shelf and the artwork.
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return
    Library.staleShelf()
    Library.staleArtwork()
    tick()
  })
})()
