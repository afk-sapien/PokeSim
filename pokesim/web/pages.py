"""Render game pages with adventure-scoped navigation and assets."""
import hashlib
import html
import os
import re
from functools import lru_cache
from pathlib import Path
from string import Template

from pokesim.build_info import build_info, version_label

PACKAGED = Path(__file__).parent / 'static'
ASSET = re.compile(r'(/static/)([A-Za-z0-9_./-]+?)(?:\?v=[A-Za-z0-9_.-]*)?"')
# Page parts that need another person, such as trade offers. An open Library leaves them out.
ACCOUNTS_ONLY = re.compile(r'<!--accounts-->(.*?)<!--/accounts-->', re.S)


def static_folder(revision=None):
    """The folder this process serves its pages and assets from, chosen once at the start.

    A server can keep pages outside the image, so tools/push_static.sh can change them with no restart.
    POKESIM_PAGES_DIR holds one folder per app revision, so pages made for one build never sit on another.
    Without a folder for this build the packaged one serves.
    """
    if (root := os.environ.get('POKESIM_PAGES_DIR')) and (revision := revision or build_info()['revision']):
        folder = Path(root) / revision / 'static'
        if (folder / 'library.html').is_file():
            return folder
    return PACKAGED


STATIC = static_folder()


def pages_revision():
    """The commit the served pages come from, which is the app's own until pages are pushed."""
    if STATIC != PACKAGED:
        try:
            return (STATIC.parent / 'commit').read_text(encoding='utf-8').strip() or None
        except OSError:
            return None
    return build_info()['revision']


@lru_cache(maxsize=256)
def _fingerprint(name, modified):
    return hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:12]


def fingerprint(name):
    """The stamp of an asset's bytes now, or None when there is no such file."""
    path = STATIC / name
    if '..' in path.parts or not path.is_file():
        return None
    return _fingerprint(name, path.stat().st_mtime_ns)


def stamp(text):
    """Point every asset at a stamp of its own bytes.

    Browsers keep stamped assets for a year without asking, so a changed file must
    change its address. Deriving the stamp from the file means no one has to remember.
    """
    def replace(match):
        # A font preload must match the stylesheet's plain url() exactly.
        if match[2].endswith('.woff2') or not (mark := fingerprint(match[2])):
            return match[0]
        return f'{match[1]}{match[2]}?v={mark}"'
    return ASSET.sub(replace, text)


@lru_cache(maxsize=64)
def _text(name, modified):
    return (STATIC / name).read_text(encoding='utf-8')


def template(name):
    # Stamped at every render, because an asset can change while the page that names it does not.
    return Template(stamp(_text(name, (STATIC / name).stat().st_mtime_ns)))


# Red, Blue and Yellow register 151 species across eight badges. Gold and Silver override these.
# The portrait stamp a page starts with. The library swaps in a stamp of the portraits an
# adventure actually shows (see Assets.sprite_version); this one is always revalidated.
SPRITE_VERSION = 'rom-portraits-1'
SPRITE_META = '<meta name="pokesim-sprites" content="%s">'
LEASE_META = '<meta name="pokesim-lease" content="1">'

GAME_CONTEXT = {'dex_total': '151', 'region': 'Kanto', 'badge_total': '8', 'marathon_name': 'Kanto Marathon'}
GEN2_CONTEXT = {'dex_total': '251', 'region': 'Johto and Kanto', 'badge_total': '16', 'marathon_name': 'Johto Marathon'}


def render_game_page(name, *, base_path='', adventure_id='', adventure_name='', viewer=False,
                     sprite_version=SPRITE_VERSION, accounts=False, **context):
    """A viewer (a /view/ link) gets the same page without library navigation or a view link.

    The parts marked for accounts show only on a Library with accounts.
    """
    navigation = view_link = ''
    if base_path and not viewer:
        # A compact key in the top rail: a link glyph and the words View link,
        # the glyph swapped for a tick while the "Copied" note shows. The words
        # show while the rail status is quiet. The label and tooltip always stay.
        view_link = ('<button id="copy-view-link" class="rail-key" type="button" aria-label="Copy view link" '
                     'title="Copy a view link. People who may watch this adventure see it without controls" '
                     f'data-view-link="/view/{html.escape(adventure_id, quote=True)}/">'
                     '<svg class="rail-key-icon" viewBox="0 0 16 16" aria-hidden="true">'
                     '<path class="glyph-link" d="M6.5 9.5l3-3M7 4.5l1.3-1.3a2.5 2.5 0 0 1 3.5 3.5L10.5 8M9 11.5l-1.3 1.3a2.5 2.5 0 0 1-3.5-3.5L5.5 8"/>'
                     '<path class="glyph-done" d="M3 8.5l3 3 7-7"/></svg>'
                     '<span class="rail-key-text" aria-hidden="true">View link</span>'
                     '<span class="rail-key-note" role="status"></span></button>')
        navigation = ('<nav class="breadcrumb" aria-label="Breadcrumb">'
                      '<span class="adventure-switch">'
                      '<select id="adventure-switcher" aria-label="Switch adventure">'
                      f'<option value="{html.escape(adventure_id, quote=True)}">'
                      f'{html.escape(adventure_name or adventure_id)}</option></select>'
                      '</span></nav>')
    page = template(name).substitute(
        game_base=html.escape(base_path, quote=True),
        adventure_id=html.escape(adventure_id, quote=True),
        adventure_name=html.escape(adventure_name or 'This adventure', quote=True),
        sprite_version=html.escape(sprite_version, quote=True),
        # Printed into the page, so the brandplate is its full width at first paint
        # instead of growing when app.js reads the version from the status.
        app_version=html.escape(version_label()),
        # A view link must not lead to the Library, which stays behind the login.
        brand_href=html.escape(f'{base_path}/' if viewer and base_path else '/', quote=True),
        brand_label='Live adventure' if viewer and base_path else 'PokeSim library' if base_path else 'PokeSim home',
        save_export_control='' if base_path else (
            '<button id="export-save" class="key" title="Download your current progress for another emulator">'
            'Download .sav</button>'),
        view_link_control=view_link, library_nav=navigation, **{**GAME_CONTEXT, **context})
    return ACCOUNTS_ONLY.sub(r'\1' if accounts else '', page)
