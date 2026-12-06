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

"""Background music: a small live sequencer playing a chiptune song note by note.

The song is note data. `Sequencer` turns it into note triggers, sixteenth by
sixteenth, without touching audio, so it can be unit-tested. `MusicPlayer`
synthesises each instrument's notes once at startup as short Sounds and plays
the triggers on reserved mixer channels.

Because the song is played live, the arrangement follows the game (`Mood`):
calm on menus, drums once a level is under way, busier from level 7, and
faster when one more lost machine would end the run.
"""
from __future__ import annotations

import array
import math
import random
from dataclasses import dataclass
from enum import Enum

import pygame

from .events import Event, EventBus


class Mood(Enum):
    SILENT = "silent"
    MENU = "menu"      # bass, arpeggio and a soft lead
    PLAY = "play"      # + drums
    BUSY = "busy"      # sixteenth arpeggio, extra kick, a second tune
    DANGER = "danger"  # busy, and faster


BUSY_FROM_LEVEL = 7


def play_mood(level: int, clean: int, required: int) -> Mood:
    """The arrangement for a level in progress."""
    if clean <= required:  # one more lost machine and the level fails
        return Mood.DANGER
    return Mood.BUSY if level >= BUSY_FROM_LEVEL else Mood.PLAY


# ------------------------------------------------------------------------ the song
BPM = {Mood.MENU: 150, Mood.PLAY: 150, Mood.BUSY: 150, Mood.DANGER: 168}
STEPS_PER_BAR = 16      # sixteenth notes
BARS_PER_PHRASE = 4     # the melodies are four bars long
# A minor, i-VI-III-VII: (bass root, arpeggio chord tones) for each bar.
CHORDS = [(45, (57, 60, 64)), (41, (53, 57, 60)), (48, (55, 60, 64)), (43, (55, 59, 62))]

H, R = "hold", None  # in a melody: hold the previous note / rest (one eighth each)
MELODY_A = [
    [69, 72, 76, 72, 74, 72, 69, H],
    [69, 72, 77, 76, 74, 72, 74, H],
    [72, 76, 79, 76, 77, 76, 74, 72],
    [71, 74, 79, 74, 71, H, 67, H],
]
MELODY_B = [
    [76, H, 76, 74, 72, 74, 76, H],
    [77, H, 77, 76, 74, 72, 69, H],
    [72, 74, 76, 79, 76, 74, 72, H],
    [74, H, 71, H, 67, 71, 74, H],
]
MELODY_C = [
    [81, H, 79, 76, 79, H, 81, 84],
    [81, H, 77, H, 76, 77, 79, H],
    [79, 76, 79, 84, 83, H, 79, H],
    [79, 81, 83, 86, 83, H, R, R],
]
# Which tune each mood plays, phrase after phrase: (melody, octave shift).
TUNES = {
    Mood.MENU: [(MELODY_A, 0), (MELODY_B, 0)],
    Mood.PLAY: [(MELODY_A, 0), (MELODY_B, 0)],
    Mood.BUSY: [(MELODY_C, 0), (MELODY_A, 12)],
    Mood.DANGER: [(MELODY_C, 0), (MELODY_C, 0)],
}
ECHO_DELAY = 3  # sixteenths


def melody_notes(melody: list[list]) -> dict[int, tuple[int, int]]:
    """Eighth index in the phrase -> (midi note, length in eighths)."""
    notes: dict[int, tuple[int, int]] = {}
    last = None
    for i, note in enumerate(n for bar in melody for n in bar):
        if note == H and last is not None:
            notes[last] = (notes[last][0], notes[last][1] + 1)
        elif note == H or note is R:
            last = None
        else:
            notes[i] = (note, 1)
            last = i
    return notes


def lead_notes() -> set[tuple[int, int]]:
    """Every (midi, eighths) lead note the song can play, so they can be made up front."""
    return {(midi + shift, length) for tunes in TUNES.values() for melody, shift in tunes
            for midi, length in melody_notes(melody).values()}


TUNE_NOTES = {mood: [(melody_notes(melody), shift) for melody, shift in tunes] for mood, tunes in TUNES.items()}


@dataclass(frozen=True)
class Note:
    voice: str           # "lead", "echo", "arp", "bass", "kick", "snare" or "hat"
    pitch: int = 0       # midi note (0 for drums)
    length: int = 1      # lead notes: length in eighths


