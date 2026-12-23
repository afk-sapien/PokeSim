// Adventure history: one chosen number as a step line. The Stats page picks the series and draws the row.
(() => {
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({'&': '&amp', '<': '&lt', '>': '&gt', '"': '&quot', "'": '&#39'}[char] + String.fromCharCode(59)))
  const WIDTH = 600
  const HEIGHT = 64
  // Keeps a line at zero or at its best clear of the edges, so its stroke is never cut in half.
  const INSET = 3
  // Badges come first, out of 8 in Kanto and 16 with Johto. A series without a max scales to
  // its own best and shows no denominator.
  // The page names its cartridge's Pokédex size: 151 in Kanto, 251 with Johto.
  const dexTotal = () => {
    const size = Number(document.querySelector('meta[name="pokesim-dex-total"]')?.content)
    return Number.isInteger(size) && size > 0 ? size : 151
  }
  const series = (total = dexTotal()) => [
    {key: 'badges', label: 'Badges', max: total > 151 ? 16 : 8},
    {key: 'owned', label: 'Pokédex registered', max: total},
    {key: 'level100', label: 'Level 100 species', max: total},
    {key: 'perfect', label: 'Perfect finds'},
    {key: 'league', label: 'League wins'},
  ]

  // A step line holds each value until the next row changes it, then runs on to `until`.
  function stepPath(rows, key, start, until, max, min = 0) {
    const span = Math.max(until - start, 1)
    const x = (ts) => (Math.min(Math.max(ts, start), until) - start) / span * WIDTH
    const y = (value) => HEIGHT - INSET - (Math.min(Math.max(value, min), max) - min) / Math.max(max - min, 1e-9) * (HEIGHT - 2 * INSET)
    let path = ''
    let active = false
    for (const row of rows) {
      if (row[key] == null) {
        if (active) path += `H${x(row.ts).toFixed(1)}`
        active = false
        continue
      }
      const point = `${x(row.ts).toFixed(1)},${y(row[key]).toFixed(1)}`
      path += active ? `H${x(row.ts).toFixed(1)}V${y(row[key]).toFixed(1)}` : `M${point}`
      active = true
    }
    return path + (active ? `H${WIDTH}` : '')
  }

  // A series with no recorded value keeps first and last as null, so nothing reads it as zero.
  function describe(rows, until, seriesList = series()) {
    const start = rows[0].ts
    return seriesList.map((series) => {
      const all = rows.map((row) => row[series.key])
      const values = all.filter((value) => value != null)
      // The line starts at its first recorded value, so only a value missing after it leaves a gap.
      const gaps = all.slice(all.indexOf(values[0])).length > values.length
      const first = values[0] ?? null
      const last = values.at(-1) ?? null
      const low = values.reduce((best, value) => Math.min(best, value), first)
      const high = values.reduce((best, value) => Math.max(best, value), first)
      let max = series.max || Math.max(high, 1)
      let min = 0
      if (series.zoom && values.length) {
        const padding = Math.max(1, (high - low) * 0.1)
        min = Math.max(0, low - padding)
        max = Math.min(series.max || Infinity, high + padding)
      }
      return {...series, min, available: values.length > 0, gaps, first, last, low, high, max, fixed: Boolean(series.max), path: stepPath(rows, series.key, start, until, max, min)}
    })
  }

  const number = (value) => Number(value).toLocaleString(undefined, {maximumFractionDigits: 1})
  const day = (ts) => new Date(ts * 1000).toLocaleDateString(undefined, {month: 'short', day: 'numeric'})

  function span(rows, until) {
    const days = Math.max(1, Math.round((until - rows[0].ts) / 86400))
    return `Since ${day(rows[0].ts)}, ${days} ${days === 1 ? 'day' : 'days'}`
  }

  // A chart line in words: where it starts and ends, how far it went when that is further than either, and whether it breaks.
  function summary({label, available, gaps, first, last, low, high}) {
    if (!available) return `${label}: not recorded`
    if (low === high) return `${label}: ${number(last)}${gaps ? ', with gaps' : ' throughout'}`
    const beyond = low < Math.min(first, last) || high > Math.max(first, last)
    return `${label}: from ${number(first)} to ${number(last)}${beyond ? `, between ${number(low)} and ${number(high)}` : ''}${gaps ? ', with gaps' : ''}`
  }

  // One chart row: the newest value, its change since the first record, and the line. `current` is
  // the value right now when the page has one, which can be unknown even when history is not.
  function row(series, current = series.last) {
    const known = current != null
    const unit = series.unit || ''
    const value = known ? `${number(current)}${series.fixed ? `<span class="unit">/${series.max}</span>` : unit}` : 'Not recorded'
    const delta = known && series.first != null ? current - series.first : null
    const change = delta == null ? '' : `<span class="note">${delta > 0 ? '+' : ''}${number(delta)}${series.deltaUnit || unit} since first record</span>`
    const scale = series.available ? `<span class="trend-scale micro">${number(series.min)} to ${number(series.max)}${unit}</span>` : ''
    return `<div class="progress-row progress-${esc(series.key)}"><div class="progress-label"><span class="micro">${esc(series.label)}</span><strong class="readout${known ? '' : ' readout--missing'}">${value}</strong>${change}</div><div class="trend">${scale}<svg class="progress-chart" viewBox="0 0 ${WIDTH} ${HEIGHT}" preserveAspectRatio="none" role="img" aria-label="${esc(summary(series))}"><path d="${series.path}" vector-effect="non-scaling-stroke"></path></svg></div></div>`
  }

  globalThis.Progress = {stepPath, describe, summary, row, span, series, WIDTH, HEIGHT}
})()
