// The community sprite pack and the item icons in Settings.
(() => {
  const {$, permissions, api, write, act, notice} = Library
  // Artwork changes only while a pack downloads, so Settings reads it every refresh only then.
  // Otherwise it is read when the tab comes back into view and once a minute.
  const artwork = {portraits: {busy: false, at: 0}, items: {busy: false, at: 0}}
  const due = kind => artwork[kind].busy || Date.now() - artwork[kind].at > Library.SLOW_POLL
  // An older pack covers only Red and Blue, so its button stays to fetch the other games.
  const partialPack = data => !data.installed && Object.values(data.sets || {}).some(Boolean)

  // What both packs show: the state, the install key, the way back, the progress bar and the feedback line.
  function renderPack(kind, prefix, data, text) {
    artwork[kind] = {busy: Boolean(data.busy), at: Date.now()}
    const active = data.active === 'community'
    $(`${prefix}-state`).textContent = data.busy ? `Downloading ${data.completed} / ${data.total}` : active ? text.on : text.off
    const install = $(`${prefix}-install`)
    install.textContent = data.busy ? 'Downloading…' : data.installed ? text.use : partialPack(data) ? text.rest : text.install
    install.hidden = active && data.installed && !data.busy
    install.toggleAttribute('data-blocked', data.busy)
    const restore = $(`${prefix}-default`)
    restore.hidden = !active
    restore.toggleAttribute('data-blocked', data.busy)
    $(`${prefix}-source`).href = data.source
    $(`${prefix}-license`).href = data.license
    const progress = $(`${prefix}-progress`)
    progress.hidden = !data.busy
    progress.max = data.total
    progress.value = data.completed
    $(`${prefix}-feedback`).textContent = data.error || text.feedback
    $(`${prefix}-feedback`).classList.toggle('is-error', Boolean(data.error))
    permissions()
  }
  function portraitFeedback(data) {
    if (data.busy) return `Your current artwork stays in place until all ${data.total} sprites for every game are ready.`
    if (data.installed) return 'Reopen adventure pages after switching artwork.'
    return partialPack(data) ? 'This older pack only covers Red and Blue. Download the rest to cover every game.' : ''
  }
  function renderPortraits(data) {
    renderPack('portraits', '#portrait', data, {on: 'Community sprites active', off: 'Default sprites active', use: 'Use community sprites',
      rest: 'Download artwork for all games', install: 'Install community sprite pack', feedback: portraitFeedback(data)})
    const preview = $('#portrait-preview')
    preview.hidden = !data.installed && !partialPack(data)
    if (preview.hidden || preview.dataset.revision === data.revision) return
    preview.dataset.revision = data.revision
    preview.innerHTML = [[1, 'Bulbasaur'], [6, 'Charizard'], [25, 'Pikachu']].map(([dex, name]) => `<div class="plate"><img src="/api/v1/portraits/preview/${dex}.png?v=${encodeURIComponent(data.revision)}" alt="${name}"></div>`).join('') + '<p class="note portrait-preview-caption">Community pack preview</p>'
  }
  function renderItemArtwork(data) {
    renderPack('items', '#item-artwork', data, {on: 'Item icons active', off: 'Item icons hidden', use: 'Show item icons',
      rest: 'Download icons for all games', install: 'Install item icons',
      feedback: data.busy ? 'Icons appear once the complete pack is ready.' : 'Stats → Items updates automatically. No simulation restart is needed.'})
  }
  const refreshPortraits = async () => renderPortraits(await api('/api/v1/portraits'))
  const refreshItemArtwork = async () => renderItemArtwork(await api('/api/v1/item-artwork'))
  function refreshDueArtwork() {
    if (due('portraits')) refreshPortraits().catch(error => { $('#portrait-feedback').textContent = error.message })
    if (due('items')) refreshItemArtwork().catch(error => { $('#item-artwork-feedback').textContent = error.message })
  }

  $('#portrait-install').onclick = () => act(async () => renderPortraits(await write('/api/v1/portraits/community')))
  $('#portrait-default').onclick = () => act(async () => {
    renderPortraits(await write('/api/v1/portraits/default'))
    notice('Default sprites restored. Reopen an adventure page to see them.')
  })
  $('#item-artwork-install').onclick = () => act(async () => renderItemArtwork(await write('/api/v1/item-artwork/install')))
  $('#item-artwork-default').onclick = () => act(async () => renderItemArtwork(await write('/api/v1/item-artwork/default')))

  Object.assign(Library, {refreshPortraits, refreshItemArtwork, refreshDueArtwork,
    staleArtwork: () => { artwork.portraits.at = artwork.items.at = 0 }})
})()