class Sequencer:
    """Steps through the song a sixteenth at a time; no audio involved."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.step = 0                 # sixteenths since the start
        self.time = 0.0               # seconds into the current sixteenth
        self.mood = Mood.MENU         # what is playing now
        self.wanted = Mood.MENU       # what should play (switches on the next bar)
        self.tune = TUNE_NOTES[Mood.MENU][0]
        self.phrase = 0
        self.echoes: list[tuple[int, Note]] = []

    @property
    def step_length(self) -> float:
        return 60 / BPM[self.mood] / 4

    def advance(self, dt: float) -> list[Note]:
        """Move `dt` seconds on and return the notes that start in that time."""
        self.time += dt
        if self.time > 0.25:  # a long stall (window dragged, debugger): skip ahead, don't burst
            self.time = self.step_length
        notes: list[Note] = []
        while self.time >= self.step_length:
            self.time -= self.step_length
            notes += self.notes_at_step()
            self.step += 1
        return notes

    def notes_at_step(self) -> list[Note]:
        step_in_bar = self.step % STEPS_PER_BAR
        bar = self.step // STEPS_PER_BAR
        if step_in_bar == 0:
            self.mood = self.wanted  # the arrangement changes only on a bar line
            if bar % BARS_PER_PHRASE == 0:
                tunes = TUNE_NOTES[self.mood]
                self.tune = tunes[self.phrase % len(tunes)]
                self.phrase += 1
        mood = self.mood
        root, tones = CHORDS[bar % len(CHORDS)]
        notes: list[Note] = []

        due = [n for s, n in self.echoes if s == self.step]
        self.echoes = [(s, n) for s, n in self.echoes if s > self.step]
        notes += due

        eighth = step_in_bar % 2 == 0
        if eighth:  # bass: eighths, jumping an octave on the off-beats once the band is in
            jump = mood is not Mood.MENU and step_in_bar % 4 == 2
            notes.append(Note("bass", root + (12 if jump else 0)))
        if eighth or mood in (Mood.BUSY, Mood.DANGER):  # arpeggio: sixteenths when busy
            k = step_in_bar if not eighth or mood in (Mood.BUSY, Mood.DANGER) else step_in_bar // 2
            notes.append(Note("arp", tones[k % 3] + (12 if k % 6 >= 3 else 0)))
        if eighth:
            melody, shift = self.tune
            hit = melody.get((bar % BARS_PER_PHRASE) * 8 + step_in_bar // 2)
            if hit:
                lead = Note("lead", hit[0] + shift, hit[1])
                notes.append(lead)
                self.echoes.append((self.step + ECHO_DELAY, Note("echo", lead.pitch, lead.length)))
        if mood is not Mood.MENU:
            beat, on_beat = divmod(step_in_bar, 4)
            if on_beat == 0 and (beat in (0, 2) or (beat == 3 and mood is not Mood.PLAY)):
                notes.append(Note("kick"))
            if on_beat == 0 and beat in (1, 3):
                notes.append(Note("snare"))
            if eighth or mood is not Mood.PLAY:
                notes.append(Note("hat"))
        return notes


# ----------------------------------------------------------------- synthesis
VOICES = ("lead", "echo", "arp", "bass", "kick", "snare", "hat")
VOICE_LEVEL = {"lead": 0.55, "echo": 0.14, "arp": 0.35, "bass": 0.8, "kick": 0.9, "snare": 0.45, "hat": 0.22}
MENU_LEAD_LEVEL = 0.6   # the lead is softer on menus
MUSIC_GAIN = 0.5        # music sits under the sound effects even at 100%
PAUSE_LEVEL = 0.3
FANFARE_DUCK = (0.25, 2.0)  # level while the level-cleared fanfare plays, and for how long
FADE_SPEED = 2.5            # volume change per second when fading in or out


def hz(midi: int) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


class Synth:
    """Builds 16-bit PCM a whole waveform period at a time (fast enough for startup)."""

    def __init__(self, rate: int, channels: int) -> None:
        self.rate, self.channels = rate, channels

    def _periods(self, freq: float, seconds: float):
        """Yield (start sample, period length) with the fractional part carried, so pitch stays true."""
        total, exact, pos, carry = int(seconds * self.rate), self.rate / freq, 0, 0.0
        while pos < total:
            length = max(2, int(exact + carry))
            carry += exact - length
            yield pos, min(length, total - pos)
            pos += length

    def _envelope(self, pos: int, total: int, decay: float) -> float:
        attack = min(1.0, pos / (self.rate * 0.003))
        release = min(1.0, (total - pos) / (self.rate * 0.012))
        return attack * release * math.exp(-pos / self.rate * decay)

    def pulse(self, midi: int, seconds: float, volume: float, duty: float, decay: float) -> bytes:
        out, total, ch = array.array("h"), int(seconds * self.rate), self.channels
        for pos, length in self._periods(hz(midi), seconds):
            a = int(volume * self._envelope(pos, total, decay) * 32767)
            high = max(1, int(length * duty))
            out.extend([a] * (high * ch) + [-a] * ((length - high) * ch))
        return out.tobytes()

    def triangle(self, midi: int, seconds: float, volume: float) -> bytes:
        out, total, ch = array.array("h"), int(seconds * self.rate), self.channels
        for pos, length in self._periods(hz(midi), seconds):
            a = volume * self._envelope(pos, total, 0.0) * 32767
            for i in range(length):
                out.extend([int(a * (4 * abs(i / length - 0.5) - 1))] * ch)
        return out.tobytes()

    def noise(self, seconds: float, volume: float, decay: float, hold: int = 1) -> bytes:
        rng, out, value = random.Random(1), array.array("h"), 0.0
        for i in range(int(seconds * self.rate)):
            if i % hold == 0:
                value = rng.uniform(-1, 1)
            out.extend([int(value * volume * math.exp(-i / self.rate * decay) * 32767)] * self.channels)
        return out.tobytes()

    def kick(self, volume: float) -> bytes:
        out, phase = array.array("h"), 0.0
        for i in range(int(0.16 * self.rate)):
            t = i / self.rate
            phase += math.tau * (150 * math.exp(-t * 30) + 45) / self.rate
            out.extend([int(math.sin(phase) * volume * math.exp(-t * 18) * 32767)] * self.channels)
        return out.tobytes()


def build_sounds(rate: int, channels: int) -> dict[Note, pygame.mixer.Sound]:
    synth = Synth(rate, channels)
    eighth = 60 / BPM[Mood.PLAY] / 2
    sounds: dict[Note, bytes] = {}
    for midi, length in lead_notes():
        sounds[Note("lead", midi, length)] = synth.pulse(midi, length * eighth * 0.95, 0.5, 0.25, 1.2)
    for root, tones in CHORDS:
        for midi in (root, root + 12):
            sounds[Note("bass", midi)] = synth.triangle(midi, eighth * 0.9, 0.6)
        for midi in tones + tuple(t + 12 for t in tones):
            sounds[Note("arp", midi)] = synth.pulse(midi, eighth * 0.85, 0.35, 0.125, 6.0)
    sounds[Note("kick")] = synth.kick(0.8)
    sounds[Note("snare")] = synth.noise(0.12, 0.5, 22, hold=3)
    sounds[Note("hat")] = synth.noise(0.03, 0.35, 120)
    return {note: pygame.mixer.Sound(buffer=pcm) for note, pcm in sounds.items()}


# --------------------------------------------------------------------- player
class MusicPlayer:
    """Plays the sequencer's notes on mixer channels kept away from the sound effects."""

    def __init__(self) -> None:
        self.sequencer = Sequencer()
        self.enabled = True
        self.volume = 0.6
        self.level = 0.0          # current fade level, 0..1
        self.duck_timer = 0.0
        self._sounds: dict[Note, pygame.mixer.Sound] = {}
        self._channels: dict[str, pygame.mixer.Channel] = {}
        init = pygame.mixer.get_init()
        if not init or init[1] != -16:  # no audio device, or an unexpected format
            return
        rate, _, channels = init
        try:
            self._sounds = build_sounds(rate, channels)
            pygame.mixer.set_num_channels(max(pygame.mixer.get_num_channels(), len(VOICES) + 10))
            pygame.mixer.set_reserved(len(VOICES))  # Sound.play() (the effects) never picks these
            self._channels = {voice: pygame.mixer.Channel(i) for i, voice in enumerate(VOICES)}
        except pygame.error:
            self._sounds, self._channels = {}, {}

    @property
    def available(self) -> bool:
        return bool(self._channels)

    def connect(self, bus: EventBus) -> None:
        bus.subscribe(Event.LEVEL_CLEARED, lambda **_: self.duck(FANFARE_DUCK[1]))

    def duck(self, seconds: float) -> None:
        self.duck_timer = seconds

    def target_level(self, mood: Mood, paused: bool, muted: bool) -> float:
        if not self.enabled or muted or mood is Mood.SILENT:
            return 0.0
        level = self.volume
        if paused:
            level *= PAUSE_LEVEL
        if self.duck_timer > 0:
            level *= FANFARE_DUCK[0]
        return level

    def update(self, dt: float, mood: Mood, paused: bool = False, muted: bool = False) -> None:
        self.duck_timer = max(0.0, self.duck_timer - dt)
        target = self.target_level(mood, paused, muted)
        step = FADE_SPEED * dt
        self.level = min(target, self.level + step) if self.level < target else max(target, self.level - step)
        if self.level <= 0.0 and target <= 0.0:
            if self.sequencer.step:  # faded out: start from the top next time
                self.stop()
            return
        if mood is not Mood.SILENT:
            self.sequencer.wanted = mood
        notes = self.sequencer.advance(dt)
        if not self.available:
            return
        for note in notes:
            self._play(note)
        for voice, channel in self._channels.items():
            channel.set_volume(self._voice_volume(voice))

    def _voice_volume(self, voice: str) -> float:
        level = VOICE_LEVEL[voice] * MUSIC_GAIN * self.level
        if voice in ("lead", "echo") and self.sequencer.mood is Mood.MENU:
            level *= MENU_LEAD_LEVEL
        return level

    def _play(self, note: Note) -> None:
        key = Note("lead", note.pitch, note.length) if note.voice == "echo" else note
        sound = self._sounds.get(key)
        if sound is not None:
            channel = self._channels[note.voice]
            channel.play(sound)
            channel.set_volume(self._voice_volume(note.voice))

    def stop(self) -> None:
        for channel in self._channels.values():
            channel.stop()
        self.sequencer.reset()
        self.level = 0.0
