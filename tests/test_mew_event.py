"""The Mew gift is a level 5 Pokémon with clear provenance."""
from pokesim.trade import boxes, gifts
from test_trade_save import Memory, populate


def test_event_mew_has_level_five_data_and_clear_provenance():
    slot = gifts.gift_slot('test adventure')
    assert slot.species == 21 and slot.level == 5
    assert slot.nick == 'MEW' and slot.trainer == 'POKESIM'
    assert slot.struct[8:12] == bytes([1, 0, 0, 0])
    assert slot.struct[29:33] == bytes([35, 0, 0, 0])
    assert int.from_bytes(slot.struct[14:17], 'big') == 135
    assert slot.struct[17:27] == bytes(10)
    assert slot == gifts.gift_slot('test adventure')
    assert slot.struct[27:29] != gifts.gift_slot('another adventure').struct[27:29]
    mem = populate(Memory())
    previous = boxes.read_slot(mem, 1, 1)
    boxes.write_slot(mem, 1, 2, slot)
    assert boxes.read_slot(mem, 1, 1) == previous
    assert boxes.read_slot(mem, 1, 2).struct == slot.struct
