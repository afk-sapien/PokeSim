from pokesim.web.journal_art import annotate, species_index

INDEX = species_index({25: 'PIKACHU', 133: 'EEVEE', 197: 'UMBREON', 151: 'MEW', 152: 'CHIKORITA'})


def test_entries_about_one_pokemon_name_its_species():
    cases = [('catch', 'Caught PIKACHU!', 25), ('catch', 'Caught the legendary EEVEE', 133),
             ('caught', 'Caught PIKACHU with a Level Ball', 25),
             ('obtain', 'Got EEVEE!', 133), ('hatch', 'CHIKORITA hatched from its Egg', 152),
             ('evolve', 'EEVEE evolved into UMBREON!', 197), ('level', 'PIKACHU grew to level 40', 25),
             ('day_care', 'PIKACHU grew to level 41 at the Day Care', 25),
             ('level', 'PIKACHU came back from the Day Care at level 100', 25)]
    for kind, title, dex in cases:
        assert annotate({'type': kind, 'title': title}, INDEX)['species_dex'] == dex, title


def test_a_received_gift_names_its_species():
    from pokesim.gen2.rewards import gift_title
    for title in (gift_title('Eevee'), 'Received Eevee from the custom PokeSim event'):
        assert annotate({'type': 'obtain', 'title': title}, INDEX).get('species_dex') == 133, title


def test_each_gift_red_blue_and_yellow_deliver_names_its_species():
    from types import SimpleNamespace
    from pokesim.runtime.reward_delivery import Gen1
    side, staged = Gen1.__new__(Gen1), SimpleNamespace(written=SimpleNamespace(nick='SPARKY'))
    for kind, species, dex in (('mew_return', 21, 151), ('event', 21, 151), ('league_reward', 84, 25)):
        title = side.title(None, kind, species, 3, staged)
        assert annotate({'type': 'obtain', 'title': title}, INDEX).get('species_dex') == dex, title


def test_other_entries_and_nicknames_are_left_alone():
    assert 'species_dex' not in annotate({'type': 'badge', 'title': 'Got EEVEE!'}, INDEX)
    assert 'species_dex' not in annotate({'type': 'level', 'title': 'SPARKY grew to level 40'}, INDEX)
    assert 'species_dex' not in annotate({'type': 'catch', 'title': 'Caught PIKACHU!'}, {})
