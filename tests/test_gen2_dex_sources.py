"""The Pokédex plan calls a source planned only while the sim has no code for it."""


def rows(data):
    from pokesim.gen2.dex_sources import describe
    return {row['species']: row for row in describe(data)}


def test_the_friday_lapras_is_available(real_data):
    row = rows(real_data)[131]
    assert row['status'] == 'available' and 'Union Cave Lapras' in row['reason']


def test_contest_only_species_are_available(real_data):
    from pokesim.gen2.contest import CONTEST_SPECIES
    wild = {row['species'] for row in real_data.encounters}
    only = [species for species in CONTEST_SPECIES if species not in wild]
    assert only
    table = rows(real_data)
    assert {species: table[species]['status'] for species in only} == dict.fromkeys(only, 'available')
    assert all(not source['planned'] for species in only for source in table[species]['sources']
               if source['kind'] == 'contest')


def test_the_plan_names_the_swarms_the_phone_friends_call_about(real_data):
    from pokesim.gen2.item_sources import CALLERS
    swarms = {species: source for species, row in rows(real_data).items() for source in row['sources'] if source['kind'] == 'swarm'}
    assert not any(source['planned'] for source in swarms.values())
    assert set(swarms) == {row.swarm for row in CALLERS if row.swarm and real_data.game in row.games}


def test_the_one_snorlax_gifts_and_prizes_are_hardest_to_get_again(real_data):
    from pokesim.gen2.release import hard
    found = hard(real_data)
    # Snorlax, Eevee, its Umbreon, Togepi, Porygon and Lugia stand above Pidgeot and a hatched Pichu.
    assert [found.get(dex, 0) for dex in (143, 133, 197, 175, 137, 249)] == [2] * 6
    assert [found.get(dex, 0) for dex in (18, 172)] == [1, 1]
    # Pidgey, Unown and the contest's Scyther can be caught again.
    assert not {16, 201, 123} & set(found)


def test_unown_is_available(real_data):
    row = rows(real_data)[201]
    assert row['status'] == 'available'
    assert not any(source['planned'] for source in row['sources'])
