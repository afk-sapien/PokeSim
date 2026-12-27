// The New adventure dialog: a name, a trainer, a game, a starter and the randomizer.
(() => {
  const {$, esc, state, johto, capital, installed, adventureUrl, write, act, notice} = Library
  const pick = list => list[Math.floor(Math.random() * list.length)]
  function randomizeAdventure() {
    const starts = ['Sleepy', 'Cozy', 'Chaotic', 'Lucky', 'Wobbly', 'Daring', 'Mighty', 'Tiny',
      'Sneaky', 'Sunny', 'Moonlit', 'Wandering', 'Bouncy', 'Curious', 'Mischievous', 'Snacktime',
      'Weekend', 'Midnight', 'Daydream', 'Unexpected']
    const endings = ['Safari', 'Expedition', 'Detour', 'Victory Lap', 'Gym Tour', 'Road Trip',
      'Adventure', 'Quest', 'Marathon', 'Ramble', 'Rivalry', 'Field Trip', 'Badge Hunt',
      'Grand Tour', 'Training Camp', 'Cave Club', 'Picnic', 'Escape', 'Homecoming', 'Stroll']
    const reserved = new Set(state.adventures.map(game => game.name.trim().toLowerCase()))
    reserved.add($('#new-name').value.trim().toLowerCase())
    let name = pick(starts.flatMap(start => endings.map(ending => `${start} ${ending}`))
      .filter(name => !reserved.has(name.toLowerCase())))
    if (!name) {
      let number = 1
      while (reserved.has(`kanto adventure ${number}`)) number += 1
      name = `Kanto Adventure ${number}`
    }
    $('#new-name').value = name
  }
  function randomizeTrainer(field, other) {
    const names = (document.body.dataset.trainerNames || '').split(',').filter(Boolean)
    const taken = [$(field).value.toUpperCase(), $(other).value.toUpperCase()]
    const choices = names.filter(name => !taken.includes(name))
    if (choices.length) $(field).value = pick(choices)
  }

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
  function pastedCode(pasted, version) {
    const parsed = parseShareCode(pasted)
    if (!parsed) throw new Error('That share code is not valid. It looks like PSR1-RED-WS-12345.')
    if (parsed.version !== version) throw new Error(`That share code is for Pokémon ${capital(parsed.version)}. Choose that game or clear the code.`)
    return shareCode(version, parsed, parsed.seed)
  }
  function randomizerCode(version) {
    if (!$('#randomize').checked) return ''
    const pasted = $('#randomizer-share').value.trim()
    if (pasted) return pastedCode(pasted, version)
    const typed = $('#randomizer-seed').value.trim()
    if (typed && !validSeed(typed)) throw new Error(`The seed must be a whole number from 0 to ${MAX_SEED}.`)
    const choices = Object.fromEntries(RANDOMIZED.map(([name]) => [name, $(`#randomize-${name}`).checked]))
    if (!Object.values(choices).some(Boolean)) throw new Error('Choose at least one thing to randomize.')
    return shareCode(version, choices, typed ? BigInt(typed).toString() : randomSeed())
  }

  const KANTO = ['bulbasaur', 'charmander', 'squirtle']
  const JOHTO = ['chikorita', 'cyndaquil', 'totodile']
  let pickerSignature = ''
  function startersFor(version) {
    const slot = state.cartridges.find(item => item.version === version)
    if (slot?.starters?.length) return slot.starters
    if (!version) return [...KANTO, ...JOHTO]
    return johto(version) ? JOHTO : KANTO
  }
  function missingGame(slot) {
    // Only admins add cartridges, so a member sees what is missing without a link to add it.
    const action = !slot.supported ? '<span class="game-card-add">Coming in this release</span>'
      : state.owner ? `<a class="game-card-add" href="/settings#cartridge-${esc(slot.version)}">Add cartridge</a>` : '<span class="game-card-add">Not in the Library</span>'
    return `<div class="game-card is-missing" data-version="${esc(slot.version)}"><span class="game-card-name">${esc(slot.title)}</span><span class="game-card-meta">${slot.supported ? 'Not installed' : 'Not playable yet'}</span>${action}</div>`
  }
  function gameChoice(slot, selected) {
    const id = esc(slot.version)
    return `<label class="game-card" data-version="${id}"><input type="radio" name="game" value="${esc(slot.rom.id)}" data-version="${id}"${selected ? ' checked' : ''}><span class="game-card-name">${esc(slot.title)}</span><span class="game-card-meta">Generation ${slot.generation === 2 ? 'II' : 'I'}</span></label>`
  }
  function renderGamePicker() {
    const ready = installed()
    if (!ready.some(slot => slot.rom.id === $('#rom-id').value)) $('#rom-id').value = ready.length === 1 ? ready[0].rom.id : ''
    const selected = $('#rom-id').value
    const markup = [...ready.map(slot => gameChoice(slot, slot.rom.id === selected)),
      ...state.cartridges.filter(slot => !slot.installed).map(missingGame)].join('')
    if (markup !== pickerSignature) {
      pickerSignature = markup
      $('#game-choices').innerHTML = markup
    }
    const none = !ready.length
    $('#create-form').classList.toggle('needs-cartridge', none)
    $('#create-needs-cartridge').hidden = !none
    Library.adminHints()
    $('#create-submit').hidden = none
    $('#create-supported').textContent = state.supportedGames
    updateStarters()
  }
  const selectedVersion = () => installed().find(slot => slot.rom.id === $('#rom-id').value)?.version || ''
  const fairDvsOffered = () => ['red', 'blue', 'yellow'].includes(selectedVersion())
  function updateStarters() {
    $('#new-fair-dvs').hidden = !fairDvsOffered()
    const choices = startersFor(selectedVersion())
    const previous = $('#starter').value
    $('#starter').innerHTML = '<option value="random">Surprise me</option>' + choices.map(name => `<option value="${esc(name)}">${esc(capital(name))}</option>`).join('')
    $('#starter').value = choices.includes(previous) ? previous : 'random'
  }
  async function openCreate() {
    await act(async () => {
      await Library.refreshCartridges()
      renderGamePicker()
      $('#new-battle-animations').checked = state.animationsDefault
      if (!$('#new-name').value.trim()) randomizeAdventure()
      if (!$('#new-trainer').value) randomizeTrainer('#new-trainer', '#new-rival')
      if (!$('#new-rival').value) randomizeTrainer('#new-rival', '#new-trainer')
      $('#create-progress').textContent = ''
      $('#create-dialog').showModal()
      if (installed().length) $('#new-name').focus()
      else if (state.owner) $('#create-add-cartridge').focus()
      else $('#create-dialog [data-close]').focus()
    })
  }
  // What the form asks for. Throws with the reason when it cannot be created.
  function newAdventure() {
    const romId = $('#rom-id').value
    if (!romId) throw new Error(installed().length ? 'Choose the game for this adventure.' : 'Add a game cartridge in Settings first.')
    const starter = $('#starter').value
    if (starter !== 'random' && !startersFor(selectedVersion()).includes(starter)) throw new Error('That starter belongs to a different game. Pick one from the list.')
    const randomizer = randomizerCode(selectedVersion())
    return {name: $('#new-name').value.trim(), rom_id: romId, starter,
      trainer_name: $('#new-trainer').value.trim().toUpperCase(), rival_name: $('#new-rival').value.trim().toUpperCase(),
      battle_animations: $('#new-battle-animations').checked, ...(randomizer ? {randomizer} : {}), ...(fairDvsOffered() && $('#new-fair-wild-dvs').checked ? {fair_wild_dvs: true} : {})}
  }
  Library.onSubmit('#create-form', async () => {
    const wanted = newAdventure()
    $('#create-progress').textContent = 'Creating your adventure…'
    const startNow = $('#start-created').checked
    const result = await write('/api/v1/adventures', wanted)
    const game = result.adventure || result
    $('#create-dialog').close()
    $('#create-form').reset()
    $('#randomizer-options').hidden = true
    $('#new-fair-dvs').hidden = true
    $('#rom-id').value = ''
    if (startNow) await write(`${adventureUrl(game.id)}/start`)
    notice('Adventure created. Its status will update as it gets ready.')
  })
  $('#new-adventure').onclick = openCreate
  $('#empty-create').onclick = openCreate
  $('#random-adventure').onclick = randomizeAdventure
  $('#random-trainer').onclick = () => randomizeTrainer('#new-trainer', '#new-rival')
  $('#random-rival').onclick = () => randomizeTrainer('#new-rival', '#new-trainer')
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
    for (const [name] of RANDOMIZED) $(`#randomize-${name}`).checked = parsed[name]
    $('#randomizer-seed').value = parsed.seed
  }
  for (const id of ['#randomize-wild', '#randomize-starters', '#randomize-trainers', '#randomizer-seed']) {
    $(id).oninput = () => { $('#randomizer-share').value = '' }
  }

  Object.assign(Library, {parseShareCode})
})()
