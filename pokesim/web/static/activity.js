(() => {
  const $ = selector => document.querySelector(selector)
  const pokemon = document.body.dataset.ledger === 'pokemon'
  const columns = pokemon
    ? [['wild', 'Wild encounters'], ['trainer', 'Trainer opponents'], ['defeated', 'Defeated'], ['caught', 'Caught'], ['gift', 'Custom gifts'], ['traded_in', 'Traded in'], ['traded_out', 'Traded out'], ['held', 'Held now'], ['per_catch', 'Encounters per catch']]
    : [['bought', 'Purchased'], ['used', 'Used'], ['bag', 'In bag now']]
  const params = new URLSearchParams(location.search)
  let rows = []
  let itemArtwork = null
  let descending = params.get('order') === 'desc'
  let busy = false
  const add = (parent, tag, text = '') => {
    const node = document.createElement(tag)
    node.textContent = text
    parent.append(node)
    return node
  }
  for (const [key, label] of [['id', 'Number'], ['name', 'Name'], ...columns]) {
    const option = add($('#ledger-sort'), 'option', label)
    option.value = key
  }
  // The box is on screen before this script runs, so keep words typed in that gap.
  if (!$('#ledger-search').value) $('#ledger-search').value = params.get('q') || ''
  $('#ledger-filter').value = params.get('show') === 'recorded' ? 'recorded' : 'all'
  if ([...$('#ledger-sort').options].some(option => option.value === params.get('sort'))) $('#ledger-sort').value = params.get('sort')
  // Columns counted from receipts. Held now and In bag now are read from the running game instead.
  const counted = new Set(['wild', 'trainer', 'defeated', 'caught', 'gift', 'traded_in', 'traded_out', 'bought', 'used'])
  const date = value => new Date(value * 1000).toLocaleString(undefined, {dateStyle: 'medium'})
  let ledger = {}
  const head = add($('#ledger-head'), 'tr')
  add(head, 'th', pokemon ? 'Pokémon' : 'Item').scope = 'col'
  const since = new Map()
  for (const [key, label] of columns) {
    const cell = add(head, 'th', label)
    cell.scope = 'col'
    if (counted.has(key)) {
      const note = add(cell, 'small')
      note.className = 'ledger-since'
      note.hidden = true
      since.set(key, note)
    }
  }
  const help = () => pokemon
    ? 'Encounters count each wild Pokémon or trainer opponent entering battle. Defeated includes both. Caught excludes gifts and trades. Encounters per catch divides wild encounters by catches. Custom gifts include PokeSim League rewards. Trades count completed cable and NPC exchanges, using the received form after evolution and the sent form before evolution. Held now includes the party and every PC box.'
    : `Purchased counts quantities bought at shops and vending machines. Used counts consumed items, including balls thrown, healing items, stones, and TMs. Reusable items show “Not counted”. Moving, selling, discarding, or giving items away does not count as use.`
  $('#ledger-help').textContent = help(1)
  function blank(cell, key) {
    // Say why a cell has no number, so a missing count never reads as zero.
    if (key === 'per_catch') {
      cell.textContent = 'No catches'
      cell.title = 'Shown once this species is caught while wild encounters are counted.'
    } else if (!counted.has(key)) {
      cell.textContent = 'Not running'
      cell.title = 'Shown while this adventure is running.'
    } else if (key === 'used' && ledger.started_at) {
      cell.textContent = 'Not counted'
      cell.title = 'Reusable items are not used up, so uses are not counted.'
    } else {
      cell.textContent = 'Not tracked yet'
      cell.title = 'Counting begins the next time this adventure runs on Red, Blue, Yellow, Gold, Silver, or Crystal.'
    }
  }
  function render() {
    const query = $('#ledger-search').value.trim().toLocaleLowerCase().replace(/^#/, '')
    const field = $('#ledger-sort').value
    const sortedColumn = columns.findIndex(column => column[0] === field) + 1
    head.querySelectorAll('th').forEach((cell, index) => {
      if (index === sortedColumn) cell.setAttribute('aria-sort', descending ? 'descending' : 'ascending')
      else cell.removeAttribute('aria-sort')
    })
    const selected = rows.filter(row => (!query || (/^\d+$/.test(query) ? row.id === Number(query) : row.name.toLocaleLowerCase().includes(query)))
      && ($('#ledger-filter').value !== 'recorded' || columns.some(([key]) => row[key] > 0)))
    selected.sort((a, b) => {
      const left = a[field]
      const right = b[field]
      if (left == null && right != null) return 1
      if (right == null && left != null) return -1
      const difference = typeof left === 'string' ? left.localeCompare(right) : (left ?? 0) - (right ?? 0)
      return difference * (descending ? -1 : 1) || a.id - b.id
    })
    const fragment = document.createDocumentFragment()
    for (const row of selected) {
      const tr = add(fragment, 'tr')
      tr.dataset.id = row.id
      const name = add(tr, 'th')
      name.scope = 'row'
      const identity = add(name, 'div')
      identity.className = 'ledger-identity'
      if (pokemon || itemArtwork) {
        const sprite = add(identity, 'img')
        sprite.src = pokemon ? PokeSim.sprite(row.id)
          : PokeSim.url(`/item-artwork/${row.id}.png?v=${encodeURIComponent(itemArtwork)}`)
        sprite.addEventListener('error', () => { sprite.hidden = true }, {once: true})
        sprite.alt = ''
        sprite.width = sprite.height = 40
        sprite.loading = 'lazy'
      }
      const label = add(identity, 'span', row.name)
      add(label, 'small', `#${String(row.id).padStart(3, '0')}`)
      for (const [key] of columns) {
        const value = row[key]
        const cell = add(tr, 'td', value == null ? '' : value.toLocaleString())
        if (value == null) {
          cell.className = 'ledger-unknown'
          blank(cell, key)
        } else if (counted.has(key) && ledger.counting_since) {
          cell.title = `Counted since ${date(ledger.counting_since)}. Earlier play is not included.`
        }
      }
    }
    if (!selected.length) add(add(fragment, 'tr'), 'td', 'No matching records.').colSpan = columns.length + 1
    $('#ledger-rows').replaceChildren(fragment)
    $('#ledger-status').textContent = `${selected.length} of ${rows.length} ${pokemon ? 'Pokémon' : 'items'}`
    // The pressed key names the order shown, and a screen reader hears the same.
    for (const key of $('#ledger-order').querySelectorAll('[data-order]'))
      key.setAttribute('aria-pressed', String((key.dataset.order === 'desc') === descending))
  }
  function change() {
    const next = new URLSearchParams()
    if ($('#ledger-search').value) next.set('q', $('#ledger-search').value)
    if ($('#ledger-filter').value !== 'all') next.set('show', $('#ledger-filter').value)
    if ($('#ledger-sort').value !== 'id') next.set('sort', $('#ledger-sort').value)
    if (descending) next.set('order', 'desc')
    history.replaceState(null, '', location.pathname + (next.size ? '?' + next : ''))
    render()
  }
  $('#ledger-search').addEventListener('input', change)
  $('#ledger-filter').addEventListener('change', change)
  $('#ledger-sort').addEventListener('change', () => {
    descending = !['id', 'name'].includes($('#ledger-sort').value)
    change()
  })
  $('#ledger-order').addEventListener('click', event => {
    const key = event.target.closest('[data-order]')
    if (!key) return
    descending = key.dataset.order === 'desc'
    change()
  })
  async function refresh() {
    if (busy) return
    busy = true
    try {
      const response = await PokeSim.fetch('/api/statistics/activity', {cache: 'no-store'})
      if (!response.ok) throw new Error('Statistics unavailable')
      const data = await response.json()
      rows = data[pokemon ? 'pokemon' : 'items']
      // The library answers each item number with art from this adventure's own generation.
      if (!pokemon) {
        try {
          // Under the adventure's own address, so a view link never reaches the Library API.
          const response = await PokeSim.fetch('/item-artwork', {cache: 'no-store'})
          const artwork = response.ok ? await response.json() : null
          itemArtwork = artwork?.active === 'community' ? artwork.revision : null
        } catch (_) { /* Keep the last known artwork setting while reconnecting. */ }
      }
      // The Champion shop sits under the filters, one row per offer, with the rules after them.
      const shop = data.champion_shop
      $('#champion-shop').hidden = pokemon || !shop
      if (!pokemon && shop) {
        const counting = shop.available && shop.started
        const list = $('#shop-offers')
        list.hidden = !counting
        list.replaceChildren()
        for (const offer of counting ? shop.offers : []) {
          const row = add(list, 'li')
          add(row, 'span', `${offer.quantity} × ${offer.name}`).className = 'shop-name'
          add(row, 'span', offer.remaining ? `${offer.remaining.toLocaleString()} steps remaining` : 'Ready to purchase')
          add(row, 'span', `₽${offer.price.toLocaleString()}`)
        }
        const lead = !shop.available ? 'Walking progress is unavailable for this cartridge. '
          : !shop.started ? 'Each countdown begins after becoming Champion. ' : ''
        $('#shop-note').textContent = `${lead}Each offer holds one purchase and renews after another 1,000,000 steps. The automatic player buys when needed, with bag space and a ₽20,000 reserve.${shop.counter ? ` ${shop.counter}.` : ''}`
      }
      ledger = data
      $('#ledger-help').textContent = help(data.generation)
      for (const note of since.values()) {
        note.hidden = !data.counting_since
        note.textContent = data.counting_since ? `Since ${date(data.counting_since)}` : ''
      }
      let coverage = data.counting_since ? `Counting since ${date(data.counting_since)}, when this adventure was already under way. Earlier activity is not estimated.`
        : data.started_at ? `Actions since ${date(data.started_at)}. Earlier activity is not estimated.`
          : 'Action tracking begins when this adventure next runs on Red, Blue, Yellow, Gold, Silver, or Crystal.'
      if (data.started_at && !data.available) coverage += ' Action tracking is currently unavailable for this cartridge.'
      if (pokemon && data.captures_available && data.captures_since) coverage += ` Catch records since ${date(data.captures_since)} are included.`
      if (pokemon) {
        coverage += data.trade_records?.npc_since ? ` Trades include verified cable history and NPC exchanges since ${date(data.trade_records.npc_since)}.` : ' Verified cable trades are included. NPC tracking begins when this adventure runs.'
        if (data.trade_records?.missing_history) coverage += ' Older trades with missing species records are excluded.'
      }
      $('#ledger-coverage').textContent = coverage
      render()
    } catch (_) {
      $('#ledger-status').textContent = 'Records are reconnecting. Previously loaded totals are still shown.'
    } finally {
      busy = false
    }
  }
  refresh()
  setInterval(() => { if (!document.hidden) refresh() }, 10000)
})()
