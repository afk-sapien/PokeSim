"""The three Stats pages share one head: switching pages never moves or restyles the page keys."""
import pytest

PAGES = ('/stats', '/stats/pokemon', '/stats/items')

# The keys' boxes and type, the current key's colours, and the title above them, as the eye sees them.
MEASURE = """() => {
  const box = el => { const r = el.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(v => Math.round(v * 100) / 100) }
  const type = el => { const s = getComputedStyle(el); return [s.fontFamily, s.fontSize, s.fontWeight, s.letterSpacing, s.textTransform, s.lineHeight] }
  const paint = el => { const s = getComputedStyle(el); return [s.color, s.backgroundColor, s.borderTopColor] }
  const nav = document.querySelector('nav[aria-label="Stats pages"]')
  const keys = [...nav.querySelectorAll('a')]
  const current = keys.find(a => a.getAttribute('aria-current') === 'page')
  const other = keys.find(a => a !== current)
  const title = document.querySelector('main h1')
  return {
    nav: box(nav),
    keys: keys.map(a => [a.textContent.trim(), box(a)]),
    type: keys.map(type),
    current: paint(current),
    other: paint(other),
    title: [box(title), type(title)],
    fits: title.scrollWidth <= title.clientWidth,
  }
}"""


def measure(page, url):
    page.goto(url)
    page.wait_for_function('() => document.fonts.status === "loaded"')
    return page.evaluate(MEASURE)


@pytest.mark.parametrize('width', [1440, 390, 320])
def test_stats_pages_share_one_head(page, game, width):
    url = game[0]
    page.set_viewport_size({'width': width, 'height': 900})
    seen = {path: measure(page, url + path) for path in PAGES}
    first = seen[PAGES[0]]
    # Every key sets its text in one face and size, whichever page it sits on.
    assert len({tuple(t) for t in first['type']}) == 1
    # The longest title stays on one line, uncut, so no page's head grows taller than another's.
    for path in PAGES:
        assert seen[path]['fits'], path
    for path in PAGES[1:]:
        assert seen[path] == first, path
