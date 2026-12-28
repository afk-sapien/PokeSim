"""A small Game Boy cartridge of our own that can carry a whole Cable Club trade.

No game cartridge may go to GitHub, so a trade there needs a stand-in. This one is written here from nothing: one
Pokémon Center with a PC and a Cable Club attendant, a save, Continue and a soft reset. It keeps its trainer in the
memory layout PokeSim reads and prints the menu words PokeSim looks for. It draws nothing on the screen.

``build(version)`` gives the cartridge of 'red' or 'blue' as bytes. The two trainers hold different spares.
"""
import re

from pokecore.gen1_link_metadata import BUILDS

SYMBOLS = next(build['symbols'] for build in BUILDS.values() if build['version'] == 'Red')
CENTER, START = 41, (5, 4)
LEVEL = 30
# Species number, Pokédex number, types and base stats of each Pokémon the two trainers hold.
SPECIES = {'SNORLAX': (132, 143, (0, 0), (160, 110, 65, 30, 65)), 'EKANS': (108, 23, (3, 3), (35, 60, 44, 55, 40)),
           'SANDSHREW': (96, 27, (4, 4), (50, 75, 85, 40, 30))}
# Each as its name and its DV bytes: the party, then the box.
TEAMS = {'red': ([('SNORLAX', (0x9A, 0x87))], [('EKANS', (0x7A, 0x95)), ('EKANS', (0x68, 0x73)), ('EKANS', (0x35, 0x5A))]),
         'blue': ([('SNORLAX', (0x8B, 0x96))],
                  [('SANDSHREW', (0x6A, 0x97)), ('SANDSHREW', (0x79, 0x64)), ('SANDSHREW', (0x46, 0x3B))])}
TRAINERS = {'red': ('RED', 0x3A51), 'blue': ('BLUE', 0x7C16)}
# The tiles of the Center a trainer can stand on.
FLOOR = ('..............', '..............', '..............', '####.########.', '.#############', '.#############',
         '##....##....##', '##....##....##')

REGISTERS = ('b', 'c', 'd', 'e', 'h', 'l', '(hl)', 'a')
PAIRS, STACKED = ('bc', 'de', 'hl', 'sp'), ('bc', 'de', 'hl', 'af')
FLAGS = ('nz', 'z', 'nc', 'c')


def opcodes():
    """Every instruction the program below uses, by its text. ``n`` is a byte, ``w`` a word, ``r`` a jump's distance."""
    table = {'nop': b'\0', 'di': b'\xf3', 'ret': b'\xc9', 'cpl': b'\x2f', 'scf': b'\x37', 'ld (hl+),a': b'\x22',
             'ld a,(hl+)': b'\x2a', 'ld (de),a': b'\x12', 'ld a,(de)': b'\x1a', 'ld a,(w)': b'\xfa', 'ld (w),a': b'\xea',
             'ldh (n),a': b'\xe0', 'ldh a,(n)': b'\xf0', 'jr r': b'\x18', 'jp w': b'\xc3', 'call w': b'\xcd'}
    for i, left in enumerate(REGISTERS):
        table[f'inc {left}'], table[f'dec {left}'] = bytes([4 + 8 * i]), bytes([5 + 8 * i])
        table[f'ld {left},n'], table[f'swap {left}'] = bytes([6 + 8 * i]), bytes([0xcb, 0x30 + i])
        for j, right in enumerate(REGISTERS):
            table[f'ld {left},{right}'] = bytes([0x40 + 8 * i + j])
        table.update({f'bit {bit},{left}': bytes([0xcb, 0x40 + 8 * bit + i]) for bit in range(8)})
    for i, name in enumerate(('add', 'adc', 'sub', 'sbc', 'and', 'xor', 'or', 'cp')):
        table[f'{name} n'] = bytes([0xc6 + 8 * i])
        table.update({f'{name} {right}': bytes([0x80 + 8 * i + j]) for j, right in enumerate(REGISTERS)})
    for i, pair in enumerate(PAIRS):
        table[f'ld {pair},w'], table[f'inc {pair}'] = bytes([1 + 16 * i]), bytes([3 + 16 * i])
        table[f'dec {pair}'], table[f'add hl,{pair}'] = bytes([11 + 16 * i]), bytes([9 + 16 * i])
        table[f'push {STACKED[i]}'], table[f'pop {STACKED[i]}'] = bytes([0xc5 + 16 * i]), bytes([0xc1 + 16 * i])
    for i, flag in enumerate(FLAGS):
        table[f'jr {flag},r'], table[f'jp {flag},w'] = bytes([0x20 + 8 * i]), bytes([0xc2 + 8 * i])
        table[f'call {flag},w'], table[f'ret {flag}'] = bytes([0xc4 + 8 * i]), bytes([0xc0 + 8 * i])
    return table


