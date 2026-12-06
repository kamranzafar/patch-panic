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

"""All drawing. Reads game state; never changes it."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

import pygame

from . import sprites
from .config import (ATTENTION_RADIUS, BLOAT, BLOAT_BUBBLES_FROM, BLOAT_ESCAPE_FROM, BLOAT_ESCAPE_PERIOD,
                     BLOAT_ESCAPE_TIME, BLOAT_MAX_BUBBLES, BLOAT_MAX_POPUPS, BLOAT_POPUP_INTERVAL, BLOAT_POPUP_TEXT,
                     BLOAT_SWELL_FROM, BLOAT_SWELL_FULL, BLOAT_SWELL_MAX, DISK_BLINK_TIME, DYING_TIME, HEIGHT,
                     HUD_HEIGHT, INSTALL_WARN_TIME, KILL9_BLINK_TIME, KILL9_TIME, OS_COLORS, RESTORE_BLINK_TIME,
                     RESTORE_BOOT_TIME, RESTORE_CLOSE_TIME, SABOTAGE_TIME, WIDTH, ZONES, Color, Gremlins, Zone,
                     zone_index)
from .effects import Effects
from .entities import Computer, Disk, Gremlin, GremlinState, Honeypot, Kill9Bomb, Point, PowerUp, Surge
from .world import World


class Fonts:
    def __init__(self) -> None:
        self.big = pygame.font.Font(None, 96)
        self.medium = pygame.font.Font(None, 44)
        self.normal = pygame.font.Font(None, 30)
        self.small = pygame.font.Font(None, 22)


@dataclass
class RackLight:
    """One blinking light on a zone's wall racks."""
    rect: pygame.Rect
    period: float  # seconds per blink
    phase: float   # seconds


RACK_WIDTH = 18          # server racks along the left and right walls
RACK_LIGHT_SIZE = 3
RACK_LIGHT_SPACING = 14
ALARM_ALPHA = 70         # strongest edge glow of a zone with an alarm
ALARM_PULSE_SPEED = 2.4  # radians per second: one slow pulse every ~2.6 s


# ------------------------------------------------------------ BloatOS
# Where each pop-up window opens on an infected screen (from its top-left), cascading like real ones.
POPUP_SPOTS = ((1, 1), (8, 9), (3, 16), (11, 4), (6, 13), (2, 6))
POPUP_TITLES = ((200, 50, 60), (220, 170, 30), (50, 100, 210), (170, 60, 170), (90, 150, 30), (230, 110, 30))
BUBBLE_RISE = 44  # pixels a bubble rises before it pops


def bloat_popups(infected_for: float) -> range:
    """Which pop-ups are open (each index is one window, opened in turn): they pile up, then the oldest close."""
    newest = int(infected_for / BLOAT_POPUP_INTERVAL)
    return range(max(0, newest - BLOAT_MAX_POPUPS + 1), newest + 1)


def bloat_bubbles(infected_for: float) -> int:
    """How many bubbles rise from the case: none at first, then more over time."""
    if infected_for < BLOAT_BUBBLES_FROM:
        return 0
    return min(BLOAT_MAX_BUBBLES, 1 + int((infected_for - BLOAT_BUBBLES_FROM) / 3))


def bloat_escape(infected_for: float) -> tuple[int, float] | None:
    """The pop-up floating away from the screen right now, as (index, 0..1 progress), or None."""
    if infected_for < BLOAT_ESCAPE_FROM:
        return None
    n, age = divmod(infected_for - BLOAT_ESCAPE_FROM, BLOAT_ESCAPE_PERIOD)
    return (int(n), age / BLOAT_ESCAPE_TIME) if age < BLOAT_ESCAPE_TIME else None


def bloat_swell(infected_for: float) -> int:
    """Pixels the case bulges out on each side: nothing at first, then a slow throb that grows."""
    grown = (infected_for - BLOAT_SWELL_FROM) / (BLOAT_SWELL_FULL - BLOAT_SWELL_FROM)
    if grown <= 0:
        return 0
    throb = 0.5 + 0.5 * math.sin(infected_for * 3)
    return round(min(1.0, grown) * BLOAT_SWELL_MAX * throb)


