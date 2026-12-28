"""The pages of an adventure's own server."""
from __future__ import annotations

from fastapi.responses import HTMLResponse, RedirectResponse


def install(app, game):
    base, page = game.base, game.page

    @app.get("/", response_class=HTMLResponse)
    def index():
        return page('index.html')

    @app.get("/pokedex", response_class=HTMLResponse)
    def pokedex_page():
        return page('pokedex.html')

    @app.get("/team", response_class=HTMLResponse)
    def team_page():
        return RedirectResponse(f"{base()}/#team", status_code=307)

    @app.get("/journey", response_class=HTMLResponse)
    def journey_page():
        return RedirectResponse(f"{base()}/#journey-progress", status_code=307)

    @app.get("/pc", response_class=HTMLResponse)
    def pc_page():
        return page('pc.html')

    @app.get("/queue", response_class=HTMLResponse)
    def queue_page():
        return page('queue.html')

    @app.get("/journal", response_class=HTMLResponse)
    def journal_page():
        return page('journal.html')

    @app.get('/journal/stats')
    def legacy_statistics_page():
        return RedirectResponse(f'{base()}/stats', status_code=308)

    @app.get('/stats', response_class=HTMLResponse)
    def statistics_page():
        return page('statistics.html')

    @app.get('/stats/pokemon', response_class=HTMLResponse)
    def pokemon_statistics_page():
        return page('activity.html', ledger_kind='pokemon', ledger_title='Pokémon stats',
                    ledger_lede='Every species: met, defeated, caught, traded and held.',
                    pokemon_current=' aria-current="page"', items_current='')

    @app.get('/stats/items', response_class=HTMLResponse)
    def item_statistics_page():
        return page('activity.html', ledger_kind='items', ledger_title='Item stats',
                    ledger_lede='Every item: bought, used and in the bag now.',
                    pokemon_current='', items_current=' aria-current="page"')

    @app.get('/item-artwork')
    def item_artwork():
        # The Library answers this before it reaches the game. A game served on its own has no icon pack.
        return {'active': None, 'revision': None}
