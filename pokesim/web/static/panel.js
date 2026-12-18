// Page chrome for the Bench Instrument pages: the theme switch, and how much of
// the rail stays pinned. Loaded in <head> so the saved theme applies before the
// first paint instead of flashing the system one.
(() => {
  const KEY = 'pokesim-panel-theme'
  const root = document.documentElement
  const read = () => { try { return localStorage.getItem(KEY) } catch (_) { return null } }
  const apply = (theme) => { root.dataset.theme = ['light', 'dark'].includes(theme) ? theme : 'auto' }
  apply(read())

  function wireTheme() {
    const buttons = document.querySelectorAll('[data-theme-choice]')
    const mark = () => buttons.forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.themeChoice === root.dataset.theme)))
    buttons.forEach((button) => button.addEventListener('click', () => {
      apply(button.dataset.themeChoice)
      try { localStorage.setItem(KEY, root.dataset.theme) } catch (_) {}
      mark()
    }))
    mark()
  }

  // On a phone the rail stacks to three rows. Pinning all of it would cost a
  // fifth of the screen, or a third of one held sideways, so it sticks at a negative offset that leaves only the
  // tab strip showing. Sticky column headers read --rail-h to sit below it.
  function wireRail() {
    const rail = document.querySelector('.rail')
    // The first nav on a game page is the Library breadcrumb, not the tab strip.
    const nav = rail?.querySelector('nav:not(.breadcrumb)')
    if (!rail || !nav) return
    const measure = () => {
      // Stacked means the tabs took a full row of their own under the brand.
      const row = nav.parentElement, pad = getComputedStyle(row)
      const stacked = nav.offsetTop > 0 && nav.offsetWidth >= row.clientWidth - parseFloat(pad.paddingLeft) - parseFloat(pad.paddingRight) - 1
      const phone = matchMedia('(max-width: 640px), (max-height: 500px)').matches
      const hidden = phone && stacked ? nav.offsetTop : 0
      root.style.setProperty('--rail-top', `${-hidden}px`)
      root.style.setProperty('--rail-h', `${rail.offsetHeight - hidden}px`)
    }
    new ResizeObserver(measure).observe(rail)
    addEventListener('resize', measure)
    measure()
    // On a phone the tabs scroll sideways, so bring the current one into view. The strip starts on a
    // whole tab, never part way through a label: it scrolls to the first tab from which the current
    // one still fits, and gains room after the last tab when it cannot otherwise scroll that far.
    const current = nav.querySelector('[aria-current]')
    if (current && nav.scrollWidth > nav.clientWidth) {
      const pad = getComputedStyle(nav), start = parseFloat(pad.paddingLeft)
      const room = nav.clientWidth - start - parseFloat(pad.paddingRight)
      const origin = nav.getBoundingClientRect().left + nav.clientLeft - nav.scrollLeft
      const left = tab => tab.getBoundingClientRect().left - origin
      const end = left(current) + current.getBoundingClientRect().width
      const tabs = [...nav.children]
      const first = tabs.slice(0, tabs.indexOf(current) + 1).find(tab => end - left(tab) <= room) || current
      const target = left(first) - start
      const short = target - (nav.scrollWidth - nav.clientWidth)
      if (short > 0) nav.style.setProperty('--tab-room', `${Math.ceil(short)}px`)
      nav.scrollLeft = target
    }
  }

  // Portraits come in two sizes: 56px art read from the owner's cartridge, and
  // 96px packs that are usually that same 56px art centred on a bigger canvas.
  // A pack whose drawing stays inside the centred 56px square is scaled as the
  // 56px picture it is, so it is not shown at half size. Either way the scale is
  // the largest whole number that fits the frame, so a pixel is always a square
  // of pixels, and every species keeps its size relative to the others.
  const GB_PORTRAIT = 56
  const spriteCells = new Map()
  function spriteCell(img) {
    const w = img.naturalWidth
    const h = img.naturalHeight
    const natural = Math.max(w, h)
    if (natural <= GB_PORTRAIT) return natural
    if (spriteCells.has(img.src)) return spriteCells.get(img.src)
    let cell = natural
    try {
      const canvas = document.createElement('canvas')
      canvas.width = w
      canvas.height = h
      const context = canvas.getContext('2d', {willReadFrequently: true})
      context.drawImage(img, 0, 0)
      const alpha = context.getImageData(0, 0, w, h).data
      const left = Math.floor((w - GB_PORTRAIT) / 2)
      const top = Math.floor((h - GB_PORTRAIT) / 2)
      let outside = false
      for (let y = 0; y < h && !outside; y++) for (let x = 0; x < w; x++) {
        if (alpha[(y * w + x) * 4 + 3] < 16) continue
        if (x < left || x >= left + GB_PORTRAIT || y < top || y >= top + GB_PORTRAIT) { outside = true; break }
      }
      if (!outside) cell = GB_PORTRAIT
    } catch (_) {}
    spriteCells.set(img.src, cell)
    return cell
  }
  // A plate can be hidden or still settling its size when its image loads, so
  // each plate is watched and its portrait refitted whenever the plate resizes.
  const plates = new ResizeObserver((entries) => fitAll(entries.flatMap(({target}) => [...target.querySelectorAll('img')])))
  const watched = new WeakSet()
  // Measure every plate first and only then resize the portraits, so a grid
  // of hundreds lays out once rather than once per sprite.
  function measure(img) {
    const frame = img.closest('.plate')
    if (!frame || !img.complete || !img.naturalWidth) return null
    if (!watched.has(frame)) { watched.add(frame); plates.observe(frame) }
    const width = frame.clientWidth
    if (!width) return null
    const scale = Math.max(1, Math.floor(Math.min(width, frame.clientHeight) / spriteCell(img)))
    return {img, width: img.naturalWidth * scale, height: img.naturalHeight * scale}
  }
  function applyFit({img, width, height}) {
    img.style.maxWidth = 'none'
    img.style.maxHeight = 'none'
    img.style.width = `${width}px`
    img.style.height = `${height}px`
  }
  function fitAll(images) {
    images.map(measure).filter(Boolean).forEach(applyFit)
  }
  function fitSprite(img) { fitAll([img]) }
  function fitSprites(root) {
    if (root?.querySelectorAll) fitAll([...root.querySelectorAll('.plate img')])
  }
  document.addEventListener('load', (event) => {
    if (event.target instanceof HTMLImageElement) fitSprite(event.target)
  }, true)
  window.Panel = {fitSprite, fitSprites}

  document.addEventListener('DOMContentLoaded', () => { wireTheme(); wireRail() })
})()
