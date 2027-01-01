from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw

from pokesim.emulator import Emulator
from pokesim.events import Event
from pokesim.gen2.emulator import Emulator as Gen2Emulator
from pokesim.runtime.emulator import FADE_PALETTE, RETAKE_FRAMES, blank_frame
from pokesim.runtime.supervision import Supervisor
from pokesim.store import Store
from test_events import snap


def solid(color):
    return Image.new('RGB', (160, 144), color)


def scene():
    image = solid((255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 100, 159, 143), fill=(0, 0, 0))
    draw.rectangle((70, 50, 86, 66), fill=(96, 96, 96))
    return image


def test_blank_frames_are_single_colour_screens():
    assert blank_frame(solid((255, 255, 255)))
    assert blank_frame(solid((0, 0, 0)))
    speck = solid((0, 0, 0))
    speck.putpixel((5, 5), (255, 255, 255))
    assert blank_frame(speck)
    assert not blank_frame(scene())


class Ntfy:
    def __init__(self):
        self.sent = []

    def wants(self, ev):
        return True

    def send(self, title, body, **kwargs):
        self.sent.append((title, kwargs['image']))


def game(tmp_path, screen):
    emu = Emulator.__new__(Emulator)
    emu.store = Store(tmp_path)
    emu.ntfy = Ntfy()
    emu.frame = 1000
    emu.mem = SimpleNamespace(championships=0)
    emu.supervisor = Supervisor()
    emu._image = lambda: screen[0]
    return emu


def test_a_blank_screenshot_is_retaken_and_pushed_when_the_fade_ends(tmp_path):
    screen = [solid((0, 0, 0))]
    emu = game(tmp_path, screen)
    emu._handle_events([Event('badge', 'Boulder Badge', 'Brock beaten', priority=5)], snap())
    [entry] = emu.store.events()
    faded = (emu.store.shots / entry['shot']).read_bytes()
    assert emu.ntfy.sent == []
    emu.frame += 30
    emu._retake_shots()
    assert emu.ntfy.sent == [] and (emu.store.shots / entry['shot']).read_bytes() == faded
    screen[0] = scene()
    emu.frame += 30
    emu._retake_shots()
    retaken = (emu.store.shots / entry['shot']).read_bytes()
    assert retaken != faded and not blank_frame(Image.open(emu.store.shots / entry['shot']).convert('RGB'))
    assert emu.ntfy.sent == [('Boulder Badge', retaken)]
    emu._retake_shots()
    assert len(emu.ntfy.sent) == 1


def test_a_screen_that_stays_blank_is_kept_and_pushed_at_the_deadline(tmp_path):
    screen = [solid((0, 0, 0))]
    emu = game(tmp_path, screen)
    emu._handle_events([Event('badge', 'Rock Tunnel', 'A dark cave', priority=2)], snap())
    emu.frame += RETAKE_FRAMES - 1
    emu._retake_shots()
    assert emu.ntfy.sent == []
    emu.frame += 1
    emu._retake_shots()
    assert [title for title, _ in emu.ntfy.sent] == ['Rock Tunnel']


def test_a_clear_screen_is_kept_and_pushed_at_once(tmp_path):
    emu = game(tmp_path, [scene()])
    emu._handle_events([Event('catch', 'Caught PIKACHU', 'A new entry', priority=4)], snap())
    assert [title for title, _ in emu.ntfy.sent] == ['Caught PIKACHU']
    assert emu._retakes == ()


def arrival(tmp_path, generation, screen, event=Event('map', 'Arrived at Route 1', priority=2)):
    """A game of ``generation`` that just arrived at the map of ``snap()``, or has another ``event`` there."""
    if generation == 1:
        emu = game(tmp_path, screen)
    else:
        emu = Gen2Emulator.__new__(Gen2Emulator)
        emu.store, emu.ntfy, emu.frame = Store(tmp_path), Ntfy(), 1000
        emu._state_bytes, emu._manifest = lambda: b'state', lambda: None
    emu.pb = SimpleNamespace(memory={FADE_PALETTE: 0}, screen=SimpleNamespace(image=screen[0]))
    emu.place = snap().map
    emu._loaded_map = lambda: emu.place
    emu._event(event, snap())
    return emu


def pass_frames(emu, screen, image, palette, frames):
    screen[0] = emu.pb.screen.image = image
    emu.pb.memory[FADE_PALETTE] = palette
    for _ in range(0, frames, 4):
        emu.frame += 4
        emu._retake_shots()
    [entry] = emu.store.events()
    return entry


@pytest.mark.parametrize('event', (Event('map', 'Arrived at Route 1', priority=2), Event('trainer', 'Defeated Red', priority=4)))
@pytest.mark.parametrize('generation', (1, 2))
def test_an_arrival_and_a_won_battle_are_pictured_once_the_fade_is_over(tmp_path, generation, event):
    screen = [scene()]
    emu = arrival(tmp_path, generation, screen, event)
    [arrived] = emu.store.events()
    assert arrived['shot'] is None
    assert pass_frames(emu, screen, scene(), 0x90, 40)['shot'] is None      # half faded
    assert pass_frames(emu, screen, scene(), 0xE4, 4)['shot'] is None       # Yellow draws it a frame later
    entry = pass_frames(emu, screen, scene(), 0xE4, 4)
    assert not blank_frame(Image.open(emu.store.shots / entry['shot']).convert('RGB'))
    assert (entry['ts'], entry['map']) == (arrived['ts'], arrived['map'])
    assert [title for title, _ in emu.ntfy.sent] == [event.title] and emu._retakes == ()


