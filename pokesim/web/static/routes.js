(() => {
  const meta = name => typeof document === 'undefined' ? '' : document.querySelector?.(`meta[name="${name}"]`)?.content || ''
  const base = meta('pokesim-base')
  const adventureId = meta('pokesim-adventure')
  // The browser keeps a stamped portrait for a year.
  const spriteVersion = meta('pokesim-sprites') || 'rom-portraits-1'
  // The library answers the normal portrait where there is no shiny one (Generation I).
  const sprite = (dex, shiny = false) => `${base}/sprites/${shiny ? 'shiny/' : ''}${Number(dex) || 0}.png?v=${encodeURIComponent(spriteVersion)}`
  let csrf = ''
  let sessionRequest = null
  const url = path => {
    if (!path.startsWith('/') || path.startsWith('//') || path.includes('..')) throw new Error('Expected an absolute game route')
    return base + path
  }
  async function session() {
    if (!sessionRequest) sessionRequest = fetch('/api/v1/session', {cache: 'no-store', credentials: 'same-origin'})
      .then(async response => {
        if (!response.ok) throw new Error('Could not connect to PokeSim. Try again in a moment.')
        const data = await response.json()
        csrf = data.csrf_token || ''
        return data
      }).catch(error => { sessionRequest = null
        throw error })
    return sessionRequest
  }
  async function request(target, options = {}, retried = false) {
    const method = (options.method || 'GET').toUpperCase()
    if (!base || ['GET', 'HEAD', 'OPTIONS'].includes(method)) return fetch(target, options)
    await session()
    const sentCsrf = csrf
    const response = await fetch(target, {...options, credentials: 'same-origin', headers: {...options.headers, 'X-PokeSim-CSRF': sentCsrf}})
    if (!retried && response.status === 403) {
      let data = {}
      try { data = await response.clone().json() } catch (_) {}
      if (data.code === 'csrf_expired' || data.detail === 'Reload this page before making changes') {
        if (csrf === sentCsrf) sessionRequest = null
        return request(target, options, true)
      }
    }
    return response
  }
  const gameFetch = (path, options = {}) => request(url(path), options)
  // The error for a refused change: the server's reason, or the fallback when it gave none.
  async function refusal(response, fallback) {
    let reason = ''
    try { reason = (await response.json()).detail } catch (_) {}
    return new Error(typeof reason === 'string' && reason ? reason : fallback)
  }
  // A manager changes speed too, and may not use the owner's settings route.
  const setSpeed = speed => base && adventureId
    ? request(`/api/v1/adventures/${encodeURIComponent(adventureId)}/speed`, {
      method: 'PATCH', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({speed}),
    })
    : gameFetch('/api/control', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'speed', value: speed}),
    })
  // The last data a page drew, kept per adventure in IndexedDB so a reload can paint it at once. Only for
  // display: anything that acts waits for the server. Storage can be missing, blocked or full.
  const SAVED = 'pokesim-saved'
  const SAVED_SHAPE = 1
  let savedStore = null
  function saved() {
    if (!savedStore) savedStore = new Promise((resolve, reject) => {
      const open = globalThis.indexedDB.open(SAVED, 1)
      open.onupgradeneeded = () => open.result.createObjectStore('pages')
      open.onsuccess = () => resolve(open.result)
      open.onerror = () => reject(open.error)
      open.onblocked = () => reject(new Error('blocked'))
    })
    return savedStore
  }
  const savedKey = name => `${adventureId || base || 'local'}:${name}`
  async function recall(name) {
    try {
      const db = await saved()
      const row = await new Promise((resolve, reject) => {
        const read = db.transaction('pages').objectStore('pages').get(savedKey(name))
        read.onsuccess = () => resolve(read.result)
        read.onerror = () => reject(read.error)
      })
      return row?.shape === SAVED_SHAPE ? row.data : null
    } catch (_) { return null }
  }
  async function remember(name, data) {
    try {
      const db = await saved()
      const write = db.transaction('pages', 'readwrite')
      write.objectStore('pages').put({shape: SAVED_SHAPE, saved: Date.now(), data}, savedKey(name))
      await new Promise(resolve => { write.oncomplete = write.onerror = write.onabort = resolve })
    } catch (_) {}
  }
  // The adventures this person may open. Null without the switcher: a view link, a standalone install or
  // a page outside an adventure. Readers within a few seconds of each other share one answer.
  let listed = null
  function adventures() {
    if (!base || !adventureId || !document.querySelector('#adventure-switcher')) return Promise.resolve(null)
    if (!listed || Date.now() - listed.at > 5000) {
      const answer = fetch('/api/v1/adventures', {cache: 'no-store'}).then(response => response.ok ? response.json() : null)
      answer.catch(() => { if (listed?.answer === answer) listed = null })
      listed = {at: Date.now(), answer}
    }
    return listed.answer
  }
  // From an age in seconds: hours up to two days, then days, and past about two months the date.
  function ago(seconds) {
    if (seconds < 60) return 'just now'
    if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
    if (seconds < 48 * 3600) return `${Math.floor(seconds / 3600)}h ago`
    if (seconds < 60 * 86400) return `${Math.floor(seconds / 86400)} days ago`
    const day = new Date(Date.now() - seconds * 1000)
    return `on ${day.toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'})}`
  }
  globalThis.PokeSim = {base, adventureId, spriteVersion, sprite, recall, remember, url, fetch: gameFetch, api: request, refusal, session, setSpeed, adventures, ago}
  if (!base || !adventureId) return
  document.addEventListener('DOMContentLoaded', async () => {
    const switcher = document.querySelector('#adventure-switcher')
    if (!switcher) return
    switcher.onchange = () => {
      const page = location.pathname.slice(base.length)
      const next = ['/', '/pc', '/queue', '/pokedex', '/journal', '/journal/stats', '/stats', '/stats/pokemon', '/stats/items', '/trading'].includes(page) ? page : '/'
      location.href = `/games/${encodeURIComponent(switcher.value)}${next}`
    }
    try {
      const listing = await adventures()
      if (!listing) return
      const {adventures: rows} = listing
      switcher.replaceChildren(...rows.filter(game => !game.archived || game.id === adventureId).map(game => {
        const option = document.createElement('option')
        option.value = game.id
        option.textContent = `${game.name} (${game.version})`
        option.selected = game.id === adventureId
        return option
      }))
    } catch (_) { switcher.title = 'Adventure list is reconnecting' }
  })
})()
