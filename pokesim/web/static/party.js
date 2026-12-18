// The party's cards for Live and Stats, from the party in the live state.
// Live draws the full bay: health, moves, DV lamps and the button that opens the details.
// Stats draws who is travelling: portrait, name, species, level and experience, and an Egg's
// cycles. It leaves out moves, stats and identity values such as DVs, even from titles.
(() => {
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => `&#${char.charCodeAt(0)}${String.fromCharCode(59)}`)
  const fmt = value => Number(value || 0).toLocaleString()
  const clamp = value => Math.max(0, Math.min(100, Number(value) || 0))
  const slotNo = index => String(index + 1).padStart(2, '0')
  // Same scale as dv_rating() on the server: five DVs out of 75, HP derived from the rest.
  const dvStars = dvs => {
    if (!Array.isArray(dvs) || dvs.length !== 5) return null
    if (!dvs.every(value => Number.isInteger(value) && value >= 0 && value <= 15)) return null
    const total = dvs.reduce((sum, value) => sum + value, 0)
    return total === 75 ? 4 : total >= 60 ? 3 : total >= 38 ? 2 : 1
  }
  const openBay = (index, title, note) =>
    `<li class="mon mon--empty"><div class="mon-plate"><div class="plate plate--bay"><span class="plate-num">${slotNo(index)}</span></div></div><div class="mon-body">${title ? `<p class="micro">${title}</p>` : ''}<p>${note}</p></div></li>`
  const firstPartner = '<li class="mon mon--empty"><div class="mon-plate"><div class="plate plate--bay"><span class="plate-num">01</span></div></div><div class="mon-body"><p class="micro">Every team starts somewhere</p><p>The first partner will appear here.</p></div></li>'
  // Sixteen cells, and a cell only lights once it is earned, so a sliver of HP
  // still shows one lit cell rather than an empty meter.
  const meter = (percent, level, label) => {
    const lit = percent > 0 ? Math.max(1, Math.round(percent / 100 * 16)) : 0
    return `<div class="meter" data-level="${level}" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(percent)}" aria-label="${label}">${Array.from({length: 16}, (_, i) => `<i${i < lit ? ' class="on"' : ''}></i>`).join('')}</div>`
  }
  const types = () => globalThis.PokemonTypes
  const nameOf = mon => mon.nick && mon.nick.toUpperCase() !== mon.name.toUpperCase() ? mon.nick : mon.name
  const sprite = mon => mon.egg ? types().eggPlate
    : mon.dex ? `<img src="${PokeSim.sprite(mon.dex, Boolean(mon.shiny))}" alt="${esc(mon.name)} portrait">` : '<span class="plate-num">?</span>'
  const xpText = xp => xp ? xp.max_level ? 'MAX' : `${Math.floor(clamp(xp.percent))}%` : '—'

  function fullCard(mon, index) {
    mon = types().asEgg(mon)
    const hp = clamp(mon.max_hp ? mon.hp / mon.max_hp * 100 : 0)
    const health = hp < 20 ? 'crit' : hp < 50 ? 'warn' : 'ok'
    const xp = mon.experience
    const name = nameOf(mon)
    const dex = mon.dex ? `<span class="micro dexno">No.${String(mon.dex).padStart(3, '0')}</span>` : ''
    const status = mon.status_label || (mon.hp ? 'Healthy' : 'Fainted')
    const statusTag = status !== 'Healthy' && !mon.egg ? `<span class="tag ${mon.hp ? 'tag--warn' : 'tag--crit'}">${esc(status)}</span>` : ''
    const moveRows = (mon.move_details || []).map(move => `<div class="move" title="${esc(move.name)}, ${esc(move.type || '')}, ${move.pp}/${move.max_pp} PP"><span class="nm">${esc(move.name)}</span><span class="pp${move.pp ? '' : ' empty'}">${move.pp}</span></div>`).join('')
    const rating = dvStars(mon.dvs)
    const dvLamps = rating ? `<span class="dv" title="DV rating ${rating} of 4" role="img" aria-label="DV rating ${rating} of 4">${Array.from({length: 4}, (_, i) => `<i class="lamp"${i < rating ? ' data-on="signal"' : ''}></i>`).join('')}</span>` : ''
    return `<li class="mon${mon.hp ? '' : ' mon--fainted'}"><div class="mon-plate"><div class="plate plate--bay ${types().portraitClass(mon.type_names)}">${sprite(mon)}</div></div><div class="mon-body"><div class="mon-head"><span class="slotno">${slotNo(index)}</span><h3 class="name">${esc(name)}</h3><span class="spacer"></span>${dvLamps}<span class="lv"><em>LV</em>${mon.level}</span><button class="mon-open" data-partner="${index}" aria-haspopup="dialog" aria-label="View ${esc(name)} details"><span aria-hidden="true">▶</span></button></div><div class="mon-id">${dex}<span class="micro">${esc(mon.name)}</span>${types().badges(mon.type_names)}${types().shinyBadge(mon)}${statusTag}</div><div class="mon-lower"><div class="mon-meters"><div class="meter-row"><span class="micro">HP</span>${meter(hp, health, `${esc(name)} health: ${mon.hp} of ${mon.max_hp}`)}<span class="value">${fmt(mon.hp)}/${fmt(mon.max_hp)}</span></div><div class="meter-row"><span class="micro">XP</span>${meter(clamp(xp?.percent), 'signal', `${esc(name)} progress to next level`)}<span class="value">${xpText(xp)}</span></div></div><div class="mon-moves">${moveRows || '<p class="no-moves">No moves yet.</p>'}</div></div></div></li>`
  }

  // Portrait, name, species, level and experience, the species on its own row as on Live. An Egg
  // shows its cycles and the steps they take in the party, 256 a cycle, in place of a species and level.
  // The partner in training (training) carries a Training tag after its species.
  function briefCard(mon, training) {
    mon = types().asEgg(mon)
    const name = nameOf(mon)
    training = training && !mon.egg
    const species = mon.egg ? '' : `<div class="mon-id"><span class="micro">${esc(mon.name)}</span>${training ? '<span class="tag tag--trainee">Training</span>' : ''}</div>`
    const cycles = mon.egg_cycles
    const lower = mon.egg
      ? `<p class="mon-egg"><span>${Number.isFinite(cycles) ? `${fmt(cycles)} egg ${cycles === 1 ? 'cycle' : 'cycles'}` : 'Hatch time unknown'}</span>${Number.isFinite(cycles) ? `<span class="note">About ${fmt(cycles * 256)} steps</span>` : ''}</p>`
      : `<div class="mon-meters"><div class="meter-row"><span class="micro">XP</span>${meter(clamp(mon.experience?.percent), 'signal', `${esc(name)} progress to next level`)}<span class="value">${xpText(mon.experience)}</span></div></div>`
    return `<li class="mon mon--brief${mon.egg ? ' mon--egg' : ''}${training ? ' mon--trainee' : ''}"><div class="mon-plate"><div class="plate plate--bay ${types().portraitClass(mon.type_names)}">${sprite(mon)}</div></div><div class="mon-body"><div class="mon-head"><h3 class="name">${esc(name)}</h3><span class="spacer"></span>${mon.egg ? '' : `<span class="lv"><em>LV</em>${mon.level}</span>`}</div>${species}${lower}</div></li>`
  }

  // The cards for ``party`` as HTML. Live (brief false) keeps a bay for each of the six slots,
  // and Stats (brief true) draws only the Pokémon travelling. ``trainee`` is the party slot in
  // training, or null when none is.
  function html(party, {brief = false, trainee = null} = {}) {
    if (!party.length) return firstPartner
    // A Pokémon on the naming screen is counted before the cartridge writes its stats,
    // so show the slot as arriving rather than as a fainted level 0 nobody.
    const cards = party.map((mon, index) => mon.pending ? openBay(index, `Slot ${slotNo(index)}`, 'Joining the team…')
      : brief ? briefCard(mon, index === trainee) : fullCard(mon, index)).join('')
    if (brief) return cards
    return cards + Array.from({length: Math.max(0, 6 - party.length)}, (_, slot) =>
      openBay(party.length + slot, `Slot ${slotNo(party.length + slot)}`, 'Room for one more')).join('')
  }

  globalThis.PartyCards = {html}
})()
