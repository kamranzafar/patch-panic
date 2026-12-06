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


"""Menu buttons click softly; buttons that go back or cancel click with a lower tone."""
import array

import pygame
import pytest
from test_tutorial import FakeApp

from patch_panic.audio import MIXER_SETTINGS, SOUND_DEFS, SoundBank, synthesize
from patch_panic.run import Run
from patch_panic.scenes import CheckpointScene, LeaderboardScene, PlayScene, SettingsScene, TitleScene


def key(k):
    return pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode="")


def click(pos):
    return pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)


@pytest.fixture
def app(tmp_path):
    return FakeApp(tmp_path)


# --- the sounds ---------------------------------------------------------------------------
def test_back_is_lower_than_click_and_both_are_quiet():
    (click_segment,), click_volume = SOUND_DEFS["click"]
    (back_segment,), back_volume = SOUND_DEFS["back"]
    assert max(back_segment[:2]) < min(click_segment[:2])
    loudest_game_sound = max(volume for name, (_, volume) in SOUND_DEFS.items() if name not in ("click", "back"))
    assert max(click_volume, back_volume) < loudest_game_sound / 2


def test_a_sine_tone_is_smooth_where_a_square_wave_jumps():
    sine = array.array("h", synthesize([(440, 440, 0.05, "sine")], 0.5, 22050, 1))
    square = array.array("h", synthesize([(440, 440, 0.05)], 0.5, 22050, 1))
    assert max(abs(b - a) for a, b in zip(sine, sine[1:])) < 2000
    assert max(abs(b - a) for a, b in zip(square, square[1:])) > 10000
    assert max(map(abs, sine)) <= 0.5 * 32767


@pytest.fixture
def mixer():
    pygame.mixer.pre_init(**MIXER_SETTINGS)
    pygame.mixer.init()
    yield
    pygame.mixer.quit()


def test_the_sound_bank_has_both_clicks(mixer):
    bank = SoundBank()
    bank.play("click")
    bank.play("back")  # must not raise


# --- which buttons click ------------------------------------------------------------------
def test_a_menu_button_clicks_then_acts(app):
    title = TitleScene(app)
    scores = title.buttons[3]
    title.handle_event(click(scores.rect.center))
    assert app.sounds.played == ["click"] and isinstance(app.scene, LeaderboardScene)


def test_a_number_key_clicks_like_its_button(app):
    TitleScene(app).handle_event(key(pygame.K_4))
    assert app.sounds.played == ["click"]


def test_missing_every_button_is_silent(app):
    TitleScene(app).handle_event(click((2, 2)))
    assert app.sounds.played == []


@pytest.mark.parametrize("scene", [LeaderboardScene, SettingsScene, lambda app: CheckpointScene(app, Run().difficulty)])
def test_back_buttons_and_escape_use_the_lower_tone(app, scene):
    screen = scene(app)
    screen.handle_event(click(screen.back_button.rect.center))
    screen.handle_event(key(pygame.K_ESCAPE))
    assert app.sounds.played == ["back", "back"] and app.titles == 2


def test_the_volume_button_clicks_on_each_step(app):
    settings = SettingsScene(app)
    for _ in range(2):
        settings.handle_event(click(settings.volume_button.rect.midleft))
    assert app.sounds.played == ["click", "click"]


def test_the_quit_dialog_clicks_to_end_and_goes_back_to_resume(app):
    play = PlayScene(app, Run())
    app.change_scene(play)
    play.handle_event(key(pygame.K_ESCAPE))  # opens the dialog: not a button
    play.handle_event(key(pygame.K_n))
    play.handle_event(key(pygame.K_ESCAPE))
    play.handle_event(key(pygame.K_y))
    assert app.sounds.played == ["back", "click"]
