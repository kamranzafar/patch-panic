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


"""BloatOS on an infected computer, the boot-up after a restore, and the reduced-motion setting."""
import random
from types import SimpleNamespace

import pygame
import pytest

from patch_panic import sprites
from patch_panic.app import App
from patch_panic.config import (BLOAT, BLOAT_BUBBLES_FROM, BLOAT_ESCAPE_FROM, BLOAT_ESCAPE_PERIOD, BLOAT_ESCAPE_TIME,
                                BLOAT_MAX_BUBBLES, BLOAT_MAX_POPUPS, BLOAT_POPUP_INTERVAL, BLOAT_POPUP_TEXT,
                                BLOAT_SWELL_FROM, BLOAT_SWELL_FULL, BLOAT_SWELL_MAX, OS_COLORS, RESTORE_CLOSE_TIME,
                                RESTORE_TIME, Color)
from patch_panic.effects import Effects
from patch_panic.entities import Computer
from patch_panic.events import EventBus
from patch_panic.render import (POPUP_SPOTS, POPUP_TITLES, Renderer, bloat_bubbles, bloat_escape, bloat_popups,
                                bloat_swell)
from patch_panic.run import Run
from patch_panic.settings import Settings
from patch_panic.world import World


# --- how long a machine has been infected ---------------------------------------------
def test_infection_time_counts_only_while_infected():
    c = Computer(100, 100, 0)
    c.tick(1.0)
    assert c.infected_for == 0
    c.os = BLOAT
    c.tick(1.0)
    c.tick(0.5)
    assert c.infected_for == pytest.approx(1.5)


def test_restoring_or_ejecting_resets_the_infection_time():
    c = Computer(100, 100, 0)
    c.os = BLOAT
    c.tick(5.0)
    c.restore()
    c.tick(0.1)
    assert c.infected_for == 0
    c.os = BLOAT
    c.tick(2.0)
    c.os = None  # a surge ejected it
    c.tick(0.1)
    assert c.infected_for == 0


def test_a_world_ages_its_infections():
    world = World(5, 0, EventBus(), random.Random(5), Run().level_config(5))
    computer = world.computers[0]
    computer.os = BLOAT
    world.update(0.5)
    assert computer.infected_for == pytest.approx(0.5)


# --- how bad it looks ------------------------------------------------------------------
def test_popups_pile_up_then_the_oldest_close():
    assert list(bloat_popups(0)) == [0]
    assert list(bloat_popups(BLOAT_POPUP_INTERVAL * 2 + 0.01)) == [0, 1, 2]
    many = bloat_popups(BLOAT_POPUP_INTERVAL * 20 + 0.01)
    assert len(many) == BLOAT_MAX_POPUPS and many[-1] == 20


def test_bubbles_start_late_and_grow_to_a_limit():
    assert bloat_bubbles(BLOAT_BUBBLES_FROM - 0.01) == 0
    assert bloat_bubbles(BLOAT_BUBBLES_FROM) == 1
    assert bloat_bubbles(1000) == BLOAT_MAX_BUBBLES
    counts = [bloat_bubbles(f / 10) for f in range(300)]
    assert counts == sorted(counts)  # never fewer over time


def test_popups_escape_now_and_then_once_it_has_been_a_while():
    assert bloat_escape(BLOAT_ESCAPE_FROM - 0.01) is None
    assert bloat_escape(BLOAT_ESCAPE_FROM + 0.1) == (0, pytest.approx(0.1 / BLOAT_ESCAPE_TIME))
    assert bloat_escape(BLOAT_ESCAPE_FROM + BLOAT_ESCAPE_TIME + 0.05) is None  # a gap between them
    assert bloat_escape(BLOAT_ESCAPE_FROM + BLOAT_ESCAPE_PERIOD + 0.1)[0] == 1


def test_the_case_swells_late_and_only_so_far():
    assert all(bloat_swell(f / 10) == 0 for f in range(int(BLOAT_SWELL_FROM * 10) + 1))
    late = [bloat_swell(BLOAT_SWELL_FULL + f / 10) for f in range(100)]
    assert max(late) == BLOAT_SWELL_MAX and min(late) >= 0


def test_every_joke_has_a_title_colour_and_there_are_spots_for_the_stack():
    assert len(POPUP_TITLES) >= len(BLOAT_POPUP_TEXT)
    assert len(POPUP_SPOTS) >= BLOAT_MAX_POPUPS


# --- drawing -----------------------------------------------------------------------------
@pytest.fixture(scope="module")
def renderer():
    pygame.init()
    pygame.display.set_mode((1, 1))
    return Renderer(pygame.Surface((960, 640)), sprites.load_sprites())


@pytest.mark.parametrize("infected_for", [0.0, 3.0, 5.0, 8.0, 12.0, 25.0, 300.0])
def test_an_infected_computer_draws_at_every_stage(renderer, infected_for):
    c = Computer(480, 320, 2)
    c.os, c.infected_for = BLOAT, infected_for
    renderer.draw_computer(c, t=infected_for)


def test_popups_stay_inside_the_screen(renderer):
    c = Computer(480, 320, 1)
    c.os, c.infected_for = BLOAT, 4.0  # popups only: nothing spills out yet
    renderer.surface.fill((1, 2, 3))
    renderer.draw_computer(c, t=0)
    case = pygame.Rect(c.x - 40, c.y - 40, 80, 82)
    outside = [(x, y) for x in range(case.left - 30, case.right + 30, 3) for y in range(case.top - 60, case.top, 3)]
    assert all(renderer.surface.get_at(p)[:3] == (1, 2, 3) for p in outside)