OPCODES = opcodes()


def encoded(line):
    """The opcode of one instruction, what its operand is ('n', 'w', 'r' or '') and the operand's text."""
    if line in OPCODES:
        return OPCODES[line], '', ''
    # The operand is the last part, with or without brackets around it.
    for pattern in (r'^(.*\()([^()]+)(\).*)$', r'^(.*[ ,])([^ ,]+)()$'):
        if found := re.match(pattern, line):
            before, value, after = found.groups()
            for kind in 'nwr':
                if (code := OPCODES.get(before + kind + after)) is not None:
                    return code, kind, value
    raise ValueError(f'Unknown instruction: {line}')


def assemble(source, names, origin):
    """The bytes of ``source`` placed at ``origin``. ``names`` gives the addresses it may use by name."""
    names, lines, at = dict(names), [], origin
    for text in source.splitlines():
        line = re.sub(r'tile\((\d+),(\d+)\)', lambda place: hex(0xc3a0 + int(place[1]) + 20 * int(place[2])),
                      text.split(';')[0].strip())
        if line.endswith(':'):
            names[line[:-1]] = at
        elif line.startswith('text '):
            lines.append((at, letters(line[5:].strip('"')) + b'\x50', '', ''))
        elif line:
            lines.append((at, *encoded(line)))
        if line and not line.endswith(':'):
            at += len(lines[-1][1]) + {'': 0, 'n': 1, 'r': 1, 'w': 2}[lines[-1][2]]
    out = bytearray()
    for at, code, kind, value in lines:
        out += code
        if kind:
            number = sum(names[part] if part in names else int(part, 0) for part in value.split('+'))
            if kind == 'r':
                number -= at + 2
                assert -128 <= number < 128, f'{value} is too far for jr'
            out += (number & 0xffff).to_bytes(2, 'little') if kind == 'w' else bytes([number & 0xff])
    return bytes(out)


def letters(text):
    codes = {' ': 0x7f, "'s": 0xbd, '!': 0xe7}
    return bytes(codes[part] if part in codes else 0x80 + ord(part) - 65 for part in re.findall("'s|.", text))


def name(text):
    return letters(text).ljust(11, b'\x50')


