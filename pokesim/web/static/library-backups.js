// Backups in Settings: make, download, upload, load and delete one, and import an older archive.
(() => {
  const {$, esc, dateLabel, inMiB, plural, permissions, api, write, act, notice} = Library
  const PAGE_SIZE = 5
  let backups = []
  let backupPage = 0
  let toDelete = null
  let selection = null
  const backupUrl = id => `/api/v1/backups/${encodeURIComponent(id)}`

  function backupRow(backup) {
    const date = esc(dateLabel(backup.created_at))
    const id = esc(backup.id)
    return `<div class="backup-row"><div><strong>${date}</strong><p class="note">${inMiB(backup.size_bytes)}</p></div><div class="backup-row-actions"><a class="key" href="${backupUrl(backup.id)}/download" download aria-label="Download the backup from ${date}">Download</a><button type="button" class="key" data-load-backup="${id}" data-owner aria-label="Load the backup from ${date}">Load</button><button type="button" class="key key--danger" data-delete-backup="${id}" data-owner aria-label="Delete the backup from ${date}">Delete</button></div></div>`
  }
  function openDelete(id) {
    toDelete = backups.find(backup => backup.id === id)
    $('#backup-delete-description').textContent = `Delete the backup from ${dateLabel(toDelete.created_at)} (${inMiB(toDelete.size_bytes)})?`
    $('#backup-delete-dialog .dialog-feedback').textContent = ''
    $('#backup-delete-dialog').showModal()
    $('#backup-delete-cancel').focus()
  }
  function renderBackups() {
    backupPage = Math.max(0, Math.min(backupPage, Math.ceil(backups.length / PAGE_SIZE) - 1))
    const start = backupPage * PAGE_SIZE
    const visible = backups.slice(start, start + PAGE_SIZE)
    const stored = backups.reduce((total, backup) => total + backup.size_bytes, 0)
    $('#backups').innerHTML = visible.map(backupRow).join('') || '<p class="section-note">No backups yet. Create one here or load a backup ZIP.</p>'
    $('#backup-summary').textContent = backups.length ? `${plural(backups.length, 'backup')}, ${inMiB(stored)} stored` : ''
    $('#backup-pagination').hidden = backups.length <= PAGE_SIZE
    $('#backup-page-label').textContent = `${start + 1}–${start + visible.length} of ${backups.length}`
    $('#backup-previous').disabled = backupPage === 0
    $('#backup-next').disabled = start + PAGE_SIZE >= backups.length
    $('#backups').querySelectorAll('[data-load-backup]').forEach(button => { button.onclick = () => act(() => openBackup(button.dataset.loadBackup)) })
    $('#backups').querySelectorAll('[data-delete-backup]').forEach(button => { button.onclick = () => openDelete(button.dataset.deleteBackup) })
    permissions()
  }
  async function refreshBackups() {
    const data = await api('/api/v1/backups')
    backups = Array.isArray(data) ? data : data.backups || []
    renderBackups()
  }
  function turnPage(step) {
    backupPage += step
    renderBackups()
  }
  async function openBackup(id, inspected) {
    notice('Checking backup…')
    const data = inspected || await api(`${backupUrl(id)}/inspect`)
    selection = {id, adventures: data.adventures}
    $('#backup-date').textContent = `Backup from ${dateLabel(data.created_at)}`
    const usable = data.adventures.filter(game => game.restorable)
    $('#backup-adventure').innerHTML = usable.map(game => `<option value="${esc(game.id)}">${esc(game.name)}, ${esc(game.version)}</option>`).join('')
    $('#backup-load').toggleAttribute('data-blocked', !usable.length)
    $('#backup-adventure').onchange()
    $('#backup-dialog .dialog-feedback').textContent = usable.length ? '' : 'This backup has no saved adventures to load.'
    $('#backup-dialog').showModal()
    notice('')
  }

  $('#backup-previous').onclick = () => turnPage(-1)
  $('#backup-next').onclick = () => turnPage(1)
  Library.onSubmit('#backup-delete-form', async () => {
    await write(backupUrl(toDelete.id), {}, 'DELETE')
    $('#backup-delete-dialog').close()
    toDelete = null
    await refreshBackups()
    notice('Backup deleted. Your adventures are unchanged.')
    $('#create-backup').focus()
  })
  $('#create-backup').onclick = () => act(async () => {
    notice('Saving adventures and creating a backup…')
    backupPage = 0
    await write('/api/v1/backups')
    await refreshBackups()
    notice('Backup ready to download.')
  })
  $('#backup-adventure').onchange = () => {
    const game = selection?.adventures.find(game => game.id === $('#backup-adventure').value)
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
  Library.onSubmit('#backup-load-form', async () => {
    $('#backup-dialog .dialog-feedback').textContent = 'Checking and loading the adventure…'
    await write(`${backupUrl(selection.id)}/load`, {adventure_id: $('#backup-adventure').value, name: $('#backup-name').value})
    $('#backup-dialog').close()
    notice('Adventure loaded as a stopped copy. Open the Library when you are ready to start it.')
  })
  Library.onSubmit('#import-form', async () => {
    notice('Checking and importing the archive…')
    await api('/api/v1/imports', {method: 'POST', headers: {'Content-Type': 'application/zip'}, body: $('#import-file').files[0]})
    $('#import-form').reset()
    notice('Import complete. Open the Library to see the adventure.')
  })

  Object.assign(Library, {refreshBackups})
})()
