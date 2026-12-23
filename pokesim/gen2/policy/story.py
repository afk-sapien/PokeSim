"""Pick the Generation II story goal and answer the prompts on the way."""
from __future__ import annotations

import re
from dataclasses import replace

from ... import story as facts
from ..navigation import DIRS
from ..puzzles import push_plan
from ..kanto import first, journey as kanto_journey
from ..ledger import make_room, no_ball
from ..menus import menu_label
from ..standdown import standing_down
from .state import Goal

# The stand-down of the walk that makes room for the Dragon Fang, named like a gift's (quests.gift_key).
DRAGON_FANG_KEY = 'gift:dragon_fang:DRAGONS_DEN_B1F'


def _flag(name):
    return lambda snapshot: snapshot.event(name)


def _badges(mask):
    return lambda snapshot: snapshot.badges & mask == mask


# Each story milestone and what the save holds once it is done, in story order. The story notes every one
# the save holds, with its frame, before it picks a goal. A step it takes at any depth, as the Bicycle loan,
# so never hides a milestone past it. The Ice Path is noted in the chain on arrival in Blackthorn City,
# since the story walks it until then.
MILESTONES = (
    ('starter', _flag('EVENT_GOT_A_POKEMON_FROM_ELM')),
    ('mystery_egg', _flag('EVENT_GOT_MYSTERY_EGG_FROM_MR_POKEMON')),
    ('deliver_egg', _flag('EVENT_GAVE_MYSTERY_EGG_TO_ELM')),
    ('zephyr', _badges(1)),
    ('flash', _flag('EVENT_GOT_HM05_FLASH')),
    ('togepi', _flag('EVENT_GOT_TOGEPI_EGG_FROM_ELMS_AIDE')),
    ('slowpoke', _flag('EVENT_CLEARED_SLOWPOKE_WELL')),
    ('hive', _badges(2)),
    ('cut', _flag('EVENT_GOT_HM01_CUT')),
    ('bicycle', _flag('EVENT_GOT_BICYCLE')),
    ('plain', _badges(4)),
    ('sudowoodo', _flag('EVENT_FOUGHT_SUDOWOODO')),
    ('surf', _flag('EVENT_GOT_HM03_SURF')),
    ('fog', _badges(8)),
    ('storm', _badges(32)),
    ('mineral', _badges(16)),
    ('rocket_hideout', _flag('EVENT_CLEARED_ROCKET_HIDEOUT')),
    ('glacier', _badges(64)),
    ('radio_tower', _flag('EVENT_CLEARED_RADIO_TOWER')),
    ('rising', _badges(128)),
    ('champion', lambda snapshot: snapshot.hall_of_fame_count),
    ('kanto', _flag('EVENT_FAST_SHIP_FIRST_TIME')),
    ('surge', _badges(1024)),
    ('sabrina', _badges(8192)),
    ('erika', _badges(2048)),
    ('janine', _badges(4096)),
    ('sixteen_badges', _badges(0xFFFF)),
    # Red's flag counts only once Oak has opened Silver Cave, as the Kanto story reads it.
    ('red', lambda snapshot: snapshot.event('EVENT_OPENED_MT_SILVER') and snapshot.event('EVENT_RED_IN_MT_SILVER')),
)

# The Strength puzzles of the story, in the order it solves them. Each hole entry is (boulder number, warp of
# the hole): the boulder whose flag ends in that number falls through that warp of the floor. The Cianwood
# entries are (boulder, square to push from, facing), and the gym puts its boulders back on every visit.
ICE_PATH_HOLES = ((1, 3), (2, 4), (3, 5), (4, 6))
BLACKTHORN_GYM_HOLES = ((3, 4), (2, 3), (1, 5))
CIANWOOD_GYM_PUSHES = (((3, 7), (3, 8), 'up'), ((5, 7), (5, 8), 'up'), ((4, 7), (5, 7), 'left'))


