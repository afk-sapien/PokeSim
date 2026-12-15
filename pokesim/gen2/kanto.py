"""Kanto story objectives selected from cartridge progress flags.

Where each step happens is in pokesim/story/gen2.json. The order of the steps stays here.
"""

# wPokegearFlags bits: the Radio Card and the Kanto expansion card (bit 7 is the Pokégear itself).
RADIO_CARD = 2
EXPANSION = 8


def pokegear_cards(mem):
    """The Pokégear's flag byte, which holds each card the player has."""
    return mem.byte('wPokegearFlags')


def first(steps):
    """The first of ``steps``, story steps that may come in any order, that has not stood down, or None. Each
    step is built only once every step before it stood down (StoryPart.stage)."""
    return next((goal for goal in steps if goal is not None), None)


def journey(policy, snapshot, mem, Goal):
    step = lambda key, title: policy.story_step(snapshot, key, title)
    name = policy.data.maps[snapshot.map]['constant']
    if not snapshot.event('EVENT_GOT_SS_TICKET_FROM_ELM'):
        return step('ticket', 'Receive the S.S. Aqua ticket')
    if not pokegear_cards(mem) & RADIO_CARD:
        return step('radio_card', 'Get the Pokégear Radio Card')
    if not snapshot.event('EVENT_FAST_SHIP_FIRST_TIME'):
        if not name.startswith('FAST_SHIP'):
            return step('board_ship', 'Board the S.S. Aqua for Kanto')
        if not snapshot.event('EVENT_FAST_SHIP_INFORMED_ABOUT_LAZY_SAILOR'):
            return step('ship_sailor', 'Help the crew find the missing sailor')
        if not snapshot.event('EVENT_FAST_SHIP_LAZY_SAILOR'):
            return step('wake_sailor', 'Wake the sailor in his cabin')
        if not snapshot.event('EVENT_FAST_SHIP_FOUND_GIRL'):
            return step('find_girl', 'Find the missing granddaughter')
        return step('leave_ship', 'Disembark in Vermilion City')
    # Kanto's first four gyms, and later Brock and Blaine, open in any order.
    left = [key for mask, key in [(1024, 'surge'), (8192, 'sabrina'), (2048, 'erika'), (4096, 'janine')]
            if not snapshot.badges & mask]
    if left:
        return first(step(key, f'Challenge {key.title()}') for key in left)
    if not snapshot.event('EVENT_MET_MANAGER_AT_POWER_PLANT'):
        return step('power_plant', 'Investigate the Power Plant theft')
    if not snapshot.event('EVENT_MET_ROCKET_GRUNT_AT_CERULEAN_GYM'):
        return step('cerulean_rocket', 'Investigate Cerulean Gym')
    if not snapshot.event('EVENT_ROUTE_24_ROCKET'):
        return step('rocket_part', 'Find the Rocket on Nugget Bridge')
    if not snapshot.event('EVENT_FOUND_MACHINE_PART_IN_CERULEAN_GYM'):
        return step('machine_part', 'Recover the missing Machine Part')
    if not snapshot.event('EVENT_RETURNED_MACHINE_PART'):
        return step('restore_power', 'Restore power to Kanto')
    if snapshot.event('EVENT_TRAINERS_IN_CERULEAN_GYM'):
        return step('find_misty', 'Find Misty on Route 25')
    if not snapshot.badges & 512:
        return step('misty', 'Challenge Misty')
    if not pokegear_cards(mem) & EXPANSION:
        return step('expansion', 'Receive the Kanto radio expansion')
    snorlax = lambda: step('snorlax', 'Wake Snorlax with the Poké Flute channel')
    if not snapshot.event('EVENT_FOUGHT_SNORLAX'):
        return snorlax()
    if not snapshot.event('EVENT_VERMILION_CITY_SNORLAX'):
        # A walking return shows Snorlax again without clearing the fought flag.
        goal = policy.returned_encounter(snapshot, Goal, 'Snorlax')
        if goal is not None:
            return goal or snorlax()
    left = [key for mask, key in [(256, 'brock'), (16384, 'blaine')] if not snapshot.badges & mask]
    if left:
        return first(step(key, f'Challenge {key.title()}') for key in left)
    if snapshot.event('EVENT_VIRIDIAN_GYM_BLUE'):
        return step('find_blue', 'Invite Blue back to his Gym')
    if not snapshot.badges & 32768:
        return step('blue', 'Challenge Blue')
    if not snapshot.event('EVENT_OPENED_MT_SILVER'):
        return step('oak', 'Show Professor Oak all sixteen badges')
    if not red_beaten(policy, snapshot):
        goal = red_funding(policy, snapshot, Goal)
        return goal or step('red', 'Challenge Red on Mt. Silver')
    from .collection import journey as collect
    from .trips import follow
    return follow(policy, snapshot, collect(policy, snapshot, mem, Goal))


def red_beaten(policy, snapshot):
    """Red is beaten, so the run has moved on to the collection ladder (collection.journey)."""
    return 'red' in policy.completed or snapshot.event('EVENT_RED_IN_MT_SILVER')


def red_funding(policy, snapshot, Goal):
    """Win League prize money before Red when healing items run low and the purse cannot restock them.

    Each loss to Red halves the money, so without this the policy keeps walking back to Mt. Silver
    with an empty bag and no way to buy the potions the shop asks for.
    """
    from .collection import funding_closed, funding_run, league_funding
    goal = funding_run(policy, snapshot, Goal)
    if policy.collection.get('funding') is not None:
        return goal
    from .ledger import red_short
    if not red_short(policy, snapshot) or funding_closed(policy, snapshot):
        return None
    policy.collection['funding'] = snapshot.hall_of_fame_count + 1
    return league_funding(policy, snapshot, Goal)
