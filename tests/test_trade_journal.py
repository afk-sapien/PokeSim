import pytest

from pokesim.gen2.timecapsule_conversion import convert
from pokesim.gen2.trading import display
from pokesim.runtime.participant import Participant, _trade_story, _traded_mon
from pokesim.ram import SPECIES_NAMES
from pokesim.trade import boxes
from test_gen2_shiny import hexed, real_data, receiving  # noqa: F401


def species_id(name):
    return next(sid for sid, label in SPECIES_NAMES.items() if label.upper() == name)


def side(name, level, nick, trainer):
    """A row of pokecore.trade.party. The level a party member had in its last box is left over from then."""
    struct = bytearray(44)
    struct[boxes.SPECIES], struct[boxes.LEVEL], struct[33] = species_id(name), 2, level
    return hexed({'struct': bytes(struct), 'nickname': boxes.encode_text(nick), 'trainer': boxes.encode_text(trainer)})


def test_the_entry_names_both_pokemon_and_the_trainer_on_the_other_end():
    record = {'outgoing': side('WEEDLE', 13, 'CRUMBOSS', 'ZIGGY'),
              'incoming': side('RATTATA', 9, 'BORKUS', 'BLUE')}
    title, body, detail = _trade_story(record)
    assert title == 'Traded CRUMBOSS for BORKUS'
    assert 'Weedle at level 13' in body and 'Rattata at level 9' in body
    assert 'first trained by BLUE' in body
    assert detail['kind'] == 'trade' and detail['peer'] == 'BLUE'
    assert detail['sent']['dex'] == 13 and detail['received']['dex'] == 19
    assert detail['sent']['nick'] == 'CRUMBOSS' and detail['received']['nick'] == 'BORKUS'


@pytest.mark.parametrize('nick, renamed, arrived', [('MACHOKE', True, 'MACHAMP'), ('BRICK', False, 'BRICK')])
def test_a_gen1_pokemon_that_evolves_on_arrival_is_journaled_as_what_arrived(nick, renamed, arrived):
    participant = Participant.__new__(Participant)
    record = {'outgoing': side('WEEDLE', 13, 'CRUMBOSS', 'ZIGGY')}
    incoming = side('MACHOKE', 30, nick, 'BLUE')
    evidence = {'incoming_species': species_id('MACHOKE'), 'received_species': species_id('MACHAMP'),
                'default_name_evolved': renamed}
    mon = participant.incoming_record(record, {'incoming': incoming, 'result': {'evidence': evidence}})
    assert (mon['dex'], mon['arrived_dex'], mon['level'], len(mon['dvs'])) == (67, 68, 30, 5)
    record['incoming'] = incoming  # staging keeps the Pokémon as the other side sent it
    title, body, detail = _trade_story(record)
    assert title == f'Traded CRUMBOSS for {arrived}'
    assert f'{arrived} the Machamp at level 30 came back' in body
    assert (detail['received']['dex'], detail['received']['name']) == (68, 'Machamp')


def test_a_pokemon_from_the_time_capsule_is_journaled_with_its_level_and_trainer(real_data):
    struct = bytearray(48)
    struct[0], struct[31] = 19, 23
    row = {'struct': bytes(struct), 'nickname': boxes.encode_text('BORKUS'), 'trainer': boxes.encode_text('GOLD')}
    incoming = hexed(convert(row, 1, real_data))
    _, body, detail = _trade_story({'outgoing': side('WEEDLE', 13, 'CRUMBOSS', 'ZIGGY'), 'incoming': incoming})
    assert 'BORKUS the Rattata at level 23 came back, first trained by GOLD' in body
    assert (detail['received']['level'], detail['peer']) == (23, 'GOLD')


@pytest.mark.parametrize('nick, renamed, arrived', [('MACHOKE', True, 'MACHAMP'), ('BRICK', False, 'BRICK')])
def test_a_gen2_pokemon_that_evolves_on_arrival_is_journaled_as_what_arrived(real_data, nick, renamed, arrived):
    struct = bytearray(48)
    struct[0], struct[31] = 67, 30
    row = {'struct': bytes(struct), 'nickname': boxes.encode_text(nick), 'trainer': boxes.encode_text('BLUE')}
    record = {'cartridge_generation': 2, 'outgoing_display': display(row, real_data)}
    evidence = {'incoming_species': 67, 'received_species': 68, 'default_name_evolved': renamed}
    receiving(real_data).incoming_record(record, {'incoming': hexed(row), 'result': {'evidence': evidence}})
    title, _, detail = _trade_story(record)
    assert title == f'Traded {nick} for {arrived}'
    assert (detail['received']['dex'], detail['received']['name']) == (68, real_data.species[68]['name'])
    assert detail['sent']['dex'] == 67


def test_a_record_written_before_this_keeps_the_old_wording():
    """Records staged by an older build have no incoming side."""
    title, body, detail = _trade_story({'outgoing': side('WEEDLE', 13, 'CRUMBOSS', 'ZIGGY')})
    assert title == 'Cable Club trade completed'
    assert body == 'Both cartridges completed their exchange and saved the result.'
    assert detail is None


def test_damaged_or_missing_sides_never_raise():
    for bad in ({}, {'struct': ''}, {'struct': 'nothex'}, {'struct': '00'}, None, 'text'):
        assert _traded_mon(bad) is None
    title, _, detail = _trade_story({'outgoing': {'struct': 'nothex'}, 'incoming': {'struct': 'zz'}})
    assert title == 'Cable Club trade completed' and detail is None


def test_a_nameless_pokemon_falls_back_to_its_species():
    record = {'outgoing': side('WEEDLE', 5, '', 'ZIGGY'), 'incoming': side('RATTATA', 5, '', '')}
    title, body, detail = _trade_story(record)
    assert title == 'Traded Weedle for Rattata'
    assert 'first trained by' not in body
    assert detail['peer'] == ''
