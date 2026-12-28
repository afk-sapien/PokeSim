// Plain CSS cannot read a variable inside a media query, so Stylelint rejects any width not listed here.
// wide is where an adventure's tabs share the rail. panel.js matches the phone width for the pinned tab
// strip, and tests/test_stylelint.py checks it.
export const widths = {smallPhone: 400, phone: 640, tablet: 860, laptop: 1100, wide: 1280}

const steps = [widths.smallPhone, widths.phone, widths.tablet, widths.laptop]
const max = [...steps, widths.wide - 1].map((n) => `${n}px`)
const min = [...steps.map((n) => n + 1), widths.wide].map((n) => `${n}px`)

export default {
  widths,
  allowed: {
    'max-width': max,
    'min-width': min,
    // A phone on its side.
    'max-height': ['500px'],
  },
}
