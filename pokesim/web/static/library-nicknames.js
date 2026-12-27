// The nickname words in Settings, shared by every adventure.
(() => {
  const {$, esc, permissions, write, notice} = Library
  const KINDS = ['prefixes', 'suffixes', 'names']
  const FIELDS = [...KINDS, ...KINDS.map(kind => 'excluded-' + kind),
    'shiny-prefixes', 'shiny-suffixes', 'perfect-prefixes', 'perfect-suffixes']
  const setting = field => 'nickname_' + field.replace('-', '_')
  const words = field => [...new Set($('#nickname-' + field).value.split(/[,\n]/).map(word => word.trim().toUpperCase()).filter(Boolean))]
  let settings = {}

  // Every name the built-in and added words make, less the excluded ones.
  function availableNames() {
    const catalog = settings.nickname_catalog || {}
    const kept = kind => {
      const excluded = new Set(words('excluded-' + kind))
      return [...(catalog[kind] || []), ...words(kind)].filter(word => !excluded.has(word))
    }
    const made = kept('prefixes').flatMap(prefix => kept('suffixes').map(suffix => prefix + suffix)).filter(name => name.length <= 10)
    const names = new Set([...kept('names'), ...made])
    for (const name of words('excluded-names')) names.delete(name)
    return names
  }
  function renderPreview() {
    $('#nickname-preview').textContent = `${availableNames().size.toLocaleString()} available names with these choices.`
    for (const kind of KINDS) {
      const excluded = new Set(words('excluded-' + kind))
      const choices = $('#nickname-default-' + kind).querySelectorAll('input')
      choices.forEach(input => { input.checked = !excluded.has(input.value) })
      $('#nickname-count-' + kind).textContent = `(${[...choices].filter(input => input.checked).length}/${choices.length})`
    }
  }
  function toggleWord(kind, input) {
    const excluded = new Set(words('excluded-' + kind))
    if (input.checked) excluded.delete(input.value)
    else excluded.add(input.value)
    $('#nickname-excluded-' + kind).value = [...excluded].join('\n')
    renderPreview()
  }
  function renderNicknameSettings(answer) {
    settings = answer
    for (const field of FIELDS) $('#nickname-' + field).value = (settings[setting(field)] || []).join('\n')
    const catalog = settings.nickname_catalog || {}
    $('#nickname-summary').textContent = `${Number(catalog.available || 0).toLocaleString()} available names. Applies to all adventures.`
    for (const kind of KINDS) {
      const list = $('#nickname-default-' + kind)
      list.innerHTML = (catalog[kind] || []).map(word => `<label class="check"><input type="checkbox" value="${esc(word)}" data-owner>${esc(word)}</label>`).join('')
      list.querySelectorAll('input').forEach(input => { input.onchange = () => toggleWord(kind, input) })
    }
    renderPreview()
    permissions()
  }

  $('#nickname-edit').onclick = () => {
    renderNicknameSettings(settings)
    $('#nickname-dialog .dialog-feedback').textContent = ''
    $('#nickname-dialog').showModal()
  }
  for (const field of FIELDS) $('#nickname-' + field).oninput = renderPreview
  Library.onSubmit('#nickname-form', async () => {
    const result = await write('/api/v1/settings', Object.fromEntries(FIELDS.map(field => [setting(field), words(field)])), 'PATCH')
    renderNicknameSettings(result)
    $('#nickname-dialog').close()
    notice(result.pending?.length ? 'Nicknames saved. Reconnecting games will receive them shortly.' : 'Nickname settings saved for all adventures.')
  })
  $('#nickname-reset').onclick = () => {
    const special = settings.nickname_catalog?.special || {}
    for (const field of FIELDS) $('#nickname-' + field).value = (special[field.replace('-', '_')] || []).join('\n')
    renderPreview()
    $('#nickname-dialog .dialog-feedback').textContent = 'Defaults loaded in the editor. Save to apply them.'
  }

  Object.assign(Library, {renderNicknameSettings})
})()
