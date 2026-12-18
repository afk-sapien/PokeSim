(() => {
  // Every adventure this person may open, one row each, with the figures its own Library card reads.
  // Each counts against its own Pokédex, in the Library's order, and none is ranked.
  // The list is the switcher's (PokeSim.adventures), so a view link or a standalone install shows none.
  const section = document.querySelector('#adventure-compare')
  const rows = document.querySelector('#adventure-compare-rows')
  if (!section || !rows) return
  const number = value => Number.isFinite(value) ? value.toLocaleString() : 'Not recorded'
  const capital = text => text ? text[0].toUpperCase() + text.slice(1) : ''
  const live = ['running', 'paused', 'held', 'waiting_for_trade']
  const date = seconds => new Date(seconds * 1000).toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'})
  function add(parent, tag, className, text) {
    const node = document.createElement(tag)
    if (className) node.className = className
    if (text != null) node.textContent = text
    parent.append(node)
    return node
  }
  function cell(row, label, text) {
    const node = add(row, 'td', 'compare-figure', text)
    node.dataset.label = label
    return node
  }
  // Running, or stopped with the day its figures were last read.
  function state(game, figures) {
    if (live.includes(game.state)) return 'Running'
    return Number.isFinite(figures?.as_of) ? `Last saved ${date(figures.as_of)}` : 'Stopped'
  }
  function row(game) {
    const figures = game.summary?.collection || null
    const current = game.id === PokeSim.adventureId
    const line = document.createElement('tr')
    line.className = current ? 'compare-row compare-row--current' : 'compare-row'
    line.dataset.adventureId = game.id
    const head = add(line, 'th', 'compare-name')
    head.scope = 'row'
    const link = add(head, 'a', '', game.name)
    link.href = `/games/${encodeURIComponent(game.id)}/stats`
    if (current) {
      link.setAttribute('aria-current', 'page')
      add(head, 'span', 'tag compare-current', 'Current')
    }
    add(head, 'span', 'compare-version micro', `Pokémon ${capital(game.version)}`)
    add(head, 'span', 'compare-state note', state(game, figures))
    if (!figures || !Number.isFinite(figures.registered) || !(figures.dex_total > 0)) {
      // A worker reads the figures once its game is loaded, so one that has not run since has none.
      const empty = add(line, 'td', 'compare-empty note', 'No figures read yet.')
      empty.colSpan = 4
      return line
    }
    const total = figures.dex_total
    const registered = cell(line, 'Registered')
    add(registered, 'span', 'compare-count', `${number(figures.registered)}/${number(total)}`)
    add(registered, 'span', 'compare-share micro', `${Math.floor(Math.min(1, figures.registered / total) * 100)}%`)
    const meter = add(registered, 'progress', 'compare-meter')
    meter.max = total
    meter.value = Math.min(figures.registered, total)
    meter.setAttribute('aria-label', `${game.name}: ${number(figures.registered)} of ${number(total)} registered`)
    const level100 = figures.level100_species
    cell(line, 'Level 100 species', Number.isFinite(level100) ? `${number(level100)}/${number(total)}` : number(level100))
    cell(line, 'Shinies held', number(figures.shinies_held))
    cell(line, 'League wins', number(figures.league_wins))
    return line
  }
  let busy = false
  async function refresh() {
    if (busy) return
    busy = true
    try {
      const listing = await PokeSim.adventures()
      // Archived adventures stay off, as in the switcher, unless this is one.
      const shown = (listing?.adventures || []).filter(game => !game.archived || game.id === PokeSim.adventureId)
      section.hidden = shown.length < 2
      if (!section.hidden) rows.replaceChildren(...shown.map(row))
    } catch (_) {
      // The table keeps its last rows and tries again with the next refresh.
    }
    busy = false
  }
  refresh()
  setInterval(() => { if (!document.hidden) refresh() }, 120000)
})()