def struct(species, dvs, trainer):
    """A party Pokémon's 44 bytes, its stats worked out from its DVs as the games do."""
    number, _, types, base = SPECIES[species]
    values = [dvs[0] >> 4, dvs[0] & 15, dvs[1] >> 4, dvs[1] & 15]
    values.insert(0, sum((value & 1) << 3 - i for i, value in enumerate(values)))
    stats = [(2 * (stat + dv)) * LEVEL // 100 + 5 for stat, dv in zip(base, values)]
    stats[0] += LEVEL + 5
    hp = stats[0].to_bytes(2, 'big')
    # Tackle in the first move slot, and the experience of a level 30 Pokémon.
    return (bytes([number]) + hp + bytes([LEVEL, 0, *types, 0, 33, 0, 0, 0]) + trainer.to_bytes(2, 'big')
            + (LEVEL ** 3).to_bytes(3, 'big') + bytes(10) + bytes(dvs) + bytes([35, 0, 0, 0, LEVEL])
            + b''.join(value.to_bytes(2, 'big') for value in stats))


def trainer_memory(version):
    """0xD000 to 0xDEFF as a new game of ``version`` starts: the trainer, the party, the box and the place."""
    memory = bytearray(0xf00)
    title, number = TRAINERS[version]

    def put(address, data):
        memory[address - 0xd000:address - 0xd000 + len(data)] = data
    party, box = TEAMS[version]
    for held, count, structs, owners, nicknames, size in ((party, 0xd163, 0xd16b, 0xd273, 0xd2b5, 44),
                                                          (box, 0xda80, 0xda96, 0xdd2a, 0xde06, 33)):
        put(count, bytes([len(held), *(SPECIES[species][0] for species, _ in held), 0xff]))
        for i, (species, dvs) in enumerate(held):
            put(structs + size * i, struct(species, dvs, number)[:size])
            put(owners + 11 * i, name(title))
            put(nicknames + 11 * i, name(species))
    for species, _ in party + box:
        dex = SPECIES[species][1] - 1
        memory[0x2f7 + dex // 8] |= 1 << dex % 8
        memory[0x30a + dex // 8] |= 1 << dex % 8
    put(0xd158, name(title))
    put(0xd34a, name('RIVAL'))
    put(0xd359, number.to_bytes(2, 'big'))
    put(0xd31e, b'\xff')
    put(0xd53b, b'\xff')
    put(0xd355, b'\x01')
    put(0xd35e, bytes([CENTER, 0, 0, START[1], START[0]]))
    # The play time runs.
    put(0xd732, b'\x01')
    put(0xda41, bytes([1]))
    return bytes(memory)


def known_pokemon():
    """What the cartridge adds to a boxed Pokémon in the party: species, DVs, then Pokédex number, level and stats."""
    held = sorted({mon for party, box in TEAMS.values() for mon in party + box})
    return b''.join(bytes([SPECIES[species][0], *dvs, SPECIES[species][1]]) + struct(species, dvs, 0)[33:]
                    for species, dvs in held) + b'\xff'


PROGRAM = '''
start:
    di
    ld sp,0xdfff
    ld a,0x0a
    ld (0x0000),a
    ld a,1
    ld (0x4000),a
    ld hl,0xc000            ; clear work memory below the stack
clear_memory:
    ld a,0
    ld (hl+),a
    ld a,h
    cp 0xdf
    jr nz,clear_memory
    ld a,0xff
    ldh (0xaa),a            ; no cable connection
    ld (0xcfcb),a           ; the overworld does not run yet
    ldh (HELD),a
    ld a,0xe4
    ldh (0x47),a
    ld a,0x91
    ldh (0x40),a

title:
    call blank
    ld a,(0xaf00)
    cp 0x5a
    jr nz,no_save
    ld de,word_continue
    ld hl,tile(2,2)
    call print
    ld de,word_new
    ld hl,tile(2,4)
    call print
    ld de,word_option
    ld hl,tile(2,6)
    call print
    ld bc,0x0201
    ld a,2
    call menu
    cp 1
    jr nz,title
    ld a,(ITEM)
    cp 0
    jr z,continue_game
    cp 1
    jr z,new_game
    jr title
no_save:
    ld de,word_new
    ld hl,tile(2,2)
    call print
    ld de,word_option
    ld hl,tile(2,4)
    call print
    ld bc,0x0201
    ld a,1
    call menu
    cp 1
    jr nz,title
    ld a,(ITEM)
    cp 0
    jr nz,title
new_game:
    ld a,2
    ld (0x2000),a
    ld de,0x4000
    jr load_game
continue_game:
    ld de,0xa000
load_game:
    ld hl,0xd000
    ld bc,0x0f00
    call copy
    ld a,1
    ld (0x2000),a
    ld a,4                  ; a loaded trainer faces up
    ld (0xc109),a

overworld:
    call blank
    ld a,1
    ld (0xcfcb),a
walk_loop:
    call frame
    ld a,(0xcfc5)
    cp 0
    jr z,standing
    dec a
    ld (0xcfc5),a
    jr nz,walk_loop
    ld a,(NEXT_X)
    ld (0xd362),a
    ld a,(NEXT_Y)
    ld (0xd361),a
    jr walk_loop
standing:
    ldh a,(NEW)
    bit 0,a
    jp nz,talk
    ld a,(0xd362)
    ld b,a
    ld a,(0xd361)
    ld c,a
    ldh a,(HELD)
    ld d,0                  ; the direction faced
    inc c
    bit 7,a
    jr nz,step
    dec c
    ld d,4
    dec c
    bit 6,a
    jr nz,step
    inc c
    ld d,8
    dec b
    bit 5,a
    jr nz,step
    inc b
    ld d,12
    inc b
    bit 4,a
    jr nz,step
    jr walk_loop
step:
    ld a,d
    ld (0xc109),a
    ld a,(0xd35e)
    cp 239
    jr nz,in_center
    ld a,1                  ; any step in the Club room reaches the seat
    ld (SEATED),a
    jr walk_loop
in_center:
    ld a,b
    cp 14
    jr nc,walk_loop
    ld a,c
    cp 8
    jr nc,walk_loop
    ld (NEXT_Y),a
    swap a
    add b
    ld hl,floor
    ld e,a
    ld d,0
    add hl,de
    ld a,(hl)
    cp 0
    jr z,walk_loop
    ld a,b
    ld (NEXT_X),a
    ld a,16
    ld (0xcfc5),a
    jp walk_loop

talk:
    ld a,(0xd35e)
    cp 239
    jr nz,talk_in_center
    ld a,(SEATED)
    cp 0
    jp z,walk_loop
    call CableClub_DoBattleOrTrade
    ld a,3
    ld (LINK),a
    jp trade_center
talk_in_center:
    ld a,(0xc109)
    cp 4
    jp nz,walk_loop
    ld a,(0xd362)
    cp 13
    jr nz,not_the_pc
    ld a,(0xd361)
    cp 4
    jp z,pc
not_the_pc:
    ld a,(0xd362)
    cp 11
    jp nz,walk_loop
    ld a,(0xd361)
    cp 3
    jp nz,walk_loop

attendant:
    call blank
    ld a,0x79
    ld (tile(0,12)),a
    ld de,word_welcome
    ld hl,tile(1,14)
    call print
    call wait_for_a
    ld a,28
    ld (0x2000),a
    call SavePartyAndDexData
    ld a,1
    ld (0x2000),a
    ld de,0xd000            ; the whole trainer, standing here
    ld hl,0xa000
    ld bc,0x0f00
    call copy
    ld a,0x5a
    ld (0xaf00),a
connect:
    call frame
    call establishConnectionLoop
    ldh a,(0xaa)
    cp 1
    jr z,connected
    cp 2
    jr nz,connect
connected:
    ld a,1
    ld (LINK),a
    ld a,239
    ld (0xd35e),a
    ld a,0
    ld (SEATED),a
    jp overworld

trade_center:
    call TradeCenter_SelectMon
choose_mon:
    call blank
    ld a,(0xd163)
    ld de,0xd2b5
    ld hl,tile(2,1)
    call names
    ld de,word_cancel
    call print
    ld a,(0xd163)
    ld bc,0x0101
    call menu
    cp 1
    jr nz,choose_mon
    ld a,(ITEM)
    ld b,a
    ld a,(0xd163)
    cp b
    jr z,cancel_trade
    ld a,b
    ld (CHOSEN),a
    ld de,word_stats_trade
    ld hl,tile(2,16)
    call print
    ld a,0x7f
    ld hl,tile(1,1)
    call unmark
    ld a,16
    ld (0xcc24),a
    ld a,0
    ld (ITEM),a
    ld a,0xed
    ld (tile(1,16)),a
stats_or_trade:
    call frame
    ldh a,(NEW)
    bit 4,a
    jr z,not_right
    ld a,11
    ld (0xcc25),a
    ld a,0x7f
    ld (tile(1,16)),a
    ld a,0xed
    ld (tile(11,16)),a
not_right:
    ldh a,(NEW)
    bit 1,a
    jr nz,choose_mon
    bit 0,a
    jr z,stats_or_trade
    ld a,(0xcc25)
    cp 11
    jr nz,stats_or_trade
    ld a,(CHOSEN)
    add 0x60
    ld (0xcc42),a
    call Serial_SyncAndExchangeNybble
    jr trade
cancel_trade:
    ld a,0x6f
    ld (0xcc42),a
    call Serial_SyncAndExchangeNybble
    call ReturnToCableClubRoom
    jp connected

trade:
    call TradeCenter_Trade
    call blank
    ld de,BUFFER            ; send the chosen Pokemon and keep what arrives
    ld hl,0xd16b
    ld bc,44
    call send_record
    ld hl,0xd273
    ld bc,11
    call send_record
    ld hl,0xd2b5
    ld bc,11
    call send_record
    ld a,(CHOSEN)
    ld b,a
    ld a,(0xd163)
    sub b
    ld b,a                  ; the records from the chosen one to the end
    ld hl,0xd164
    ld de,1
    call drop_record
    ld hl,0xd16b
    ld de,44
    call drop_record
    ld hl,0xd273
    ld de,11
    call drop_record
    ld hl,0xd2b5
    ld de,11
    call drop_record
    ld a,(0xd163)
    dec a
    ld (0xd163),a
    ld de,BUFFER
    call add_to_party
    ld b,30
animation:
    push bc
    call frame
    pop bc
    dec b
    jr nz,animation
    call tradeCompleted
    ld a,28
    ld (0x2000),a
    call SavePartyAndDexData
    ld a,1
    ld (0x2000),a
    ld de,0xd158            ; the party and the Pokedex only
    ld hl,0xa158
    ld bc,0x01c5
    call copy
    jp trade_center

send_record:                ; the chosen record of bc bytes in the list at hl, received at de
    push de
    ld d,b
    ld e,c
    ld a,(CHOSEN)
    call index
    pop de
    ld b,c
send_byte:
    ld a,(hl+)
    ldh (0xac),a
    call Serial_ExchangeByte
    ld (de),a
    inc de
    dec b
    jr nz,send_byte
    ret

drop_record:                ; close the gap of the chosen record: list at hl, record size de, b records from it on
    push bc
    ld a,(CHOSEN)
    call index
    pop bc
    push bc
drop_next:
    push bc
    push de
    ld b,e
    push hl
    add hl,de
    ld d,h
    ld e,l
    pop hl
drop_byte:
    ld a,(de)
    ld (hl+),a
    inc de
    dec b
    jr nz,drop_byte
    pop de
    pop bc
    dec b
    jr nz,drop_next
    pop bc
    ret

index:                      ; hl += a * de
    cp 0
    ret z
    add hl,de
    dec a
    jr index

add_to_party:               ; the 44, 11 and 11 bytes at de join the party and the Pokedex
    ld a,(0xd163)
    push de
    ld hl,0xd164
    ld de,1
    call index
    pop de
    ld a,(de)
    ld (hl+),a
    ld a,0xff
    ld (hl),a
    push de
    ld a,(0xd163)
    ld hl,0xd16b
    ld de,44
    call index
    pop de
    ld bc,44
    call copy
    push de
    ld a,(0xd163)
    ld hl,0xd273
    ld de,11
    call index
    pop de
    ld bc,11
    call copy
    push de
    ld a,(0xd163)
    ld hl,0xd2b5
    ld de,11
    call index
    pop de
    ld bc,11
    call copy
    ld a,(0xd163)
    inc a
    ld (0xd163),a
    ld a,(BUFFER)           ; its Pokedex number
    ld b,a
    ld hl,known
find_dex:
    ld a,(hl)
    cp b
    jr z,dex_found
    ld de,15
    add hl,de
    jr find_dex
dex_found:
    inc hl
    inc hl
    inc hl
    ld a,(hl)
    dec a
    ld c,0
dex_byte:
    cp 8
    jr c,dex_bit
    sub 8
    inc c
    jr dex_byte
dex_bit:
    ld b,a
    ld a,1
    inc b
dex_shift:
    dec b
    jr z,dex_mark
    add a
    jr dex_shift
dex_mark:
    ld d,a
    ld b,0
    ld hl,0xd2f7
    add hl,bc
    ld a,(hl)
    or d
    ld (hl),a
    ld hl,0xd30a
    add hl,bc
    ld a,(hl)
    or d
    ld (hl),a
    ret

pc:
    call blank
    ld de,word_bill
    ld hl,tile(2,2)
    call print
    ld de,word_own
    ld hl,tile(2,4)
    call print
    ld de,word_log_off
    ld hl,tile(2,6)
    call print
    ld bc,0x0201
    ld a,2
    call menu
    cp 1
    jp nz,overworld
    ld a,(ITEM)
    cp 2
    jp z,overworld
    cp 0
    jr nz,pc
bills_pc:
    call blank
    ld de,word_withdraw_mon
    ld hl,tile(2,2)
    call print
    ld de,word_deposit
    ld hl,tile(2,4)
    call print
    ld de,word_release
    ld hl,tile(2,6)
    call print
    ld de,word_change
    ld hl,tile(2,8)
    call print
    ld de,word_see_ya
    ld hl,tile(2,10)
    call print
    ld bc,0x0201
    ld a,4
    call menu
    cp 1
    jp nz,pc
    ld a,(ITEM)
    cp 4
    jp z,pc
    cp 0
    jr nz,bills_pc
    ld a,(0xd163)
    cp 6
    jr z,bills_pc
    ld a,0x80               ; the list of the box
    ld (0xcf8b),a
    ld a,0xda
    ld (0xcf8c),a
    call blank
    ld a,(0xda80)
    ld de,0xde06
    ld hl,tile(6,4)
    call names
    ld de,word_cancel
    call print
    ld a,(0xda80)
    ld bc,0x0405
    call menu
    cp 1
    jr nz,bills_pc
    ld a,(ITEM)
    ld b,a
    ld a,(0xda80)
    cp b
    jp z,bills_pc
    ld a,b
    ld (CHOSEN),a
    call blank
    ld de,word_withdraw
    ld hl,tile(11,10)
    call print
    ld de,word_stats
    ld hl,tile(11,12)
    call print
    ld de,word_cancel
    ld hl,tile(11,14)
    call print
    ld bc,0x0a0a
    ld a,2
    call menu
    cp 1
    jp nz,bills_pc
    ld a,(ITEM)
    cp 0
    jp nz,bills_pc

withdraw:
    ld de,33                ; gather the record, then the stats a box leaves out
    ld hl,0xda96
    ld a,(CHOSEN)
    call index
    ld d,h
    ld e,l
    ld hl,BUFFER
    ld bc,33
    call copy
    ld hl,known
find_known:
    ld a,(BUFFER)
    cp (hl)
    jr nz,next_known
    inc hl
    ld a,(BUFFER+27)
    cp (hl)
    jr nz,next_known_1
    inc hl
    ld a,(BUFFER+28)
    cp (hl)
    jr z,known_found
    dec hl
next_known_1:
    dec hl
next_known:
    ld de,15
    add hl,de
    jr find_known
known_found:
    inc hl
    inc hl
    ld d,h
    ld e,l
    ld hl,BUFFER+33
    ld bc,11
    call copy
    ld de,11
    ld hl,0xdd2a
    ld a,(CHOSEN)
    call index
    ld d,h
    ld e,l
    ld hl,BUFFER+44
    ld bc,11
    call copy
    ld de,11
    ld hl,0xde06
    ld a,(CHOSEN)
    call index
    ld d,h
    ld e,l
    ld hl,BUFFER+55
    ld bc,11
    call copy
    ld a,(CHOSEN)
    ld b,a
    ld a,(0xda80)
    sub b
    ld b,a
    ld hl,0xda81
    ld de,1
    call drop_record
    ld hl,0xda96
    ld de,33
    call drop_record
    ld hl,0xdd2a
    ld de,11
    call drop_record
    ld hl,0xde06
    ld de,11
    call drop_record
    ld a,(0xda80)
    dec a
    ld (0xda80),a
    ld de,BUFFER
    call add_to_party
    jp bills_pc

menu:                       ; a list of a + 1 entries from row b, cursor column c. Gives 1 for A and 2 for B.
    ld (0xcc28),a
    ld a,b
    ld (0xcc24),a
    ld a,c
    ld (0xcc25),a
    ld a,0
    ld (ITEM),a
menu_draw:
    ld a,(0xcc24)
    ld hl,0xc3a0
    ld de,20
    call index
    ld a,(0xcc25)
    ld e,a
    add hl,de
    ld a,(0xcc28)
    inc a
    ld b,a
    ld c,0
menu_mark:
    ld a,(ITEM)
    cp c
    ld a,0x7f
    jr nz,menu_unmarked
    ld a,0xed
menu_unmarked:
    ld (hl),a
    ld de,40
    add hl,de
    inc c
    dec b
    jr nz,menu_mark
menu_wait:
    call frame
    ldh a,(NEW)
    bit 0,a
    jr nz,menu_a
    bit 1,a
    jr nz,menu_b
    bit 7,a
    jr nz,menu_down
    bit 6,a
    jr z,menu_wait
    ld a,(ITEM)
    cp 0
    jr z,menu_wait
    dec a
    ld (ITEM),a
    jr menu_draw
menu_down:
    ld a,(0xcc28)
    ld b,a
    ld a,(ITEM)
    cp b
    jr z,menu_wait
    inc a
    ld (ITEM),a
    jr menu_draw
menu_a:
    ld a,1
    ret
menu_b:
    ld a,2
    ret

unmark:                     ; clear a cursor column of seven entries from hl
    ld b,7
    ld de,40
unmark_next:
    ld (hl),a
    add hl,de
    dec b
    jr nz,unmark_next
    ret

names:                      ; a names of 11 bytes from de, every other row from hl. hl ends at the row after them.
    cp 0
    ret z
    push af
    push de
    push hl
    call print
    pop hl
    ld de,40
    add hl,de
    pop de
    push hl
    ld hl,11
    add hl,de
    ld d,h
    ld e,l
    pop hl
    pop af
    dec a
    jr names

print:
    ld a,(de)
    inc de
    cp 0x50
    ret z
    ld (hl+),a
    jr print

blank:
    ld hl,0xc3a0
    ld bc,360
blank_next:
    ld a,0x7f
    ld (hl+),a
    dec bc
    ld a,b
    or c
    jr nz,blank_next
    ret

copy:                       ; bc bytes from de to hl
    ld a,(de)
    ld (hl+),a
    inc de
    dec bc
    ld a,b
    or c
    jr nz,copy
    ret

wait_for_a:
    call frame
    ldh a,(NEW)
    bit 0,a
    jr z,wait_for_a
    ret

frame:                      ; wait for the next picture, read the buttons and run the clock
    ldh a,(0x44)
    cp 144
    jr z,frame
frame_wait:
    ldh a,(0x44)
    cp 144
    jr nz,frame_wait
    ld a,0x20
    ldh (0x00),a
    ldh a,(0x00)
    ldh a,(0x00)
    cpl
    and 15
    swap a
    ld b,a
    ld a,0x10
    ldh (0x00),a
    ldh a,(0x00)
    ldh a,(0x00)
    ldh a,(0x00)
    cpl
    and 15
    or b
    ld b,a
    and 15
    cp 15
    jp z,start              ; A, B, Select and Start together
    ldh a,(HELD)
    cpl
    and b
    ldh (NEW),a
    ld a,b
    ldh (HELD),a
    ld a,(0xd732)
    bit 0,a
    ret z
    ld hl,0xda45
    ld b,2
clock:
    inc (hl)
    ld a,(hl)
    cp 60
    ret nz
    ld (hl),0
    dec hl
    dec b
    jr nz,clock
    ret

word_continue:
    text "CONTINUE"
word_new:
    text "NEW GAME"
word_option:
    text "OPTION"
word_welcome:
    text "WELCOME TO THE CLUB"
word_cancel:
    text "CANCEL"
word_stats_trade:
    text "STATS     TRADE"
word_bill:
    text "BILL's PC"
word_own:
    text "YOUR PC"
word_log_off:
    text "LOG OFF"
word_withdraw_mon:
    text "WITHDRAW PKMN"
word_deposit:
    text "DEPOSIT PKMN"
word_release:
    text "RELEASE PKMN"
word_change:
    text "CHANGE BOX"
word_see_ya:
    text "SEE YA!"
word_withdraw:
    text "WITHDRAW"
word_stats:
    text "STATS"
'''


def build(version):
    rom = bytearray(0x80000)
    floor = b''.join(bytes(tile == '#' for tile in row).ljust(16, b'\0') for row in FLOOR)
    rom[0x3000:0x3000 + len(floor)] = floor
    known = known_pokemon()
    rom[0x3100:0x3100 + len(known)] = known
    memory = trainer_memory(version)
    rom[0x8000:0x8000 + len(memory)] = memory
    names = {'HELD': 0x80, 'NEW': 0x81, 'NEXT_X': 0xc700, 'NEXT_Y': 0xc701, 'SEATED': 0xc702, 'CHOSEN': 0xc703,
             'BUFFER': 0xc710, 'ITEM': 0xcc26, 'LINK': SYMBOLS['wLinkState'][1], 'floor': 0x3000, 'known': 0x3100}
    # The routines the cable session watches sit where it looks for them. Each returns at once.
    for symbol in ('CableClubNPC.establishConnectionLoop', 'Serial_ExchangeByte', 'Serial_SyncAndExchangeNybble',
                   'CableClub_DoBattleOrTrade', 'TradeCenter_SelectMon', 'TradeCenter_Trade',
                   'TradeCenter_Trade.tradeCompleted', 'SavePartyAndDexData', 'ReturnToCableClubRoom'):
        bank, address = SYMBOLS[symbol]
        rom[bank * 0x4000 + address % 0x4000] = 0xc9
        names[symbol.split('.')[-1]] = address
    program = assemble(PROGRAM, names, 0x150)
    assert 0x150 + len(program) < SYMBOLS['Serial_ExchangeByte'][1]
    rom[0x150:0x150 + len(program)] = program
    rom[0x100:0x104] = b'\0\xc3\x50\x01'
    title = f'CLUB {version}'.upper().encode()
    rom[0x134:0x134 + len(title)] = title
    # An MBC3 cartridge with a battery, 512 KB of program and 32 KB of save memory.
    rom[0x147:0x14a] = bytes([0x13, 4, 3])
    checksum = 0
    for value in rom[0x134:0x14d]:
        checksum = checksum - value - 1 & 255
    rom[0x14d] = checksum
    return bytes(rom)
