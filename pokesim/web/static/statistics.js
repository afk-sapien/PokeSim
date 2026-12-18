(() => {
  // The adventure records the history chart can show besides the Pokédex and League goals.
  const records = [
    {key: 'collection_power', label: 'Total collection Stat Power', zoom: true},
    {key: 'strongest_six_power', label: 'Strongest six Stat Power', zoom: true},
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
  const number = value => Number(value).toLocaleString(undefined, {maximumFractionDigits: 1})
  const raceTime = frames => {
    const seconds = Math.floor(frames / 60)
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
  }
  let latest = null
  // Pokédex, badge and League goals, one row per journal entry, for the history chart and the level 100 count.
  let progressRows = []
  // The history the reader picked. Until they pick one, the chart follows the default.
  let chosen = null
  const $ = selector => document.querySelector(selector)
  const dexTotal = Number($('#stats-registered').dataset.total) || 151
  const badgeTotal = Number($('#stats-badges').dataset.total) || 8
  const display = value => Number.isFinite(value) ? number(value) : 'Not tracked'
  const date = value => value == null ? 'Date unknown' : new Date(value * 1000).toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'})
  const duration = value => value == null ? 'Time unknown' : `${Math.floor(value / 3600).toLocaleString()}h ${Math.floor(value % 3600 / 60)}m`
  function add(parent, tag, className, text) {
    const node = document.createElement(tag)
    node.className = className
    node.textContent = text
    parent.append(node)
    return node
  }
  function fraction(node, value, total) {
    node.replaceChildren(number(value))
    add(node, 'span', 'unit', `/${total}`)
  }

  // Whether the live state says the adventure is stopped, which hides the hunt it last ran.
  let stoppedNow = false
  // The running hunt from /api/statistics: its target, where and how, and the wild encounters counted
  // while its goal ran. A worker restart keeps the counts and restarts the game time from that moment.
  function renderHunt() {
    const hunt = latest?.hunt
    const panel = $('#stats-hunt')
    panel.hidden = !hunt || stoppedNow
    // The hunt names where it hunts. The player can still be on the way there, so the place line
    // would name a different map, and it steps aside while the hunt shows.
    $('#stats-place').hidden = !panel.hidden
    if (panel.hidden) return
    const name = hunt.name || (hunt.species ? `#${hunt.species}` : null)
    $('#stats-hunt-title').textContent = hunt.kind === 'shiny' ? (name ? `Shiny search for ${name}` : 'Shiny search')
      : hunt.kind === 'better' ? `Searching for a better ${name || 'copy'}` : `Hunting for ${name || 'a wild Pokémon'}`
    $('#stats-hunt-where').textContent = [hunt.place, hunt.method && hunt.method[0].toUpperCase() + hunt.method.slice(1)].filter(Boolean).join(' · ')
    const met = hunt.species ? `${number(hunt.target)} of them ${name}` : `${number(hunt.target)} on its map`
    $('#stats-hunt-count').textContent = `${number(hunt.encounters)} wild ${hunt.encounters === 1 ? 'encounter' : 'encounters'} on this goal, ${met}${
      hunt.seconds == null ? '' : ` · ${duration(hunt.seconds)} of game time`}`
  }

  // app.js reads the live state for the rail on every page and hands each answer over, so the goal
  // here is the one the Live page shows and the page asks for nothing more.
  document.addEventListener('pokesim:state', event => {
    const {state, objective, reason, playback, planning} = event.detail
    const game = state.game
    const stopped = playback === 'Stopped'
    if (stopped !== stoppedNow) {
      stoppedNow = stopped
      renderHunt()
    }
    $('#stats-playback').textContent = playback
    // A stopped adventure reports its start-up goal, not the one it last worked on, so none is named.
    $('#stats-goal').textContent = stopped ? 'Not playing right now.'
      : !objective ? (!game ? 'Waiting for the adventure to begin.' : 'Choosing the next activity.') : objective.title
    // Training counts its partner's level toward its goal. Otherwise the line explains the goal, and a battle
    // step such as "Use TACKLE" explains only the next turn, so it is left to the Live page.
    const strategy = state.strategy || {}
    const trainee = Number.isInteger(strategy.trainee) && strategy.trainee_goal ? game?.party?.[strategy.trainee] : null
    $('#stats-goal-detail').textContent = stopped ? '' : planning ? 'Choosing what is next.'
      : trainee?.level ? `Level ${trainee.level} of ${strategy.trainee_goal}` : /^Use ([A-Z0-9_]+|an available move)$/.test(reason) ? '' : reason
    $('#stats-place').textContent = game?.map_name ? `${stopped ? 'Saved in' : 'In'} ${game.map_name}.` : ''
    const achievement = state.progress?.last_achievement
    $('#stats-achievement').textContent = achievement ? `Last achievement: ${achievement.title}, ${PokeSim.ago(achievement.age_seconds || 0)}.` : ''
    if (!game) return
    const total = game.dex_total || dexTotal
    fraction($('#stats-registered'), game.owned, total)
    $('#stats-registered-note').textContent = `${number(Math.max(0, total - game.owned))} to go, ${number(game.seen)} seen`
    fraction($('#stats-badges'), (game.badges || []).length, game.badge_total || badgeTotal)
    // A stopped adventure trains no one, so its card carries no Training tag.
    renderParty(game.party || [], stopped ? null : state.strategy?.trainee)
  })

  // Who is travelling, drawn by party.js from the live state: portrait, name, species, level and
  // experience, and only the cards the party fills. The planner names the slot in training, if any.
  let partySignature = ''
  function renderParty(party, trainee) {
    const signature = JSON.stringify([party, trainee])
    if (signature === partySignature) return
    partySignature = signature
    $('#stats-party-count').textContent = party.length ? `${party.length} in the party` : 'No party yet'
    $('#stats-party').innerHTML = PartyCards.html(party, {brief: true, trainee: Number.isInteger(trainee) ? trainee : null})
    globalThis.Panel?.fitSprites?.($('#stats-party'))
  }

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
  if (lastVisit) $('#recent-period').append(new Option('Since last visit', 'last'))
  const dateTime = seconds => new Date(seconds * 1000).toLocaleString(undefined, {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'})
  const PERIOD_NAMES = {day: 'in the last 24 hours', week: 'in the last 7 days', last: 'since your last visit'}

  // Up to three journal entries from the period, newest first, each a link to its journal page and
  // drawn with the Pokémon it is about, as the journal draws it.
  function renderMoments(period, key) {
    const list = $('#recent-moments')
    list.replaceChildren()
    for (const moment of period?.moments || []) {
      const link = add(add(list, 'li', '', ''), 'a', 'stats-moment', '')
      link.href = `${PokeSim.base}/events/${moment.id}`
      const art = add(link, 'span', 'stats-moment-art', '')
      if (moment.species_dex) {
        const image = add(art, 'img', '', '')
        Object.assign(image, {src: PokeSim.sprite(moment.species_dex), alt: '', width: 40, height: 40, loading: 'lazy'})
      }
      add(link, 'time', 'micro', dateTime(moment.ts)).dateTime = new Date(moment.ts * 1000).toISOString()
      add(link, 'span', 'stats-moment-title', moment.title)
    }
    list.hidden = !list.children.length
    const empty = $('#recent-moments-empty')
    empty.hidden = !period || !list.hidden
    empty.textContent = `No new recorded milestones ${PERIOD_NAMES[key]}.`
  }

  function renderRecent() {
    const key = $('#recent-period').value
    const period = latest?.recent?.[key]
    const target = $('#recent-list')
    target.replaceChildren()
    for (const [key, label] of [['catches', 'Catches and gifts'], ['league', 'League wins'], ['registered', 'Registered'], ['level100', 'Level 100 species']]) {
      const row = add(target, 'div', '', '')
      add(row, 'span', 'micro', label)
      const value = period?.[key]
      add(row, 'strong', Number.isFinite(value) ? 'readout' : 'readout readout--missing', display(value))
    }
    renderMoments(period, key)
    $('#recent-note').textContent = !period ? 'Recent history is not available yet.'
      : `${key === 'last' ? `Since your last visit, ${dateTime(period.since)}.` : 'Real-world time window.'} ${period.partial ? `Partial history. Catch records from ${date(period.catches_since)}. ${
        // The collection start is missing only when no collection record exists yet.
        period.progress_since == null ? 'No collection records yet.' : `Collection records from ${date(period.progress_since)}.`}`
        : 'Registered and level 100 are net changes over this period.'}${period.undated_gifts ? ' Older gifts without dates are excluded.' : ''}`
  }
  $('#recent-period').onchange = renderRecent
  function renderTallies(tallies) {
    const list = $('#tally-list')
    list.replaceChildren()
    const rate = tallies?.trainer_win_rate
    for (const [key, label, text] of [
      ['trainers_defeated', 'Trainers defeated'],
      ['trainer_win_rate', 'Trainer win rate', !tallies ? null : rate == null ? 'No battles yet' : `${number(rate)}%`],
      ['blackouts', 'Blackouts'], ['faints', 'Faints'], ['evolutions', 'Evolutions'], ['releases', 'Releases']]) {
      const row = add(list, 'div', '', '')
      row.dataset.tally = key
      add(row, 'span', 'micro', label)
      const shown = text ?? display(tallies?.[key])
      // Words wrap like any missing value, so a phone keeps them inside the panel.
      const missing = !tallies || (key === 'trainer_win_rate' ? rate == null : !Number.isFinite(tallies[key]))
      add(row, 'strong', missing ? 'readout readout--missing' : 'readout', shown)
    }
    $('#tally-note').textContent = !tallies ? 'Tallies are not available yet.'
      : `Counted from journal entries and kept when old entries are pruned${tallies.complete_history ? '.' : `, from the entries kept since ${date(tallies.since)}.`} The win rate counts a blackout outside a wild battle as a trainer loss.`
  }
  function renderMoney(flow) {
    const list = $('#money-list')
    list.replaceChildren()
    const counted = flow?.available
    const sources = flow?.sources || {}
    const money = value => counted && Number.isFinite(value) ? `₽${number(value)}` : 'Not tracked'
    for (const [key, label, value] of [
      ['earned', 'Earned', flow?.earned], ['spent', 'Spent', flow?.spent], ['net', 'Net change', flow?.net],
      ['battles', 'Prize money', sources.battles], ['other', 'Sales and other income', sources.other],
      ['shops', 'Shops and fees', sources.shops], ['blackouts', 'Lost in blackouts', sources.blackouts]]) {
      const row = add(list, 'div', '', '')
      row.dataset.money = key
      add(row, 'span', 'micro', label)
      const shown = key === 'net' && counted && value < 0 ? `−₽${number(-value)}` : money(value)
      add(row, 'strong', shown === 'Not tracked' ? 'readout readout--missing' : 'readout', shown)
    }
    $('#money-note').textContent = !counted
      ? 'Money is counted once this version runs the adventure.'
      : `${flow.complete_history ? 'Counted for the whole adventure.' : `Counted since ${date(flow.since)}.`} Prize money is any rise during a battle. A drop just after the whole party fainted is the blackout penalty. Other drops are shops and fees, such as the Safari Zone or Day Care.`
  }
  function renderGoals(record) {
    const counted = record?.available
    const current = record?.current
    $('#goal-current').textContent = !current ? 'No goal recorded yet.'
      : `Now: ${current.label}, since ${date(current.since)}.`
    const shares = $('#goal-shares')
    shares.replaceChildren()
    const rows = [...(record?.shares || [])]
    if (record?.other_frames > 0) rows.push({key: 'other', label: 'Other goals', frames: record.other_frames, share: record.other_frames / record.frames})
    for (const row of rows) {
      const item = add(shares, 'li', 'goal-row', '')
      item.dataset.goal = row.key
      add(item, 'span', '', row.label)
      add(item, 'strong', '', `${Math.round(row.share * 100)}%`)
      add(item, 'span', 'note', duration(row.frames / 60))
    }
    if (!rows.length) add(shares, 'li', 'note', 'Nothing counted yet.')
    const stood = $('#goal-stand-downs')
    stood.replaceChildren()
    for (const row of record?.stand_downs || []) {
      const item = add(stood, 'li', 'goal-row', '')
      item.dataset.standDown = row.key
      add(item, 'span', '', row.label || row.key)
      add(item, 'strong', '', row.in_a_row > 1 ? `${row.in_a_row} in a row` : 'Once')
      add(item, 'span', 'note', date(row.at))
    }
    if (!record?.stand_downs?.length) add(stood, 'li', 'note', 'Nothing paused for later.')
    $('#goal-note').textContent = !counted
      ? 'Goals are counted once this version runs the adventure.'
      : `Counted in game time since ${date(record.since)}. A goal is paused for later when it spends its budget without progress, and waits before it is tried again.`
  }
  function renderOverview(data) {
    latest = data
    const overview = data.overview || {}
    const clock = overview.play_clock
    $('#stats-playtime').textContent = clock ? duration(clock.seconds) + (clock.lower_bound ? '+' : '') : 'Not tracked'
    $('#stats-playtime').title = clock?.lower_bound ? 'At least this much playtime. The cartridge clock had reached its limit before app tracking began.' : 'Uses the same app clock as Live.'
    $('#stats-league').textContent = display(overview.league_wins)
    $('#stats-held').textContent = display(overview.held)
    $('#stats-perfect-held').textContent = display(overview.perfect_held)
    const list = $('#milestone-list')
    list.replaceChildren()
    const milestones = data.milestone_records?.milestones || []
    for (const milestone of milestones) {
      const row = add(list, 'div', 'milestone-row', '')
      row.dataset.milestone = milestone.key
      add(row, 'span', '', milestone.label)
      add(row, 'strong', '', milestone.achieved ? duration(milestone.seconds) + (milestone.seconds != null && milestone.lower_bound ? '+' : '') : 'Not reached')
      add(row, 'span', 'note', milestone.achieved ? `${milestone.source === 'first_recorded' ? 'First recorded ' : ''}${date(milestone.at)}${milestone.clock_source === 'cartridge' ? ', cartridge time' : ''}` : '')
    }
    if (!milestones.length) add(list, 'p', 'note', 'Milestone tracking begins when this adventure runs.')
    // The count shows while the list is closed.
    $('#milestone-summary').textContent = milestones.length
      ? `${milestones.filter(milestone => milestone.achieved).length} of ${milestones.length} reached` : ''
    const activity = $('#activity-list')
    activity.replaceChildren()
    for (const [label, value] of [['Areas explored', overview.areas], ['Steps tracked', overview.steps], ['Current money', overview.money], ['Battles entered', data.current?.battles]]) {
      const row = add(activity, 'div', '', '')
      add(row, 'span', 'micro', label)
      add(row, 'strong', Number.isFinite(value) ? 'readout' : 'readout readout--missing', display(value))
    }
    $('#activity-note').textContent = `Steps use the return-visit counter${overview.steps_since ? ', tracked since ' + date(overview.steps_since) : ''}. Battles are sampled observations. Money is the current balance.`
    renderTallies(data.tallies)
    renderMoney(data.money_flow)
    renderGoals(data.goal_time)
    // The strongest Pokémon held. Identity values such as DVs are not shown on this page.
    const highlights = $('#stats-highlights')
    highlights.replaceChildren()
    const mon = data.highlights?.battle
    const card = add(highlights, 'div', 'progress-panel', '')
    add(card, 'span', 'micro', 'Strongest Battle Power')
    if (mon) {
      const link = add(card, 'a', 'highlight-name', mon.name)
      link.href = `${document.querySelector('meta[name="pokesim-base"]').content}/${mon.url}`
      add(card, 'p', 'note', `Lv. ${mon.level}, ${number(mon.value)} Battle Power${mon.partial ? ', among known ratings' : ''}`)
    } else {
      add(card, 'p', 'note', 'No rated Pokémon available')
    }
    renderRecent()
    renderHunt()
  }
  // The newest shinies come with every refresh and older ones load a page at a time. A refresh keeps
  // the pages already loaded until a new shiny arrives, then starts over from the newest.
  const shinyLog = {rows: [], total: 0}
  function renderShinyRows() {
    const list = $('#shiny-log-list')
    list.replaceChildren()
    // Newest first. Receipts kept before dates were recorded say so rather than guess.
    for (const entry of shinyLog.rows) {
      const row = add(list, 'li', 'milestone-row shiny-log-row', '')
      row.dataset.dex = entry.dex
      add(row, 'strong', '', entry.name)
      add(row, 'span', 'note', `${entry.kind === 'seen' ? 'Seen in the wild' : 'Acquired'}, ${date(entry.ts)}`)
    }
    $('#shiny-log-more').hidden = shinyLog.rows.length >= shinyLog.total
  }
  function renderShinyLog(shiny) {
    const log = shiny?.log || []
    const species = shiny?.species || []
    shinyLog.total = species.reduce((sum, row) => sum + row.seen + row.acquired, 0)
    if (log[0]?.id !== shinyLog.rows[0]?.id) shinyLog.rows = log
    $('#shiny-log').hidden = !log.length
    $('#shiny-log-count').textContent = `${number(shinyLog.total)} ${shinyLog.total === 1 ? 'entry' : 'entries'}, ${number(species.length)} species, newest first`
    const summary = $('#shiny-species')
    summary.replaceChildren()
    for (const row of species) {
      const item = add(summary, 'li', 'shiny-species-row', '')
      item.dataset.dex = row.dex
      add(item, 'strong', '', row.name)
      add(item, 'span', 'note', [row.seen && `${number(row.seen)} seen`, row.acquired && `${number(row.acquired)} acquired`].filter(Boolean).join(', '))
    }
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

  // Words, not a number, so they read in body type like any other missing value.
  function markMissing() {
    document.querySelectorAll('#stats-progress .readout, #collection-details .readout').forEach(node => {
      node.classList.toggle('readout--missing', ['Not tracked', 'Not recorded'].includes(node.textContent))
    })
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
        .map(series => latest.generation === 2 && series.gen2Label ? {...series, label: series.gen2Label} : series)])
    }
    return groups.flatMap(([title, source, list]) => list.map(series => ({title, value: `${source}:${series.key}`, source, series})))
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
    const value = values.includes(chosen) ? chosen : values.includes('progress:owned') ? 'progress:owned' : values[0]
    const status = $('#statistics-status')
    $('#history-picker').hidden = !value
    if (!value) {
      $('#history-chart').replaceChildren()
      $('#history-span').textContent = ''
      $('#statistics-window').textContent = ''
      status.textContent = 'History appears once the adventure starts moving.'
      return
    }
    select.value = value
    const option = options.find(option => option.value === value)
    const rows = option.source === 'progress' ? progressRows : latest.history
    // The goals run on to now. The records end at their newest sample.
    const until = option.source === 'progress' ? Math.max(Date.now() / 1000, rows.at(-1).ts) : rows.at(-1).ts
    const [series] = Progress.describe(rows, until, [option.series])
    $('#history-chart').innerHTML = option.source === 'progress' ? Progress.row(series)
      // The value right now can be unknown even when its history is not, and it is never filled from the history.
      : Progress.row({...series, fixed: false}, latest.current?.[option.series.key] ?? null)
    $('#history-span').textContent = Progress.span(rows, until)
    const when = ts => new Date(ts * 1000).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'})
    $('#statistics-window').textContent = `${when(rows[0].ts)} → ${when(until)}`
    status.textContent = option.source === 'progress' ? 'Recorded with each journal entry.'
      : 'Stat Power includes the party and PC. Sampled counters are kept apart from the totals above.'
  }
  $('#history-metric').onchange = event => {
    chosen = event.currentTarget.value
    renderHistory()
  }

  function renderProgress() {
    const level100 = progressRows.map(row => row.level100).filter(value => value != null).at(-1)
    const node = $('#stats-level100')
    if (level100 == null) node.textContent = 'Not recorded'
    else fraction(node, level100, dexTotal)
    markMissing()
    renderHistory()
  }

  function render(data) {
    renderOverview(data)
    const records = data.collection_records || {}
    const catches = records.catches
    const shiny = records.shiny
    const caught = $('#stats-caught')
    caught.textContent = catches?.available ? number(catches.total) : 'Not tracked'
    $('#stats-caught-note').textContent = !catches?.available ? 'Unavailable for this game'
      : catches.complete_history ? 'Every catch and gift this run' : 'Since tracking began'
    const perfect = records.perfect_found
    $('#stats-perfect').textContent = Number.isFinite(perfect)
      ? number(perfect) + (perfect && records.perfect_count_is_minimum ? '+' : '') : 'Not tracked'
    $('#stats-perfect-note').textContent = records.perfect_count_is_minimum
      ? 'Verified minimum of individual finds' : 'Individual finds'
    $('#stats-shiny-seen').textContent = shiny?.available ? number(shiny.seen) : 'Not tracked'
    // Older adventures never counted shinies as they arrived, but the ones held now are always
    // known. Show one honest figure rather than "Not tracked" beside a shiny in the PC.
    const acquiredKnown = Number.isFinite(shiny?.acquired)
    const heldKnown = Number.isFinite(shiny?.held)
    const useHeld = !acquiredKnown && heldKnown
    $('#stats-shiny-label').textContent = useHeld ? 'Shinies held' : 'Shinies acquired'
    $('#stats-shiny-note').textContent = useHeld
      ? 'In the party and PC now. Arrivals were not counted on this adventure' : 'Tracked catches and custom gifts'
    $('#stats-shiny-acquired').textContent = shiny ? display(useHeld ? shiny.held : shiny.acquired) : 'Not tracked'
    $('#stats-shiny-held').textContent = shiny ? display(shiny.held) : 'Not tracked'
    $('#stats-shiny-held-cell').hidden = useHeld
    // Only Red, Blue and Yellow send this, and only off keeps the cartridge's wild DV limits.
    $('#stats-wild-dv-note').hidden = records.fair_wild_dvs !== false
    const rates = records.rates || {}
    $('#stats-catch-pace').textContent = Number.isFinite(rates.catches_per_hour) ? number(rates.catches_per_hour) : 'Not tracked'
    $('#stats-catch-pace-note').textContent = rates.partial
      ? 'Catches since tracking began, over all playtime' : 'Per hour of simulated playtime'
    $('#stats-per-catch').textContent = Number.isFinite(rates.encounters_per_catch) ? number(rates.encounters_per_catch) : 'Not tracked'
    renderShinyLog(shiny)
    markMissing()

    // Red, Blue, Yellow, Gold, Silver and Crystal all race. A game with no course sends null and hides the panel.
    $('#marathon-records').hidden = data.marathon === null
    const marathon = data.marathon || {}
    $('#marathon-best').textContent = marathon.best_frames == null
      ? 'No finish yet' : raceTime(marathon.best_frames)
    const race = marathon.current
    $('#marathon-current').textContent = race
      ? (race.started ? raceTime(race.frames) : 'Heading to start') : 'Not racing'
    $('#marathon-checkpoints').textContent = race?.started
      ? `${race.checkpoints} of ${marathon.total_checkpoints} checkpoints` : ''
    $('#marathon-last').textContent = marathon.last
      ? raceTime(marathon.last.frames) : 'No attempts yet'
    $('#marathon-result').textContent = marathon.last
      ? (marathon.last.finished ? (marathon.last.personal_best ? 'Finished, personal best' : 'Finished') : 'Did not finish') : ''

    const returns = data.legendary_returns
    const legendaryAvailable = returns?.enabled && returns.available
    const activities = data.event_returns
    const mew = data.mew_returns
    const activityPanel = $('#event-returns')
    activityPanel.hidden = !activities?.enabled && !mew?.enabled && !legendaryAvailable
    const activityList = $('#event-return-list')
    activityList.replaceChildren()
    const labels = {sudowoodo: 'Sudowoodo', snorlax: 'Snorlax', eevee: 'Eevee', dojo: 'Dojo rematch', fossil: 'Fossil expedition', trade_1: 'Mr. Mime exchange', trade_4: 'Farfetch’d exchange', trade_5: 'Lickitung exchange', trade_6: 'Jynx exchange'}
    const cards = (activities?.enabled ? activities.activities : []).map(row => {
      const remaining = Math.max(0, row.remaining)
      const ready = row.ready
      return {title: row.name || labels[row.key] || 'Exchange', key: row.key,
        state: ready ? 'ready' : remaining ? 'walking' : 'pending',
        badge: ready ? 'Ready' : remaining ? 'Walking' : 'Pending',
        value: ready ? 'Ready to revisit' : remaining ? number(remaining) : 'Steps complete',
        detail: ready ? 'Another visit is available.' : remaining ? 'steps remaining' : 'Waiting for the game to reopen this visit.',
        remaining, interval: activities.interval}
    })
    if (mew?.enabled) cards.push({title: 'Mew', key: 'mew',
      state: mew.first_gift || mew.league_required ? 'league' : 'walking',
      badge: mew.first_gift ? 'First gift' : mew.league_required ? 'League win' : 'Walking',
      value: mew.first_gift ? 'Become Champion' : mew.league_required ? 'Win the League' : number(mew.remaining),
      detail: mew.first_gift ? 'Your first Mew awaits a League victory.' : mew.league_required ? 'Claim another Mew with your next victory.' : 'steps remaining, then a League win',
      remaining: mew.remaining, interval: mew.first_gift ? null : mew.interval})
    if (legendaryAvailable) {
      const names = {144: 'Articuno', 145: 'Zapdos', 146: 'Moltres', 150: 'Mewtwo', 243: 'Raikou', 244: 'Entei', 245: 'Suicune', 249: 'Lugia', 250: 'Ho-Oh', 251: 'Celebi'}
      const ready = returns.ready.length > 0
      cards.push({title: 'Legendary returns', key: 'legendary',
        state: ready ? 'ready' : 'walking', badge: ready ? 'Ready' : 'Walking',
        value: ready ? 'Ready to revisit' : number(returns.remaining),
        detail: ready
          ? `${returns.ready.map(dex => names[dex]).join(', ')} available. ${number(returns.remaining)} steps until the next return.`
          : 'steps until the next return. Previously acquired legendaries return at their original locations.',
        remaining: returns.remaining, interval: returns.interval})
    }
    $('#event-return-summary').textContent = `${cards.filter(card => card.state === 'ready').length} ready to revisit`
    for (const card of cards) {
      const element = document.createElement('article')
      element.className = `return-card return-card--${card.state}`
      element.dataset.return = card.key
      const head = add(element, 'div', 'return-card-head', '')
      add(head, 'h3', 'legend legend--ink', card.title)
      add(head, 'span', 'return-state micro', card.badge)
      add(element, 'strong', 'return-value readout', card.value)
      add(element, 'p', 'return-detail note', card.detail)
      if (Number.isFinite(card.interval) && card.interval > 0) {
        const completed = Math.min(card.interval, Math.max(0, card.interval - card.remaining))
        const meter = add(element, 'progress', 'return-meter', '')
        meter.max = card.interval
        meter.value = completed
        meter.setAttribute('aria-label', `${card.title}: ${number(completed)} of ${number(card.interval)} steps`)
        add(element, 'p', 'return-count micro', `${number(completed)} / ${number(card.interval)} steps`)
      }
      activityList.append(element)
    }
    if (!cards.length) {
      $('#event-return-summary').textContent = ''
      add(activityList, 'p', 'return-empty note', 'Complete original events to unlock return visits.')
    }
    renderHistory()
  }
  let busy = false
  async function refresh() {
    if (busy) return
    busy = true
    try {
      const response = await PokeSim.fetch(lastVisit ? `/api/statistics?since=${Math.floor(lastVisit)}` : '/api/statistics', {cache: 'no-store'})
      if (!response.ok) throw new Error('Stats unavailable')
      render(await response.json())
      saveVisit()
    } catch (_) {
      $('#statistics-status').textContent = 'Stats are reconnecting. Saved history is safe.'
    }
    busy = false
  }
  // The Pokédex and League goals, once a minute as before. The Journal page draws no chart and asks for none.
  let progressBusy = false
  async function refreshProgress() {
    if (progressBusy) return
    progressBusy = true
    try {
      const response = await PokeSim.fetch('/api/progress', {cache: 'no-store'})
      if (response.ok) {
        progressRows = await response.json()
        renderProgress()
      }
    } catch (_) {
      // The history tries again with the next refresh.
    }
    progressBusy = false
  }
  // Red, Blue and Yellow keep fair wild DVs off unless chosen, so their note shows from the start
  // and the first answer rarely moves the page.
  $('#stats-wild-dv-note').hidden = dexTotal !== 151
  refresh()
  refreshProgress()
  setInterval(() => { if (!document.hidden) refresh() }, 30000)
  setInterval(() => { if (!document.hidden) refreshProgress() }, 60000)
})()
