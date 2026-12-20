"""PC menu state and partner selection with explicit goals and protection data."""
from dataclasses import dataclass, field

from .menus import MenuDecision, select, tap
from .collection import Collection
from .progression import fly_free, spent_items
from .team import hunt_focus, release_rated, release_target, reserve_to_deposit
from . import league_rotation
from ..strategy_data import SPECIES


FIELD_MOVE_GOALS = {'party_cut': 15, 'party_fly': 19, 'party_surf': 57, 'party_strength': 70}


def field_partners(snapshot, goal_key):
    """(box, position, level) of each stored partner a field-move goal can withdraw. Fly takes only one
    it costs no battle move (progression.fly_free), as fly_goal asked for."""
    if goal_key == 'party_fly':
        return [(mon.box, mon.position, mon.level) for mon in snapshot.stored_details if fly_free(mon)]
    move = FIELD_MOVE_GOALS.get(goal_key)
    return [(box, None, level) for box, species, level, _ in snapshot.stored_pokemon
            if move in SPECIES.get(species, {}).get('hms', [])]

@dataclass
class StorageController:
    operation: str | None = None
    species: int | None = None
    destination: int | None = None
    # Slots whose release failed recently. The planner refreshes this before every PC decision.
    avoid: frozenset = frozenset()
    # Trainer ids of linked adventures (trade/partners.py), refreshed with ``avoid``.
    partners: frozenset = frozenset()
    # The (dex, DVs) of the party seen at this PC visit (pcvalue.VisitTeam), so a member deposited at
    # this visit is never released at it. The planner refreshes it every step.
    team: frozenset = frozenset()
    # The planner's own release ranking (snapshot -> (box, position) or None), so the menu takes the
    # Pokémon it chose with every input: League rewards, owner requests and the Favor setting.
    ranker: object = field(default=None, compare=False, repr=False)

    def _release(self, snapshot, project, preferences, collection):
        if self.ranker is not None:
            return self.ranker(snapshot)
        return self.release_target(snapshot, project, preferences, collection, self.avoid, self.partners,
                                   team=self.team)

    @staticmethod
    def release_target(snapshot, project, preferences, collection=None, avoid=(), partners=frozenset(),
                       rewards=frozenset(), requested=None, favor=None, team=frozenset()):
        """The Pokémon to let go as (box, position), lowest value first (pcvalue.py). ``avoid`` holds
        slots whose release just failed and ``team`` is as on the controller.

        The running project's family, a League rotation parent and a trade's give are stock, which holds
        a plan role for its best copies. Peer demand keeps the copies it asks for. ``partners`` are the
        linked adventures, ``rewards`` the League reward marks and ``requested`` the owner's release
        requests. An open DV hunt keeps its best copy (team.hunt_focus).
        """
        stock, roles, gifts, demand = StorageController.plan_inputs(project, collection, snapshot)
        return release_target(snapshot, stock, avoid, partners, gifts, preferences, demand, rewards, requested, roles, favor,
                              team, hunt_focus(project))

    @staticmethod
    def plan_inputs(project, collection=None, snapshot=None):
        """The stock species, role keys, gift species and copy demand the running plan gives a release.
        Stock maps each species to 'plan' or, for a trade's give, 'trade'. The copy each wanted in-game
        trade would hand over holds a role too (collection.trade_gives)."""
        project = project or {}
        stock = set(project.get('family', [project['parent']])) if project.get('method') in ('evolve', 'train') and project.get('parent') else set()
        if project.get('league_rotation') and not project.get('rotation_ready'):
            stock.add(project['parent'])
        stock = dict.fromkeys(stock, 'plan')
        if project.get('method') == 'trade':
            stock.setdefault(project['give'], 'trade')
        roles = {project['trainee_key']} if isinstance(project.get('trainee_key'), str) else set()
        if snapshot is not None and hasattr(collection, 'trade_gives'):
            roles |= collection.trade_gives(snapshot)
        return (stock, roles, collection.gift_species() if hasattr(collection, 'gift_species') else frozenset(),
                collection.demand() if collection else {})

    @staticmethod
    def rated(snapshot, project, preferences, collection=None, partners=frozenset(), rewards=frozenset(),
              requested=None, favor=None, extra=(), team=frozenset()):
        """Every Pokémon scored as release_target scores it, for the PC tab. ``extra`` adds rows."""
        stock, roles, gifts, demand = StorageController.plan_inputs(project, collection, snapshot)
        return release_rated(snapshot, preferences, roles, stock, partners, gifts, rewards, requested, demand, favor,
                             extra, team, hunt_focus(project))

    @staticmethod
    def field_move_box(snapshot, goal_key):
        """Box holding the strongest stored partner for a field move, preferring the open box."""
        boxes = [(box == snapshot.active_box, level, box) for box, _, level in field_partners(snapshot, goal_key)]
        return max(boxes)[2] if goal_key in FIELD_MOVE_GOALS and boxes else None

    @staticmethod
    def withdrawal(snapshot, project, collection):
        """Where the Pokémon a collection or League goal withdraws next sits, as (box, position), or None when
        no box holds it. The withdraw itself (target) and the open box's owner (withdraw_box) both read this."""
        if project.get('trainee_key'):
            matches = [mon for mon in Collection.partner_matches(snapshot, project) if 'party_index' not in mon]
            return (matches[0]['box'], matches[0]['position']) if len(matches) == 1 else None
        if project.get('method') == 'trade':
            partner = collection.trade_candidate(snapshot, project) if collection else None
            return (partner['box'], partner['position']) if partner and partner.get('box') is not None else None
        position = next((i for i, (species, _) in enumerate(snapshot.boxed_pokemon) if species == project['parent']),
                        None)
        return None if position is None else (snapshot.active_box, position)

    def withdraw_box(self, snapshot, goal_key, project, collection=None):
        """The box holding the Pokémon the running goal's next PC move withdraws, the open box included, or
        None when that move withdraws nothing.

        The goal owns the open box while this names one, and no make-room switch runs (strategic.py). A switch
        would open a roomier box, the goal would open its own again, and the two would trade the open box.
        """
        if len(snapshot.party) >= 6:
            return None
        if day_care(goal_key, project):
            move = Collection.day_care_move(snapshot, project)
            return move[1]['box'] if isinstance(move, tuple) and move[0] == 'withdraw' else None
        if goal_key in ('party_collection', 'party_league'):
            spot = self.withdrawal(snapshot, project, collection) if project else None
            return spot[0] if spot else None
        if goal_key in FIELD_MOVE_GOALS:
            return self.field_move_box(snapshot, goal_key)
        if goal_key == 'party_upgrade' and any(species == self.species for species, _ in snapshot.boxed_pokemon):
            return snapshot.active_box
        return None

    def target(self, snapshot, goal_key, project, preferences, collection=None):
        if goal_key == 'party_release':
            release = self._release(snapshot, project, preferences, collection)
            return release[1] if release and release[0] == snapshot.active_box else None
        if self.operation == 'deposit':
            if len(snapshot.party) < 6 or snapshot.box_full:
                return None
            project = project or {}
            if goal_key == 'party_league':
                return league_rotation.deposit_target(snapshot, preferences, collection.league_appearances)
            if goal_key == 'party_collection' and project.get('method') == 'trade':
                return collection.trade_deposit_target(snapshot, project) if collection else None
            return reserve_to_deposit(snapshot, prefer_completed=goal_key == 'party_collection'
                                      and project.get('method') == 'train')
        if goal_key == 'party_collection_space':
            return None
        if goal_key in ('party_collection', 'party_league') and project:
            spot = self.withdrawal(snapshot, project, collection)
            return spot[1] if spot and spot[0] == snapshot.active_box and len(snapshot.party) < 6 else None
        if goal_key == 'party_fly':
            candidates = [(level, position) for box, position, level in field_partners(snapshot, goal_key)
                          if box == snapshot.active_box]
            return max(candidates)[1] if candidates and len(snapshot.party) < 6 else None
        move = FIELD_MOVE_GOALS.get(goal_key)
        candidates = [(level, i) for i, (species, level) in enumerate(snapshot.boxed_pokemon)
                      if (species == self.species if goal_key == 'party_upgrade'
                          else move in SPECIES.get(species, {}).get('hms', []))]
        return max(candidates)[1] if candidates and len(snapshot.party) < 6 else None

    def confirmation(self, snapshot, screen, text, goal_key, project, preferences, context, collection=None):
        if 'GONE FOREVER' in text or 'RELEASED' in text or 'BYE BYE' in text:
            # Releases run as Core shortcuts, which answer their own prompt. Any other is refused.
            return MenuDecision(select(screen, 1))
        if context == 'pc' and goal_key.startswith('party_'):
            return MenuDecision(select(screen, 0), 'Confirm the storage prompt')
        return None

    def box_target(self, snapshot, goal_key, project, preferences, collection=None):
        """The box a storage goal wants as the current box, or None."""
        if goal_key == 'party_release':
            release = self._release(snapshot, project, preferences, collection)
            return release[0] if release else None
        if goal_key == 'party_box':
            return snapshot.next_free_box
        if goal_key in FIELD_MOVE_GOALS:
            return self.field_move_box(snapshot, goal_key)
        if day_care(goal_key, project):
            return day_care_box(snapshot, Collection.day_care_move(snapshot, project))
        return project.get('box') if goal_key in ('party_collection', 'party_league') and project else None

    @staticmethod
    def change_box(screen, box, reason):
        """Change boxes with the Core shortcut. CHANGE BOX is opened by hand if Core refuses."""
        if box is None:
            return MenuDecision(select(screen, 3), reason)
        return MenuDecision(select(screen, 3), reason, request=('change_box', box))

    def step(self, snapshot, screen, kind, goal_key, project, preferences, collection=None):
        if kind == 'pc_root':
            spent = spent_items(snapshot) if goal_key == 'bag_room' else ()
            if spent:
                return MenuDecision(tap('b'), 'Store a key item whose use is over to make room in the bag',
                                    request=('deposit_item', spent[0]))
            return MenuDecision(select(screen, 0) if goal_key.startswith('party_') else tap('b'))
        if kind == 'change_box':
            target = self.box_target(snapshot, goal_key, project, preferences, collection)
            return MenuDecision(tap('b') if target is None or target == snapshot.active_box else select(screen, target),
                                'Select a storage box with room for new catches')
        if kind == 'pc':
            if not goal_key.startswith('party_') or screen.cursor and screen.cursor[0] == 10:
                return MenuDecision(tap('b'))
            if goal_key == 'party_release':
                release = self._release(snapshot, project, preferences, collection)
                if release is None:
                    return MenuDecision(tap('b'))
                if release[0] != snapshot.active_box:
                    return self.change_box(screen, release[0], 'Open the box holding the spare duplicate')
                return MenuDecision(tap('b'), 'Let a spare duplicate go, keeping one of every species',
                                    request=('release', release[1]))
            if day_care(goal_key, project):
                return self.day_care_step(snapshot, screen, project)
            if goal_key == 'party_box' or (goal_key in ('party_collection', 'party_league') and len(snapshot.party) < 6
                                           and project and project.get('box') != snapshot.active_box):
                return self.change_box(screen, self.box_target(snapshot, goal_key, project, preferences, collection),
                                       'Change the active storage box without releasing any Pokémon')
            if (goal_key in FIELD_MOVE_GOALS and len(snapshot.party) < 6
                    and self.field_move_box(snapshot, goal_key) not in (None, snapshot.active_box)):
                return self.change_box(screen, self.field_move_box(snapshot, goal_key),
                                       'Open the box holding a partner that can learn the field move')
            self.operation = 'deposit' if len(snapshot.party) >= 6 else 'withdraw'
            target = self.target(snapshot, goal_key, project, preferences, collection)
            if target is None:
                return MenuDecision(tap('b'))
            return MenuDecision(tap('b'), 'Deposit a reserve Pokémon' if self.operation == 'deposit'
                                else 'Withdraw a stored partner', request=(self.operation, target))
        raise ValueError(f'Unsupported PC menu: {kind}')

    def day_care_step(self, snapshot, screen, project):
        """The PC move of the Day Care errand ``project`` (Collection.day_care_move), after opening its box."""
        move = Collection.day_care_move(snapshot, project)
        if not isinstance(move, tuple) or move[0] not in ('deposit', 'withdraw'):
            return MenuDecision(tap('b'))
        box = day_care_box(snapshot, move)
        if box is not None:
            return self.change_box(screen, box, 'Open the box the Day Care errand needs')
        self.operation = move[0]
        if move[0] == 'deposit':
            if snapshot.box_full:
                return MenuDecision(tap('b'))
            return MenuDecision(tap('b'), 'Box a Pokémon for the Day Care errand', request=('deposit', move[1]))
        return MenuDecision(tap('b'), 'Withdraw a Pokémon for the Day Care errand',
                            request=('withdraw', move[1]['position']))


def day_care(goal_key, project):
    """Whether ``goal_key`` is a PC visit of a Day Care errand."""
    return goal_key == 'party_collection' and bool(project) and project.get('method') == 'day_care'


def day_care_box(snapshot, move):
    """The box a Day Care errand's PC ``move`` needs open: one with room for a deposit, or the box of the
    Pokémon to withdraw. None when the open box serves."""
    if not isinstance(move, tuple):
        return None
    if move[0] == 'deposit' and snapshot.box_full:
        return snapshot.next_free_box
    if move[0] == 'withdraw' and move[1]['box'] != snapshot.active_box:
        return move[1]['box']
    return None
