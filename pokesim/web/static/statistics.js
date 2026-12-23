// The Stats overview of one adventure: right now, the long run, lately, rare finds, then more detail.
// Every figure comes from the live state, /api/statistics or /api/progress. Nothing is estimated: a
// figure the adventure never recorded says so in words, and a comparison shows only where the record
// covers the whole period before.
(() => {
  // The adventure records the history chart can show besides the Pokédex and League goals.
  // The stored stat-only strongest six stays in the data. Battle Power ranks and sums them on the page.
  const records = [
    {key: 'best_thirty_battle_power', label: 'Best 30 Battle Power', zoom: true, battle: true},
    {key: 'strongest_six_battle_power', label: 'Strongest six Battle Power', zoom: true, battle: true},
    {key: 'collection_power', label: 'Total collection Stat Power', zoom: true},
    {key: 'average_power', label: 'Average Stat Power', zoom: true},
    {key: 'held', label: 'Pokémon held'},
    {key: 'average_level', label: 'Average level', max: 100, zoom: true},
    // The counter takes cartridge captures and committed custom gifts, so it is named for both.
    {key: 'captures', label: 'Catches and gifts'},
    // Gold, Silver and Crystal count every step the cartridge takes. Red, Blue and Yellow sample them.
    {key: 'steps', label: 'Sampled steps (legacy)', gen2Label: 'Steps walked'},
    {key: 'battles', label: 'Battles entered'},
    {key: 'marathons', label: 'Marathons completed', marathon: true},
    {key: 'recorded_hours', label: 'Sampled game hours (legacy)'},
    {key: 'damage_dealt', label: 'Observed damage dealt'},
    {key: 'damage_taken', label: 'Observed damage taken'},
  ]
  const $ = selector => document.querySelector(selector)
  const main = $('main.ov')
  const dexTotal = Number(main.dataset.dexTotal) || 151
  const badgeTotal = Number(main.dataset.badgeTotal) || 8
  const gen2 = dexTotal > 151
  // The page knows its game from the Pokédex size, and the statistics answer names Gold, Silver and Crystal too.
  const countsEveryStep = () => gen2 || latest?.generation === 2
  const base = document.querySelector('meta[name="pokesim-base"]').content
  const adventureName = $('#ov-subline').textContent.trim()
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => `&#${char.charCodeAt(0)};`)
  const number = value => Number(value).toLocaleString(undefined, {maximumFractionDigits: 1})
  const known = value => Number.isFinite(value)
  const clamp = value => Math.max(0, Math.min(100, Number(value) || 0))
  const date = value => value == null ? 'Date unknown' : new Date(value * 1000).toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'})
  const shortDate = value => value == null ? 'date unknown' : new Date(value * 1000).toLocaleDateString(undefined, {month: 'short', day: 'numeric'})
  const duration = value => value == null ? 'Time unknown' : `${Math.floor(value / 3600).toLocaleString()}h ${Math.floor(value % 3600 / 60)}m`
  const hours = value => `${Math.floor(value / 3600).toLocaleString()}h`
  const money = value => value < 0 ? `−₽${number(-value)}` : `₽${number(value)}`
  const raceTime = frames => {
    const seconds = Math.floor(frames / 60)
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
  }
  const plural = (count, one, many = `${one}s`) => `${number(count)} ${count === 1 ? one : many}`
  // A meter lights whole cells, so --v is a share and the stylesheet rounds it down to a cell.
  const meter = (share, extra = '', label = '') =>
    `<div class="ov-meter${extra}" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(clamp(share))}"${label ? ` aria-label="${esc(label)}"` : ''} style="--v:${clamp(share).toFixed(1)}%"><i></i></div>`
  const sprite = (dex, shiny = false) => dex
    ? `<span class="ov-spr ov-spr--s"><img src="${PokeSim.sprite(dex, shiny)}" alt="" width="28" height="28" loading="lazy"></span>`
    : '<span class="ov-spr ov-spr--s" aria-hidden="true"></span>'
  // A missing figure reads in body type, as words, never as a zero.
  const figure = (node, value, text = null) => {
    const shown = known(value)
    node.textContent = shown ? (text ?? number(value)) : 'Not tracked'
    node.classList.toggle('ov-missing', !shown)
  }

  let latest = null
  // Pokédex, badge and League goals, one row per journal entry, for the history chart and the level 100 count.
  let progressRows = []
  // Whether /api/progress has answered, so a level 100 count still missing was never recorded.
  let progressAnswered = false
  // The history the reader picked, kept in this browser. Until they pick one, the chart follows the default.
  const chosenKey = 'pokesim:stats-history-series'
  let chosen = (() => { try { return localStorage.getItem(chosenKey) } catch (_) { return null } })()
  // The newest live state app.js handed over: the game, the goal and whether it plays.
  let live = null
  let stoppedNow = false

  // ---- 1. Right now ----

  // One line on how the adventure runs, in the Live page's words and from the live state only. A stall
  // shows while it lasts. No stall history is kept, so the line never claims a quiet week.
  function health(detail) {
    const {state, playback} = detail
    if (playback === 'Stopped') return ['off', 'Stopped.', 'Start it from the library to play on.']
    if (playback === 'Paused') return ['off', 'Paused.', 'The game waits until it is resumed.']
    if (playback === 'In control') return ['off', 'In your control.', 'The adventure waits while you play.']
    const progress = state.progress || {}
    if (progress.state === 'stalled') {
      return ['warn', 'Stuck?', known(progress.quiet_game_minutes)
        ? `No progress for ${plural(Math.round(progress.quiet_game_minutes), 'game minute')}.` : 'No progress for a while.']
    }
    if (progress.state === 'recovering') return ['warn', 'Recovering.', 'Getting back on course.']
    if (progress.state === 'waiting') return ['ok', 'Waiting.', 'The game is busy for a moment.']
    return ['ok', 'Healthy.', progress.state === 'making_progress' ? 'Making progress.' : 'Exploring.']
  }

  // The running hunt from /api/statistics: its target, where and how, and the wild encounters counted
  // while its goal ran. A worker restart keeps the counts and restarts the game time from that moment.
  function renderHunt() {
    const hunt = stoppedNow ? null : latest?.hunt
    for (const id of ['#stats-hunt', '#stats-hunt-where-row', '#stats-hunt-count-row']) $(id).hidden = !hunt
    // The hunt names where it hunts. The player can still be on the way there, so the place row
    // would name a different map, and it steps aside while the hunt shows.
    $('#stats-place-row').hidden = Boolean(hunt)
    if (!hunt) return
    const name = hunt.name || (hunt.species ? `#${hunt.species}` : null)
    $('#stats-hunt-title').textContent = hunt.kind === 'shiny' ? (name ? `Shiny search for ${name}` : 'Shiny search')
      : hunt.kind === 'better' ? `Searching for a better ${name || 'copy'}` : `Hunting for ${name || 'a wild Pokémon'}`
    $('#stats-hunt-where').textContent = [hunt.place, hunt.method && hunt.method[0].toUpperCase() + hunt.method.slice(1)].filter(Boolean).join(' · ') || 'Not known yet'
    const met = hunt.species ? `${number(hunt.target)} of them ${name}` : `${number(hunt.target)} on its map`
    // A hunt that could not read its key's earlier counts when it began leaves its counts unknown.
    const counted = hunt.encounters == null ? 'Wild encounters not known'
      : `${plural(hunt.encounters, 'wild encounter')} on this goal, ${met}`
    $('#stats-hunt-count').textContent = `${counted}${
      hunt.seconds == null ? '' : ` · ${duration(hunt.seconds)} of game time`}`
  }

  // app.js reads the live state for the rail on every page and hands each answer over, so the goal
  // here is the one the Live page shows and the page asks for nothing more.
  document.addEventListener('pokesim:state', event => {
    live = event.detail
    const {state, objective, reason, playback, planning} = live
    const game = state.game
    const stopped = playback === 'Stopped'
    if (stopped !== stoppedNow) {
      stoppedNow = stopped
      renderHunt()
    }
    $('#stats-playback').textContent = playback
    const [level, word, rest] = health(live)
    $('#stats-health').dataset.health = level
    $('#stats-health-text').innerHTML = `<b>${esc(word)}</b> ${esc(rest)}`
    // A stopped adventure reports its start-up goal, not the one it last worked on, so none is named.
    $('#stats-goal').textContent = stopped ? 'Not playing right now.'
      : !objective ? (!game ? 'Waiting for the adventure to begin.' : 'Choosing the next activity.') : objective.title
    // Training counts its partner's level toward its goal, and that is the one goal with a meter.
    const strategy = state.strategy || {}
    const trainee = !stopped && Number.isInteger(strategy.trainee) && strategy.trainee_goal ? game?.party?.[strategy.trainee] : null
    const row = $('#stats-goal-meter-row')
    row.hidden = !trainee?.level
    if (trainee?.level) {
      const share = trainee.level / strategy.trainee_goal * 100
      const bar = $('#stats-goal-meter')
      bar.style.setProperty('--v', `${clamp(share).toFixed(1)}%`)
      bar.setAttribute('aria-valuemax', String(strategy.trainee_goal))
      // A trainee can pass its goal between two decisions, and a meter's value never exceeds its max.
      bar.setAttribute('aria-valuenow', String(Math.min(trainee.level, strategy.trainee_goal)))
      bar.setAttribute('aria-label', `Level ${trainee.level} of ${strategy.trainee_goal}`)
      $('#stats-goal-meter-value').textContent = `Lv ${trainee.level} / ${strategy.trainee_goal}`
    }
    // A battle step such as "Use TACKLE" explains only the next turn, so it is left to the Live page.
    $('#stats-goal-detail').textContent = stopped || trainee?.level ? '' : planning ? 'Choosing what is next.'
      : /^Use ([A-Z0-9_]+|an available move)$/.test(reason || '') ? '' : (reason || '')
    $('#stats-place-label').textContent = stopped ? 'Saved in' : 'Where'
    $('#stats-place').textContent = game?.map_name || 'Not known yet'
    const achievement = state.progress?.last_achievement
    $('#stats-achievement-row').hidden = !achievement
    $('#stats-achievement').textContent = achievement ? `${achievement.title}, ${PokeSim.ago(achievement.age_seconds || 0)}` : ''
    // A stopped adventure trains no one, so no row carries the training mark.
    renderParty(game?.party || [], stopped ? null : strategy.trainee)
    renderLong()
  })

  const nameOf = mon => mon.nick && mon.nick.toUpperCase() !== String(mon.name).toUpperCase() ? mon.nick : mon.name
  function monRow(mon, index, training) {
    // A partner on the naming screen is counted before the cartridge writes its stats, so the row
    // shows it arriving, as Live does, rather than as an Egg at level 0.
    if (mon.pending) return `<li class="ov-mon ov-mon--joining" data-slot="${index + 1}"><span class="ov-label">Joining the team…</span></li>`
    // An Egg keeps its species to itself until it hatches.
    const egg = Boolean(mon.egg)
    const name = egg ? 'Egg' : nameOf(mon)
    const fainted = !egg && Boolean(mon.max_hp) && !mon.hp
    training = training && !egg
    const cycles = mon.egg_cycles
    const label = egg ? (known(cycles) ? plural(cycles, 'egg cycle') : 'Hatch time unknown')
      : [name !== mon.name ? mon.name : '', fainted ? 'fainted' : '', training ? 'training' : ''].filter(Boolean).join(', ')
    const art = egg || !mon.dex ? '<span class="ov-spr ov-spr--egg" aria-hidden="true"></span>'
      : `<span class="ov-spr"><img src="${PokeSim.sprite(mon.dex, Boolean(mon.shiny))}" alt="" width="56" height="56"></span>`
    const xp = mon.experience
    const lower = egg ? `<div class="ov-xp"><span class="ov-label">${known(cycles) ? `About ${number(cycles * 256)} steps` : ''}</span></div>`
      : `<div class="ov-xp">${meter(xp?.max_level ? 100 : xp?.percent, ' ov-meter--thin', `${name} progress to next level`)}<span class="ov-label">${
        xp?.max_level ? 'Max level' : xp ? `${Math.floor(clamp(xp.percent))}% to next` : 'Not known'}</span></div>`
    return `<li class="ov-mon${training ? ' is-training' : ''}${fainted ? ' is-fainted' : ''}" data-slot="${index + 1}">${art}<div class="ov-mon-top"><span class="ov-mon-id"><span class="ov-px ov-px16">${esc(name)}</span><span class="ov-label">${esc(label)}</span></span>${
      egg ? '' : `<span class="ov-px ov-px16 ov-num">Lv ${esc(mon.level)}</span>`}</div>${lower}</li>`
  }
  // Who is travelling: portrait, name, species, level and experience. The planner names the slot in training.
  let partySignature = ''
  function renderParty(party, trainee) {
    const signature = JSON.stringify([party, trainee])
    if (signature === partySignature) return
    partySignature = signature
    const eggs = party.filter(mon => mon.egg).length
    const fainted = party.filter(mon => !mon.egg && mon.max_hp && !mon.hp).length
    const notes = [fainted && `${number(fainted)} fainted`, eggs && plural(eggs, 'Egg')].filter(Boolean)
    $('#stats-party-count').textContent = !party.length ? 'No party yet'
      : `${party.length} of 6, ${notes.length ? notes.join(', ') : 'all able to battle'}`
    $('#stats-party').innerHTML = party.length ? party.map((mon, index) => monRow(mon, index, index === trainee)).join('')
      : '<li class="ov-party-empty">The first partner will appear here.</li>'
  }

  // ---- 2. The long run ----

  // The goals that end, in the order the adventure meets them. The first one still moving gets the big
  // number. Finished ones move to the ticked strip with the playtime they were first reached at.
  function goals() {
    const game = live?.state?.game
    const level100 = progressRows.map(row => row.level100).filter(value => value != null).at(-1)
    return [
      {key: 'badges', label: 'Gym badges', short: 'Badges', value: game ? (game.badges || []).length : null, total: game?.badge_total || badgeTotal, milestone: 'all_badges'},
      {key: 'owned', label: 'Pokédex registered', short: 'Pokédex', value: game ? game.owned : null, total: game?.dex_total || dexTotal, milestone: 'pokedex', recent: 'registered'},
      {key: 'level100', label: 'Species raised to level 100', short: 'Level 100 species', value: level100 ?? null, total: dexTotal, recent: 'level100'},
    ]
  }
  const milestoneOf = key => (latest?.milestone_records?.milestones || []).find(row => row.key === key)
  // The recorded change over the last 7 days. League, Pokédex and level 100 changes come from the
  // collection records, so when those begin inside the week the line names the day they begin.
  function weekLine(count, some, none) {
    const week = latest?.recent?.week
    if (!known(count) || week?.progress_since == null) return ''
    const span = week.progress_since > week.since ? `since ${shortDate(week.progress_since)}` : 'in the last 7 days'
    return `${count > 0 ? `${number(count)} ${some}` : none} ${span}.`
  }
  function cell(node, label, value, rest = '') {
    node.innerHTML = `<span class="ov-label">${esc(label)}</span><div class="ov-fig">${value}</div>${rest}`
  }
  // Until the first statistics answer a figure is a dash, so nothing reads as untracked too early.
  const big = (value, size, id = '') => !latest ? `<span class="ov-px ov-px${size} ov-num"${id && ` id="${id}"`}>—</span>`
    : known(value) ? `<span class="ov-px ov-px${size} ov-num"${id && ` id="${id}"`}>${number(value)}</span>`
      : `<span class="ov-px ov-px${size} ov-missing"${id && ` id="${id}"`}>Not tracked</span>`
  function renderLong() {
    const list = goals()
    const week = latest?.recent?.week
    const overview = latest?.overview || {}
    const lead = list.find(goal => goal.value != null && goal.value < goal.total)
    const leadNode = $('#stats-long-lead')
    const wins = overview.league_wins
    const winsLine = weekLine(week?.league, week?.league === 1 ? 'win' : 'wins', 'No wins')
    const winsNote = !known(wins) ? '' : wins === 0 ? '<p>No League win yet.</p>' : `<p>Elite Four and Champion runs. ${esc(winsLine)}</p>`
    if (lead) {
      leadNode.dataset.goal = lead.key
      const left = lead.total - lead.value
      const line = lead.key === 'badges' ? `${plural(left, 'gym')} still to beat.`
        : weekLine(week?.[lead.recent], lead.key === 'owned' ? 'registered' : 'reached level 100',
          lead.key === 'owned' ? 'None registered' : 'None reached level 100')
      cell(leadNode, lead.label, `<span class="ov-px ov-px40 ov-num">${number(lead.value)}/${number(lead.total)}</span><span class="ov-label">${number(left)} to go</span>`,
        meter(lead.value / lead.total * 100, '', `${lead.label}: ${lead.value} of ${lead.total}`) + (line ? `<p>${esc(line)}</p>` : ''))
      cell($('#stats-long-a'), 'League wins', big(wins, 24, 'stats-league'), winsNote)
    } else if (list.every(goal => goal.value != null)) {
      // Every goal that ends has ended, so the count that keeps growing takes the big slot.
      leadNode.dataset.goal = 'league'
      cell(leadNode, 'League wins', big(wins, 40, 'stats-league'), known(wins)
        ? `<p>Every badge, Pokédex entry and level 100 species is done, so League runs are what is left. ${esc(winsLine)}</p>` : '')
      const catches = latest?.collection_records?.catches
      cell($('#stats-long-a'), 'Catches and gifts', big(catches?.available ? catches.total : null, 24),
        catches?.available ? `<p>${catches.complete_history ? 'Every catch and gift this run.' : 'Since tracking began.'}</p>` : '')
    } else {
      // The goal still to come has no record yet: the live game or the level 100 count is on its way.
      const waiting = list.find(goal => goal.value == null)
      leadNode.dataset.goal = waiting.key
      // Progress rows from before the long goals were kept hold no level 100 count, so once they
      // have answered the count is not on its way and the lead says it was not recorded.
      if (waiting.key === 'level100' && progressAnswered) cell(leadNode, waiting.label, '<span class="ov-px ov-px40 ov-missing">Not recorded</span>')
      // An empty label, meter and line hold the places the figure's own will take.
      else cell(leadNode, waiting.label, '<span class="ov-px ov-px40 ov-num">—</span><span class="ov-label">&nbsp;</span>',
        '<div class="ov-meter" aria-hidden="true"><i></i></div><p>&nbsp;</p>')
      cell($('#stats-long-a'), 'League wins', big(wins, 24, 'stats-league'), winsNote)
    }
    const clock = overview.play_clock
    cell($('#stats-long-b'), 'Simulated playtime', clock ? `<span class="ov-px ov-px24 ov-num" id="stats-playtime">${hours(clock.seconds)}${clock.lower_bound ? '+' : ''}</span>`
      : big(null, 24, 'stats-playtime'),
    `<p>${clock?.lower_bound ? 'At least this much. The cartridge clock had reached its limit before tracking began.' : 'Pauses excluded.'}</p>`)
    // The strip: finished goals and the first Champion win, each at the playtime it was first reached,
    // then the other goals still moving, so early in an adventure the Pokédex is not lost behind the badges.
    const at = key => {
      const row = milestoneOf(key)
      return row?.achieved && row.seconds != null ? ` at ${hours(row.seconds)}${row.lower_bound ? '+' : ''}` : ''
    }
    const title = goal => `${goal.short} ${number(goal.value)}/${number(goal.total)}`
    const others = list.filter(goal => goal !== lead && goal.value != null)
    const strip = others.filter(goal => goal.value >= goal.total).map(goal => [goal.key, title(goal), goal.milestone ? at(goal.milestone) : '', 'done'])
    const champion = milestoneOf('champion')
    if (champion?.achieved) strip.push(['champion', 'First Champion win', at('champion'), 'done'])
    strip.push(...others.filter(goal => goal.value < goal.total).map(goal => [goal.key, title(goal), '', 'open']))
    $('#stats-done').innerHTML = strip.map(([key, name, when, state]) =>
      `<span data-strip="${key}" data-state="${state}"><i class="ov-${state === 'done' ? 'tick' : 'open'}" aria-hidden="true"></i><span><b>${esc(name)}</b>${esc(when)}</span></span>`).join('')
    renderSubline()
  }
  // One line under the title: the adventure and how long it has played, and how much of that came
  // after the first Champion win when that time is known.
  function renderSubline() {
    const clock = latest?.overview?.play_clock
    const champion = milestoneOf('champion')
    const parts = [adventureName]
    if (clock) {
      const total = Math.floor(clock.seconds / 3600)
      const before = champion?.achieved && champion.seconds != null && !champion.lower_bound ? Math.round(champion.seconds / 3600) : null
      parts.push(before != null && before < total ? `${plural(total, 'simulated hour')}, all but ${number(before)} of them after the Champion.`
        : `${plural(total, 'simulated hour')} so far.`)
    }
    $('#ov-subline').textContent = parts.filter(Boolean).join('. ').replace(/\.\./g, '.')
  }

  // ---- 3. Lately ----

  // When this browser last showed this adventure's stats, in seconds. It stays in this browser: the page
  // sends it only as the since query, which adds a window from it, and the server never keeps it. Each
  // answered visit moves it on, so the next visit counts from this one.
  const visitKey = `pokesim:stats-visit:${PokeSim.adventureId || PokeSim.base || 'local'}`
  const lastVisit = (() => { try { return Number(localStorage.getItem(visitKey)) || null } catch (_) { return null } })()
  let visitSaved = false
  function saveVisit() {
    if (visitSaved) return
    visitSaved = true
    try { localStorage.setItem(visitKey, String(Math.floor(Date.now() / 1000))) } catch (_) {}
  }
  const periodKeys = [...document.querySelectorAll('#recent-period [data-period]')]
  if (lastVisit) periodKeys.find(key => key.dataset.period === 'last').hidden = false
  let period = 'week'
  for (const key of periodKeys) {
    key.onclick = () => {
      period = key.dataset.period
      for (const other of periodKeys) other.setAttribute('aria-pressed', String(other === key))
      // The last answer can be up to a poll old, so the choice shows it and asks again at once.
      renderRecent()
      refresh(true)
    }
  }
  const LENGTHS = {day: '24 hours', week: '7 days', month: '30 days'}
  const dateTime = seconds => new Date(seconds * 1000).toLocaleString(undefined, {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'})
  function when(seconds) {
    const moment = new Date(seconds * 1000)
    const today = new Date()
    const yesterday = new Date(today.getTime() - 86400000)
    const same = (a, b) => a.toDateString() === b.toDateString()
    const day = same(moment, today) ? 'Today' : same(moment, yesterday) ? 'Yesterday' : moment.toLocaleDateString(undefined, {month: 'short', day: 'numeric'})
    return `${day}<span>, ${esc(moment.toLocaleTimeString(undefined, {hour: 'numeric', minute: '2-digit'}))}</span>`
  }
  // Against the same length of time just before. Small counts read as a difference, large ones as a share.
  function against(value, before) {
    if (!known(value) || !known(before)) return ['', false]
    const change = value - before
    if (!change) return ['same', false]
    if (!before || Math.max(Math.abs(value), Math.abs(before)) < 20) return [`${number(Math.abs(change))} ${change > 0 ? 'more' : 'fewer'}`, change > 0]
    const share = Math.round(change / before * 100)
    return share ? [`${share > 0 ? 'up' : 'down'} ${Math.abs(share)}%`, share > 0] : ['about the same', false]
  }
  const TOTALS = [
    ['level100', 'Species to level 100', true], ['registered', 'Pokédex registered', true],
    ['league', 'League wins'], ['catches', 'Catches and gifts'], ['shinies', 'Shinies acquired']]
  function renderRecent() {
    const window = latest?.recent?.[period]
    const last = period === 'last'
    $('#recent-title').textContent = last ? 'Totals since your last visit' : `Totals for the last ${LENGTHS[period]}`
    $('#recent-against').textContent = last ? '' : `against the ${LENGTHS[period]} before`
    $('#recent-list').innerHTML = TOTALS.map(([key, label, net]) => {
      const value = window?.[key]
      const [delta, up] = against(value, window?.previous?.[key])
      const shown = !latest ? '—' : known(value) ? `${net && value > 0 ? '+' : ''}${number(value)}` : '<span class="ov-missing">Not recorded</span>'
      return `<li class="ov-row" data-total="${key}"><span>${label}</span><span class="ov-val ov-px ov-px16 ov-num">${shown}</span><span class="ov-delta${up ? ' is-up' : ''}">${delta}</span></li>`
    }).join('')
    const moments = window?.moments || []
    $('#recent-moments').innerHTML = moments.map(moment =>
      `<li><a class="ov-row" href="${base}/events/${encodeURIComponent(moment.id)}"><time datetime="${new Date(moment.ts * 1000).toISOString()}">${when(moment.ts)}</time>${
        sprite(moment.species_dex)}<span class="ov-what">${esc(moment.title)}</span></a></li>`).join('')
    $('#recent-moments').hidden = !moments.length
    const empty = $('#recent-moments-empty')
    empty.hidden = !window || moments.length > 0
    empty.textContent = last ? 'No new recorded milestones since your last visit.' : `No new recorded milestones in the last ${LENGTHS[period]}.`
    // A period with nothing to name shrinks to one strip above the totals.
    $('.ov-recent').classList.toggle('is-quiet', !empty.hidden)
    const notes = []
    if (!latest) notes.push('Pokédex and level 100 are net changes.')
    else if (!window) notes.push('Recent history is not available yet.')
    else {
      if (last) notes.push(`Since your last visit, ${dateTime(window.since)}.`)
      if (window.partial) {
        // A cartridge whose catches are not counted keeps no catch record, so no catch start is named.
        // The collection start is missing only when no collection record exists yet.
        notes.push(`Partial history. ${known(window.catches) ? `Catch records from ${date(window.catches_since)}. ` : ''}${
          window.progress_since == null ? 'No collection records yet.' : `Collection records from ${date(window.progress_since)}.`}`)
      }
      notes.push('Pokédex and level 100 are net changes.')
      if (!last) notes.push('A comparison shows only where the record covers the whole period before.')
      if (window.undated_gifts) notes.push('Older gifts without dates are excluded.')
    }
    $('#recent-note').textContent = notes.join(' ')
  }

  // ---- 4. Rare finds ----

  const pcLink = query => `${base}/pc?${new URLSearchParams({scope: 'all', ...query})}`
  const monName = mon => mon.species && mon.species !== mon.name ? `${mon.species}, ${mon.name}` : mon.name
  const place = mon => mon.box ? `Box ${mon.box}` : 'Party'
  function rows(node, list, render, empty) {
    node.innerHTML = list.length ? list.map(render).join('') : `<li class="ov-empty">${esc(empty)}</li>`
  }
  // The newest shinies come with every refresh and older ones load a page at a time. A refresh keeps
  // the pages already loaded until a new shiny arrives, then starts over from the newest.
  const shinyLog = {rows: [], total: 0}
  function renderRare(data) {
    const records = data.collection_records || {}
    const shiny = records.shiny
    figure($('#stats-shiny-seen'), shiny?.available ? shiny.seen : null)
    // Older adventures never counted shinies as they arrived, but the ones held now are always
    // known. Show one honest figure rather than "Not tracked" beside a shiny in the PC.
    const useHeld = !known(shiny?.acquired) && known(shiny?.held)
    $('#stats-shiny-acquired-cell').hidden = useHeld
    figure($('#stats-shiny-acquired'), shiny?.acquired)
    figure($('#stats-shiny-held'), shiny?.held)
    rows($('#rare-shiny-list'), (shiny?.log || []).slice(0, 3), entry =>
      `<li class="ov-row" data-dex="${esc(entry.dex)}">${sprite(entry.dex, entry.kind !== 'seen')}<span>${esc(entry.name)}</span><span class="ov-label">${
        entry.kind === 'seen' ? 'seen' : 'acquired'} ${esc(shortDate(entry.ts))}</span></li>`,
    useHeld ? 'Arrivals were not counted on this adventure.' : 'No shiny recorded yet.')
    $('#rare-shiny-foot').innerHTML = shiny?.log?.length ? '<a href="#shiny-log" data-open="shiny-log">Full shiny log</a>' : ''
    // Only Red, Blue and Yellow send this, and only off keeps the cartridge's wild DV limits.
    $('#stats-wild-dv-note').hidden = gen2 || records.fair_wild_dvs !== false

    const perfect = records.perfect_found
    figure($('#stats-perfect'), perfect, known(perfect) ? number(perfect) + (perfect && records.perfect_count_is_minimum ? '+' : '') : null)
    figure($('#stats-perfect-held'), data.overview?.perfect_held)
    const highlights = data.highlights || {}
    rows($('#rare-perfect-list'), highlights.perfect || [], mon =>
      `<li class="ov-row">${sprite(mon.dex)}<span>${esc(monName(mon))}</span><span class="ov-label">Lv ${esc(mon.level)}, ${esc(place(mon))}</span></li>`,
    'None held right now.')
    const count = highlights.perfect_count || 0
    $('#rare-perfect-foot').innerHTML = `${records.perfect_count_is_minimum ? 'Found is a verified minimum. ' : ''}${
      count ? `<a href="${esc(pcLink({rating: '4', sort: 'level', order: 'desc'}))}">All ${number(count)} in the PC</a>` : ''}`

    const top = highlights.battle
    figure($('#stats-top-power'), top?.value)
    figure($('#stats-at-100'), highlights.level100)
    rows($('#rare-strong-list'), highlights.strongest || [], mon =>
      `<li class="ov-row">${sprite(mon.dex)}<span>${esc(monName(mon))}</span><span class="ov-label ov-num">${known(mon.value) ? number(mon.value) : ''}</span></li>`,
    'No rated Pokémon yet.')
    const weakest = data.types?.weakest || []
    $('#rare-strong-foot').innerHTML = `Battle Power is level, stats and moves combined.${top?.partial ? ' Among known ratings.' : ''}${
      weakest.length ? ` Weakest against ${esc(listed(weakest))}.` : ''} ${
      top ? `<a href="${esc(pcLink({sort: 'battle_power', order: 'desc'}))}">Ranked list</a>` : ''}${
      weakest.length ? ` <a href="#type-details" data-open="type-details">Each type</a>` : ''}`
    renderShinyLog(shiny)
  }
  const listed = names => names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`
  document.addEventListener('click', event => {
    const link = event.target.closest('[data-open]')
    if (!link) return
    const details = document.getElementById(link.dataset.open)
    if (details) details.open = true
  })

  // ---- 5. More detail ----

  function kv(node, list) {
    node.innerHTML = list.map(([key, label, value, text]) => {
      const missing = text == null && !known(value)
      return `<div data-key="${key}"><dt>${esc(label)}</dt><dd${missing ? ' class="ov-missing"' : ''}>${esc(text ?? (missing ? 'Not tracked' : number(value)))}</dd></div>`
    }).join('')
  }
  function renderShinyRows() {
    $('#shiny-log-list').innerHTML = shinyLog.rows.map(entry =>
      `<tr data-dex="${esc(entry.dex)}"><td>${esc(entry.name)}</td><td>${entry.kind === 'seen' ? 'Seen' : 'Acquired'}</td><td class="ov-r ov-num">${esc(date(entry.ts))}</td></tr>`).join('')
    $('#shiny-log-more').hidden = shinyLog.rows.length >= shinyLog.total
  }
  function renderShinyLog(shiny) {
    const log = shiny?.log || []
    const species = shiny?.species || []
    shinyLog.total = species.reduce((sum, row) => sum + row.seen + row.acquired, 0)
    if (log[0]?.id !== shinyLog.rows[0]?.id) shinyLog.rows = log
    $('#shiny-log').hidden = !log.length
    $('#shiny-log-count').textContent = `${plural(shinyLog.total, 'entry', 'entries')}, ${plural(species.length, 'species', 'species')}`
    $('#shiny-species').innerHTML = species.map(row =>
      `<tr data-dex="${esc(row.dex)}"><td>${esc(row.name)}</td><td class="ov-r ov-num">${number(row.seen)}</td><td class="ov-r ov-num">${number(row.acquired)}</td></tr>`).join('')
    renderShinyRows()
  }
  $('#shiny-log-more').onclick = async event => {
    const button = event.currentTarget
    const last = shinyLog.rows.at(-1)
    if (!last || button.disabled) return
    button.disabled = true
    try {
      const response = await PokeSim.fetch(`/api/shiny-log?before=${last.id}`, {cache: 'no-store'})
      if (!response.ok) throw new Error('Shiny log unavailable')
      const older = await response.json()
      // A refresh that started over from the newest while this loaded keeps its own rows.
      if (shinyLog.rows.at(-1) === last) shinyLog.rows = [...shinyLog.rows, ...older]
      renderShinyRows()
    } catch (_) {
      $('#statistics-status').textContent = 'Stats are reconnecting. Saved history is safe.'
    }
    button.disabled = false
  }

  const RETURN_LABELS = {sudowoodo: 'Sudowoodo', snorlax: 'Snorlax', eevee: 'Eevee', dojo: 'Dojo rematch', fossil: 'Fossil expedition', trade_1: 'Mr. Mime exchange', trade_4: 'Farfetch’d exchange', trade_5: 'Lickitung exchange', trade_6: 'Jynx exchange'}
  const LEGENDS = {144: 'Articuno', 145: 'Zapdos', 146: 'Moltres', 150: 'Mewtwo', 243: 'Raikou', 244: 'Entei', 245: 'Suicune', 249: 'Lugia', 250: 'Ho-Oh', 251: 'Celebi'}
  function renderReturns(data) {
    const returns = data.legendary_returns
    const legendary = returns?.enabled && returns.available
    const activities = data.event_returns
    const mew = data.mew_returns
    $('#event-returns').hidden = !activities?.enabled && !mew?.enabled && !legendary
    const cards = (activities?.enabled ? activities.activities : []).map(row => {
      const remaining = Math.max(0, row.remaining)
      return {title: row.name || RETURN_LABELS[row.key] || 'Exchange', key: row.key, remaining, interval: activities.interval,
        state: row.ready ? 'ready' : remaining ? 'walking' : 'pending'}
    })
    if (mew?.enabled) {
      cards.push({title: 'Mew', key: 'mew', remaining: mew.remaining, interval: mew.first_gift ? null : mew.interval,
        state: mew.first_gift || mew.league_required ? 'league' : 'walking', first: mew.first_gift})
    }
    const notes = []
    if (legendary) {
      const ready = returns.ready.length > 0
      cards.push({title: 'Legendary returns', key: 'legendary', remaining: returns.remaining, interval: returns.interval, state: ready ? 'ready' : 'walking'})
      if (ready) notes.push(`${returns.ready.map(dex => LEGENDS[dex] || `#${dex}`).join(', ')} available again.`)
      notes.push('Legendaries acquired before return at their original places.')
    }
    if (mew?.enabled) notes.push(mew.first_gift ? 'The first Mew waits for a League win.' : 'Each Mew after the first takes its walk and then a League win.')
    const STATES = {ready: '<span class="ov-tag ov-tag--ok">Ready</span>', walking: '<span class="ov-dim">Walking</span>',
      pending: '<span class="ov-dim">Waiting for the game</span>', league: '<span class="ov-tag">League win</span>'}
    $('#event-return-list').innerHTML = cards.map(card => {
      const steps = known(card.interval) && card.interval > 0
      const walked = steps ? Math.min(card.interval, Math.max(0, card.interval - card.remaining)) : null
      // Returned legendaries wait while the walk to the next return goes on, so a ready row can still have steps left.
      const left = card.state === 'ready' && !card.remaining ? '0' : card.first ? 'Become Champion' : steps ? `${number(card.remaining)} of ${number(card.interval)}` : known(card.remaining) ? number(card.remaining) : '—'
      return `<tr data-return="${esc(card.key)}" data-state="${card.state}"><td>${esc(card.title)}</td><td>${STATES[card.state]}</td><td>${
        steps ? meter(walked / card.interval * 100, card.state === 'ready' ? ' ov-meter--ok' : '', `${card.title}: ${number(walked)} of ${number(card.interval)} steps`) : ''}</td><td class="ov-r ov-num">${esc(left)}</td></tr>`
    }).join('') || '<tr><td colspan="4" class="ov-dim">Complete original events to unlock return visits.</td></tr>'
    const ready = cards.filter(card => card.state === 'ready').length
    $('#event-return-summary').textContent = cards.length ? `${number(ready)} of ${number(cards.length)} ready to revisit` : ''
    $('#event-return-note').textContent = notes.join(' ')
  }

  // The best answer held against each opponent type, from the Pokémon held now. It keeps no history:
  // it changes only with a catch, a release or new moves.
  function renderTypes(data) {
    const view = data.types
    $('#type-details').hidden = !view
    if (!view) return
    const weakest = new Set(view.weakest)
    // A tie across third place names no weakest type, so the heading then names none, as the footer does.
    $('#type-summary').textContent = view.weakest.length ? `Weakest against ${listed(view.weakest)}` : ''
    $('#type-list').innerHTML = view.types.map(row => {
      const mon = row.holder
      const reach = row.at_cap ? `${plural(row.at_cap, 'Pokémon held reaches', 'Pokémon held reach')} 99.6%, a one-hit knockout.`
        : 'No Pokémon held reaches 99.6%.'
      return `<tr data-type="${esc(row.type)}"><td>${esc(row.type)}${weakest.has(row.type) ? ' <span class="ov-tag">Weakest</span>' : ''}</td><td><span class="ov-who">${
        sprite(mon.dex)}<span>${esc(monName(mon))}<span class="ov-label">Lv ${esc(mon.level)}, ${esc(place(mon))}</span></span></span></td><td class="ov-r ov-num">${
        number(row.power)}</td><td class="ov-r ov-num" title="${esc(reach)}">${number(row.best_percent)}%</td></tr>`
    }).join('')
    $('#type-note').textContent = `Power is Battle Power as if every opponent were that type. Best hit is the most of its HP the Pokémon named takes in a turn, and 99.6% is a one-hit knockout. Rated from the moves each one knows.${
      view.partial ? ' Some Pokémon held cannot be rated yet.' : ''}`
  }

  function renderMilestones(data) {
    const milestones = data.milestone_records?.milestones || []
    $('#milestone-list').innerHTML = milestones.map(row => `<tr data-milestone="${esc(row.key)}"><td>${esc(row.label)}</td><td class="ov-r ov-num">${
      row.achieved ? esc(duration(row.seconds) + (row.seconds != null && row.lower_bound ? '+' : '')) : '<span class="ov-dim">Not reached</span>'}</td><td class="ov-r">${
      row.achieved ? esc(`${row.source === 'first_recorded' ? 'First recorded ' : ''}${date(row.at)}${row.clock_source === 'cartridge' ? ', cartridge time' : ''}`) : ''}</td></tr>`).join('')
      || '<tr><td colspan="3" class="ov-dim">Milestone tracking begins when this adventure runs.</td></tr>'
    $('#milestone-summary').textContent = milestones.length ? `${milestones.filter(row => row.achieved).length} of ${milestones.length} reached` : ''
  }

  function renderCatching(data) {
    const records = data.collection_records || {}
    const catches = records.catches
    const rates = records.rates || {}
    const held = data.overview?.held
    kv($('#catch-list'), [
      ['held', 'Pokémon held', held],
      ['catches', 'Catches and gifts', catches?.available ? catches.total : null],
      ['catch_pace', 'Catches per hour', rates.catches_per_hour],
      ['per_catch', 'Wild encounters per catch', rates.encounters_per_catch],
      ['perfect', 'Perfect finds', records.perfect_found, known(records.perfect_found) ? number(records.perfect_found) + (records.perfect_found && records.perfect_count_is_minimum ? '+' : '') : null],
      ['perfect_held', 'Perfect Pokémon held', data.overview?.perfect_held]])
    $('#catch-summary').textContent = [known(held) && `${number(held)} held`, catches?.available && `${number(catches.total)} caught or given`].filter(Boolean).join(', ')
    $('#catch-note').textContent = `${!catches?.available ? 'Catches are not tracked for this game.' : catches.complete_history ? 'Every catch and gift this run.' : 'Catches since tracking began.'} ${
      rates.partial ? 'The hourly rate spreads catches since tracking began over all playtime.' : 'Per hour of simulated playtime.'} Encounters per catch count since encounter counting began.`
  }

  function renderTallies(data) {
    const tallies = data.tallies
    const overview = data.overview || {}
    const rate = tallies?.trainer_win_rate
    kv($('#tally-list'), [
      ['trainers_defeated', 'Trainers defeated', tallies?.trainers_defeated],
      ['trainer_win_rate', 'Trainer win rate', rate, !tallies ? null : rate == null ? 'No battles yet' : `${number(rate)}%`],
      ['blackouts', 'Blackouts', tallies?.blackouts], ['faints', 'Faints', tallies?.faints],
      ['evolutions', 'Evolutions', tallies?.evolutions], ['releases', 'Releases', tallies?.releases],
      ['battles', 'Battles entered', data.current?.battles], ['areas', 'Areas explored', overview.areas],
      ['steps', countsEveryStep() ? 'Steps walked' : 'Steps tracked', overview.steps]])
    $('#tally-summary').textContent = [known(tallies?.trainers_defeated) && `${number(tallies.trainers_defeated)} trainers defeated`,
      known(rate) && `${number(rate)}% won`].filter(Boolean).join(', ')
    $('#tally-note').textContent = `${!tallies ? 'Tallies are not available yet.'
      : `Counted from journal entries and kept when old entries are pruned${tallies.complete_history ? '.' : `, from the entries kept since ${date(tallies.since)}.`} The win rate counts a blackout outside a wild battle as a trainer loss.`} Steps use the return-visit counter${
      overview.steps_since ? `, tracked since ${date(overview.steps_since)}` : ''}. Battles are sampled observations.`
  }

  function renderMoney(data) {
    const flow = data.money_flow
    const counted = flow?.available
    const sources = flow?.sources || {}
    const balance = data.overview?.money
    const amount = value => counted && known(value) ? money(value) : null
    kv($('#money-list'), [
      ['current', 'Money now', balance, known(balance) ? money(balance) : null],
      ['earned', 'Earned', null, amount(flow?.earned)], ['spent', 'Spent', null, amount(flow?.spent)],
      ['net', 'Net change', null, amount(flow?.net)], ['battles', 'Prize money', null, amount(sources.battles)],
      ['other', 'Sales and other income', null, amount(sources.other)], ['shops', 'Shops and fees', null, amount(sources.shops)],
      ['blackouts', 'Lost in blackouts', null, amount(sources.blackouts)]])
    $('#money-note').textContent = !counted ? 'Money is counted once this version runs the adventure.'
      : `${flow.complete_history ? 'Counted for the whole adventure.' : `Counted since ${date(flow.since)}.`} Prize money is any rise during a battle. A drop just after the whole party fainted is the blackout penalty. Other drops are shops and fees.`
    const record = data.goal_time
    const current = record?.current
    $('#goal-current').textContent = current ? `Share of play by goal. Now: ${current.label}, since ${date(current.since)}` : 'Share of play by goal'
    const shares = [...(record?.shares || [])]
    if (record?.other_frames > 0) shares.push({key: 'other', label: 'Other goals', frames: record.other_frames, share: record.other_frames / record.frames})
    $('#goal-shares').innerHTML = shares.map(row => `<tr data-goal="${esc(row.key)}"><td>${esc(row.label)}</td><td>${meter(row.share * 100, ' ov-meter--thin')}</td><td class="ov-r ov-num">${
      Math.round(row.share * 100)}%</td><td class="ov-r ov-num ov-dim">${esc(duration(row.frames / 60))}</td></tr>`).join('')
      || '<tr><td class="ov-dim">Nothing counted yet.</td></tr>'
    $('#goal-stand-downs').innerHTML = (record?.stand_downs || []).map(row => `<tr data-stand-down="${esc(row.key)}"><td>${esc(row.label || row.key)}</td><td class="ov-r">${
      row.in_a_row > 1 ? `${number(row.in_a_row)} in a row` : 'Once'}</td><td class="ov-r ov-dim">${esc(date(row.at))}</td></tr>`).join('')
      || '<tr><td class="ov-dim">Nothing paused for later.</td></tr>'
    $('#goal-note').textContent = !record?.available ? 'Goals are counted once this version runs the adventure.'
      : `Counted in game time since ${date(record.since)}. A goal is paused for later when it spends its budget without progress, and waits before it is tried again.`
    const top = shares.filter(row => row.key !== 'other').sort((a, b) => b.share - a.share)[0]
    $('#money-summary').textContent = [known(balance) && `${money(balance)} now`, top && `${top.label}: ${Math.round(top.share * 100)}% of play`].filter(Boolean).join(', ')
  }

  function renderMarathon(data) {
    // Red, Blue, Yellow, Gold, Silver and Crystal all race. A game with no course sends null and hides the row.
    $('#marathon-records').hidden = data.marathon === null
    const marathon = data.marathon || {}
    const best = marathon.best_frames == null ? 'No finish yet' : raceTime(marathon.best_frames)
    $('#marathon-best').textContent = best
    const race = marathon.current
    $('#marathon-current').textContent = race ? (race.started ? raceTime(race.frames) : 'Heading to start') : 'Not racing'
    $('#marathon-checkpoints').textContent = race?.started ? `${race.checkpoints} of ${marathon.total_checkpoints}` : '—'
    $('#marathon-last').textContent = marathon.last ? raceTime(marathon.last.frames) : 'No attempts yet'
    $('#marathon-result').textContent = marathon.last
      ? `The last attempt ${marathon.last.finished ? (marathon.last.personal_best ? 'finished with a personal best.' : 'finished.') : 'did not finish.'}` : ''
    $('#marathon-summary').textContent = marathon.best_frames == null ? best : `Best ${best}`
  }

  // One history chart. The Pokédex and League goals come first, then the adventure records.
  function historyOptions() {
    const groups = []
    if (progressRows.length) groups.push(['Progress', 'progress', Progress.series(dexTotal)])
    // One sample is not a history yet, so a new adventure draws no flat line.
    if (latest?.history?.length > 1) {
      groups.push(['Adventure records', 'stats', records
        // A game with no marathon course sends null, so it gets no marathon history.
        .filter(series => !series.marathon || latest.marathon !== null)
        .map(series => countsEveryStep() && series.gen2Label ? {...series, label: series.gen2Label} : series)])
    }
    return groups.flatMap(([title, source, list]) => list.map(series => ({title, value: `${source}:${series.key}`, source, series})))
  }
  // The chart opens on the last 30 days, so a gauge still climbing is not flattened by the record's first
  // months. 7 days and the whole record are a click away.
  const RANGES = {30: 30 * 86400, 7: 7 * 86400, all: null}
  let range = '30'
  const rangeKeys = [...document.querySelectorAll('#history-period [data-range]')]
  for (const key of rangeKeys) {
    key.onclick = () => {
      range = key.dataset.range
      for (const other of rangeKeys) other.setAttribute('aria-pressed', String(other === key))
      renderHistory()
    }
  }
  // The rows inside the chosen period. The value held as it opens is carried to its first moment, so the
  // step line starts where the record stood then rather than at the first change inside it.
  function windowed(rows, until) {
    const length = RANGES[range]
    if (!length || until - length <= rows[0].ts) return rows
    const start = until - length
    return [{...rows.filter(row => row.ts <= start).at(-1), ts: start}, ...rows.filter(row => row.ts > start)]
  }
  // The newest Battle Power line once its samples span 7 days, then the stat total once it has two, then the
  // Pokédex. A reader who never picked one moves to Battle Power by itself on the refresh that reaches 7 days.
  const SETTLED = {best_thirty_battle_power: 7 * 86400}
  function settled(key) {
    const rows = (latest?.history || []).filter(row => known(row[key]))
    return rows.length > 1 && rows.at(-1).ts - rows[0].ts >= (SETTLED[key] ?? 0)
  }
  const defaultSeries = values => ['stats:best_thirty_battle_power', 'stats:collection_power', 'progress:owned']
    .find(value => values.includes(value) && (value.startsWith('progress:') || settled(value.slice(6)))) ?? values[0]
  // The change over the period shown, with its share of where it began: "+1,234 (+5.2%) in 30 days". A
  // record or gauge that begins inside the period names the day it begins instead.
  function changeLine(first, current, since, until) {
    if (first == null || current == null) return ''
    const change = current - first
    const share = first ? ` (${change > 0 ? '+' : ''}${number(change / first * 100)}%)` : ''
    const span = RANGES[range] && since <= until - RANGES[range] ? `in ${range} days` : `since ${shortDate(since)}`
    return change ? `${change > 0 ? '+' : ''}${number(change)}${share} ${span}` : `no change ${span}`
  }
  function renderHistory() {
    const options = historyOptions()
    const select = $('#history-metric')
    // The list is rebuilt only when it changes, so a refresh never closes it under the reader.
    const signature = options.map(option => `${option.value}=${option.series.label}`).join('|')
    if (select.dataset.signature !== signature) {
      select.dataset.signature = signature
      const groups = new Map()
      for (const option of options) {
        if (!groups.has(option.title)) {
          const group = document.createElement('optgroup')
          group.label = option.title
          groups.set(option.title, group)
        }
        groups.get(option.title).append(new Option(option.series.label, option.value))
      }
      select.replaceChildren(...groups.values())
    }
    const values = options.map(option => option.value)
    const value = values.includes(chosen) ? chosen : defaultSeries(values)
    $('#history-picker').hidden = !value
    $('#history-period').hidden = !value
    if (!value) {
      $('#history-chart').replaceChildren()
      $('#history-span').textContent = 'Starts once the adventure moves'
      $('#statistics-window').textContent = ''
      $('#history-note').textContent = 'History appears once the adventure starts moving.'
      return
    }
    select.value = value
    const option = options.find(option => option.value === value)
    const all = option.source === 'progress' ? progressRows : latest.history
    // The goals run on to now. The records end at their newest sample.
    const until = option.source === 'progress' ? Math.max(Date.now() / 1000, all.at(-1).ts) : all.at(-1).ts
    const rows = windowed(all, until)
    const [series] = Progress.describe(rows, until, [option.series])
    // The value right now can be unknown even when its history is not, and it is never filled from the history.
    const current = option.source === 'progress' ? series.last : latest.current?.[option.series.key] ?? null
    const fixed = option.source === 'progress' && series.fixed
    const shown = current == null ? '<span class="ov-missing">Not recorded</span>'
      : `${number(current)}${fixed ? `<span class="ov-label">/${number(series.max)}</span>` : ''}`
    // A gauge newer than the record starts on its own first sample, and nothing before it is filled in.
    const began = all.find(row => known(row[option.series.key]))?.ts
    const change = changeLine(series.first, current, Math.max(began ?? rows[0].ts, rows[0].ts), until)
    $('#history-chart').innerHTML = `<div><span class="ov-label">${esc(series.label)}</span><div class="ov-fig"><span class="ov-px ov-px24 ov-num">${shown}</span></div><p class="ov-label">${
      esc(change)}</p></div>${series.available
      ? `<svg viewBox="0 0 ${Progress.WIDTH} ${Progress.HEIGHT}" preserveAspectRatio="none" role="img" aria-label="${esc(Progress.summary(series))}"><path class="ov-chart-line" vector-effect="non-scaling-stroke" d="${series.path}"/></svg>`
      : '<p class="ov-label">Not recorded</p>'}`
    // The closed list names the change, so a gauge still climbing does not read as flat from outside.
    $('#history-span').textContent = `${option.series.label}, ${change || Progress.span(rows, until).replace(/^Since/, 'since')}`
    const at = ts => new Date(ts * 1000).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'})
    $('#statistics-window').textContent = `${at(rows[0].ts)} to ${at(until)}, scale ${number(series.min)} to ${number(series.max)}`
    const starts = began != null && began > all[0].ts ? ` This line starts on ${date(began)}. Nothing before it is filled in.` : ''
    $('#history-note').textContent = (option.source === 'progress' ? 'Recorded with each journal entry.'
      : option.series.battle ? `Battle Power sums the ${option.series.key.startsWith('best') ? '30' : '6'} strongest held in the party and PC, rated by level, stats and moves.`
        : 'Stat Power includes the party and PC. Sampled counters are kept apart from the totals above.') + starts
  }
  $('#history-metric').onchange = event => {
    chosen = event.currentTarget.value
    try { localStorage.setItem(chosenKey, chosen) } catch (_) {}
    renderHistory()
  }

  function render(data) {
    latest = data
    $('#statistics-status').textContent = ''
    renderLong()
    renderRecent()
    renderHunt()
    renderRare(data)
    renderReturns(data)
    renderTypes(data)
    renderMilestones(data)
    renderCatching(data)
    renderTallies(data)
    renderMoney(data)
    renderMarathon(data)
    renderHistory()
  }
  // A period chosen while a request runs asks again once that one ends. The timer does not, since on a
  // server slower than its 30 seconds the page would then ask without a pause.
  let busy = false, again = false
  // The window since the last visit, from the newest answer that was asked for it.
  let lastWindow = null
  async function refresh(chosen = false) {
    if (busy) {
      again ||= chosen
      return
    }
    busy = true
    try {
      // The last visit goes with the first request, then only while its period is the one shown.
      const since = lastVisit && (!visitSaved || period === 'last')
      const response = await PokeSim.fetch(since ? `/api/statistics?since=${Math.floor(lastVisit)}` : '/api/statistics', {cache: 'no-store'})
      if (!response.ok) throw new Error('Stats unavailable')
      const data = await response.json()
      if (data.recent?.last) lastWindow = data.recent.last
      else if (data.recent && lastWindow) data.recent.last = lastWindow
      render(data)
      saveVisit()
    } catch (_) {
      $('#statistics-status').textContent = 'Stats are reconnecting. Saved history is safe.'
    }
    busy = false
    if (again) {
      again = false
      refresh()
    }
  }
  // The Pokédex and League goals, once a minute. The Journal page draws no chart and asks for none.
  let progressBusy = false
  async function refreshProgress() {
    if (progressBusy) return
    progressBusy = true
    try {
      const response = await PokeSim.fetch('/api/progress', {cache: 'no-store'})
      if (response.ok) {
        progressRows = await response.json()
        progressAnswered = true
        renderLong()
        renderHistory()
      }
    } catch (_) {
      // The history tries again with the next refresh.
    }
    progressBusy = false
  }
  // Red, Blue and Yellow keep fair wild DVs off unless chosen, so their note shows from the start
  // and the first answer rarely moves the page.
  $('#stats-wild-dv-note').hidden = gen2
  // The period totals draw their rows with dashes now, so the first answer fills them in place.
  renderRecent()
  refresh()
  refreshProgress()
  setInterval(() => { if (!document.hidden) refresh() }, 30000)
  setInterval(() => { if (!document.hidden) refreshProgress() }, 60000)
})()
