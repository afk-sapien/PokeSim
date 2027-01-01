from collections import defaultdict

import pytest

from pokecore.gen2 import memory_map, state


class BankedMemory:
    def __init__(self, version):
        self.banks = defaultdict(lambda: bytearray(65536))
        self.symbols = memory_map.symbols(version)

    def __getitem__(self, key):
        bank, address = key if isinstance(key, tuple) else (0, key)
        return self.banks[bank][address]

    def put(self, name, data, offset=0):
        bank, address = self.symbols[name]
        self.banks[bank][address + offset:address + offset + len(data)] = bytes(data)


def text(value):
    return bytes(0x80 + ord(c) - ord('A') for c in value) + b'\x50'


def struct(species, level, *, party=True, item=0, dvs=(0xAA, 0xAA), pokerus=0, caught=(0, 0), friendship=70):
    raw = bytearray(48 if party else 32)
    raw[0], raw[1], raw[2:6] = species, item, bytes((33, 45, 0, 0))
    raw[6:8] = (12345).to_bytes(2, 'big')
    raw[8:11] = (level ** 3).to_bytes(3, 'big')
    raw[11:13] = (500).to_bytes(2, 'big')
    raw[21], raw[22] = dvs
    raw[23:27] = bytes((35 | 0x40, 40, 0, 0))
    raw[27], raw[28] = friendship, pokerus
    raw[29], raw[30] = caught
    raw[31] = level
    if party:
        raw[32], raw[34:36] = 0, (20).to_bytes(2, 'big')
        raw[36:48] = b''.join(value.to_bytes(2, 'big') for value in (21, 11, 12, 13, 14, 15))
    return bytes(raw)


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_party_and_boxes(version):
    memory = BankedMemory(version)
    memory.put('wPartyCount', [2])
    memory.put('wPartySpecies', [152, 0xFD, 0xFF])
    memory.put('wPartyMons', struct(152, 5, item=7, pokerus=0x23, caught=(0x85, 0x83))
               + struct(175, 1, dvs=(0x12, 0x34), friendship=10))
    memory.put('wPartyMonNicknames', text('CHIKO').ljust(11, b'\x50') + text('EGG').ljust(11, b'\x50'))
    memory.put('wPartyMonOTs', text('KRIS').ljust(22, b'\x50'))
    party = state.read_party_structs(memory, version)
    first, egg = party
    assert first['species'] == 152 and first['level'] == 5 and first['held_item'] == 7
    assert first['nickname'] == 'CHIKO' and first['ot_name'] == 'KRIS' and first['trainer_id'] == 12345
    assert first['shiny'] and first['dvs'] == (0, 10, 10, 10, 10) and first['stat_exp'][0] == 500
    assert first['pp'] == (35, 40, 0, 0) and first['pp_ups'] == (1, 0, 0, 0)
    assert first['pokerus'] == {'strain': 2, 'days': 3, 'infected': True, 'cured': False}
    assert first['hp'] == 20 and first['stats'] == (21, 11, 12, 13, 14, 15)
    if version == 'crystal':
        assert first['caught'] == {'time': 'day', 'level': 5, 'trainer_gender': 'Female', 'location': 3}
    else:
        assert first['caught'] is None
    assert egg['egg'] and egg['egg_cycles'] == 10 and not egg['shiny'] and egg['dvs'] == (10, 1, 2, 3, 4)

    memory.put('wCurBox', [3])
    box = bytearray(1102)
    box[0], box[1:3] = 1, bytes((19, 0xFF))
    box[22:54] = struct(19, 9, party=False)
    box[22 + 32 * 20:22 + 32 * 20 + 6] = text('GOLD')
    box[22 + 43 * 20:22 + 43 * 20 + 6] = text('RAT')
    memory.put('sBox', box)
    memory.put('sBox1', [4])
    (rat,) = state.read_box_structs(memory, version)
    assert rat['species'] == 19 and rat['nickname'] == 'RAT' and rat['ot_name'] == 'GOLD' and 'hp' not in rat
    assert [mon['species'] for mon in state.read_box_structs(memory, version, 0)] == [0] * 4
    assert state.read_box_counts(memory, version) == ((4, 0, 0, 1) + (0,) * 10, 3)
    with pytest.raises(ValueError):
        state.read_box_structs(memory, version, 14)
    with pytest.raises(ValueError):
        state.decode_struct(b'\x00' * 31, version)


