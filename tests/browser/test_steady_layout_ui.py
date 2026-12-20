"""The first answer fills Stats in place: Lately, the section below Right now and the long run, keeps its position.
The Trading check is in test_trading_tabs.py, which has the library the page talks to."""
import pytest

from test_flows import expect


# Desktop only: on a phone the goal title and the notes arrive with the answer and can wrap to more lines.
@pytest.mark.parametrize('width', [1280, 1024])
def test_the_first_stats_answer_leaves_the_page_where_it_was(page, game, width):
    held, released = [], []

    # Hold every data request, so the page shows only what it draws before an answer.
    def hold(route):
        if released:
            route.continue_()
        else:
            held.append(route)

    page.set_viewport_size({'width': width, 'height': 900})
    page.route('**/api/**', hold)
    page.goto(game[0] + '/stats')
    page.wait_for_timeout(300)
    below = page.locator('#stats-recent')
    before = below.bounding_box()
    # The period totals already stand as rows of dashes.
    expect(page.locator('#recent-list li')).to_have_count(5)
    expect(page.locator('#stats-playtime')).to_have_text('—')
    released.append(True)
    for route in held:
        route.continue_()
    expect(page.locator('#stats-playtime')).not_to_have_text('—')
    expect(page.locator('#recent-list')).not_to_contain_text('—')
    expect(page.locator('#statistics-status')).to_be_empty()
    page.wait_for_timeout(300)
    assert below.bounding_box()['y'] == before['y']
