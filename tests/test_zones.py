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


"""Zones: a new floor and ambience every ZONE_LENGTH levels, and the banners that announce them."""
import random

import pygame
import pytest
from test_tutorial import FakeApp

from patch_panic import sprites
from patch_panic.config import (OS_COLORS, ZONE_LENGTH, ZONES, Color, starts_zone, zone_for_level, zone_index,
                                zone_title)
from patch_panic.effects import Effects
from patch_panic.events import EventBus
from patch_panic.render import Renderer
from patch_panic.run import Run
from patch_panic.scenes import LevelCompleteScene, PlayScene
from patch_panic.world import World


# --- which zone a level is in ----------------------------------------------------------
@pytest.mark.parametrize("level, zone", [(1, 0), (10, 0), (11, 1), (20, 1), (21, 2), (31, 3), (40, 3), (41, 4),
                                         (50, 4), (51, 4), (500, 4)])
def test_zones_change_every_ten_levels_and_the_last_one_never_ends(level, zone):
    assert ZONE_LENGTH == 10
    assert zone_index(level) == zone
    assert zone_for_level(level) is ZONES[zone]


def test_only_the_first_level_of_a_new_zone_starts_one():
    assert [n for n in range(1, 200) if starts_zone(n)] == [11, 21, 31, 41]


def test_zone_titles():
    assert zone_title(1) == "Zone 1: Office"
    assert zone_title(11) == "Zone 2: Server Room"
    assert zone_title(99) == "Zone 5: Meltdown"


# --- floors ----------------------------------------------------------------------------
def test_every_zone_has_a_floor_tile():
    assert len(sprites.ZONE_FLOORS) == len(ZONES)
    art = sprites.build_all()
    for zone, (tile, palette) in enumerate(sprites.ZONE_FLOORS):
        rows = tile()
        assert len(rows) == 16 and all(len(row) == 16 for row in rows)
        assert set("".join(rows)) <= set(palette), f"zone {zone} uses a colour its palette lacks"
        assert art[sprites.floor_name(zone)].get_size() == (16, 16)
    assert sprites.floor_name(0) == "floor"  # the first zone keeps the original sprite (and its PNG override)


def luminance(color):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in color)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# Things the player has to pick out of the floor at a glance.
MUST_STAND_OUT = (*OS_COLORS, Color.GREMLIN, Color.SURGE, Color.RED, Color.BLOAT, Color.ICE, Color.KILL9)


@pytest.mark.parametrize("zone", range(len(ZONES)))
def test_zone_floors_stay_dark_enough_for_the_game_to_read(zone):
    office = sprites.ZONE_FLOORS[0][1]["a"]
    floor = sprites.ZONE_FLOORS[zone][1]["a"]  # every tile is mostly "a"
    for color in MUST_STAND_OUT:
        assert contrast(color, floor) >= 0.95 * contrast(color, office), color


@pytest.mark.parametrize("zone", range(len(ZONES)))
def test_cables_show_on_their_floor_and_differ_from_surge_warnings(zone):
    floor = sprites.ZONE_FLOORS[zone][1]["a"]
    cable = ZONES[zone].cable
    assert contrast(cable, floor) >= 1.3
    assert sum(abs(a - b) for a, b in zip(cable, Color.SURGE_PATH)) >= 60  # warnings flash in SURGE_PATH


# --- drawing -----------------------------------------------------------------------------
@pytest.fixture(scope="module")
def renderer():
    pygame.init()
    screen = pygame.display.set_mode((1, 1))
    renderer = Renderer(pygame.Surface(screen.get_size()), sprites.load_sprites())
    renderer.surface = pygame.Surface((960, 640))
    return renderer


def world_at(level):
    run = Run()
    return World(level, 0, EventBus(), random.Random(level), run.level_config(level))


@pytest.mark.parametrize("level", [1, 11, 21, 31, 41, 77])
def test_every_zone_draws(renderer, level):
    renderer.draw_world(world_at(level), Effects(), t=1.3)
    renderer.draw_world(world_at(level), Effects(), t=2.9)  # lights blink, the alarm pulses


def test_office_floor_is_unchanged(renderer):
    background = renderer._level_background(world_at(1))
    tile = renderer.art["floor"]
    assert background.get_at((0, 0)) == tile.get_at((0, 0))
    assert not renderer._rack_lights.get(0)  # no racks, no vignette, no alarm in the office


def test_deeper_zones_get_wall_racks_with_lights(renderer):
    renderer._level_background(world_at(21))
    assert renderer._rack_lights[2]


# --- banners -----------------------------------------------------------------------------
@pytest.fixture
def app(tmp_path):
    return FakeApp(tmp_path)


def test_entering_a_new_zone_shows_a_banner(app):
    PlayScene(app, Run(), level=11)
    assert app.effects.banner.text == "ENTERING ZONE 2: SERVER ROOM"


def test_levels_inside_a_zone_show_no_banner(app):
    PlayScene(app, Run(), level=12)
    assert app.effects.banner is None
    PlayScene(app, Run(), level=1)
    assert app.effects.banner is None


def test_starting_from_a_checkpoint_inside_a_zone_names_it(app):
    PlayScene(app, Run.classic(start_level=13), level=13)
    assert app.effects.banner.text == "ENTERING ZONE 2: SERVER ROOM"


def test_the_level_cleared_panel_announces_the_next_zone(app):
    world = world_at(10)
    lines = LevelCompleteScene(app, world, Run()).panel_lines()
    assert "Next: Zone 2: Server Room" in lines
    assert lines[-1] == "Click to continue"
    assert not any(line.startswith("Next: Zone") for line in LevelCompleteScene(app, world_at(9), Run()).panel_lines())
    assert not any(line.startswith("Next: Zone") for line in LevelCompleteScene(app, world_at(50), Run()).panel_lines())


def test_a_banner_waits_for_the_one_on_screen():
    effects = Effects()
    effects.show_banner("ENTERING ZONE 2: SERVER ROOM")
    effects.show_banner("NEW THREAT: Splitter!")
    assert effects.banner.text == "ENTERING ZONE 2: SERVER ROOM"
    effects.update(effects.banner.life + 0.01)
    assert effects.banner.text == "NEW THREAT: Splitter!"
    effects.update(effects.banner.life + 0.01)
    assert effects.banner is None


def test_clearing_effects_drops_queued_banners():
    effects = Effects()
    effects.show_banner("one")
    effects.show_banner("two")
    effects.clear()
    effects.update(10)
    assert effects.banner is None