@pytest.mark.parametrize('version', ['gold', 'crystal'])
def test_items_player_dex_clock_daycare(version):
    memory = BankedMemory(version)
    memory.put('wNumItems', [2, 18, 3, 0x20, 1, 0xFF])
    memory.put('wNumBalls', [1, 5, 10, 0xFF])
    memory.put('wNumKeyItems', [2, 7, 9, 0xFF])
    memory.put('wNumPCItems', [1, 18, 99, 0xFF])
    memory.put('wTMsHMs', [1] + [0] * 55 + [1])
    items = state.read_items(memory, version)
    assert items['items'] == ((18, 3), (0x20, 1)) and items['balls'] == ((5, 10),)
    assert items['key'] == ((7, 1), (9, 1)) and items['pc'] == ((18, 99),)
    assert items['tms_hms'][0] == 1 and items['tms_hms'][56] == 1 and len(items['tms_hms']) == 57

    memory.put('wPlayerName', text('KRIS'))
    memory.put('wRivalName', text('SILVER'))
    memory.put('wPlayerID', (54321).to_bytes(2, 'big'))
    memory.put('wJohtoBadges', [0b101])
    memory.put('wKantoBadges', [0b1])
    memory.put('wMoney', (123456).to_bytes(3, 'big'))
    memory.put('wMomsMoney', (2000).to_bytes(3, 'big'))
    memory.put('wCoins', (99).to_bytes(2, 'big'))
    memory.put('wMapGroup', [24])
    memory.put('wMapNumber', [4])
    memory.put('wXCoord', [3])
    memory.put('wYCoord', [7])
    memory.put('wPlayerDirection', [4])
    memory.put('wPlayerState', [1])
    memory.put('wGameTimeHours', (12).to_bytes(2, 'big'))
    memory.put('wGameTimeMinutes', [34])
    if version == 'crystal':
        memory.put('wPlayerGender', [1])
    player = state.read_player(memory, version)
    assert player['name'] == 'KRIS' and player['rival_name'] == 'SILVER' and player['trainer_id'] == 54321
    assert player['gender'] == ('Female' if version == 'crystal' else 'Male')
    assert player['badges'] == ['Zephyr', 'Plain', 'Boulder'] and player['money'] == 123456
    assert player['moms_money'] == 2000 and player['coins'] == 99
    assert player['map'] == 24 * 256 + 4 and (player['x'], player['y']) == (3, 7)
    assert player['facing'] == 'up' and player['state'] == 'bike' and player['playtime'] == (12, 34, 0)

    memory.put('wPokedexSeen', [0b11] + [0] * 30 + [0x04])
    memory.put('wPokedexCaught', [0b10])
    memory.put('wUnownDex', [1, 5, 0])
    dex = state.read_pokedex(memory, version)
    assert dex == {'seen': frozenset({1, 2, 251}), 'caught': frozenset({2}), 'unown': (1, 5)}

    memory.put('wCurDay', [9])
    memory.put('hHours', [13])
    memory.put('hMinutes', [5])
    memory.put('wTimeOfDay', [1])
    memory.put('wStartDay', [2])
    memory.put('wDST', [0x80])
    clock = state.read_clock(memory, version)
    assert state.clock_hour(memory, version) == 13
    assert clock['weekday'] == 'Tuesday' and clock['hours'] == 13 and clock['minutes'] == 5
    assert clock['time_of_day'] == 'day' and clock['start']['day'] == 2 and clock['daylight_saving']

    memory.put('wCurItem', [159])
    memory.put('wDailyFlags1', [0b10])
    assert state.current_item(memory, version) == 159 and not state.kurt_works(memory, version)
    memory.put('wDailyFlags1', [0b11])
    assert state.kurt_works(memory, version)

    memory.put('wDayCareMan', [1 | 64 | 32])
    memory.put('wBreedMon1', struct(133, 20, party=False))
    memory.put('wBreedMon1Nickname', text('EEVEE'))
    memory.put('wEggMon', struct(133, 5, party=False, friendship=20))
    memory.put('wStepsToEgg', [180])
    daycare = state.read_daycare(memory, version)
    assert daycare['parents'][0]['nickname'] == 'EEVEE' and daycare['parents'][1] is None
    assert daycare['egg_ready'] and daycare['compatible'] and daycare['steps_to_egg'] == 180
    assert daycare['egg']['egg'] and daycare['egg']['egg_cycles'] == 20

    memory.put('wRoamMon1', [243, 40, 10, 2, 150])
    assert state.read_roamers(memory, version) == ({'species': 243, 'level': 40, 'map': 10 * 256 + 2, 'hp': 150},)


