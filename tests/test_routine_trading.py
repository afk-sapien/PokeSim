"""Automatic trades offer only copies the adventure can spare, and rate what a copy brings."""
from pokesim.broker import routine
from pokesim.trade import worth
from test_broker import DEX_TO_SPECIES, KADABRA, MAGIKARP, ZUBAT, boxed, inv, status


def levels(inventory, allow_last_copies=False):
    return [copy.level for copy in routine.offers(inventory, allow_last_copies)]


def test_last_copies_and_best_copies_are_never_offered():
    assert levels(inv('red', {MAGIKARP}, stored=[(MAGIKARP, 5)])) == []
    assert levels(inv('red', {MAGIKARP}, stored=[(MAGIKARP, 5), (MAGIKARP, 15)])) == [5]


def test_hunting_partners_and_party_members_are_protected():
    pair = [(MAGIKARP, 5), (MAGIKARP, 15)]
    assert levels(inv('red', {MAGIKARP}, stored=pair, hunting=DEX_TO_SPECIES[MAGIKARP])) == []
    assert levels(inv('red', {MAGIKARP}, party=pair)) == []


def test_last_copy_mode_keeps_party_projects_and_best_of_multiple_copies():
    assert levels(inv('red', {MAGIKARP}, party=[(MAGIKARP, 5)]), True) == []
    hunted = inv('red', {MAGIKARP}, stored=[(MAGIKARP, 5)], hunting=DEX_TO_SPECIES[MAGIKARP])
    assert levels(hunted, True) == []
    assert levels(inv('red', {MAGIKARP}, stored=[(MAGIKARP, 5), (MAGIKARP, 15)]), True) == [5]


def test_last_copy_policy_decides_offers_and_listings_show_the_setting():
    red = inv('red', {MAGIKARP}, stored=[(MAGIKARP, 5)])
    assert not routine.offers(red, False)
    assert routine.offers(red, True)
    row, = routine.listings(red)
    assert row['setting'] == 'auto' and not {'listed', 'reason', 'source', 'can_offer', 'locked'} & set(row)


def test_a_stronger_copy_alone_is_no_gain_once_registered():
    # Any copy can be trained, so the PC keeps no second copy for its level.
    red = status({ZUBAT}, stored=[(ZUBAT, 9)])
    assert worth.gain(red, boxed(ZUBAT, 25)).points == 0


def test_a_trade_evolution_is_worth_taking_even_once_the_evolution_is_registered():
    """The cable is the only way Kadabra evolves, so the swap brings an Alakazam the PC keeps as its
    only copy, which beats a DV upgrade."""
    alakazam = 65
    red = status({KADABRA, alakazam}, stored=[(KADABRA, 20), (KADABRA, 25)])
    gain = worth.gain(red, {**boxed(KADABRA, 20), 'arrived_dex': alakazam})
    assert (gain.points, gain.reason, gain.new) == (20, 'Only copy', ())
    # A plain species with nothing to evolve into still scores on its own merits, not on this.
    plain = status({ZUBAT}, stored=[(ZUBAT, 20), (ZUBAT, 25)])
    assert worth.gain(plain, boxed(ZUBAT, 20)).points < 20