class Renderer:
    def __init__(self, surface: pygame.Surface, art: dict[str, pygame.Surface]) -> None:
        self.surface = surface
        self.art = art
        self.fonts = Fonts()
        self._flipped: dict[str, pygame.Surface] = {}
        self._floor = self._build_floor("floor")
        self._zone_floors: dict[int, pygame.Surface] = {}
        self._rack_lights: dict[int, list[RackLight]] = {}
        self._alarm_glows: dict[int, pygame.Surface] = {}
        self._ice = self._build_ice_bubble()
        self._popups = self._build_popups(13)          # on an infected screen
        self._big_popups = self._build_popups(18)      # escaping it, so the joke can be read
        self._bubbles = [self._build_bubble(r) for r in range(4, 9)]
        self._swollen: dict[tuple[str, int], pygame.Surface] = {}
        self._level_bg: pygame.Surface | None = None
        self._level_bg_world: World | None = None
        self._shake_layer = pygame.Surface((WIDTH, HEIGHT))
        self.colourblind = False  # stamp a shape on disks and computers (a player setting)
        self.reduced_motion = False  # calm ambience: steady lights, no pulsing, bubbling or swelling (a setting)

    # -------------------------------------------------------------- helpers
    def sprite(self, name: str, flip: bool = False) -> pygame.Surface:
        if not flip:
            return self.art[name]
        if name not in self._flipped:
            self._flipped[name] = pygame.transform.flip(self.art[name], True, False)
        return self._flipped[name]

    def blit_center(self, image: pygame.Surface, center: Point) -> None:
        self.surface.blit(image, image.get_rect(center=(round(center[0]), round(center[1]))))

    def text(self, text: str, font: pygame.font.Font, color, pos: Point,
             anchor: str = "center", shadow: bool = True) -> pygame.Rect:
        image = font.render(text, True, color)
        rect = image.get_rect(**{anchor: pos})
        if shadow:
            self.surface.blit(font.render(text, True, Color.BLACK), rect.move(2, 2))
        self.surface.blit(image, rect)
        return rect

    def _build_floor(self, sprite: str) -> pygame.Surface:
        floor = pygame.Surface((WIDTH, HEIGHT))
        tile = self.art[sprite]
        for ty in range(0, HEIGHT, tile.get_height()):
            for tx in range(0, WIDTH, tile.get_width()):
                floor.blit(tile, (tx, ty))
        return floor

    @staticmethod
    def _build_ice_bubble() -> pygame.Surface:
        ice = pygame.Surface((64, 64), pygame.SRCALPHA)
        pygame.draw.circle(ice, (*Color.ICE, 100), (32, 32), 30)
        pygame.draw.circle(ice, (*Color.WHITE, 190), (32, 32), 30, 2)
        pygame.draw.arc(ice, (*Color.WHITE, 220), (10, 10, 30, 30), 1.7, 2.8, 3)
        return ice

    # ---------------------------------------------------------------- zones
    def _zone_floor(self, zone: int) -> pygame.Surface:
        """A zone's tiled floor with its wall racks and vignette, built the first time the zone is reached."""
        if zone not in self._zone_floors:
            config = ZONES[zone]
            floor = self._floor.copy() if zone == 0 else self._build_floor(sprites.floor_name(zone))
            if config.led:
                self._build_racks(floor, zone, config)
            if config.vignette:
                floor.blit(self._edge_glow(Color.BLACK, config.vignette), (0, 0))
            self._zone_floors[zone] = floor
        return self._zone_floors[zone]

    def _build_racks(self, floor: pygame.Surface, zone: int, config: Zone) -> None:
        """Draw racks down both side walls, with every light dark; draw_zone_ambience lights them."""
        body = sprites.shade(config.led, 0.08)
        edge = sprites.shade(config.led, 0.22)
        unlit = sprites.shade(config.led, 0.3)
        rng = random.Random(zone)  # the same lights blink the same way every time
        lights = []
        for left in (0, WIDTH - RACK_WIDTH):
            rack = pygame.Rect(left, HUD_HEIGHT, RACK_WIDTH, HEIGHT - HUD_HEIGHT)
            floor.fill(body, rack)
            pygame.draw.line(floor, edge, (rack.right - 1 if left == 0 else rack.x, rack.y),
                             (rack.right - 1 if left == 0 else rack.x, rack.bottom))
            for y in range(HUD_HEIGHT + 10, HEIGHT - 8, RACK_LIGHT_SPACING):
                pygame.draw.line(floor, edge, (rack.x + 2, y - 4), (rack.right - 3, y - 4))  # a shelf
                for x in (left + 4, left + RACK_WIDTH - 4 - RACK_LIGHT_SIZE):
                    rect = pygame.Rect(x, y, RACK_LIGHT_SIZE, RACK_LIGHT_SIZE)
                    floor.fill(unlit, rect)
                    if rng.random() < 0.6:  # not every slot has a busy light
                        lights.append(RackLight(rect, rng.uniform(0.6, 2.4), rng.uniform(0, 2.4)))
        self._rack_lights[zone] = lights

    @staticmethod
    def _edge_glow(color, strength: int) -> pygame.Surface:
        """A full-screen layer in `color` that is clear in the middle and fades in towards the edges."""
        w, h = 48, 32  # computed small, then smoothly scaled up
        small = pygame.Surface((w, h), pygame.SRCALPHA)
        for y in range(h):
            for x in range(w):
                dx, dy = (x + 0.5) / w * 2 - 1, (y + 0.5) / h * 2 - 1
                d = math.hypot(dx, dy) / math.sqrt(2)  # 0 at the centre, 1 in the corners
                fade = max(0.0, (d - 0.45) / 0.55)
                small.set_at((x, y), (*color, round(strength * fade * fade)))
        return pygame.transform.smoothscale(small, (WIDTH, HEIGHT))

    def _alarm_glow(self, zone: int) -> pygame.Surface:
        if zone not in self._alarm_glows:
            self._alarm_glows[zone] = self._edge_glow(ZONES[zone].alarm, ALARM_ALPHA)
        return self._alarm_glows[zone]

    def draw_zone_ambience(self, zone: int, t: float) -> None:
        """What moves on a zone's floor: blinking rack lights and, in the last zone, the alarm glow."""
        config = ZONES[zone]
        if config.led:
            for light in self._rack_lights.get(zone, ()):
                if self.reduced_motion:
                    lit = light.phase < light.period * 0.5  # some on, some off, and staying that way
                else:
                    lit = (t + light.phase) % light.period < light.period * 0.5
                if lit:
                    self.surface.fill(config.led, light.rect)
        if config.alarm:
            pulse = 0.5 if self.reduced_motion else 0.5 + 0.5 * math.sin(t * ALARM_PULSE_SPEED)
            glow = self._alarm_glow(zone)
            glow.set_alpha(round(255 * (0.3 + 0.7 * pulse)))
            self.surface.blit(glow, (0, 0))

    @staticmethod
    def _build_popups(size: int) -> list[pygame.Surface]:
        """A little bloatware window for each joke: coloured title bar, close box, body text."""
        font = pygame.font.Font(None, size)
        bar = max(4, size // 3)
        popups = []
        for text, title in zip(BLOAT_POPUP_TEXT, POPUP_TITLES):
            label = font.render(text, False, Color.BLACK)
            w, h = label.get_width() + 6, label.get_height() + bar + 5
            popup = pygame.Surface((w, h))
            popup.fill((225, 225, 212))
            popup.fill(title, (0, 0, w, bar + 1))
            popup.fill(Color.WHITE, (w - bar - 1, 1, bar - 1, bar - 1))  # close box (that never works)
            pygame.draw.rect(popup, Color.BLACK, popup.get_rect(), 1)
            popup.blit(label, (3, bar + 3))
            popups.append(popup)
        return popups

    @staticmethod
    def _build_bubble(radius: int) -> pygame.Surface:
        bubble = pygame.Surface((radius * 2 + 2, radius * 2 + 2), pygame.SRCALPHA)
        center = (radius + 1, radius + 1)
        pygame.draw.circle(bubble, (*Color.BLOAT, 200), center, radius)
        pygame.draw.circle(bubble, (190, 235, 110), center, radius, 1)
        bubble.fill((240, 255, 210), (radius - radius // 3, radius - radius // 2, 2, 2))  # glint
        return bubble

    def _swollen_case(self, name: str, swell: int) -> pygame.Surface:
        key = (name, swell)
        if key not in self._swollen:
            art = self.art[name]
            self._swollen[key] = pygame.transform.scale(art, (art.get_width() + 2 * swell,
                                                              art.get_height() + 2 * swell))
        return self._swollen[key]

    def _level_background(self, world: World) -> pygame.Surface:
        """The zone's floor plus this level's network cables, cached per level."""
        if self._level_bg_world is not world:
            zone = zone_index(world.level)
            self._level_bg = self._zone_floor(zone).copy()
            for a, b in world.cables:
                pygame.draw.line(self._level_bg, ZONES[zone].cable, a.cable_anchor(), b.cable_anchor(), 3)
            self._level_bg_world = world
        return self._level_bg

    # ---------------------------------------------------------------- world
    def draw_floor(self) -> None:
        self.surface.blit(self._floor, (0, 0))

    def draw_world(self, world: World, effects: Effects, t: float) -> None:
        strength = effects.shake_strength
        if strength <= 0:
            self._draw_world(world, effects, t)
            return
        screen, self.surface = self.surface, self._shake_layer
        try:
            self._draw_world(world, effects, t)
        finally:
            self.surface = screen
        offset = (round(math.sin(t * 91) * strength), round(math.cos(t * 67) * strength))
        screen.fill(Color.BLACK)
        screen.blit(self._shake_layer, offset)

    def _draw_world(self, world: World, effects: Effects, t: float) -> None:
        self.surface.blit(self._level_background(world), (0, 0))
        self.draw_zone_ambience(zone_index(world.level), t)
        if world.is_shielded and (world.shield_timer > 2 or int(t * 6) % 2):
            for a, b in world.cables:
                pygame.draw.line(self.surface, Color.ICE, a.cable_anchor(), b.cable_anchor(), 3)
        for surge in world.surges:
            pygame.draw.line(self.surface, Color.SURGE_PATH, surge.pos, surge.dst.cable_anchor(), 4)
        warn_color = Color.SURGE if int(t * 16) % 2 else Color.SURGE_PATH
        for warning in world.surge_warnings:
            pygame.draw.line(self.surface, warn_color, warning.src.cable_anchor(), warning.dst.cable_anchor(), 4)
        for a, b in world.cables_about_to_spark:
            pygame.draw.line(self.surface, warn_color, a.cable_anchor(), b.cable_anchor(), 4)

        if world.honeypot:
            self.draw_honeypot(world.honeypot, t)

        # computers and live gremlins, back to front
        standing = world.computers + world.alive_gremlins
        for obj in sorted(standing, key=lambda o: (o.y, isinstance(o, Gremlin))):
            if isinstance(obj, Gremlin):
                self.draw_gremlin(obj, t)
            else:
                self.draw_computer(obj, t)
        for gremlin in world.alive_gremlins:
            if gremlin.state is GremlinState.INSTALL and gremlin.target is not None:
                self.draw_progress_ring(gremlin, gremlin.target.install, world.config.install_time, t)
            elif gremlin.state is GremlinState.SABOTAGE:
                self.draw_progress_ring(gremlin, gremlin.timer / SABOTAGE_TIME, SABOTAGE_TIME, t)
        if world.dragging is not None:
            self.draw_snap_targets(world, world.dragging.kind, t)

        for disk in world.disks:
            self.draw_disk(disk, t)
        for gremlin in world.gremlins:
            if not gremlin.is_alive:
                self.draw_gremlin(gremlin, t)
        for surge in world.surges:
            self.draw_surge(surge)
        if world.is_frozen:
            for gremlin in world.alive_gremlins:
                self.surface.blit(self._ice, (gremlin.x - 32, gremlin.y - 44))
        if world.kill9:
            self.draw_kill9(world.kill9, t)
        if world.powerup:
            self.draw_powerup(world.powerup, t)
        self.draw_effects(effects)

    def draw_computer(self, c: Computer, t: float) -> None:
        x, y = c.x, c.y
        bloated = c.os == BLOAT and not c.is_rebooting
        swell = bloat_swell(c.infected_for) if bloated and not self.reduced_motion else 0
        pygame.draw.ellipse(self.surface, Color.SHADOW, (x - 38 - swell, y + 25, 76 + 2 * swell, 16))
        case = f"computer_{c.native}"
        if swell:
            self.surface.blit(self._swollen_case(case, swell), (x - 36 - swell, y - 38 - swell))
        else:
            self.surface.blit(self.art[case], (x - 36, y - 38))
        screen = pygame.Rect(x - 27, y - 32, 54, 33)
        if c.is_rebooting:
            self.surface.blit(self.art[f"static{int(t * 14) % 2}"], screen)
            if int(t * 10) % 2:
                self.blit_center(self.art["bolt"], screen.center)
        elif c.os is None:
            if int(t * 2) % 2:
                self.blit_center(self.art["no_os"], screen.center)
        elif c.os == BLOAT:
            self.draw_bloat_screen(c, screen)
        elif c.since_restore is not None:
            self.draw_restore(c, screen)
        else:
            self.draw_clean_screen(c, screen)
        if c.install > 0:
            bar = pygame.Rect(screen.x + 3, screen.bottom - 6, screen.w - 6, 4)
            self.surface.fill(Color.BLACK, bar)
            self.surface.fill(Color.RED, (bar.x, bar.y, bar.w * c.install, bar.h))
        if self.colourblind:
            self.blit_center(self.art[f"glyph_{c.native}"], (x, y + 6))  # on the colour stripe
        if bloated:
            self.draw_bloat_overflow(c, screen)

    def draw_bloat_screen(self, c: Computer, screen: pygame.Rect) -> None:
        """BloatOS at work: the screen flickers and pop-up windows pile up behind its logo."""
        f = c.infected_for
        flicker = not self.reduced_motion and int(f * 3) % 2 == 0
        self.draw_bloat_popups(c, screen, list(bloat_popups(f)), Color.BLOAT_SCREEN_ALT if flicker
                               else Color.BLOAT_SCREEN)

    def draw_bloat_popups(self, c: Computer, screen: pygame.Rect, popups: list[int], background) -> None:
        self.surface.fill(background, screen)
        clip = self.surface.get_clip()
        self.surface.set_clip(screen)
        for i in popups:
            self.surface.blit(self._popups[(i + c.native) % len(self._popups)], self._popup_spot(screen, i))
        self.surface.set_clip(clip)
        self.blit_center(self.art["logo_bloat"], screen.center)

    @staticmethod
    def _popup_spot(screen: pygame.Rect, i: int) -> Point:
        dx, dy = POPUP_SPOTS[i % len(POPUP_SPOTS)]
        return screen.x + dx, screen.y + dy

    def draw_clean_screen(self, c: Computer, screen: pygame.Rect) -> None:
        r, g, b = OS_COLORS[c.os]
        self.surface.fill((r // 5, g // 5, b // 5), screen)
        self.blit_center(self.art[f"logo_{c.os}"], screen.center)

    def restore_close_time(self, c: Computer) -> float:
        """How long the pop-ups take to slam shut after a restore: none to close, or reduced motion, skips it."""
        return 0.0 if self.reduced_motion or c.cleared_infection <= 0 else RESTORE_CLOSE_TIME

    def draw_restore(self, c: Computer, screen: pygame.Rect) -> None:
        """After a restore: BloatOS's pop-ups slam shut, the machine's own OS boots, then it blinks."""
        age, close = c.since_restore, self.restore_close_time(c)
        if age < close:
            popups = list(bloat_popups(c.cleared_infection))
            closed = min(len(popups), int(age / close * (len(popups) + 1)))  # newest first; then a beat
            self.draw_bloat_popups(c, screen, popups[:len(popups) - closed], Color.BLOAT_SCREEN)
            if 0 < closed <= len(popups):  # a white outline where the last one slammed shut
                i = popups[len(popups) - closed]
                size = self._popups[(i + c.native) % len(self._popups)].get_size()
                outline = pygame.Rect(self._popup_spot(screen, i), size).clip(screen)
                pygame.draw.rect(self.surface, Color.WHITE, outline, 1)
            return
        self.draw_clean_screen(c, screen)
        boot = (age - close) / RESTORE_BOOT_TIME
        if boot < 1:
            bar = pygame.Rect(screen.x + 6, screen.bottom - 6, screen.w - 12, 3)
            self.surface.fill(Color.BLACK, bar)
            self.surface.fill(OS_COLORS[c.os], (bar.x, bar.y, round(bar.w * boot), bar.h))
            return
        blink = min(1.0, (age - close - RESTORE_BOOT_TIME) / RESTORE_BLINK_TIME)
        overlay = pygame.Surface(screen.size, pygame.SRCALPHA)
        overlay.fill((255, 255, 255, round((90 if self.reduced_motion else 200) * (1 - blink))))
        self.surface.blit(overlay, screen)

    def draw_bloat_overflow(self, c: Computer, screen: pygame.Rect) -> None:
        """What spills out of a machine that has been infected a while: bubbles, then escaping pop-ups."""
        if self.reduced_motion:
            return
        f = c.infected_for
        for j in range(bloat_bubbles(f)):
            period = 1.8 + 0.4 * j
            progress = ((f - BLOAT_BUBBLES_FROM + 0.6 * j) % period) / period
            bubble = self._bubbles[min(len(self._bubbles) - 1, j % 2 + round(progress * 2))]
            bubble.set_alpha(round(255 * min(1.0, (1 - progress) / 0.4)))  # fades out near the top
            bx = c.x - 18 + 18 * j + 3 * math.sin(progress * 6 + j)
            self.blit_center(bubble, (bx, screen.top - 4 - progress * BUBBLE_RISE))
        escaping = bloat_escape(f)
        if escaping:
            n, progress = escaping
            popup = self._big_popups[(n * 5 + c.native) % len(self._big_popups)]
            popup.set_alpha(round(255 * min(1.0, 2 * (1 - progress))))
            self.blit_center(popup, (c.x + 10 * math.sin(progress * 3), screen.top - 10 - 40 * progress))
            popup.set_alpha(None)

    def draw_progress_ring(self, g: Gremlin, progress: float, duration: float, t: float) -> None:
        """A ring around a busy gremlin (installing, sabotaging) that fills up, flashing red near the end."""
        progress = min(1.0, progress)
        center = (g.x, g.y + Gremlin.BODY_OFFSET_Y)
        rect = pygame.Rect(0, 0, 60, 60)
        rect.center = (round(center[0]), round(center[1]))
        warn = (1 - progress) * duration < INSTALL_WARN_TIME
        color = (Color.RED if int(t * 12) % 2 else Color.WHITE) if warn else Color.INSTALL_RING
        pygame.draw.circle(self.surface, Color.INSTALL_RING_BACK, rect.center, 30, 2)
        if progress > 0:
            top = math.pi / 2  # pygame arcs run anticlockwise, so clockwise fill ends at the top
            pygame.draw.arc(self.surface, color, rect, top - progress * math.tau, top, 4)

    def draw_snap_targets(self, world: World, kind: int, t: float) -> None:
        """Outline every computer that would accept the disk being dragged."""
        color = OS_COLORS[kind] if int(t * 4) % 2 else Color.SNAP_HIGHLIGHT
        for computer in world.computers:
            if computer.accepts(kind):
                pygame.draw.rect(self.surface, color, computer.rect.inflate(10, 10), 2, border_radius=8)

    def draw_honeypot(self, honeypot: Honeypot, t: float) -> None:
        pulse = 0.5 + 0.5 * math.sin(t * 6)
        glow = pygame.Surface((120, 120), pygame.SRCALPHA)
        pygame.draw.circle(glow, (*Color.HONEYPOT, int(40 + 50 * pulse)), (60, 60), 50)
        self.surface.blit(glow, (honeypot.x - 60, honeypot.y - 64))
        pygame.draw.ellipse(self.surface, Color.SHADOW, (honeypot.x - 38, honeypot.y + 25, 76, 16))
        self.surface.blit(self.art["honeypot"], (honeypot.x - 36, honeypot.y - 38))
        self.blit_center(self.art[f"star{int(t * 5) % 2}"], (honeypot.x, honeypot.y - 16))

    def draw_kill9(self, bomb: Kill9Bomb, t: float) -> None:
        """A round bomb with a sparking fuse, `-9` on its face and a ring that runs down with its timer."""
        if bomb.timer < KILL9_BLINK_TIME and int(t * 10) % 2:
            return
        x, y = round(bomb.x), round(bomb.y)
        pulse = 0.5 + 0.5 * math.sin(t * 8)
        glow = pygame.Surface((100, 100), pygame.SRCALPHA)
        pygame.draw.circle(glow, (*Color.KILL9, int(40 + 60 * pulse)), (50, 50), 44)
        self.surface.blit(glow, (x - 50, y - 50))
        pygame.draw.ellipse(self.surface, Color.SHADOW, (x - 22, y + 16, 44, 10))
        pygame.draw.line(self.surface, Color.GREY, (x + 10, y - 16), (x + 18, y - 26), 3)  # fuse
        spark = Color.YELLOW if int(t * 16) % 2 else Color.WHITE
        pygame.draw.circle(self.surface, spark, (x + 19, y - 28), 4 + round(2 * pulse))
        pygame.draw.circle(self.surface, Color.KILL9_BODY, (x, y), 20)
        pygame.draw.circle(self.surface, Color.KILL9, (x, y), 20, 2)
        self.text("-9", self.fonts.normal, Color.KILL9, (x, y + 1), shadow=False)
        ring = pygame.Rect(0, 0, 60, 60)
        ring.center = (x, y)
        top = math.pi / 2
        pygame.draw.arc(self.surface, Color.KILL9, ring, top, top + bomb.timer / KILL9_TIME * math.tau, 3)

    @staticmethod
    def gremlin_prefix(g: Gremlin) -> str:
        if g.kind is Gremlins.ARMORED and g.is_damaged:
            return "armored_cracked"
        return g.kind.name

    def draw_gremlin(self, g: Gremlin, t: float) -> None:
        x, y = g.x, g.y
        prefix = self.gremlin_prefix(g)
        if g.state is GremlinState.DYING:
            image = self.art[f"{prefix}_squashed"]
            progress = min(1.0, g.timer / DYING_TIME)
            if progress > 0.5:
                image = image.copy()
                image.set_alpha(int(255 * (1 - progress) * 2))
            self.surface.blit(image, (x - image.get_width() / 2, y + 16 - image.get_height()))
            return
        pygame.draw.ellipse(self.surface, Color.SHADOW, (x - 16, y + 11, 32, 9))
        if g.state in (GremlinState.INSTALL, GremlinState.SABOTAGE):
            name, bob = f"{prefix}_type{int(t * 10) % 2}", 0
        else:
            frame = int(t * 8 + g.phase) % 2
            pose = "carry" if g.carry is not None else "walk"
            name, bob = f"{prefix}_{pose}{frame}", (-3 if frame else 0)
        image = self.sprite(name, flip=g.facing < 0)
        top = y - 32 + bob
        self.surface.blit(image, (x - image.get_width() / 2, top))
        if g.carry is not None:
            self.draw_disk_icon(g.carry, (x, top - 15))

    def draw_surge(self, surge: Surge) -> None:
        image = self.sprite(f"spark{random.randrange(2)}", flip=random.random() < 0.5)
        self.blit_center(image, surge.pos)

    def draw_disk(self, disk: Disk, t: float) -> None:
        if disk.remaining < DISK_BLINK_TIME and int(t * 8) % 2:
            return
        self.draw_disk_icon(disk.kind, (disk.x, disk.y))

    def draw_disk_icon(self, kind: int, center: Point) -> None:
        self.blit_center(self.art[f"disk_{kind}"], center)
        if self.colourblind:
            self.blit_center(self.art[f"glyph_{kind}"], (center[0], center[1] + 6))  # on the label

    def draw_powerup(self, powerup: PowerUp, t: float) -> None:
        pulse = 0.5 + 0.5 * math.sin(t * 8)
        glow = pygame.Surface((80, 80), pygame.SRCALPHA)
        pygame.draw.circle(glow, (*Color.YELLOW, int(60 + 60 * pulse)), (40, 40), 28 + 6 * pulse)
        self.surface.blit(glow, (powerup.x - 40, powerup.y - 40))
        self.blit_center(self.art[f"star{int(t * 5) % 2}"], (powerup.x, powerup.y))

    def draw_effects(self, effects: Effects) -> None:
        for p in effects.particles:
            pygame.draw.circle(self.surface, p.color, (p.x, p.y), max(1, int(p.life * 7)))
        for p in effects.popups:
            image = self.fonts.normal.render(p.text, True, p.color)
            image.set_alpha(int(255 * min(1.0, p.life * 2)))
            self.surface.blit(image, image.get_rect(center=(p.x, p.y)))
        if effects.banner:
            alpha = min(1.0, effects.banner.life * 2)
            image = self.fonts.medium.render(effects.banner.text, True, Color.YELLOW)
            image.set_alpha(int(255 * alpha))
            rect = image.get_rect(center=(WIDTH // 2, HUD_HEIGHT + 50))
            back = pygame.Surface(rect.inflate(30, 16).size, pygame.SRCALPHA)
            back.fill((0, 0, 0, int(140 * alpha)))
            self.surface.blit(back, rect.inflate(30, 16))
            self.surface.blit(image, rect)

    # ------------------------------------------------------------------- UI
    def draw_hud(self, world: World, best: int, muted: bool, tags: tuple[str, ...] = ()) -> None:
        pygame.draw.rect(self.surface, Color.HUD_BG, (0, 0, WIDTH, HUD_HEIGHT))
        pygame.draw.line(self.surface, Color.HUD_LINE, (0, HUD_HEIGHT - 1), (WIDTH, HUD_HEIGHT - 1))
        clean, total = world.clean_count, len(world.computers)
        cy = HUD_HEIGHT // 2
        f = self.fonts
        self.text(f"Level {world.level}", f.normal, Color.WHITE, (16, cy), "midleft", False)
        self.text(f"Score {world.score}", f.normal, Color.YELLOW, (130, cy), "midleft", False)
        clean_text = f"Clean {clean}/{total}" + (" +" if world.safety else "")  # '+': safety net active
        self.text(clean_text, f.normal, Color.WHITE if clean >= world.required_clean else Color.RED,
                  (300, cy), "midleft", False)
        self.text(f"Gremlins {world.remaining_gremlins}", f.normal, Color.GREMLIN, (450, cy), "midleft", False)
        if world.combo > 1:
            self.text(f"x{world.combo}", f.normal, Color.COMBO, (600, cy), "midleft", False)
        status = self.powerup_status(world)
        if status:
            self.text(status, f.small, Color.ICE, (650, cy), "midleft", False)
        right = self.text(f"Best {best}", f.normal, Color.GREY, (WIDTH - 16, cy), "midright", False).left
        for tag in tags + (("muted",) if muted else ()):
            right = self.text(tag, f.small, Color.GREY, (right - 14, cy), "midright", False).left

    @staticmethod
    def powerup_status(world: World) -> str:
        """Short HUD text for whichever power-up is running."""
        if world.is_frozen:
            return f"Firewall {world.freeze_timer:.0f}s"
        if world.is_shielded:
            return f"Guard {world.shield_timer:.0f}s"
        if world.honeypot:
            return f"Honeypot {world.honeypot.timer:.0f}s"
        if world.kill9:
            return f"KILL -9 {world.kill9.timer:.0f}s"
        if world.sweep_clicks:
            return f"Sweep x{world.sweep_clicks}"
        return ""

    def draw_button(self, rect: pygame.Rect, label: str, hot: bool, selected: bool = False) -> None:
        """A rounded menu button; `hot` when under the mouse, `selected` for the active tab."""
        fill = Color.BUTTON_HOT if hot else (Color.BUTTON_SELECTED if selected else Color.HUD_BG)
        pygame.draw.rect(self.surface, fill, rect, border_radius=10)
        border = Color.YELLOW if hot or selected else Color.PANEL_BORDER
        pygame.draw.rect(self.surface, border, rect, 2, border_radius=10)
        self.text(label, self.fonts.normal, Color.WHITE, rect.center)

    def draw_attention(self, pos: Point, t: float) -> None:
        """A pulsing ring and a bouncing arrow that point the player at `pos` (used by the tutorial)."""
        x, y = round(pos[0]), round(pos[1])
        pulse = math.sin(t * 8)
        pygame.draw.circle(self.surface, Color.YELLOW, (x, y), ATTENTION_RADIUS + round(4 * pulse), 3)
        tip = y - ATTENTION_RADIUS - 8 - round(5 * abs(pulse))
        arrow = [(x, tip), (x - 11, tip - 14), (x - 4, tip - 14), (x - 4, tip - 26), (x + 4, tip - 26),
                 (x + 4, tip - 14), (x + 11, tip - 14)]
        pygame.draw.polygon(self.surface, Color.YELLOW, arrow)
        pygame.draw.polygon(self.surface, Color.BLACK, arrow, 2)

    def draw_hint(self, text: str) -> None:
        """A persistent instruction box along the bottom of the play area."""
        image = self.fonts.normal.render(text, True, Color.WHITE)
        rect = image.get_rect(center=(WIDTH // 2, HEIGHT - 34))
        back = rect.inflate(32, 18)
        pygame.draw.rect(self.surface, Color.HUD_BG, back, border_radius=10)
        pygame.draw.rect(self.surface, Color.YELLOW, back, 2, border_radius=10)
        self.surface.blit(image, rect)

    def draw_toast(self, text: str) -> None:
        """A short notice in the top-right corner, under the HUD."""
        image = self.fonts.small.render(text, True, Color.WHITE)
        rect = image.get_rect(topright=(WIDTH - 18, HUD_HEIGHT + 14))
        back = rect.inflate(20, 12)
        pygame.draw.rect(self.surface, Color.HUD_BG, back, border_radius=8)
        pygame.draw.rect(self.surface, Color.YELLOW, back, 2, border_radius=8)
        self.surface.blit(image, rect)

    def draw_panel(self, lines: list[str]) -> None:
        shade = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 150))
        self.surface.blit(shade, (0, 0))
        panel = pygame.Rect(0, 0, 520, 60 + 46 * len(lines))
        panel.center = (WIDTH // 2, HEIGHT // 2)
        pygame.draw.rect(self.surface, Color.HUD_BG, panel, border_radius=12)
        pygame.draw.rect(self.surface, Color.PANEL_BORDER, panel, 2, border_radius=12)
        y = panel.y + 50
        for i, line in enumerate(lines):
            font, color = (self.fonts.medium, Color.YELLOW) if i == 0 else (self.fonts.normal, Color.WHITE)
            self.text(line, font, color, (WIDTH // 2, y))
            y += 46

    def draw_cursor(self, pos: Point, dragging_kind: int | None, swatting: bool) -> None:
        if dragging_kind is not None:
            self.draw_disk_icon(dragging_kind, pos)
            return
        scale = sprites.CURSOR_SCALE
        hx, hy = (c * scale + scale // 2 for c in sprites.CURSOR_HOTSPOT)
        x, y = pos
        if swatting:
            self.surface.blit(self.art["cursor_hit"], (x - hx + 2, y - hy + 2))
        else:
            self.surface.blit(self.art["cursor"], (x - hx, y - hy))