@pytest.mark.parametrize('version', ['gold', 'silver'])
def test_gold_and_silver_have_one_map_and_one_fish_that_swarm(version):
    memory = BankedMemory(version)
    assert state.read_swarms(memory, version) == ()
    memory.put('wSwarmMapGroup', [10, 2])
    assert state.read_swarms(memory, version) == (10 * 256 + 2,)
    memory.put('wFishingSwarmFlag', [2])
    assert state.read_swarms(memory, version) == (10 * 256 + 2, 'remoraid')


@pytest.mark.parametrize('version', ['gold', 'crystal'])
def test_the_park_balls_left_are_read(version):
    memory = BankedMemory(version)
    memory.put('wParkBallsRemaining', [17])
    assert state.park_balls(state.memory_reader(memory, version)) == 17


def test_a_swarm_in_crystal_ends_with_its_flag():
    memory = BankedMemory('crystal')
    memory.put('wDunsparceMapGroup', [3, 78])
    memory.put('wYanmaMapGroup', [10, 2])
    memory.put('wFishingSwarmFlag', [1])
    assert state.read_swarms(memory, 'crystal') == ()
    memory.put('wSwarmFlags', [0b1100])
    memory.put('wDailyFlags1', [0b100])
    assert state.read_swarms(memory, 'crystal') == (3 * 256 + 78, 10 * 256 + 2, 'qwilfish')


