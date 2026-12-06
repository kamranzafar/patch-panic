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

"""Tests for the quit-to-title dialog and the music volume shortcuts."""
from types import SimpleNamespace

import pygame
import pytest
from test_tutorial import FakeApp, tick

from patch_panic.app import App
from patch_panic.music import Mood
from patch_panic.run import Run
from patch_panic.events import Event
from patch_panic.config import Difficulty
from patch_panic.scenes import CheckpointScene, GameOverScene, InitialsScene, PlayScene, TitleScene
from patch_panic.settings import Settings
from patch_panic.stats import RunStats
from patch_panic.tutorial import TutorialScene
from patch_panic.world import Outcome


def key(k):
    return pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode="")


def click(pos):
    return pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)


@pytest.fixture
def app(tmp_path):
    fake = FakeApp(tmp_path)
    fake.stats = RunStats()  # the game over screen shows the run's stats
    return fake


@pytest.fixture
def play(app):
    scene = PlayScene(app, Run())
    app.change_scene(scene)
    return scene


# --- checkpoints ------------------------------------------------------------------------
def test_reaching_a_prime_level_saves_a_checkpoint(app):
    PlayScene(app, Run.classic(), level=7)
    assert app.save.checkpoint(Difficulty.NORMAL) == 7
    assert app.toast == "Checkpoint saved: level 7"
    PlayScene(app, Run.classic(), level=8)
    assert app.save.checkpoint(Difficulty.NORMAL) == 7


def test_daily_runs_do_not_save_checkpoints(app):
    PlayScene(app, Run.daily(), level=7)
    assert app.save.checkpoint(Difficulty.NORMAL) == 0


def test_classic_starts_at_level_1_without_a_checkpoint(app):
    TitleScene(app)._start_classic()
    assert isinstance(app.scene, PlayScene) and app.scene.world.level == 1


def test_classic_offers_the_checkpoints_reached(app):
    app.save.reach_checkpoint(Difficulty.NORMAL, 11)
    TitleScene(app)._start_classic()
    picker = app.scene
    assert isinstance(picker, CheckpointScene)
    assert [b.label() for b in picker.buttons] == ["Level 1", "Level 2", "Level 3", "Level 5", "Level 7",
                                                  "Level 11", "Back"]
    picker.handle_event(key(pygame.K_RETURN))
    assert app.scene.world.level == 11 and app.scene.world.score == 0


def test_checkpoint_picker_can_start_from_an_earlier_checkpoint(app):
    app.save.reach_checkpoint(Difficulty.NORMAL, 11)
    picker = CheckpointScene(app, Difficulty.NORMAL)
    picker.handle_event(click(picker.buttons[4].rect.center))
    assert app.scene.world.level == 7


# --- quit dialog ------------------------------------------------------------------------
def test_escape_asks_before_quitting_and_freezes_the_game(app, play):
    play.handle_event(key(pygame.K_ESCAPE))
    assert play.confirming_quit and app.titles == 0
    timer = play.world.spawn_timer
    tick(play, 1.0)
    assert play.world.spawn_timer == timer  # nothing moves while the dialog is open
    assert play.music_paused


@pytest.mark.parametrize("answer", [pygame.K_ESCAPE, pygame.K_n])
def test_escape_or_n_resumes(app, play, answer):
    play.handle_event(key(pygame.K_ESCAPE))
    play.handle_event(key(answer))
    assert not play.confirming_quit and app.titles == 0
    timer = play.world.spawn_timer
    tick(play, 0.5)
    assert play.world.spawn_timer < timer


@pytest.mark.parametrize("answer", [pygame.K_y, pygame.K_RETURN])
def test_y_or_enter_ends_the_run(app, play, answer):
    play.handle_event(key(pygame.K_ESCAPE))
    play.handle_event(key(answer))
    assert play.world.outcome is Outcome.QUIT
    assert isinstance(app.scene, GameOverScene) and app.titles == 0  # score 0: not a leaderboard score
    assert app.scene.panel_lines()[0] == "RUN ENDED"


