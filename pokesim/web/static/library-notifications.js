// The Notifications page: Discord, Telegram and ntfy integrations and what each one sends.
(() => {
  const {$, esc, state, plural, permissions, write, act, notice} = Library
  // Each provider's name, the field that holds its secret, what the server calls it and whether one is saved.
  const PROVIDERS = {
    ntfy: {label: 'ntfy', field: '#notify-token', saved: 'token_set', replace: 'Replace token'},
    discord: {label: 'Discord', field: '#notify-discord-webhook', saved: 'discord_webhook_set', replace: 'Replace webhook URL'},
    telegram: {label: 'Telegram', field: '#notify-telegram-token', saved: 'telegram_token_set', replace: 'Replace token'},
  }
  let data = {integrations: [], categories: [], integration_defaults: {}}
  // The integration whose dialog is open.
  let integration = null
  let secretChanged = false
  let secretCleared = false
  let adventuresSignature = ''
  // Checkbox choices on the page, kept apart from the markup that shows them.
  const choices = {categories: {}, adventures: {}}
  const integrationUrl = id => '/api/v1/notifications/integrations' + (id ? '/' + encodeURIComponent(id) : '')

  function randomTopic() {
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
    return 'pokesim-' + Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => alphabet[byte % alphabet.length]).join('')
  }
  function choice(kind, key, label, detail, checked) {
    return `<label class="inline-label"><input type="checkbox" data-notify="${kind}" data-key="${esc(key)}" ${checked ? 'checked' : ''} data-owner><span>${esc(label)}${detail ? `<small>${esc(detail)}</small>` : ''}</span></label>`
  }
  function renderSubscribe() {
    const server = $('#notify-server').value.trim().replace(/\/+$/, '')
    const topic = $('#notify-topic').value.trim()
    const valid = /^https?:\/\/[^\s/]+/.test(server) && /^[A-Za-z0-9_-]{1,64}$/.test(topic)
    $('#notify-subscribe').innerHTML = valid ? `<a class="text-link" href="${esc(`${server}/${topic}`)}" target="_blank" rel="noreferrer">${esc(`${server}/${topic}`)}</a>`
      : 'Choose a topic to see its address.'
  }
  // New adventures notify until they are turned off, so a missing choice counts as on.
  const chosen = game => choices.adventures[game.id] ?? $('#notify-include-new').checked
  function renderNotifyAdventures() {
    if (!integration) return
    const markup = state.adventures.filter(game => !game.archived).map(game => choice('adventures', game.id, game.name, '', chosen(game))).join('')
      || '<p class="section-note">Adventures appear here once you create them.</p>'
    if (markup === adventuresSignature) return
    adventuresSignature = markup
    $('#notify-adventures').innerHTML = markup
    permissions()
  }
  function integrationCard(row) {
    const count = list => Object.values(list || {}).filter(Boolean).length
    const games = count(row.adventures)
    const scope = row.include_new_adventures ? `${plural(games, 'adventure')}, plus new adventures` : plural(games, 'selected adventure')
    const key = (action, label) => `<button type="button" class="key" data-integration-action="${action}" data-id="${esc(row.id)}" data-owner>${label}</button>`
    return `<article class="panel integration-card"><div><p class="micro">${esc(PROVIDERS[row.provider]?.label || row.provider)}, ${row.enabled ? 'Enabled' : 'Disabled'}</p><h2 class="legend legend--ink">${esc(row.name)}</h2><p class="note">${plural(count(row.categories), 'event type')}, ${esc(scope)}</p></div><div class="integration-card-actions">${key('edit', 'Edit')}${key('test', 'Test')}${key('toggle', row.enabled ? 'Disable' : 'Enable')}</div><p class="form-result" data-integration-result="${esc(row.id)}" role="status"></p></article>`
  }
  function renderNotifications(answer) {
    data = answer
    $('#notify-enabled').checked = Boolean(data.enabled)
    $('#notify-delivery-state').textContent = data.enabled ? 'Delivery is on for enabled integrations.' : 'Delivery is paused for all integrations.'
    $('#notify-integrations').innerHTML = (data.integrations || []).map(integrationCard).join('')
      || '<div class="panel empty-state"><h2 class="legend legend--ink">No integrations yet</h2><p>Add a Discord channel, Telegram chat or ntfy topic. You can add several of each.</p></div>'
    permissions()
  }
  function renderProvider() {
    const provider = $('#notify-provider').value
    const resting = !state.owner || state.busy
    $('#notify-provider').disabled = Boolean(integration?.id) || resting
    for (const name of Object.keys(PROVIDERS)) {
      const panel = $('#notify-' + name)
      panel.hidden = name !== provider
      for (const input of panel.querySelectorAll('input, button')) input.disabled = name !== provider || resting
    }
    const {field, saved, replace} = PROVIDERS[provider]
    const kept = Boolean(integration?.[saved]) && !secretChanged && !secretCleared
    $(field).closest('label').hidden = kept
    $('#notify-change-secret').hidden = !kept
    $('#notify-remove-token').hidden = provider !== 'ntfy' || !kept
    $('#notify-credential-note').textContent = kept ? 'Credential saved. Replacing it is optional.'
      : secretCleared ? 'The saved access token will be removed when you save.' : ''
    $('#notify-change-secret').textContent = replace
  }
  function clearSecrets() {
    for (const {field} of Object.values(PROVIDERS)) $(field).value = ''
  }
  function openIntegration(row = null) {
    integration = row || {provider: 'discord', name: '', enabled: true, include_new_adventures: true,
      categories: data.integration_defaults || {}, adventures: {}}
    secretChanged = false
    secretCleared = false
    $('#integration-heading').textContent = row ? 'Edit integration' : 'Add integration'
    $('#notify-name').value = integration.name
    $('#notify-provider').value = integration.provider
    $('#notify-integration-enabled').checked = integration.enabled
    $('#notify-include-new').checked = integration.include_new_adventures
    $('#notify-server').value = integration.server || 'https://ntfy.sh'
    $('#notify-topic').value = integration.topic || ''
    $('#notify-telegram-chat').value = integration.telegram_chat_id || ''
    clearSecrets()
    $('#notify-priority').value = String(integration.min_priority ?? 2)
    choices.categories = {...integration.categories}
    choices.adventures = {...integration.adventures}
    $('#notify-categories').innerHTML = (data.categories || []).map(row => choice('categories', row.key, row.label, row.detail, choices.categories[row.key])).join('')
    adventuresSignature = ''
    renderNotifyAdventures()
    renderSubscribe()
    $('#notify-delete').hidden = !row
    $('#notify-delete-confirm').hidden = true
    $('#notify-result').textContent = ''
    permissions()
    $('#integration-dialog').showModal()
  }
  // A new integration sends its secret even when it is empty, so the server can ask for it.
  function secret(name, value) {
    return value || !integration?.id ? {[name]: value} : {}
  }
  function destination() {
    const provider = $('#notify-provider').value
    const value = $(PROVIDERS[provider].field).value
    if (provider === 'discord') return {provider, ...secret('discord_webhook', value.trim())}
    if (provider === 'telegram') return {provider, telegram_chat_id: $('#notify-telegram-chat').value.trim(), ...secret('telegram_token', value.trim())}
    return {provider, server: $('#notify-server').value.trim(), topic: $('#notify-topic').value.trim(),
      ...(secretCleared ? {token: ''} : secret('token', value))}
  }
  const testResult = result => result.ok ? 'Test accepted. Check your destination.' : `Test failed: ${result.error}`

  $('#notify-add').onclick = () => openIntegration()
  $('#notify-enabled').onchange = () => act(async () => {
    try {
      renderNotifications(await write('/api/v1/notifications', {enabled: $('#notify-enabled').checked}, 'PATCH'))
    } catch (error) {
      $('#notify-enabled').checked = Boolean(data.enabled)
      throw error
    }
  })
  $('#notify-integrations').onclick = event => {
    const button = event.target.closest('[data-integration-action]')
    if (!button || state.busy) return
    const row = data.integrations.find(row => row.id === button.dataset.id)
    if (!row) return
    if (button.dataset.integrationAction === 'edit') return openIntegration(row)
    act(async () => {
      if (button.dataset.integrationAction === 'toggle') {
        renderNotifications(await write(integrationUrl(row.id), {enabled: !row.enabled}, 'PATCH'))
      } else {
        const result = await write(integrationUrl(row.id) + '/test', {})
        $(`[data-integration-result="${row.id}"]`).textContent = testResult(result)
      }
    })
  }
  $('#notify-form').oninput = event => {
    if (event.target?.id === 'notify-token' && event.target.value) {
      secretCleared = false
      secretChanged = true
      renderProvider()
    }
    renderSubscribe()
  }
  $('#notify-form').onchange = event => {
    const input = event?.target
    if (input?.dataset?.notify) choices[input.dataset.notify][input.dataset.key] = Boolean(input.checked)
  }
  $('#notify-provider').onchange = () => {
    secretChanged = false
    secretCleared = false
    clearSecrets()
    renderProvider()
  }
  $('#notify-include-new').onchange = () => {
    for (const input of $('#notify-adventures').querySelectorAll('input[data-notify="adventures"]')) choices.adventures[input.dataset.key] = input.checked
    adventuresSignature = ''
    renderNotifyAdventures()
  }
  $('#notify-change-secret').onclick = () => {
    secretChanged = true
    renderProvider()
  }
  $('#notify-remove-token').onclick = () => {
    secretCleared = true
    $('#notify-token').value = ''
    renderProvider()
  }
  $('#notify-generate').onclick = () => {
    $('#notify-topic').value = randomTopic()
    renderSubscribe()
  }
  Library.onSubmit('#notify-form', async () => {
    const known = new Set(state.adventures.map(game => game.id))
    const adventures = Object.fromEntries(state.adventures.filter(game => !game.archived).map(game => [game.id, chosen(game)]))
    for (const [id, on] of Object.entries(choices.adventures)) if (known.has(id)) adventures[id] = on
    const result = await write(integrationUrl(integration.id), {
      name: $('#notify-name').value.trim(), enabled: $('#notify-integration-enabled').checked,
      ...destination(), min_priority: Number($('#notify-priority').value), categories: choices.categories,
      include_new_adventures: $('#notify-include-new').checked, adventures,
    }, integration.id ? 'PATCH' : 'POST')
    $('#integration-dialog').close()
    renderNotifications(result)
    notice(result.pending?.length ? 'Integration saved. Reconnecting adventures will pick it up automatically.' : 'Integration saved.')
  })
  $('#notify-test').onclick = () => act(async () => {
    $('#notify-result').textContent = 'Sending…'
    const url = integration.id ? integrationUrl(integration.id) + '/test' : '/api/v1/notifications/test'
    $('#notify-result').textContent = testResult(await write(url, destination()))
  })
  $('#notify-delete').onclick = () => { $('#notify-delete-confirm').hidden = false }
  $('#notify-delete-cancel').onclick = () => { $('#notify-delete-confirm').hidden = true }
  $('#notify-delete-yes').onclick = () => act(async () => {
    const result = await write(integrationUrl(integration.id), {}, 'DELETE')
    $('#integration-dialog').close()
    renderNotifications(result)
    notice('Integration deleted.')
  })
  $('#integration-dialog').onclose = () => {
    clearSecrets()
    integration = null
    permissions()
  }

  Object.assign(Library, {renderNotifications, renderNotifyAdventures, integrationOpen: () => Boolean(integration),
    integrationPermissions: () => { if (integration) renderProvider() }})
})()