def test_the_password_of_the_radio_show_is_one_of_three_words():
    memory = BankedMemory('crystal')
    assert state.read_buena(memory) == {'points': 0, 'word': 0, 'heard': False, 'played': False}
    memory.put('wBlueCardBalance', [29])
    memory.put('wBuenasPassword', [0xA2])
    memory.put('wDailyFlags2', [0x80])
    memory.put('wSwarmFlags', [1])
    assert state.read_buena(memory) == {'points': 29, 'word': 2, 'heard': True, 'played': True}


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_named_dvs(version):
    memory = BankedMemory(version)
    memory.put('wPartyMons', struct(155, 5) + struct(16, 3, dvs=(0x12, 0x34)))
    memory.put('sBox', struct(19, 4, party=False, dvs=(0x56, 0x78)), offset=22)
    memory.put('wCurPartyMon', [1])
    mem = state.memory_reader(memory, version)
    named = []
    for source in range(5):
        memory.put('wMonType', [source])
        named.append(state.named_dvs(mem))
    assert named == [b'\x12\x34', None, b'\x56\x78', None, None]
    memory.put('wMonType', [0])
    memory.put('wCurPartyMon', [6])
    assert state.named_dvs(mem) is None


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_the_move_a_learn_prompt_offers(version):
    memory = BankedMemory(version)
    memory.put('wPutativeTMHMMove', [172])
    assert state.new_move(state.memory_reader(memory, version)) == 172


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
@pytest.mark.parametrize('result, won', [(0, True), (1, False), (2, False), (0x80, True), (0x81, False)])
def test_who_won_the_battle(version, result, won):
    memory = BankedMemory(version)
    memory.put('wBattleResult', [result])
    assert state.battle_won(state.memory_reader(memory, version)) is won


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_walking(version):
    memory = BankedMemory(version)
    memory.put('wPartyCount', [2])
    memory.put('wPartyMons', struct(155, 5) + struct(16, 3))
    memory.put('wPartyMons', (7).to_bytes(2, 'big'), offset=48 + 34)
    memory.put('wMapGroup', [24])
    memory.put('wMapNumber', [3])
    memory.put('wXCoord', [9])
    memory.put('wYCoord', [28])
    assert state.walking(memory, version) == state.Walking(24 * 256 + 3, 9, 28, 0, False, (20, 7), frozenset())
    # Slot 1 steps from (11, 30) to (12, 30). Slot 2 is invisible, slot 3 is an effect the game spawned
    # with no map object, and the player's own slot 0 is not a person.
    person = bytearray(40)
    person[0], person[1], person[16:20] = 5, 2, bytes([16, 34, 15, 34])
    hidden = bytearray(person)
    hidden[4] = 1
    effect = bytearray(40)
    effect[0], effect[1], effect[4], effect[16:20] = 0xFF, 0xFF, 0x8E, bytes([14, 33, 14, 33])
    memory.put('wObjectStructs', bytes([1] + [0] * 15 + [13, 32, 13, 32]))
    memory.put('wObjectStructs', person, offset=40)
    memory.put('wObjectStructs', hidden, offset=80)
    memory.put('wObjectStructs', effect, offset=120)
    assert state.walking(memory, version).people == {(12, 30), (11, 30)}
    memory.put('wScriptRunning', [9])
    assert state.walking(memory, version).script
    memory.put('wScriptRunning', [0])
    memory.put('wScriptFlags', [0b100])
    memory.put('wBattleMode', [1])
    now = state.walking(memory, version)
    assert now.script and now.battle == 1


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_sliding(version):
    memory = BankedMemory(version)
    assert not state.sliding(memory, version)
    # Mid-slide right and left on Silver's Ice Path B2F, then the game's $f0, which is no step.
    for value, under_way in ((0x83, True), (0x82, True), (0xF0, False), (0, False)):
        memory.put('wPlayerTurningDirection', [value])
        assert state.sliding(memory, version) is under_way


# (state that holds the player without a wall, symbol, the byte that sets it). A script that waits on a
# trainer's walk clears wScriptFlags bit 2 and keeps the player event in wScriptRunning.
HOLDS = [
    ('a script runs', 'wScriptFlags', 0b100),
    ('a script waits', 'wScriptRunning', 1),
]


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
@pytest.mark.parametrize('name, symbol, value', HOLDS, ids=[row[0] for row in HOLDS])
def test_movement_ignored_names_each_hold(version, name, symbol, value):
    memory = BankedMemory(version)
    assert state.movement_ignored(memory, version) is None
    memory.put(symbol, [value])
    assert state.movement_ignored(memory, version) == name


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_movement_ignored_leaves_out_flags_that_hold_nothing(version):
    memory = BankedMemory(version)
    # wScriptFlags bit 0 (unused) and bit 3 (a deferred script not yet started).
    memory.put('wScriptFlags', [0b1001])
    assert state.movement_ignored(memory, version) is None


def test_pokerus_states():
    assert state.pokerus(0) == {'strain': 0, 'days': 0, 'infected': False, 'cured': False}
    assert state.pokerus(0x30)['cured']
