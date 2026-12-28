// Loaded in <head> so the saved theme applies before the first paint.
(() => {
  const KEY = 'pokesim-panel-theme'
  const root = document.documentElement
  const systemDark = matchMedia('(prefers-color-scheme: dark)')
  const read = () => { try { return localStorage.getItem(KEY) } catch (_) { return null } }
  let choice = 'auto'
  const paint = () => { root.dataset.theme = choice !== 'auto' ? choice : systemDark.matches ? 'dark' : 'light' }
  const apply = (theme) => {
    choice = ['light', 'dark'].includes(theme) ? theme : 'auto'
    paint()
  }
  apply(read())
  systemDark.addEventListener('change', paint)

  function wireTheme() {
    const buttons = document.querySelectorAll('[data-theme-choice]')
    const mark = () => buttons.forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.themeChoice === choice)))
    buttons.forEach((button) => button.addEventListener('click', () => {
      apply(button.dataset.themeChoice)
      try { localStorage.setItem(KEY, choice) } catch (_) {}
      mark()
    }))
    mark()
  }

  // On a phone the rail stacks to three rows, a fifth of the screen or more, so it sticks at a negative
  // offset that leaves only the tab strip showing. Sticky column headers read --rail-h to sit below it.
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
    // On a phone the tabs scroll sideways. The strip starts on the first tab from which the current one
    // still fits, and gains room after the last tab when it cannot otherwise scroll that far.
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

  // Portraits are 56px art from the owner's cartridge, or 96px packs that are usually the same 56px art
  // centred on a bigger canvas. Such a pack is scaled as the 56px picture it is. The scale is always the
  // largest whole number that fits the frame, so pixels stay square.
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
  // A plate can be hidden or still settling its size when its image loads.
  const plates = new ResizeObserver((entries) => fitAll(entries.flatMap(({target}) => [...target.querySelectorAll('img')])))
  const watched = new WeakSet()
  // Measure every plate before resizing any portrait, so a grid of hundreds lays out only once.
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
  // Hands the browser an exported save under the file name the server gave it.
  async function downloadSave(response) {
    const url = URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = url
    link.download = response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1] || 'pokesim.sav'
    document.body.append(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 60000)
  }
  window.Panel = {fitSprite, fitSprites, downloadSave}

  document.addEventListener('DOMContentLoaded', () => { wireTheme(); wireRail() })
})()
