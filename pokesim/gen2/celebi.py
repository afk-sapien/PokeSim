"""Optional GS Ball distribution followed by Crystal's original Celebi quest."""
from dataclasses import replace
import io
import time

from .. import config
from ..runtime import trace
from ..runtime.reward_delivery import BARRIER, PENDING, recover_storage, write_result
from ..state import journal, kv
from .release import full
from pokecore.gen2.ram import Memory, read_snapshot
from pokecore.gen2.resets import GS_BALL, set_gs_ball

CLAIM = 'gen2-gs-ball-distribution-v1'


def activate(emu):
    if (emu.data.game != 'crystal' or not getattr(config, 'CELEBI_EVENT', False)
            or emu.store.read(CLAIM) or emu.paused or emu.manual_mode or emu.preparation
            or emu.store.read('trade_hold') or emu.policy.collection.get('tower')):
        return None
    before = read_snapshot(emu.pb.memory, emu.data, emu.frame)
    mem = Memory(emu.pb.memory, emu.data)
    if (not before.hall_of_fame_count or before.in_battle or mem.byte('wScriptRunning')
            or '┌' in before.tiles[12] or emu.policy.menu):
        return None
    # A save from before a restart can hold the flag with the ball still waiting in Goldenrod.
    if (before.event('EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER') or 251 in before.owned
            or mem.byte('sGSBallFlag') == GS_BALL):
        emu.store.set(CLAIM, 'already_available')
        return None
    source = emu._autosave()
    if source is None:
        return None
    metadata = emu.store.checkpoint_metadata(source)
    from .rewards import clone_emulator
    clone = clone_emulator(emu)
    try:
        set_gs_ball(clone.memory, emu.data)
        if read_snapshot(clone.memory, emu.data, emu.frame) != before:
            raise ValueError('GS Ball distribution changed unrelated adventure state')
        stream = io.BytesIO()
        clone.save_state(stream)
        raw = stream.getvalue()
    finally:
        clone.stop(save=False)
    record = write_result(emu.store, raw, metadata, phase='committed', decision='COMMIT', kind='gs_ball_event')
    with emu.store.durable() as db:
        for key, value in ((CLAIM, record['id']), (PENDING, record), (BARRIER, record['id'])):
            kv.put(db, key, value)
        journal.add(db, time.time(), 'milestone', 'Custom GS Ball distribution unlocked',
                    'Visit Goldenrod Pokémon Center to begin Crystal’s original Celebi quest.', 1, 4, before.map_name)
    try:
        with trace.reason(emu, 'gift'):
            emu._load_state_file(recover_storage(emu.store))
    except BaseException:
        emu.fatal_error = 'A committed GS Ball event needs recovery. Restart this adventure.'
        raise
    return record


def journey(policy, snapshot, Goal, returned=frozenset()):
    if policy.data.game != 'crystal' or 251 in snapshot.owned and 251 not in returned:
        return None
    mem = Memory(policy.memory, policy.data)
    if not snapshot.event('EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER'):
        if mem.byte('sGSBallFlag') != 0x0b:
            return None
        y = 6 if snapshot.map == policy.data.map_ids['GOLDENROD_POKECENTER_1F'] and (snapshot.x, snapshot.y) == (3, 7) else 7
        return Goal('celebi_delivery', 'Receive the GS Ball in Goldenrod', 'GOLDENROD_POKECENTER_1F', 3, y)
    if snapshot.event('EVENT_FOREST_IS_RESTLESS'):
        if policy.data.items['GS_BALL'] not in dict(snapshot.items):
            return Goal('celebi_kurt_returns', 'Meet Kurt outside his house', 'AZALEA_TOWN', 9, 6)
        if full(policy, snapshot, 251 not in snapshot.owned):
            return None
        if not snapshot.can_catch:
            goal = policy.storage_goal(snapshot)
            return replace(goal, key='collection_box', label='Make room for Celebi')
        return Goal('legend_celebi', 'Bring the GS Ball to the Ilex Forest shrine', 'ILEX_FOREST', 8, 23, 'up',
                    species=251)
    if snapshot.event('EVENT_CAN_GIVE_GS_BALL_TO_KURT'):
        if snapshot.event('EVENT_GAVE_GS_BALL_TO_KURT') and mem.byte('wDailyFlags1') & 1:
            return None
        return policy.person(snapshot, 'celebi_kurt', 'Ask Kurt to examine the GS Ball', 'KURTS_HOUSE', 'Kurt1')
    return None
