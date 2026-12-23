"""Goals and the saved state of the Generation II policy."""
from __future__ import annotations

from dataclasses import dataclass, field, fields

from ...planning.stance import STORY

STUCK_WAITS = 40  # consecutive 24-frame waits (about 16 seconds of game time) before reporting a blocked objective


@dataclass(frozen=True)
class Goal:
    key: str
    label: str
    map_name: str
    x: int
    y: int
    face: str | None = None
    # The goal kind the battle stance follows (planning/stance.py): story, travel, train or hunt.
    kind: str = STORY
    # The goal waits on the clock or the game and does no work, so the Bicycle loan may start while it waits
    # (policy/story.py, loan_waits).
    waits: bool = False
    # The species this goal goes out to catch. It decides which balls the goal may throw (ledger.empty_hunt)
    # and names its menu tasks (invariants.menu_task). None for any other goal, for a setup step, whose trip
    # names it, and for a shiny session, which takes any species.
    species: int | None = None
    # The trip a setup step prepares, such as the sleeper's lead swap before a legendary trip. The collection
    # offers the step under the trip's key and prices it as the trip (collection.Rungs.offer), so no setup
    # outranks the trip it prepares. None for any other goal.
    trip: Goal | None = None
    # Who chooses the party's lead while the goal runs (battle.level_lead): 'roam' (a roaming beast's search
    # and its setups), 'static' (a static legendary's trip and its steps), 'tower' (the Bell Tower or Lugia
    # trip), 'train' (a training walk, the trainee or its partner), 'best' (training that waits on the best
    # fighter's level) or 'keep' (a PC errand that moves the party and keeps the lead it found). None is
    # the default rule: the shareless trainee, then the strongest member by level.
    lead: str | None = None
    # What a training walk trains (progress_events.Choice), for the Stats page alone. Play never reads it, so
    # two goals that differ only here are equal.
    choice: object = field(default=None, compare=False, repr=False)


# The version Policy.state_dict writes. Version 1 kept the heal and shop errands in flat keys.
SAVE_VERSION = 2


@dataclass
class Saved:
    """The policy state a save keeps, written under ``SAVE_VERSION``.

    Each errand keeps its own state under ``errands`` by its key. A save from before the version was
    written is version 1, whose flat ``healing_map``, ``shopping`` and ``shop_location`` keys read as
    the heal and shop errands' state. A version this build does not know reads as nothing. Other
    readers find the ``menu`` (runtime/reload.py) and the ``collection`` (trade/pair.py) at the top.

    ``progress`` is a copy of the monitor's tables and ``progress_clock`` the frame they count on, so a
    run that starts from the save with no tables, as a scenario replay does, waits out the stand-downs
    the save was still waiting on. A save from before them loads with no waits, as it did.
    """
    starter: str | None = None
    rng: object = None
    completed: dict = field(default_factory=dict)
    collection: dict = field(default_factory=lambda: {'target': None})
    demand: dict = field(default_factory=dict)
    decisions: int = 0
    naming: dict = field(default_factory=dict)
    learning: bool = False
    partner_move: object = None
    menu: dict | None = None
    errands: dict = field(default_factory=dict)
    interaction: object = None
    resetting_puzzle: object = None
    objects: dict = field(default_factory=dict)
    progress: dict = field(default_factory=dict)
    progress_clock: int | None = None
    # The ladder's record, the rung the last decision picked, so the first decision after a load knows which
    # rung is running: another rung still pays to cut into it, and the Bicycle loan sees no hand-over. The
    # pick itself, ladder_rung, is not saved. Older saves read none.
    ladder_record: str | None = None

    def to_dict(self):
        return {'version': SAVE_VERSION, **{entry.name: getattr(self, entry.name) for entry in fields(self)}}

    @classmethod
    def read(cls, state):
        version = state.get('version', 1)
        if version == 1:
            errands = {'heal': {'map': state.get('healing_map')},
                       'shop': {'purchase': state.get('shopping'), 'location': state.get('shop_location')}}
        elif version == SAVE_VERSION:
            errands = state.get('errands', {})
        else:
            return None
        return cls(errands=errands, **{entry.name: state[entry.name] for entry in fields(cls)
                                       if entry.name != 'errands' and entry.name in state})