def test_a_rebooting_infected_computer_shows_only_the_reboot(renderer):
    c = Computer(480, 320, 1)
    c.os, c.infected_for, c.fried = BLOAT, 30.0, 2.0
    renderer.surface.fill((1, 2, 3))
    renderer.draw_computer(c, t=0)
    above = [(x, y) for x in range(c.x - 40, c.x + 40, 3) for y in range(c.y - 100, c.y - 42, 3)]
    assert all(renderer.surface.get_at(p)[:3] == (1, 2, 3) for p in above)  # no bubbles, no escaping pop-ups


# --- restoring ---------------------------------------------------------------------------
def infected(native=0, infected_for=12.0):
    c = Computer(480, 320, native)
    c.os, c.infected_for = BLOAT, infected_for
    return c


def test_a_restored_machine_is_clean_at_once_and_plays_its_boot_up():
    c = infected()
    c.restore()
    assert c.is_clean and c.since_restore == 0 and c.cleared_infection == 12.0
    c.tick(RESTORE_TIME / 2)
    assert c.since_restore == pytest.approx(RESTORE_TIME / 2)
    c.tick(RESTORE_TIME)
    assert c.since_restore is None


def test_restoring_an_ejected_os_has_no_popups_to_close(renderer):
    c = Computer(480, 320, 0)
    c.os = None
    c.restore()
    assert c.cleared_infection == 0
    assert renderer.restore_close_time(c) == 0


def test_retrying_a_tutorial_step_does_not_boot_every_machine():
    world = World(5, 0, EventBus(), random.Random(5), Run().level_config(5))
    world.reset_board()
    assert all(c.since_restore is None for c in world.computers)


@pytest.mark.parametrize("since", [0.0, 0.1, 0.3, 0.45, 0.8, 1.0, 1.14])
def test_every_moment_of_a_restore_draws(renderer, since):
    c = infected()
    c.restore()
    c.since_restore = since
    renderer.draw_computer(c, t=0)


def test_popups_close_before_the_os_boots(renderer):
    c = infected()
    c.restore()
    screen = pygame.Rect(c.x - 27, c.y - 32, 54, 33)
    c.since_restore = 0.0
    renderer.draw_computer(c, t=0)
    assert renderer.surface.get_at((screen.x + 1, screen.bottom - 2))[:3] == Color.BLOAT_SCREEN
    c.since_restore = RESTORE_CLOSE_TIME + 0.01
    renderer.draw_computer(c, t=0)
    r, g, b = OS_COLORS[0]
    assert renderer.surface.get_at((screen.x + 1, screen.y + 1))[:3] == (r // 5, g // 5, b // 5)


# --- reduced motion ----------------------------------------------------------------------
@pytest.fixture
def calm(renderer):
    renderer.reduced_motion = True
    yield renderer
    renderer.reduced_motion = False


def test_reduced_motion_keeps_an_infection_on_its_screen(calm):
    c = infected(infected_for=30.0)  # long enough for every effect
    calm.surface.fill((1, 2, 3))
    for t in (0.0, 0.7, 1.9):
        c.infected_for = 30.0 + t
        calm.draw_computer(c, t=t)
    above = [(x, y) for x in range(c.x - 50, c.x + 50, 3) for y in range(c.y - 110, c.y - 42, 3)]
    assert all(calm.surface.get_at(p)[:3] == (1, 2, 3) for p in above)  # no bubbles, no escaping pop-ups
    beside = [(c.x - 40, c.y), (c.x + 39, c.y)]  # where a swollen case would reach
    assert all(calm.surface.get_at(p)[:3] == (1, 2, 3) for p in beside)


def test_reduced_motion_stops_the_flicker(calm):
    c = infected()
    screen_corner = (c.x - 26, c.y - 2)
    colours = set()
    for f in (12.0, 12.2, 12.4, 12.6):
        c.infected_for = f
        calm.draw_computer(c, t=f)
        colours.add(tuple(calm.surface.get_at(screen_corner)))
    assert len(colours) == 1


def test_reduced_motion_skips_the_popups_slamming_shut(calm):
    c = infected()
    c.restore()
    assert calm.restore_close_time(c) == 0


def zone_frames(renderer, level, times):
    world = World(level, 0, EventBus(), random.Random(level), Run().level_config(level))
    world.computers.clear()  # just the floor and its ambience
    world.cables.clear()
    frames = []
    for t in times:
        renderer.draw_world(world, Effects(), t)
        frames.append(pygame.image.tobytes(renderer.surface, "RGB"))
    return frames


def test_reduced_motion_holds_the_zone_ambience_still(calm):
    frames = zone_frames(calm, 41, (0.0, 0.37, 0.9, 1.6))  # Meltdown: rack lights and the alarm glow
    assert all(frame == frames[0] for frame in frames)


def test_the_zone_ambience_moves_without_reduced_motion(renderer):
    frames = zone_frames(renderer, 41, (0.0, 0.37, 0.9, 1.6))
    assert len(set(frames)) > 1


def test_reduced_motion_is_a_saved_setting_the_renderer_follows():
    app = SimpleNamespace(settings=Settings(reduced_motion=True), effects=SimpleNamespace(),
                          renderer=SimpleNamespace(), music=SimpleNamespace())
    App.apply_settings(app)
    assert app.renderer.reduced_motion
