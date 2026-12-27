// Correctness checks for the web scripts. Only ESLint's own recommended rules, none about style.
import js from '@eslint/js'

const readable = names => Object.fromEntries(names.trim().split(/\s+/).map(name => [name, 'readonly']))

// What the pages use of the browser. A name missing here fails no-undef, so a typo does too.
const browser = readable(`
  AbortController Blob CustomEvent HTMLImageElement Image Option ResizeObserver URL URLSearchParams addEventListener
  clearTimeout confirm crypto document fetch getComputedStyle history innerHeight localStorage location matchMedia
  navigator performance setInterval setTimeout window
`)
// What one page script leaves for the next one (window.Panel and the like).
const shared = readable(`
  AdventureTrading Library MonGrid Panel PartyCards PartyPopup PokeSim PokeSimAudioBuffer PokeSimAudioSync PokeSimFrameDelay
  PokeSimFrameStream PokemonTypes Progress TradeProgress TradeTabs TradeUI
`)

export default [
  {...js.configs.recommended, files: ['pokesim/web/static/*.js']},
  {
    files: ['pokesim/web/static/*.js'],
    // The pages load these as classic scripts. The Node tests read three of them through module.exports.
    languageOptions: {sourceType: 'script', globals: {...browser, ...shared, module: 'readonly'}},
    linterOptions: {reportUnusedDisableDirectives: 'error'},
    rules: {
      // An error named _ is dropped on purpose, and so is an empty catch.
      'no-unused-vars': ['error', {caughtErrorsIgnorePattern: '^_$'}],
      'no-empty': ['error', {allowEmptyCatch: true}],
    },
  },
]
