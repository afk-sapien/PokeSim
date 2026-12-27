// The cartridge shelf: one slot per game, filled from GET /api/v1/cartridges.
(() => {
  const {$, esc, page, state, capital, inMiB, plural, permissions, api, act} = Library
  // The shelf changes only with an upload or a removal, or when an adventure that uses a
  // cartridge is added, renamed, archived or deleted. It is read again then, when the tab comes
  // back into view, and once a minute for changes made in another tab.
  let readAt = 0
  let readFor = null
  let loaded = false
  let shelfSignature = ''
  let uploadSlot = ''
  let shelfTargeted = false
  const feedbackBySlot = {}
  const installed = () => state.cartridges.filter(slot => slot.installed)
  const usersOf = list => list.map(game => [game.id, game.rom_id, game.name, game.archived].join('\u0001')).join('\u0002')
  function sizeLabel(bytes) {
    if (!Number.isFinite(bytes)) return 'Unknown'
    return bytes >= 1048576 ? inMiB(bytes) : `${Math.max(1, Math.round(bytes / 1024))} KiB`
  }
  function slotFacts(rom) {
    return rom ? `<dl class="cartridge-facts"><div><dt>Hash</dt><dd><code title="SHA-1 ${esc(rom.sha1)}">${esc(rom.short_hash)}</code></dd></div><div><dt>Size</dt><dd>${esc(sizeLabel(rom.size))}</dd></div><div><dt>Added</dt><dd>${rom.added_at ? esc(new Date(rom.added_at * 1000).toLocaleDateString()) : 'Unknown'}</dd></div></dl>` : ''
  }
  const missingFile = slot => Boolean(slot.rom?.file_missing)
  // What each state of a slot says: its status, its hint and its keys.
  const SLOT = {
    coming: slot => ['Coming in this release', `PokeSim cannot play ${esc(slot.title)} yet.`, '', ''],
    empty: slot => ['Empty slot', 'Drop a ROM file here or choose Upload.', uploadKey(slot, 'Upload', true), ''],
    installed: slot => {
      const users = (slot.adventures || []).length
      return ['✓ Installed', users ? `Used by ${plural(users, 'adventure')}` : 'Not used by any adventure yet',
        uploadKey(slot, 'Replace', missingFile(slot)),
        `<button type="button" class="key" data-cartridge-remove="${esc(slot.version)}" data-owner aria-label="Remove ${esc(slot.title)}">Remove</button>`]
    },
  }
  const uploadKey = (slot, label, primary) => `<button type="button" class="key${primary ? ' key--primary' : ''}" data-cartridge-upload="${esc(slot.version)}" data-owner aria-label="${label} ${esc(slot.title)}">${label}</button>`
  function cartridgeSlot(slot) {
    const id = esc(slot.version)
    const kind = !slot.supported ? 'coming' : slot.installed ? 'installed' : 'empty'
    const [status, hint, upload, remove] = SLOT[kind](slot)
    // Every slot reserves the same two button places so the keys line up across a row.
    const spacer = '<span class="cartridge-action-spacer" aria-hidden="true"></span>'
    const feedback = feedbackBySlot[slot.version]
    return `<article class="cartridge-slot" id="cartridge-${id}" data-slot="${id}" data-state="${kind}" aria-labelledby="cartridge-${id}-name"><div class="cartridge-face" aria-hidden="true"><span></span></div><div class="cartridge-info"><h3 class="cartridge-name" id="cartridge-${id}-name">${esc(slot.title)}</h3><p class="cartridge-state micro">${missingFile(slot) && kind !== 'coming' ? '! File missing. Upload it again' : status}</p>${slotFacts(slot.rom)}<p class="note">${hint}</p></div><p class="cartridge-feedback${feedback?.error ? ' is-error' : ''}" role="status">${esc(feedback?.text || '')}</p><div class="cartridge-actions">${upload || spacer}${remove || spacer}</div></article>`
  }
  // A link such as /settings#cartridge-red brings its slot into view once.
  function showLinkedSlot() {
    if (page !== 'settings' || !loaded || shelfTargeted || !/^#cartridge/.test(location.hash)) return
    shelfTargeted = true
    const target = document.getElementById?.(location.hash.slice(1))
    target?.classList.add('is-target')
    target?.scrollIntoView({block: 'center'})
    target?.querySelector('[data-cartridge-upload]')?.focus({preventScroll: true})
  }
  function renderCartridges(slots) {
    if (slots) {
      state.cartridges = slots
      loaded = true
    }
    const markup = state.cartridges.map(cartridgeSlot).join('')
    if (page === 'settings' && markup !== shelfSignature) {
      shelfSignature = markup
      $('#cartridge-grid').innerHTML = markup
    }
    const none = loaded && !installed().length
    $('#empty-needs-cartridge').hidden = !none
    Library.adminHints()
    $('#empty-ready').hidden = none
    $('#empty-supported').textContent = state.supportedGames
    showLinkedSlot()
    permissions()
  }
  async function refreshCartridges() {
    const data = await api('/api/v1/cartridges')
    readAt = Date.now()
    state.supportedGames = data.supported || state.supportedGames
    state.animationsDefault = data.battle_animations !== false
    renderCartridges(data.slots || [])
  }
  // Read the shelf again when its adventures changed or its reading is old. ``fresh`` says it was just read.
  async function followShelf(adventures, fresh) {
    const users = usersOf(adventures)
    if (!fresh && (users !== readFor || Date.now() - readAt > Library.SLOW_POLL)) await refreshCartridges()
    readFor = users
  }
  async function uploadCartridge(file, target) {
    if (!file) return
    if (target) feedbackBySlot[target] = {text: `Checking ${file.name}…`}
    renderCartridges()
    await act(async () => {
      let result
      try {
        result = await api(`/api/v1/cartridges${target ? `?slot=${encodeURIComponent(target)}` : ''}`,
          {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: file})
      } catch (error) {
        // The slot shows the error, so the page banner stays quiet.
        if (!target) throw error
        feedbackBySlot[target] = {text: error.message, error: true}
        renderCartridges()
        return
      }
      if (target) delete feedbackBySlot[target]
      if (result.moved) feedbackBySlot[target] = {text: `That file was ${result.title}. It went into the ${capital(result.version)} slot.`}
      feedbackBySlot[result.version] = {text: result.message}
      renderCartridges(result.slots)
      document.getElementById?.(`cartridge-${result.version}`)?.scrollIntoView({block: 'nearest'})
    })
  }
  function openCartridgeRemoval(version) {
    const slot = state.cartridges.find(item => item.version === version)
    if (!slot) return
    const users = slot.adventures || []
    const one = users.length === 1
    $('#cartridge-remove-version').value = version
    $('#cartridge-remove-heading').textContent = users.length ? `${slot.title} is in use` : `Remove ${slot.title}?`
    $('#cartridge-remove-description').textContent = users.length
      ? `${slot.title} cannot be removed while ${one ? 'this adventure uses' : `these ${users.length} adventures use`} it: ${users.map(game => game.name + (game.archived ? ' (archived)' : '')).join(', ')}. Delete ${one ? 'that adventure' : 'those adventures'} first. Archived adventures count, since they can be restored.`
      : `This deletes the stored ${slot.title} file from PokeSim. You can add it again at any time. Backups are not changed.`
    const confirm = $('#cartridge-remove-confirm')
    confirm.hidden = Boolean(users.length)
    confirm.toggleAttribute('data-blocked', Boolean(users.length))
    $('#cartridge-remove-dialog .dialog-feedback').textContent = ''
    permissions()
    $('#cartridge-remove-dialog').showModal()
  }
  Library.onSubmit('#cartridge-remove-form', async () => {
    const version = $('#cartridge-remove-version').value
    const result = await api(`/api/v1/cartridges/${encodeURIComponent(version)}`, {method: 'DELETE'})
    $('#cartridge-remove-dialog').close()
    feedbackBySlot[version] = {text: result.message}
    renderCartridges(result.slots)
  })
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
  const stopDragging = kept => document.querySelectorAll('.cartridge-slot.is-dragging').forEach(item => { if (item !== kept) item.classList.remove('is-dragging') })
  $('#cartridge-grid').ondragover = event => {
    if (!state.owner || state.busy || !event.dataTransfer?.types?.includes('Files')) return
    event.preventDefault()
    event.dataTransfer.dropEffect = 'copy'
    stopDragging(dropSlot(event))
    dropSlot(event)?.classList.add('is-dragging')
  }
  $('#cartridge-grid').ondragleave = event => {
    const slot = dropSlot(event)
    if (slot && !slot.contains(event.relatedTarget)) slot.classList.remove('is-dragging')
  }
  $('#cartridge-grid').ondrop = event => {
    event.preventDefault()
    stopDragging()
    if (!state.owner || state.busy) return
    const slot = dropSlot(event)
    uploadCartridge(event.dataTransfer?.files?.[0], slot?.dataset.state === 'coming' ? '' : slot?.dataset.slot || '')
  }

  Object.assign(Library, {installed, refreshCartridges, followShelf, shelfLoaded: () => loaded, staleShelf: () => { readAt = 0 }})
})()