def test_ending_a_run_with_a_good_score_goes_to_the_leaderboard(app, play):
    game_overs = []
    app.bus.subscribe(Event.GAME_OVER, lambda score: game_overs.append(score))
    play.world.score = 1234
    play.handle_event(key(pygame.K_ESCAPE))
    play.handle_event(key(pygame.K_y))
    assert isinstance(app.scene, InitialsScene) and game_overs == [1234]
    app.scene.handle_event(key(pygame.K_RETURN))
    assert app.save.best == 1234
    assert isinstance(app.scene, GameOverScene) and app.scene.panel_lines()[0] == "RUN ENDED"


def test_a_lost_level_still_says_system_failure(app, play):
    play.world.outcome = Outcome.FAILED
    play.on_failed()
    assert app.scene.panel_lines()[0] == "SYSTEM FAILURE"


def test_dialog_buttons(app, play):
    play.handle_event(key(pygame.K_ESCAPE))
    play.handle_event(click((5, 5)))  # a stray click outside the buttons does nothing
    assert play.confirming_quit and app.titles == 0
    play.handle_event(click(play.resume_button.rect.center))
    assert not play.confirming_quit
    play.handle_event(key(pygame.K_ESCAPE))
    play.handle_event(click(play.quit_button.rect.center))
    assert play.world.outcome is Outcome.QUIT and isinstance(app.scene, GameOverScene)


def test_clicks_do_not_reach_the_world_while_asking(app, play):
    gremlin = play.world.spawn_gremlin(play.world.computers[0])
    play.handle_event(key(pygame.K_ESCAPE))
    play.handle_event(click((int(gremlin.x), int(gremlin.y + gremlin.BODY_OFFSET_Y))))
    assert gremlin.is_alive


def test_leaving_the_tutorial_goes_to_the_title(app):
    tutorial = TutorialScene(app)
    app.change_scene(tutorial)
    tutorial.handle_event(key(pygame.K_ESCAPE))
    assert tutorial.confirming_quit  # mid-tutorial: ask
    tutorial.handle_event(key(pygame.K_y))
    assert app.titles == 1 and app.scene is tutorial  # straight to the title, no game over screen


def test_finished_tutorial_quits_without_asking(app):
    tutorial = TutorialScene(app)
    app.change_scene(tutorial)
    tutorial.index = len(tutorial.steps)
    tutorial.handle_event(key(pygame.K_ESCAPE))
    assert app.titles == 1 and not tutorial.confirming_quit
    assert tutorial.music_mood is Mood.PLAY


# --- music volume shortcuts -------------------------------------------------------------
def fake_app(music=True, muted=False):
    toasts = []
    app = SimpleNamespace(settings=Settings(music=music, music_volume=60), sounds=SimpleNamespace(muted=muted),
                          scene=SimpleNamespace(captures_keys=False), saved=0, toasts=toasts,
                          show_toast=toasts.append)
    app.save_settings = lambda: setattr(app, "saved", app.saved + 1)
    app.change_music_volume = lambda steps: App.change_music_volume(app, steps)
    return app


@pytest.mark.parametrize("k, volume", [(pygame.K_EQUALS, 70), (pygame.K_KP_PLUS, 70),
                                       (pygame.K_MINUS, 50), (pygame.K_KP_MINUS, 50)])
def test_volume_keys_change_and_save_the_music_volume(k, volume):
    app = fake_app()
    assert App._handle_global(app, key(k))
    assert app.settings.music_volume == volume and app.saved == 1
    assert app.toasts == [f"Music volume: {volume}%"]


def test_volume_keys_do_nothing_while_music_is_off():
    app = fake_app(music=False)
    App._handle_global(app, key(pygame.K_EQUALS))
    assert app.settings.music_volume == 60 and app.saved == 0
    assert "off" in app.toasts[0]


def test_volume_toast_mentions_mute():
    app = fake_app(muted=True)
    App._handle_global(app, key(pygame.K_MINUS))
    assert "muted" in app.toasts[0]


def test_volume_keys_ignored_while_typing():
    app = fake_app()
    app.scene.captures_keys = True  # e.g. entering initials
    assert not App._handle_global(app, key(pygame.K_MINUS))
    assert app.settings.music_volume == 60