@pytest.mark.parametrize('generation', (1, 2))
def test_a_blank_picture_of_any_other_event_is_taken_again(tmp_path, generation):
    screen = [solid((255, 255, 255))]
    emu = arrival(tmp_path, generation, screen, Event('catch', 'Caught PIKACHU', priority=4))
    assert emu.ntfy.sent == []
    entry = pass_frames(emu, screen, scene(), 0xE4, 4)
    assert not blank_frame(Image.open(emu.store.shots / entry['shot']).convert('RGB'))
    assert [title for title, _ in emu.ntfy.sent] == ['Caught PIKACHU'] and emu._retakes == ()


@pytest.mark.parametrize('generation', (1, 2))
def test_a_league_win_is_pictured_in_the_hall_of_fame_and_not_in_the_fade(tmp_path, generation):
    screen, text = [solid((255, 255, 255))], ['']
    emu = arrival(tmp_path, generation, screen, Event('champion', 'Champion! League victory #2', priority=5))
    emu._read = lambda: SimpleNamespace(text=text[0])
    assert pass_frames(emu, screen, scene(), 0x90, 40)['shot'] is None
    if generation == 2:
        # With a full PC the game saves for about 1,860 frames before the first Pokémon slides in and its text comes.
        assert pass_frames(emu, screen, scene(), 0xE4, 1860)['shot'] is None
        text[0] = 'New Hall of Famer!'
    entry = pass_frames(emu, screen, scene(), 0xE4, 8)
    assert entry['shot'] and [title for title, _ in emu.ntfy.sent] == ['Champion! League victory #2']


@pytest.mark.parametrize('generation', (1, 2))
def test_an_evolution_shows_the_screen_that_named_the_new_pokemon(tmp_path, generation):
    from pokesim.runtime.emulator import EVOLUTION_FRAMES
    evolved = Event('evolve', 'PIDGEY evolved into PIDGEOTTO!', priority=4)
    screen = [scene()]
    emu = arrival(tmp_path, generation, screen, Event('level', 'Level 18', priority=1))
    named = emu._shot_png()
    emu._hold_evolution('Congratulations! Your PIDGEY\nevolved into PIDGEOTTO!')
    screen[0] = emu.pb.screen.image = solid((255, 255, 255))
    emu._hold_evolution('')
    emu.frame += 90
    emu._event(evolved, snap())
    shot = next(row['shot'] for row in emu.store.events() if row['type'] == 'evolve')
    assert (emu.store.shots / shot).read_bytes() == named and emu._retakes == ()
    # The next one held no screen, and one held long ago is of another evolution.
    emu._event(evolved, snap())
    assert len(emu._retakes) == 1
    screen[0] = emu.pb.screen.image = scene()
    emu._hold_evolution('evolved into')
    emu.frame += EVOLUTION_FRAMES + 1
    assert emu._evolution_shot() is None


@pytest.mark.parametrize('generation', (1, 2))
def test_an_arrival_never_shows_another_place_or_a_white_screen(tmp_path, generation):
    screen = [scene()]
    emu = arrival(tmp_path / 'left', generation, screen)
    # Gen I still shows the old place for a few frames after the map changed.
    assert pass_frames(emu, screen, scene(), 0xE4, 8)['shot'] is None
    emu.place += 1
    assert pass_frames(emu, screen, scene(), 0xE4, 60)['shot'] is None and emu._retakes == ()
    emu = arrival(tmp_path / 'white', generation, screen)
    assert pass_frames(emu, screen, solid((255, 255, 255)), 0xE4, RETAKE_FRAMES)['shot'] is None
    # A dark cave never reaches the full palette.
    emu = arrival(tmp_path / 'cave', generation, screen)
    assert pass_frames(emu, screen, scene(), 0xFE, 160)['shot']


def test_ticking_retakes_before_reading_the_game():
    emu, calls = Emulator.__new__(Emulator), []
    emu.audio = SimpleNamespace(active=lambda: False)
    emu.pb = SimpleNamespace(tick=lambda n, render, sound: calls.append(('tick', render)))
    emu.play_clock = Mock()
    emu.speed, emu.frame, emu.executed_frames, emu.manual_mode = 0, 0, 0, False
    emu._due_to_publish, emu._sync_audio, emu._pace = lambda now: False, lambda on: None, lambda k: None
    emu._retakes = ((1, None, None, 0),)
    emu._retake_shots, emu._observe = lambda: calls.append('retake'), lambda: calls.append('observe')
    emu._tick(4)
    emu.frame = 28
    emu._tick(4)
    assert calls == [('tick', True), 'retake', ('tick', True), 'retake', 'observe']