class StoryPart:
    """The journey and story goals, boulder puzzles and story prompts."""

    def story_step(self, snapshot, key, title, row=None):
        """The goal for story step ``key`` at the place gen2.json gives it, or at ``row``, a row or place, or
        None while it stands down (stage)."""
        row = row or facts.row(2, self.data.game, key)
        if 'object' in row:
            return self.stage(self.person(snapshot, key, title, row['map'], row['object']))
        return self.stage(Goal(key, title, row['map'], row['x'], row['y'], row.get('face')))

    def story_place(self, place, title, key=None):
        """The goal ``key`` at a tile off the story chain that gen2.json names ``place``, or None while it
        stands down (stage)."""
        spot = facts.place(2, self.data.game, place)
        return self.stage(Goal(key or place, title, spot['map'], spot['x'], spot['y'], spot.get('face')))

    def stage(self, goal):
        """Story step ``goal``, or None while its walk found no route and waits: for its wait to run out
        (no_route_waiting) and for the story to note another milestone (MILESTONES), since the walls a story
        walk meets are moved by the story.

        The chain then moves on to the next step it can do. A step that every later step needs ends the
        chain, and the story keeps the first step set aside, so the walk looks around for it and tries it
        again when its wait runs out, as before. On a Silver save at Mahogany Town the takeover Rockets
        walled the bike shop door, and the loan held the story for 717,604 frames while its walk failed every
        57,600. Once the story moved on past it, the walk still failed 7 times before the Radio Tower was
        cleared, each time its wait ran out.
        """
        place = [(goal.x, goal.y)]
        if (self.no_route_waiting(goal)
                or self.unreachable().walled(goal.key, goal.map_name, place, len(self.completed))):
            self.story_stood_down = getattr(self, 'story_stood_down', None) or goal
            return None
        return goal

    def journey(self, snapshot, mem):
        """The journey goal: the story goal, or the boss training it needs. Both are offered on the step's
        ballot, or outside a step on a ballot of their own, and the ballot's pick is the journey goal. Once
        the story is done, every collection rung offers its own goal (collection.Rungs)."""
        ballot = getattr(self, 'ballot', None)
        if ballot is None:
            from ..pipeline import Ballot
            ballot = Ballot()
        goal = self.story(snapshot, mem)
        if goal is not None:
            site = self.story_site(goal)
            if site == 'rung':
                ballot.extend(self.collection_offers, self.collection_pinned)
            else:
                ballot.offer(goal, site, self.story_candidate(goal, site))
        training = self.boss_training(snapshot, goal)
        if training is not None:
            ballot.offer(training, 'boss', self.story_candidate(training, 'boss'))
        return ballot.goal

    def story_site(self, goal):
        """The site of this decision's story goal ``goal``: an activity under way that holds the collection,
        the collection's rungs, or else the story."""
        if getattr(self, 'collection_decision', None) != self.decisions:
            return 'story'
        if getattr(self, 'ladder_hold', None) is not None:
            return 'holds'
        return 'rung' if goal is getattr(self, 'collection_goal', None) else 'story'

    def story_candidate(self, goal, kind):
        """``goal`` priced as a story goal, in the story tier until Red falls and in the progress tier
        after, as Gen I prices its story until the Champion falls."""
        from ...planning.arbiter import Tier
        from ..pipeline import story_candidate
        return story_candidate(goal, kind, Tier.PROGRESS if 'red' in self.completed else Tier.STORY)

    def story(self, snapshot, mem):
        """The story goal: the chain's first step it can do, or else the first step that stood down."""
        self.story_stood_down = None
        goal = self.story_chain(snapshot, mem)
        return goal if goal is not None else self.story_stood_down

    def story_chain(self, snapshot, mem):
        for key, done in MILESTONES:
            if key not in self.completed and done(snapshot):
                self.completed[key] = snapshot.frame
        # A saved postgame outing waits while an evolution, trade or other collection task takes
        # priority. Its battle rules resume only when the director chooses its hunting goal again.
        activity = (self.collection.get('postgame') or {}).get('activity')
        if activity:
            activity['suspended'] = True
        step = lambda key, title: self.story_step(snapshot, key, title)
        if snapshot.map == self.data.map_ids['POKECENTER_2F']:
            return self.story_place('return_from_cable', 'Return downstairs after the Cable Club')
        if self.collection.get('time_capsule_restore'):
            from ..teams import assemble
            goal = assemble(self, snapshot, self.collection['time_capsule_restore'], Goal,
                            'Restore the adventure team after the Time Capsule')
            if goal:
                return goal
            self.collection.pop('time_capsule_restore', None)
        if self.collection.get('tower'):
            from ..tower import journey
            goal = journey(self, snapshot, Goal)
            if goal:
                return goal
        if self.collection.get('contest'):
            from ..contest import journey
            goal = journey(self, snapshot, Goal)
            if goal:
                return goal
        if not snapshot.event('EVENT_GOT_A_POKEMON_FROM_ELM'):
            row = next(row for row in facts.rows(2, self.data.game, 'starter') if row['starter'] == self.starter)
            return self.story_step(snapshot, 'starter', f'Choose {self.starter.title()}', row)
        if not snapshot.event('EVENT_GOT_MYSTERY_EGG_FROM_MR_POKEMON'):
            return step('mystery_egg', 'Visit Mr. Pokémon')
        if not snapshot.event('EVENT_GAVE_MYSTERY_EGG_TO_ELM'):
            if not snapshot.event('EVENT_COP_IN_ELMS_LAB'):
                return step('officer', 'Tell the officer about the rival')
            return step('deliver_egg', 'Bring the mystery egg to Elm')
        if not snapshot.badges & 1:
            return step('zephyr', 'Challenge Falkner')
        # Flash lights the dark caves for viewers. It is taken only while the road is still in Violet City,
        # so a game already past it never walks back for it.
        if not snapshot.event('EVENT_GOT_HM05_FLASH') and not snapshot.event('EVENT_GOT_TOGEPI_EGG_FROM_ELMS_AIDE'):
            goal = step('flash', 'Receive Flash from Elder Li')
            if goal:
                return goal
        if not snapshot.event('EVENT_GOT_TOGEPI_EGG_FROM_ELMS_AIDE'):
            from ..quests import room_for_gift
            room = room_for_gift(self, snapshot, Goal)
            if room:
                return room
            return step('togepi', 'Receive Elm’s egg')
        if not snapshot.event('EVENT_CLEARED_SLOWPOKE_WELL'):
            if not snapshot.event('EVENT_AZALEA_TOWN_SLOWPOKETAIL_ROCKET'):
                return step('kurt', 'Help Kurt rescue the Slowpoke')
            return step('slowpoke', 'Drive Team Rocket out of the well')
        if not snapshot.badges & 2:
            return step('hive', 'Challenge Bugsy')
        if not snapshot.event('EVENT_HERDED_FARFETCHD'):
            if snapshot.farfetchd_position is not None:
                position = snapshot.farfetchd_position or 1
            else:
                forest = self.data.maps[self.data.map_ids['ILEX_FOREST']]
                position = next((int(obj['script'].removeprefix('FarfetchdPosition'))
                                 for obj in forest['objects'] if obj['script'].startswith('FarfetchdPosition')
                                 and not snapshot.event(obj['event'])), 1)
            # Where to stand to herd it on toward the charcoal maker from each of its places, in order.
            row = facts.row(2, self.data.game, 'farfetchd')
            points = row['points']
            x, y, face = points[position - 1] if 1 <= position <= len(points) else points[0]
            return self.stage(Goal(f'farfetchd_{position}', 'Return the lost Farfetch’d', row['map'], x, y, face))
        if not snapshot.event('EVENT_GOT_HM01_CUT'):
            return step('cut', 'Receive Cut from the charcoal maker')
        # Goldenrod's bike shop lends the Bicycle to anyone who agrees to ride it. A run that never
        # borrowed it goes back for it at any depth, on a walk that stays in Johto. Kanto and the League
        # rooms have none, and Silver Cave's one way out is Route 28 into Kanto. Without that walk the
        # step stood down again and again, or took turns with Red at the Kanto border.
        if not snapshot.event('EVENT_GOT_BICYCLE'):
            walk = self.nav.walk(snapshot, self.data.map_ids['GOLDENROD_BIKE_SHOP'])
            if walk is not None and {self.travel_region(snapshot)} | {
                    self.data.maps[edge[1]]['region'] for edge in walk} == {'johto'}:
                record = getattr(self, 'ladder_record', None)
                goal = self.story_on(snapshot, mem)
                if goal is not None and self.loan_waits(snapshot, goal, record):
                    return goal
                loan = step('bicycle', 'Borrow a Bicycle from the Goldenrod bike shop')
                if loan is None:
                    return goal
                # The rung's pick did not run, so the ladder's record says no rung ran and the next decision
                # is a hand-over again, so the loan goes on. The pick, ladder_rung, stays for the replay's rung
                # marks and the stall give-up.
                self.ladder_record = None
                return loan
        return self.story_on(snapshot, mem)

    def loan_waits(self, snapshot, goal, record):
        """Whether the Bicycle loan waits for ``goal``, the goal the story picks now. ``record`` is the
        ladder's record from before this decision, the rung the last decision picked, which a checkpoint keeps.

        The loan comes when the story's own walk reaches Goldenrod City. Before that the story goal goes
        first. From a Champion save in New Bark Town the loan went before Elm's ticket, and the run walked
        to Goldenrod and back for the ticket, then to Goldenrod again for the Radio Card. Past the story an
        activity that holds the collection runs on. A rung's goal runs on unless the ladder hands over: the
        pick is another rung than the last decision's, so the ballot already made the cut and the new rung
        has done no work, or nothing is picked, or the goal says it waits. On Gold post_game the loan cut a
        Max Elixir errand at Goldenrod, and the errand walked back to the store.
        """
        site = self.story_site(goal)
        if site == 'story':
            city, target = self.data.map_ids['GOLDENROD_CITY'], self.data.map_ids.get(goal.map_name)
            walk = None if target is None else self.nav.walk(snapshot, target)
            return walk is None or city not in {snapshot.map, *(edge[1] for edge in walk)}
        if site == 'holds':
            return True
        rung = getattr(self, 'ladder_rung', None)
        return rung is not None and rung == record and not goal.waits

    def story_on(self, snapshot, mem):
        """The story chain from Whitney's badge on, then the Kanto journey and the collection."""
        step = lambda key, title: self.story_step(snapshot, key, title)
        if not snapshot.badges & 4:
            if snapshot.event('EVENT_MADE_WHITNEY_CRY'):
                return step('whitney_cry', 'Give Whitney a moment')
            return step('plain', 'Challenge Whitney')
        if not snapshot.event('EVENT_GOT_SQUIRTBOTTLE'):
            if self.data.game == 'crystal':
                if not snapshot.event('EVENT_MET_FLORIA'):
                    return step('floria', 'Ask Floria about the moving tree')
                if not snapshot.event('EVENT_TALKED_TO_FLORIA_AT_FLOWER_SHOP'):
                    return step('floria_shop', 'Visit Floria at the flower shop')
            return step('squirtbottle', 'Borrow the SquirtBottle')
        # The tree also stands again after a fled battle or a walking return.
        if not snapshot.event('EVENT_FOUGHT_SUDOWOODO'):
            return step('sudowoodo', 'Investigate the moving tree')
        if not snapshot.event('EVENT_ROUTE_36_SUDOWOODO'):
            # The tree stands again after a fled battle or a walking return.
            goal = self.returned_encounter(snapshot, Goal, 'Sudowoodo')
            if goal is not None:
                return goal or step('sudowoodo', 'Investigate the moving tree')
        if self.data.game == 'crystal' and not snapshot.event('EVENT_RELEASED_THE_BEASTS'):
            if not snapshot.event('EVENT_HOLE_IN_BURNED_TOWER'):
                return step('burned_tower', 'Explore the Burned Tower')
            return step('beasts', 'Discover the tower’s sleeping Pokémon')
        if self.data.game == 'crystal' and not snapshot.event('EVENT_EUSINE_IN_BURNED_TOWER'):
            return step('eusine', 'Talk with Eusine after the beasts awaken')
        if not snapshot.event('EVENT_GOT_HM03_SURF'):
            # The Kimono Girls battle in any order.
            left = [name for name in ('NAOKO', 'SAYO', 'ZUKI', 'KUNI', 'MIKI')
                    if not snapshot.event(f'EVENT_BEAT_KIMONO_GIRL_{name}')]
            if left:
                return first(step(f'kimono_{name.lower()}', 'Challenge the Kimono Girls') for name in left)
            return step('surf', 'Receive Surf')
        if not snapshot.badges & 8:
            return step('fog', 'Challenge Morty')
        if not snapshot.event('EVENT_GOT_HM04_STRENGTH'):
            return step('strength', 'Receive Strength')
        partner = self.partner_goal(snapshot, 57)
        if partner:
            return partner
        if not snapshot.event('EVENT_JASMINE_EXPLAINED_AMPHYS_SICKNESS'):
            return step('amphy', 'Help Jasmine at the lighthouse')
        if not snapshot.event('EVENT_GOT_SECRETPOTION_FROM_PHARMACY'):
            return step('medicine', 'Get medicine for Amphy')
        if not snapshot.badges & 32:
            if snapshot.map == self.data.map_ids['CIANWOOD_GYM']:
                entry = self.data.maps[snapshot.map]
                live = {index: (x, y) for index, x, y in snapshot.objects}
                for point, stand, face in CIANWOOD_GYM_PUSHES:
                    index = next(i for i, obj in enumerate(entry['objects'], 1)
                                 if obj['sprite'] == 'SPRITE_BOULDER' and (obj['x'], obj['y']) == point)
                    if live.get(index, point) == point:
                        return self.stage(Goal(f'push_{point}', 'Move the gym boulders with Strength', 'CIANWOOD_GYM',
                                               *stand, face))
            return step('storm', 'Challenge Chuck')
        if not snapshot.event('EVENT_GOT_HM02_FLY'):
            return step('fly', 'Receive Fly from Chuck’s wife')
        if not snapshot.event('EVENT_JASMINE_RETURNED_TO_GYM'):
            return step('heal_amphy', 'Deliver Amphy’s medicine')
        if not snapshot.badges & 16:
            return step('mineral', 'Challenge Jasmine')
        if not snapshot.event('EVENT_LAKE_OF_RAGE_RED_GYARADOS'):
            return step('red_gyarados', 'Investigate the red Gyarados')
        if not snapshot.event('EVENT_DECIDED_TO_HELP_LANCE'):
            return step('lance', 'Help Lance investigate Team Rocket')
        if not snapshot.event('EVENT_UNCOVERED_STAIRCASE_IN_MAHOGANY_MART'):
            return step('hideout_entrance', 'Find Team Rocket’s hideout')
        if not snapshot.event('EVENT_CLEARED_ROCKET_HIDEOUT'):
            if not snapshot.event('EVENT_TURNED_OFF_SECURITY_CAMERAS'):
                return step('security', 'Disable the hideout security cameras')
            # The two passwords are learned in any order.
            left = [key for event, key in [('EVENT_LEARNED_SLOWPOKETAIL', 'password_one'),
                                           ('EVENT_LEARNED_RATICATE_TAIL', 'password_two')] if not snapshot.event(event)]
            if left:
                return first(step(key, 'Find the hideout passwords') for key in left)
            if not snapshot.event('EVENT_OPENED_DOOR_TO_GIOVANNIS_OFFICE'):
                return step('office_door', 'Open the executive’s office')
            if not snapshot.event('EVENT_BEAT_ROCKET_EXECUTIVEM_4'):
                return step('executive', 'Challenge the Rocket executive')
            if not snapshot.event('EVENT_LEARNED_HAIL_GIOVANNI'):
                return step('murkrow', 'Learn the transmitter password')
            if not snapshot.event('EVENT_OPENED_DOOR_TO_ROCKET_HIDEOUT_TRANSMITTER'):
                return step('transmitter_door', 'Open the transmitter room')
            # The three Electrode fall in any order.
            left = [number for number in range(1, 4)
                    if not snapshot.event(f'EVENT_TEAM_ROCKET_BASE_B2F_ELECTRODE_{number}')]
            if left:
                return first(step(f'electrode_{number}', 'Stop the radio transmitter') for number in left)
            return self.story_place('hideout_done', 'Finish helping Lance')
        if not snapshot.badges & 64:
            return step('glacier', 'Challenge Pryce')
        if not snapshot.event('EVENT_CLEARED_RADIO_TOWER'):
            if not snapshot.event('EVENT_BEAT_ROCKET_EXECUTIVEM_3'):
                return step('fake_director', 'Find the Radio Tower director')
            if not snapshot.event('EVENT_USED_BASEMENT_KEY'):
                return step('basement_key', 'Unlock the underground passage')
            if not snapshot.event('EVENT_RECEIVED_CARD_KEY'):
                if snapshot.map == self.data.map_ids['GOLDENROD_UNDERGROUND_WAREHOUSE']:
                    return step('card_key', 'Rescue the Radio Tower director')
                if (snapshot.map == self.data.map_ids['GOLDENROD_UNDERGROUND_SWITCH_ROOM_ENTRANCES']
                        and snapshot.x >= 20 and 7 <= snapshot.y < 14
                        and not snapshot.event('EVENT_EMERGENCY_SWITCH')):
                    return self.story_place('switch_room_exit', 'Open the underground emergency exit',
                                            'emergency_switch')
                for number in (3, 2, 1):
                    if not snapshot.event(f'EVENT_SWITCH_{number}'):
                        return step(f'switch_{number}', 'Open the underground shutters')
                return step('card_key', 'Rescue the Radio Tower director')
            if snapshot.map == self.data.map_ids['GOLDENROD_UNDERGROUND_WAREHOUSE']:
                return step('warehouse_exit', 'Leave the underground warehouse')
            if (snapshot.map == self.data.map_ids['GOLDENROD_UNDERGROUND_SWITCH_ROOM_ENTRANCES']
                    and snapshot.x >= 20 and 7 <= snapshot.y < 14 and not snapshot.event('EVENT_EMERGENCY_SWITCH')):
                return step('emergency_exit', 'Open the underground exit')
            if not snapshot.event('EVENT_USED_THE_CARD_KEY_IN_THE_RADIO_TOWER'):
                return step('card_key_slot', 'Open the Radio Tower shutter')
            return step('radio_tower', 'Free the Radio Tower')
        partner = self.partner_goal(snapshot, 250)
        if partner:
            return partner
        if not snapshot.event('EVENT_GOT_HM07_WATERFALL'):
            return step('waterfall', 'Find Waterfall in the Ice Path')
        for number, warp in ICE_PATH_HOLES:
            if not snapshot.event(f'EVENT_BOULDER_IN_ICE_PATH_{number}'):
                if snapshot.map != self.data.map_ids['ICE_PATH_B1F']:
                    return step('ice_boulders', 'Clear a route through the Ice Path')
                goal = self.boulder(snapshot, mem, 'ICE_PATH_B1F', f'EVENT_BOULDER_IN_ICE_PATH_{number}', warp)
                if goal:
                    return goal
        if snapshot.map == self.data.map_ids['BLACKTHORN_CITY']:
            self.completed.setdefault('ice_path', snapshot.frame)
        if ('ice_path' not in self.completed or not snapshot.event('EVENT_BEAT_CLAIR')
                and self.constant(snapshot).startswith('ICE_PATH_')):
            name = self.constant(snapshot)
            if name == 'ICE_PATH_B2F_MAHOGANY_SIDE':
                return step('ice_crossing', 'Cross the frozen cavern')
            if name == 'ICE_PATH_B3F':
                return step('ice_lower', 'Continue toward Blackthorn')
            if name == 'ICE_PATH_B2F_BLACKTHORN_SIDE':
                return step('ice_climb', 'Climb toward the Ice Path exit')
            if name == 'ICE_PATH_B1F' and snapshot.y > 20:
                return step('ice_exit_corridor', 'Find the Ice Path exit')
            if name == 'ICE_PATH_1F' and snapshot.x > 30 and snapshot.y >= 13:
                return step('blackthorn', 'Arrive in Blackthorn City')
            if name == 'ICE_PATH_1F':
                return self.story_place('ice_stairs', 'Reach the frozen cavern stairs')
            return step('ice_descent', 'Descend into the frozen cavern')
        if not snapshot.event('EVENT_BEAT_CLAIR'):
            for number, warp in BLACKTHORN_GYM_HOLES:
                if not snapshot.event(f'EVENT_BOULDER_IN_BLACKTHORN_GYM_{number}'):
                    if snapshot.map != self.data.map_ids['BLACKTHORN_GYM_2F']:
                        return step('gym_boulders', 'Prepare a route to Clair')
                    goal = self.boulder(snapshot, mem, 'BLACKTHORN_GYM_2F', f'EVENT_BOULDER_IN_BLACKTHORN_GYM_{number}', warp)
                    if goal:
                        return goal
            return step('clair', 'Challenge Clair')
        if not snapshot.badges & 128:
            if self.data.game == 'crystal':
                return step('rising', 'Complete the Dragon Master’s test')
            if not snapshot.event('EVENT_DRAGONS_DEN_B1F_DRAGON_FANG') and not standing_down(self, DRAGON_FANG_KEY):
                # The fang stays in its ball while the Items pocket is full, and the badge comes after it. With
                # nothing to put away the walk goes on, since the story never stops.
                goal = make_room(self, snapshot, self.data.items['DRAGON_FANG'], DRAGON_FANG_KEY)
                if goal:
                    return goal
            return step('rising', 'Find the Dragon Fang')
        partner = self.partner_goal(snapshot, 127)
        if partner:
            return partner
        if not snapshot.hall_of_fame_count:
            for name in ('WILL', 'KOGA', 'BRUNO', 'KAREN'):
                if not snapshot.event(f'EVENT_BEAT_ELITE_4_{name}'):
                    return step(f'league_{name.lower()}', f'Challenge {name.title()}')
            if not snapshot.event('EVENT_BEAT_CHAMPION_LANCE'):
                return step('league_lance', 'Challenge Champion Lance')
            return step('hall_of_fame', 'Enter the Hall of Fame')
        return kanto_journey(self, snapshot, mem, Goal)

    def boulder(self, snapshot, mem, map_name, event, warp):
        if self.resetting_puzzle == snapshot.map:
            return self.reset_puzzle_goal(map_name)
        entry = self.data.maps[snapshot.map]
        known = self.nav.objects.setdefault(snapshot.map, {})
        active = [(index, obj) for index, obj in enumerate(entry['objects'], 1)
                  if obj['sprite'] == 'SPRITE_BOULDER'
                  and not (obj['event'] in self.data.events and snapshot.event(obj['event']))]
        target = next((i for i, (_, obj) in enumerate(active) if obj['event'] == event), None)
        if target is None:
            return None
        positions = tuple(known.get(index, (obj['x'], obj['y'])) for index, obj in active)
        landing = entry['warps'][warp - 1]
        hole = (landing['x'], landing['y'])
        obstacles = tuple(known.get(index, (obj['x'], obj['y'])) for index, obj in enumerate(entry['objects'], 1)
                          if obj['sprite'] != 'SPRITE_BOULDER' and obj['kind'] != 'OBJECTTYPE_ITEMBALL'
                          and not (obj['event'] in self.data.events and snapshot.event(obj['event'])))
        key = (snapshot.map, positions, target, obstacles)
        if key not in self.puzzle_cache:
            grid = self.nav.collision(snapshot, mem.memory)
            plan = push_plan(grid, entry['width'], entry['height'], self.data.permissions,
                             (snapshot.x, snapshot.y), positions, target, hole, obstacles=obstacles)
            self.puzzle_cache[key] = plan
            predicted = list(positions)
            for offset, (stand, direction) in enumerate(plan or []):
                dx, dy = DIRS[direction]
                stone = (stand[0] + dx, stand[1] + dy)
                index = predicted.index(stone)
                predicted[index] = (stone[0] + dx, stone[1] + dy)
                self.puzzle_cache[(snapshot.map, tuple(predicted), target, obstacles)] = plan[offset + 1:]
        plan = self.puzzle_cache[key]
        if plan:
            stand, direction = plan[0]
            return self.stage(Goal(f'push_{event}', 'Push a boulder into the opening', map_name, *stand, direction))
        self.puzzle_cache.clear()
        self.resetting_puzzle = snapshot.map
        return self.reset_puzzle_goal(map_name)

    def reset_puzzle_goal(self, map_name):
        if map_name == 'ICE_PATH_B1F':
            return self.story_place('reset_ice', 'Reset the boulder arrangement')
        return self.story_place('reset_gym', 'Reset the boulder arrangement')

    def needed_move(self, snapshot):
        if self.partner_move is not None:
            if not any(not mon.egg and self.partner_move in self.data.species[mon.species]['machines'] for mon in snapshot.party):
                return self.partner_move
            self.partner_move = None
        return 127 if snapshot.badges & 128 else 250 if snapshot.badges & 64 else 57

    def partner_goal(self, snapshot, move, shore=None):
        """The goal that fetches a partner for ``move``, or None. ``shore`` is the move whose shore a fishing
        trip picks, the move the partner is wanted for so far by default."""
        if any(not mon.egg and move in self.data.species[mon.species]['machines'] for mon in snapshot.party):
            return None
        if self.no_room(snapshot):
            # A full team, every box full and no spare to release leave nowhere to put a team member
            # down, so a partner can be neither withdrawn nor caught. A trade that sends the partner
            # away can leave the run here; visiting the PC would only fail to deposit forever.
            return None
        candidates = [mon for mon in snapshot.stored if not mon.egg
                      and move in self.data.species[mon.species]['machines']]
        if len(snapshot.party) == 6 or candidates:
            return self.storage_goal(snapshot)
        if not snapshot.event('EVENT_GOT_GOOD_ROD'):
            return self.story_step(snapshot, 'good_rod', 'Get a fishing rod', facts.place(2, self.data.game, 'good_rod'))
        # Whirlpool opens the Dragon's Den after Clair and Waterfall the way to the League after the badge there.
        # Until then a trip with no ball and no way to get one lets the story go on.
        waits = {250: not snapshot.event('EVENT_BEAT_CLAIR') or snapshot.badges & 128,
                 127: not snapshot.badges & 128 or snapshot.hall_of_fame_count}.get(move)
        if waits and no_ball(self, snapshot, None) and not self.shop.restocks(self, snapshot, sell=True):
            return None
        return self.fishing(snapshot, shore)

    # Prompts where the adventure should answer YES at once, and prompts it must always decline. The bike
    # shop clerk lends the Bicycle only to a player who agrees to ride it around town.
    YES_PROMPTS = re.compile(r'HEAL|BICYCLE AND ADVER')
    NO_PROMPTS = re.compile(r'MONEY|SAVE|CALL|PHONE|REGISTER|NUMBER')
    NO_LIMIT = 3

    def unknown_yes_no(self, snapshot):
        """Decline YES or NO prompts the policy has no plan for, instead of mashing A into YES.

        Mom's savings and phone calls both ask YES or NO in the overworld. A prompt that
        keeps coming back after repeated refusals is one the story needs, so it gets a YES.
        """
        rows = snapshot.tiles
        yes = next((i for i, row in enumerate(rows[:12]) if menu_label(row) == 'YES'), None)
        if yes is None or yes + 1 >= 12 or menu_label(rows[yes + 1]) != 'NO' or '▶' not in rows[yes] + rows[yes + 1]:
            return None
        question = ' '.join(' '.join(rows[13:]).upper().split())
        if self.NO_PROMPTS.search(question):
            return 'b'
        if self.YES_PROMPTS.search(question):
            return None
        count = self.refusals.get(question, 0)
        if count >= self.NO_LIMIT:
            self.refusals.clear()
            return None
        if len(self.refusals) > 32:
            self.refusals.clear()
        self.refusals[question] = count + 1
        return 'b'

    def constant(self, snapshot):
        """Map constant, or an empty name before the game has loaded a real map."""
        return self.data.maps.get(snapshot.map, {}).get('constant', '')

    def travel_region(self, snapshot):
        name = self.constant(snapshot)
        if ((name == 'TOHJO_FALLS' and snapshot.x < 20 or name == 'ROUTE_27' and snapshot.x < 32)
                and not any(127 in mon.moves for mon in snapshot.party)):
            return self.data.maps[self.data.map_ids['NEW_BARK_TOWN']]['region']
        return self.data.maps[snapshot.map]['region']

    def returned_encounter(self, snapshot, Goal, name):
        """Prepare for a one-time encounter that came back: a storage goal, False to go now, None to wait."""
        if self.in_league(snapshot) or self.in_transmitter_room(snapshot):
            # The League rooms only lead forward, so finish the run before going back for it.
            return None
        if not snapshot.can_catch:
            if self.no_room(snapshot):
                return None
            goal = self.storage_goal(snapshot)
            return replace(goal, key='collection_box', label=f'Make room for {name}')
        master = self.data.items['MASTER_BALL']
        # The Master Ball stays reserved for legendaries, and a battle without a ball only knocks it out.
        return False if any(item != master and count for item, count in snapshot.pockets['balls']) else None
