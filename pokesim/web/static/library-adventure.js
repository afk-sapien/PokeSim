// What the keys on a card do: start, stop, archive, restore, delete, download a save, and the settings dialog.
(() => {
  const {$, state, gameUrl, adventureUrl, running, johto, api, write, act, notice} = Library
  let leaseEnd = null
  // Each play setting's switch in the adventure settings, and its name in a pending notice.
  const PLAY_SWITCHES = [['nicknames', '#settings-nicknames', 'nickname setting'],
    ['battle_animations', '#settings-battle-animations', 'battle animations setting']]
  // The switches a stopped adventure saves, then its other fields with the value an old adventure has.
  const SWITCHES = [['#settings-league-rewards', 'league_rewards'], ['#settings-mew-event', 'mew_event'],
    ['#settings-celebi-event', 'celebi_event'], ['#settings-extra-store-items', 'extra_store_items']]
  const STEPS = [['#settings-legendary-steps', 'legendary_return_steps', 1000000], ['#settings-event-steps', 'event_return_steps', 100000],
    ['#settings-mew-steps', 'mew_return_steps', 1000000]]
  const CHOICES = [['#settings-fossil-preference', 'fossil_preference', 'auto'], ['#settings-dojo-preference', 'dojo_preference', 'auto']]

  function removalError(game, archiving) {
    if (game.state === 'failed') return `The adventure could not stop safely. Nothing was ${archiving ? 'archived' : 'deleted'}. ${game.error || 'Check the adventure and try again.'}`
    return game.desired_state === 'stopped' ? '' : 'The adventure was restarted. Nothing was archived or deleted.'
  }
  async function stopBeforeRemoval(id, action, confirmation) {
    const archiving = action === 'archive'
    let game = await api(adventureUrl(id))
    if (!archiving) {
      if (confirmation !== game.name) throw new Error('Type the adventure name to confirm permanent deletion')
      // Restored in another tab since the dialog opened: the server refuses, so nothing is stopped first.
      if (!game.archived) throw new Error('Archive this adventure before deleting it')
      if (game.state === 'deleting') return
    }
    if (['stopped', 'failed'].includes(game.state) && game.desired_state === 'stopped') return
    const message = `Saving and stopping before ${archiving ? 'archiving' : 'deleting'}… Waiting for any current trade to finish. Keep this page open.`
    notice(message)
    Library.dialogFeedback(message)
    await write(`${adventureUrl(id)}/stop`)
    const deadline = Date.now() + 180000
    while (Date.now() < deadline) {
      game = await api(adventureUrl(id))
      const error = removalError(game, archiving)
      if (error) throw new Error(error)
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
  function openDelete(game) {
    $('#delete-id').value = game.id
    $('#delete-name').textContent = game.name
    $('#delete-confirmation').value = ''
    $('#adventure-delete-dialog .dialog-feedback').textContent = ''
    Library.openFor('#adventure-delete-dialog', game)
  }

  // A control that rests stays off when the page's keys come back.
  function block(id, blocked) {
    $(id).disabled = blocked
    $(id).toggleAttribute('data-blocked', blocked)
  }
  function hide(hidden, ...ids) {
    for (const id of ids) $(id).hidden = hidden
  }
  function fillSpeed(settings) {
    const speed = String(settings.speed ?? 1)
    const input = $('#settings-speed')
    input.value = speed
    if (input.value) return
    input.add(new Option(`${speed}×`, speed))
    input.value = speed
  }
  // Yellow, Gold, Silver and Crystal already render in colour, so only Red and Blue offer a palette.
  function fillPalette(game, settings) {
    const colour = johto(game.version) || game.version === 'yellow'
    $('#settings-palette').value = settings.palette || 'original'
    hide(colour, '#settings-palette-label', '#settings-palette-note')
    const refused = game.summary?.settings_errors?.palette
    $('#settings-palette-note').textContent = refused ? `This adventure has not accepted the palette yet: ${refused}` : 'GBC-inspired colors applied to the whole screen. Changes apply immediately, including while paused.'
    $('#settings-palette').disabled = colour
  }
  function fillLease(game) {
    const labels = ['#settings-lease-end-label', '#settings-lease-end-note']
    const handsOn = state.accounts && game.access === 'owner'
    leaseEnd = null
    hide(!handsOn, ...labels)
    $('#settings-lease-end').value = 'resume'
    if (handsOn) api(`${gameUrl(game.id)}api/lease`).then(status => {
      if ($('#settings-id').value !== game.id) return
      leaseEnd = status.end || 'resume'
      $('#settings-lease-end').value = leaseEnd
    }).catch(() => hide(true, ...labels))
  }
  function fillRandomizer(code) {
    $('#settings-randomizer').hidden = !code
    $('#settings-randomizer-code').textContent = code
    const randomized = Library.parseShareCode(code)
    $('#settings-randomizer-options').textContent = randomized ? `${[['wild', 'wild Pokémon'], ['starters', 'starters'], ['trainers', 'trainer parties']].filter(([name]) => randomized[name]).map(([, label]) => label).join(', ')}, seed ${randomized.seed}` : ''
  }
  // Settings the game reads as it starts, so they rest while it runs. Each game offers its own.
  function fillRewards(game, settings) {
    const second = johto(game.version)
    const crystal = game.version === 'crystal'
    for (const [id, setting] of SWITCHES) {
      $(id).checked = Boolean(settings[setting])
      block(id, running(game))
    }
    if (!crystal) block('#settings-celebi-event', true)
    if (!second) block('#settings-extra-store-items', true)
    hide(!crystal, '#settings-celebi-label', '#settings-celebi-note')
    hide(!second, '#settings-store-label')
    for (const [id, setting, fallback] of [...STEPS, ...CHOICES]) {
      $(id).value = settings[setting] ?? fallback
      $(id).disabled = running(game)
    }
    // Gold, Silver and Crystal return legendaries, Sudowoodo, Snorlax, gifts and a trade. They have no fossil or Dojo choice.
    for (const [id] of CHOICES) {
      $(id).closest('label').hidden = second
      if (second) $(id).disabled = true
    }
    $('#settings-event-steps-label').textContent = second ? 'Steps between gift, trade, Sudowoodo and Snorlax returns' : 'Steps between gift, trade and Snorlax returns'
  }
  function openSettings(game) {
    const settings = game.settings || {}
    $('#settings-id').value = game.id
    $('#settings-name').value = game.name
    fillSpeed(settings)
    fillPalette(game, settings)
    $('#settings-autostart').checked = Boolean(settings.auto_start)
    // Play settings save through the play route, so they stay editable while the adventure runs.
    for (const [name, id] of PLAY_SWITCHES) $(id).checked = settings[name] !== false
    fillLease(game)
    fillRandomizer(settings.randomizer || '')
    fillRewards(game, settings)
    // Fair wild DVs only changes the next wild encounter, so it applies while the adventure runs.
    $('#settings-fair-wild-dvs').checked = Boolean(settings.fair_wild_dvs)
    hide(johto(game.version), '#settings-fair-dvs-label', '#settings-fair-dvs-note')
    block('#settings-fair-wild-dvs', johto(game.version))
    Library.openFor('#adventure-settings', game)
  }

  // The settings only this game has and takes in its present state.
  function rewardSettings(game) {
    if (!game) return {}
    const second = johto(game.version)
    const rewards = second ? {} : {fair_wild_dvs: $('#settings-fair-wild-dvs').checked}
    if (running(game)) return rewards
    for (const [id, setting] of SWITCHES) rewards[setting] = $(id).checked
    for (const [id, setting] of STEPS) rewards[setting] = Number($(id).value)
    if (!second) for (const [id, setting] of CHOICES) rewards[setting] = $(id).value
    return rewards
  }
  // Only a switch that differs from the saved setting goes to the play route.
  function changedSwitches(game) {
    return Object.fromEntries(PLAY_SWITCHES.filter(([name, id]) => game && $(id).checked !== (game.settings?.[name] !== false))
      .map(([name, id]) => [name, $(id).checked]))
  }
  Library.onSubmit('#adventure-settings-form', async () => {
    const id = $('#settings-id').value
    const game = state.adventures.find(item => item.id === id)
    const palette = $('#settings-palette').disabled ? {} : {palette: $('#settings-palette').value || 'original'}
    const result = await write(adventureUrl(id), {name: $('#settings-name').value.trim(),
      settings: {auto_start: $('#settings-autostart').checked, speed: Number($('#settings-speed').value), ...palette, ...rewardSettings(game)}}, 'PATCH')
    const changed = changedSwitches(game)
    const play = Object.keys(changed).length ? await write(`${adventureUrl(id)}/play`, changed, 'PATCH') : {}
    const end = $('#settings-lease-end').value
    // The lease route takes only its own fields, so this skips write and its request id.
    if (game && leaseEnd && end !== leaseEnd) await api(`${gameUrl(game.id)}api/lease`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'setting', end})})
    $('#adventure-settings').close()
    const pending = [result.pace_pending && 'speed', result.palette_pending && 'palette', result.fair_wild_dvs_pending && 'fair wild DVs setting',
      ...PLAY_SWITCHES.map(([name, , label]) => play.play_pending && name in changed && label)].filter(Boolean).join(' and ')
    notice(pending ? `Settings saved. The ${pending} will apply when this adventure reconnects.` : 'Adventure settings saved.')
  })
  Library.onSubmit('#adventure-delete-form', async () => {
    const id = $('#delete-id').value
    const confirmation = $('#delete-confirmation').value
    await stopBeforeRemoval(id, 'delete', confirmation)
    await write(adventureUrl(id), {confirmation}, 'DELETE')
    $('#adventure-delete-dialog').close()
    notice('Adventure deleted. Existing backups are kept.')
  })

  const OPENS = {delete: openDelete, settings: openSettings, 'download-save': game => act(() => downloadSave(game))}
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-action]')
    if (!button || button.disabled) return
    const game = state.adventures.find(item => item.id === button.dataset.id)
    if (!game) return
    const action = button.dataset.action
    if (OPENS[action]) {
      OPENS[action](game)
      return
    }
    act(async () => {
      if (action === 'archive') await stopBeforeRemoval(game.id, 'archive')
      if (action === 'restore') await write(adventureUrl(game.id), {archived: false}, 'PATCH')
      else await write(`${adventureUrl(game.id)}/${action}`)
      notice(action === 'stop' ? 'Saving and stopping this adventure.' : 'Adventure updated.')
    })
  })
})()
