// Formatting rules stay off. The compact one-declaration-per-rule style is deliberate.
import breakpoints from './tools/stylelint/breakpoints.mjs'
import plugins from './tools/stylelint/plugins.mjs'

export default {
  plugins,
  rules: {
    'media-feature-name-value-allowed-list': breakpoints.allowed,
    'media-feature-name-no-unknown': true,
    'property-no-unknown': true,
    'unit-no-unknown': true,
    'color-no-invalid-hex': true,
    'function-calc-no-unspaced-operator': true,
    'declaration-block-no-duplicate-properties': [true, {ignore: ['consecutive-duplicates-with-different-syntaxes']}],
    'declaration-block-no-shorthand-property-overrides': true,
    'selector-pseudo-class-no-unknown': true,
    'selector-pseudo-element-no-unknown': true,
    'selector-type-no-unknown': [true, {ignore: ['custom-elements']}],
    'at-rule-no-unknown': true,
    'block-no-empty': true,
    'no-invalid-double-slash-comments': true,
    'no-invalid-position-at-import-rule': true,
    'string-no-newline': true,
    // The plain no-duplicate-selectors rule would flag the deliberate repeats on every line.
    'pokesim/no-duplicate-declarations': true,
    'pokesim/fits-narrowest-phone': true,
  },
}
