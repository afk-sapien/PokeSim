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
    # The battle stance follows it (planning/stance.py): story, travel, train or hunt.
    kind: str = STORY
    # The goal waits on the clock and does no work, so the Bicycle loan may start.
    waits: bool = False
    # The species this goal goes out to catch. None for a setup step, whose trip names it, and a shiny session.
    species: int | None = None
    # The trip a setup step prepares. The step is priced as the trip, so no setup outranks it.
    trip: Goal | None = None
    # Who chooses the party's lead while the goal runs (battle.level_lead): 'roam', 'static', 'tower', 'train',
    # 'keep' (a PC errand that keeps the lead it found) or None for the default rule.
    lead: str | None = None
    # The line the pages show below the label. Empty when the label says it all. It may count time, so it is no part of
    # the answer a kept walk compares.
    reason: str = field(default='', compare=False)
    # A progress_events.Choice, for the Stats page alone. Play never reads it.
    choice: object = field(default=None, compare=False, repr=False)


# Version 1 kept the heal and shop errands in flat keys.
SAVE_VERSION = 2


@dataclass
class Saved:
    """The policy state a save keeps. A save with no version is version 1, and an unknown version reads as nothing.
    runtime/reload.py reads ``menu`` at the top level.

    ``progress`` is a copy of the monitor's tables and ``progress_clock`` the frame they count on, for a run that
    starts from the save with no tables, as a scenario replay does.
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
    # The rung the last decision picked, so the first decision after a load knows which rung is running.
    ladder_record: str | None = None
    # Whose turn it is after the story (turns.Turns).
    turns: dict = field(default_factory=dict)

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
