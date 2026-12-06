# Patch Panic - defend your workstations from bloatware gremlins.
# Copyright (C) 2026 Kamran Zafar
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# Additional terms apply under section 7 of the GNU GPL; see ADDITIONAL-TERMS.md.

"""Tests for the background music: moods, the sequencer, and the player's volume rules."""
from collections import Counter

import pygame
import pytest

from patch_panic.audio import MIXER_SETTINGS
from patch_panic.events import Event, EventBus
from patch_panic.music import (BPM, ECHO_DELAY, FANFARE_DUCK, PAUSE_LEVEL, STEPS_PER_BAR, Mood, MusicPlayer,
                               Note, Sequencer, lead_notes, play_mood)

FRAME = 1 / 60


def play_bars(seq: Sequencer, bars: int) -> list[tuple[int, Note]]:
    """Run the sequencer at 60 fps for `bars` bars; returns (step, note) pairs."""
    played = []
    end = seq.step + bars * STEPS_PER_BAR
    while seq.step < end:
        before = seq.step
        notes = seq.advance(FRAME)
        played += [(before, n) for n in notes]
    return played


def voices(played) -> Counter:
    return Counter(note.voice for _, note in played)


# --- moods ------------------------------------------------------------------------------
@pytest.mark.parametrize("level, clean, required, mood", [
    (1, 6, 3, Mood.PLAY),
    (6, 11, 6, Mood.PLAY),
    (7, 12, 6, Mood.BUSY),
    (3, 4, 4, Mood.DANGER),   # one more lost machine fails the level
    (12, 5, 6, Mood.DANGER),
])
def test_play_mood(level, clean, required, mood):
    assert play_mood(level, clean, required) is mood


# --- sequencer ------------------------------------------------------------------------
def test_menu_has_no_drums_and_play_adds_them():
    seq = Sequencer()
    menu = voices(play_bars(seq, 4))
    assert menu["bass"] == 32 and menu["arp"] == 32 and menu["lead"] > 0
    assert not {"kick", "snare", "hat"} & set(menu)
    seq.reset()
    seq.wanted = Mood.PLAY
    play = voices(play_bars(seq, 4))
    assert play["kick"] == 8 and play["snare"] == 8 and play["hat"] == 32


def test_busy_doubles_arpeggio_and_hats():
    seq = Sequencer()
    seq.wanted = Mood.BUSY
    busy = voices(play_bars(seq, 4))
    assert busy["arp"] == 64 and busy["hat"] == 64 and busy["kick"] == 12


def test_mood_changes_only_on_a_bar_line():
    seq = Sequencer()
    play_bars(seq, 1)
    seq.advance(seq.step_length * 3)  # a few sixteenths into bar 2
    seq.wanted = Mood.PLAY
    rest_of_bar = []
    while seq.step % STEPS_PER_BAR:
        rest_of_bar += seq.advance(FRAME)
    assert seq.mood is Mood.MENU and "kick" not in {n.voice for n in rest_of_bar}
    assert any(n.voice == "kick" for n in seq.advance(seq.step_length))
    assert seq.mood is Mood.PLAY


def test_danger_is_faster_and_tempo_holds_at_60fps():
    for mood in (Mood.PLAY, Mood.DANGER):
        seq = Sequencer()
        seq.mood = seq.wanted = mood
        frames = 0
        while seq.step < 4 * STEPS_PER_BAR:
            seq.advance(FRAME)
            frames += 1
        assert frames * FRAME == pytest.approx(4 * 4 * 60 / BPM[mood], abs=2 * FRAME)
    assert BPM[Mood.DANGER] > BPM[Mood.PLAY]


def test_echo_follows_each_lead_note():
    played = play_bars(Sequencer(), 4)
    leads = [(step, n.pitch) for step, n in played if n.voice == "lead"]
    echoes = {(step, n.pitch) for step, n in played if n.voice == "echo"}
    assert leads and all((step + ECHO_DELAY, pitch) in echoes for step, pitch in leads[:-1])


def test_a_long_stall_skips_ahead_instead_of_bursting():
    seq = Sequencer()
    assert len([n for n in seq.advance(3.0) if n.voice == "bass"]) <= 1


def test_every_lead_note_the_song_plays_is_prebuilt():
    needed = lead_notes()
    for mood in (Mood.MENU, Mood.PLAY, Mood.BUSY, Mood.DANGER):
        seq = Sequencer()
        seq.wanted = mood
        for _, note in play_bars(seq, 16):
            if note.voice == "lead":
                assert (note.pitch, note.length) in needed


# --- player ---------------------------------------------------------------------------
@pytest.fixture
def mixer():
    pygame.mixer.pre_init(**MIXER_SETTINGS)
    pygame.mixer.init()
    yield
    pygame.mixer.quit()


def test_player_without_audio_is_silent_but_keeps_time():
    pygame.mixer.quit()
    player = MusicPlayer()
    assert not player.available
    for _ in range(60):
        player.update(FRAME, Mood.PLAY)  # must not raise
    assert player.sequencer.step > 0


def test_player_plays_on_reserved_channels(mixer):
    player = MusicPlayer()
    assert player.available
    for _ in range(120):
        player.update(FRAME, Mood.PLAY)
    assert player.level == pytest.approx(player.volume)
    assert pygame.mixer.Channel(len(player._channels)).get_sound() is None  # effects' channels untouched


def test_volume_rules():
    player = MusicPlayer()
    player.volume = 0.8
    assert player.target_level(Mood.PLAY, paused=False, muted=False) == pytest.approx(0.8)
    assert player.target_level(Mood.PLAY, paused=True, muted=False) == pytest.approx(0.8 * PAUSE_LEVEL)
    assert player.target_level(Mood.PLAY, paused=False, muted=True) == 0
    assert player.target_level(Mood.SILENT, paused=False, muted=False) == 0
    player.enabled = False
    assert player.target_level(Mood.MENU, paused=False, muted=False) == 0


def test_level_cleared_ducks_the_music():
    bus, player = EventBus(), MusicPlayer()
    player.connect(bus)
    bus.emit(Event.LEVEL_CLEARED, bonus=0)
    assert player.target_level(Mood.MENU, False, False) == pytest.approx(player.volume * FANFARE_DUCK[0])


def test_turning_music_off_fades_out_and_restarts_from_the_top():
    player = MusicPlayer()
    for _ in range(60):
        player.update(FRAME, Mood.MENU)
    player.enabled = False
    for _ in range(60):
        player.update(FRAME, Mood.MENU)
    assert player.level == 0 and player.sequencer.step == 0
