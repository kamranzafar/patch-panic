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

"""The game rules for one level.

`World` owns every game object and decides what happens each tick. It has no
knowledge of drawing or audio: it reports what happened through the event
bus, which keeps it easy to test (see tests/test_world.py).
"""
from __future__ import annotations

import math
import random
from enum import Enum, auto

from .config import (BLOAT, CABLES_PER_COMPUTER, CARRIER_SPEED_FACTOR, COMBO_MAX, COMBO_WINDOW,
                     DISK_SNAP_RADIUS, DYING_TIME, FIRST_SPAWN_DELAY, FRY_TIME, GRID_COLS, GRID_ROWS, HEIGHT,
                     HUD_HEIGHT, KILL9_SPAWN_PAUSE, LATE_CATCH_FRACTION, OS_NAMES, PATCH_BREATHER, PERFECT_SAFETY, SABOTAGE_TIME,
                     SCAVENGE_WAIT, SURGE_WARNING_TIME, SWEEP_RADIUS_SCALE, WIDTH, GremlinKind, Gremlins, LevelConfig,
                     Points)
from .entities import (Computer, Disk, Gremlin, GremlinState, Honeypot, Kill9Bomb, Point, PowerUp, Surge,
                       SurgeWarning,
                       distance, nearest_exit, random_edge_point)
from .events import Event, EventBus
from .powerups import choose_powerup


class Outcome(Enum):
    IN_PROGRESS = auto()
    CLEARED = auto()
    FAILED = auto()
    QUIT = auto()      # the player ended the run from the pause dialog


class World:
    def __init__(self, level: int = 1, score: int = 0, bus: EventBus | None = None,
                 rng: random.Random | None = None, config: LevelConfig | None = None, safety: int = 0,
                 scripted: bool = False) -> None:
        self.level = level
        self.scripted = scripted  # never spawns anything by itself or ends (the tutorial drives it)
        self.score = score
        self.safety = safety  # this many fewer clean machines needed (earned by a perfect level)
        self.config = config or LevelConfig.for_level(level)
        self.bus = bus or EventBus()
        self.rng = rng or random.Random()

        self.computers = self._place_computers()
        self.cables = self._wire_network()
        self.gremlins: list[Gremlin] = []
        self.surges: list[Surge] = []
        self.surge_warnings: list[SurgeWarning] = []
        self.disks: list[Disk] = []
        self.powerup: PowerUp | None = None
        self.honeypot: Honeypot | None = None
        self.kill9: Kill9Bomb | None = None
        self.dragging: Disk | None = None

        self.to_spawn = self.config.gremlins
        self.spawn_timer = FIRST_SPAWN_DELAY
        self.surge_timer = self.config.surge_interval * 0.6
        self.patches_spawned = 0
        self.patch_quiet = 0.0          # seconds with no patch on screen and no power-up running
        self.freeze_timer = 0.0
        self.shield_timer = 0.0
        self.sweep_clicks = 0           # clicks left with the Antivirus Sweep's longer reach
        self.announced: set[GremlinKind] = set()  # kinds already introduced this level
        self.combo = 0
        self.combo_timer = 0.0
        self.outcome = Outcome.IN_PROGRESS
        self.level_bonus = 0
        self.perfect_bonus = 0
        self.earned_safety = 0
        self.bus.emit(Event.LEVEL_STARTED, level=level)

    # ------------------------------------------------------------------ setup
    def _place_computers(self) -> list[Computer]:
        n = self.config.computers
        assert n <= GRID_COLS * GRID_ROWS, "not enough grid cells for computers"
        left, top = 60, HUD_HEIGHT + 60
        cell_w = (WIDTH - 160) / GRID_COLS
        cell_h = (HEIGHT - HUD_HEIGHT - 110) / GRID_ROWS
        cells = self.rng.sample([(c, r) for c in range(GRID_COLS) for r in range(GRID_ROWS)], n)
        kinds = [i % len(OS_NAMES) for i in range(n)]
        self.rng.shuffle(kinds)
        computers = []
        for (col, row), kind in zip(cells, kinds):
            x = left + cell_w * (col + 0.5 + self.rng.uniform(-0.15, 0.15))
            y = top + cell_h * (row + 0.5 + self.rng.uniform(-0.12, 0.12))
            computers.append(Computer(int(x), int(y), kind))
        return computers

    def _wire_network(self) -> list[tuple[Computer, Computer]]:
        """Link each computer to its nearest neighbours (no duplicate cables)."""
        pairs = set()
        for i, c in enumerate(self.computers):
            others = sorted((j for j in range(len(self.computers)) if j != i),
                            key=lambda j: distance((c.x, c.y), (self.computers[j].x, self.computers[j].y)))
            pairs.update(tuple(sorted((i, j))) for j in others[:CABLES_PER_COMPUTER])
        return [(self.computers[i], self.computers[j]) for i, j in sorted(pairs)]

    # ---------------------------------------------------------------- queries
    @property
    def clean_count(self) -> int:
        return sum(c.is_clean for c in self.computers)

    @property
    def required_clean(self) -> int:
        """Clean machines needed at the end of the level to survive it."""
        return max(1, math.ceil(len(self.computers) / 2) - self.safety)

    @property
    def alive_gremlins(self) -> list[Gremlin]:
        return [g for g in self.gremlins if g.is_alive]

    @property
    def remaining_gremlins(self) -> int:
        return self.to_spawn + len(self.alive_gremlins)

    @property
    def is_frozen(self) -> bool:
        return self.freeze_timer > 0

    @property
    def is_shielded(self) -> bool:
        return self.shield_timer > 0

    @property
    def powerup_active(self) -> bool:
        """A power-up effect is still running."""
        return (self.is_frozen or self.is_shielded or self.honeypot is not None or self.kill9 is not None
                or self.sweep_clicks > 0)

    def available_targets(self) -> list[Computer]:
        return [c for c in self.computers if c.is_clean and c.targeted is None]

    def repairable_computers(self) -> list[Computer]:
        return [c for c in self.computers if c.is_broken and not c.is_rebooting and c.targeted is None]

    def neighbours(self, computer: Computer) -> list[Computer]:
        return [b if a is computer else a for a, b in self.cables if computer in (a, b)]

    def snap_target(self, pos: Point, kind: int) -> Computer | None:
        """The nearest computer that would accept a disk of `kind` dropped at `pos`."""
        candidates = [c for c in self.computers
                      if c.accepts(kind) and distance(pos, (c.x, c.y)) <= DISK_SNAP_RADIUS]
        return min(candidates, key=lambda c: distance(pos, (c.x, c.y)), default=None)

    def _disk_is_needed(self, disk: Disk) -> bool:
        return any(c.native == disk.kind and c.is_broken for c in self.computers)

    # ------------------------------------------------------------------ input
    def click(self, pos: Point) -> bool:
        """Handle a click; returns True if it hit something."""
        if self.powerup and self.powerup.hit(pos):
            self._collect_powerup()
            return True
        if self.kill9 and self.kill9.hit(pos):
            self._detonate_kill9()
            return True
        reach = 1.0
        if self.sweep_clicks > 0:
            self.sweep_clicks -= 1
            reach = SWEEP_RADIUS_SCALE
        for g in sorted(self.alive_gremlins, key=lambda g: g.y, reverse=True):  # front-most first
            if g.hit(pos, reach):
                self._squash(g)
                return True
        for surge in self.surges:
            if surge.hit(pos, reach):
                self._zap(surge)
                return True
        for disk in reversed(self.disks):
            if disk.rect.collidepoint(pos):
                self.disks.remove(disk)
                self.dragging = disk
                self.bus.emit(Event.DISK_PICKED_UP, disk=disk)
                return True
        self.combo = 0
        self.bus.emit(Event.CLICK_MISSED, x=pos[0], y=pos[1])
        return False

    def release(self, pos: Point) -> None:
        """Drop the dragged disk, installing it if it's over a matching computer."""
        disk, self.dragging = self.dragging, None
        if disk is None:
            return
        target = (self.snap_target(pos, disk.kind)
                  or next((c for c in self.computers if c.rect.collidepoint(pos)), None))
        if target is not None and target.accepts(disk.kind):
            self.restore_computer(target)
            self._award(Points.RESTORE_OS, target.x, target.y - 30)
            return
        if target is not None:
            self.bus.emit(Event.DISK_REJECTED, computer=target, reason=self._rejection_reason(target))
        else:
            self.bus.emit(Event.DISK_DROPPED, disk=disk)
        self.disks.append(Disk(disk.kind, *pos, age=disk.age))

    @staticmethod
    def _rejection_reason(computer: Computer) -> str:
        if computer.is_rebooting:
            return "Rebooting..."
        if computer.is_clean:
            return "Already clean"
        return f"Needs {OS_NAMES[computer.native]}"

    # ----------------------------------------------- actions (used by power-ups)
    def freeze_gremlins(self, seconds: float) -> None:
        self.freeze_timer = seconds

    def shield_cables(self, seconds: float) -> None:
        self.shield_timer = seconds
        for surge in self.surges:
            self.bus.emit(Event.SURGE_CLEARED, x=surge.pos[0], y=surge.pos[1])
        self.surges.clear()
        self.surge_warnings.clear()

    def restore_computer(self, computer: Computer) -> None:
        computer.restore()
        self.bus.emit(Event.OS_RESTORED, computer=computer)

    def discard_unneeded_disks(self) -> None:
        self.disks = [d for d in self.disks if self._disk_is_needed(d)]

    def rollback_disks(self) -> int:
        """Send every useful disk (floor or hand) home; returns how many computers were restored."""
        restored = 0
        for disk in self.disks + ([self.dragging] if self.dragging else []):
            computer = next((c for c in self.computers if c.accepts(disk.kind)), None)
            if computer is not None:
                self.restore_computer(computer)
                restored += 1
        self.dragging = None
        self.discard_unneeded_disks()
        return restored

    def activate_sweep(self, clicks: int) -> None:
        self.sweep_clicks = clicks

    def place_honeypot(self, seconds: float) -> Honeypot:
        """Put a decoy in the open spot farthest from every computer."""
        self.honeypot = Honeypot(*self._open_spot(), seconds)
        return self.honeypot

    def place_kill9(self, seconds: float) -> Kill9Bomb:
        """Drop a KILL -9 bomb on open floor, clear of the computers."""
        self.kill9 = Kill9Bomb(*self._open_spot(), seconds)
        return self.kill9

    def _open_spot(self) -> Point:
        """A random spot on the floor, the farthest of a few tries from every computer."""
        spots = [(self.rng.uniform(120, WIDTH - 120), self.rng.uniform(HUD_HEIGHT + 80, HEIGHT - 80))
                 for _ in range(12)]
        return max(spots, key=lambda p: min(distance(p, (c.x, c.y)) for c in self.computers))

    def spawn_surge(self, src: Computer, dst: Computer, progress: float = 0.05, chained: bool = False) -> Surge:
        surge = Surge(src, dst, progress, self.config.surge_speed, chained)
        self.surges.append(surge)
        return surge

    def warn_surge(self, src: Computer, dst: Computer, progress: float) -> SurgeWarning:
        """Announce a surge on the src→dst cable; it appears after SURGE_WARNING_TIME."""
        warning = SurgeWarning(src, dst, progress, SURGE_WARNING_TIME)
        self.surge_warnings.append(warning)
        self.bus.emit(Event.SURGE_WARNING, src=src, dst=dst)
        return warning

    def spawn_powerup(self) -> PowerUp:
        self.patches_spawned += 1
        self.powerup = PowerUp(self.rng)
        return self.powerup

    def reset_board(self) -> None:
        """Every computer clean again and nothing moving (used to retry a tutorial step)."""
        for computer in self.computers:
            computer.restore()
            computer.fried = computer.install = 0.0
            computer.since_restore = None  # nothing to celebrate
            computer.targeted = None
        self.gremlins.clear()
        self.surges.clear()
        self.surge_warnings.clear()
        self.disks.clear()
        self.dragging = self.powerup = self.kill9 = None

    def spawn_gremlin(self, target: Computer, kind: GremlinKind = Gremlins.STANDARD,
                      pos: Point | None = None) -> Gremlin:
        gremlin = self._new_gremlin(kind, pos)
        gremlin.assign(target)
        return gremlin

    def spawn_saboteur(self, cable: tuple[Computer, Computer], pos: Point | None = None,
                       kind: GremlinKind = Gremlins.SABOTEUR) -> Gremlin:
        gremlin = self._new_gremlin(kind, pos)
        gremlin.assign_cable(cable)
        return gremlin

    def _new_gremlin(self, kind: GremlinKind, pos: Point | None) -> Gremlin:
        x, y = pos or random_edge_point(self.rng)
        speed = self.config.gremlin_speed * kind.speed_factor * self.rng.uniform(0.85, 1.15)
        gremlin = Gremlin(x, y, speed, phase=self.rng.uniform(0, 6.28), kind=kind)
        self.gremlins.append(gremlin)
        if kind.first_level == self.level and kind not in self.announced and kind is not Gremlins.STANDARD:
            self.announced.add(kind)
            self.bus.emit(Event.NEW_THREAT, kind=kind)
        return gremlin

    # ----------------------------------------------------------------- update
    def update(self, dt: float) -> None:
        if self.outcome is not Outcome.IN_PROGRESS:
            return
        self.freeze_timer = max(0.0, self.freeze_timer - dt)
        self.shield_timer = max(0.0, self.shield_timer - dt)
        self.combo_timer = max(0.0, self.combo_timer - dt)
        if self.combo_timer <= 0:
            self.combo = 0
        if not self.scripted:
            self._update_spawning(dt)
        self._update_powerup(dt)
        if self.honeypot and not self.honeypot.advance(dt):
            self.honeypot = None
        if self.kill9 and not self.kill9.advance(dt):
            self.kill9 = None  # fizzled out unswatted
        self._update_gremlins(dt)
        self._update_surges(dt)
        self._update_disks(dt)
        for computer in self.computers:
            computer.tick(dt)
        if not self.scripted:
            self._check_outcome()

    def _update_spawning(self, dt: float) -> None:
        self.spawn_timer -= dt
        if (self.to_spawn <= 0 or self.spawn_timer > 0 or self.is_frozen
                or len(self.alive_gremlins) >= self.config.max_alive):
            return
        kind = self.rng.choices(self.config.kinds, weights=[k.weight for k in self.config.kinds])[0]
        targets = self.available_targets()
        if kind.sabotages and self.cables:
            self.spawn_saboteur(self.rng.choice(self.cables), kind=kind)
        elif targets:
            self.spawn_gremlin(self.rng.choice(targets), Gremlins.STANDARD if kind.sabotages else kind)
        else:
            return
        self.to_spawn -= 1
        self.spawn_timer = self.config.spawn_interval * self.rng.uniform(0.6, 1.3)

    def _update_powerup(self, dt: float) -> None:
        busy = self.powerup is not None or self.powerup_active
        self.patch_quiet = 0.0 if busy else self.patch_quiet + dt
        if not self.scripted and self._patch_due():
            self.spawn_powerup()
        if self.powerup and not self.powerup.advance(dt):
            self.powerup = None

    def _patch_due(self) -> bool:
        """Patches are spread evenly over the level: with n of them, the k-th flies
        by once k/(n+1) of the level's gremlins have been dealt with. Clearing
        gremlins is what ends a level, so this tracks its real length (spawning
        alone finishes long before the end). A patch also waits until the last
        one has gone and its effect has worn off, plus a short breather, so
        power-ups never overlap or come back to back."""
        total = self.config.patches
        if self.patches_spawned >= total or (self.patches_spawned and self.patch_quiet < PATCH_BREATHER):
            return False
        cleared = max(0, self.config.gremlins - self.remaining_gremlins)
        return cleared * (total + 1) >= self.config.gremlins * (self.patches_spawned + 1)

    def _update_gremlins(self, dt: float) -> None:
        for g in list(self.gremlins):
            if g.state is GremlinState.DYING:
                g.timer += dt
                if g.timer > DYING_TIME:
                    self.gremlins.remove(g)
            elif self.is_frozen:
                continue
            elif g.state is GremlinState.WALK_IN:
                self._walk_in(g, dt)
            elif g.state is GremlinState.INSTALL:
                self._install(g, dt)
            elif g.state is GremlinState.SABOTAGE:
                self._sabotage(g, dt)
            elif g.state is GremlinState.WALK_OUT and g.move_toward(*g.exit, dt):
                self.gremlins.remove(g)  # escaped with whatever it was carrying

    def _walk_in(self, g: Gremlin, dt: float) -> None:
        if self.honeypot is not None:  # lured: wait by the decoy until it expires
            g.move_toward(*self.honeypot.spot_for(g), dt)
            return
        if g.kind.scavenges:
            self._scavenge(g, dt)
            return
        if g.cable is not None:
            if g.move_toward(*g.cable_spot(), dt):
                g.start_sabotage()
            return
        if g.target.targeted is not g:  # target was fried on the way: find another
            targets = self.available_targets()
            if not targets:
                g.leave(nearest_exit(g.x, g.y))
                return
            g.assign(self.rng.choice(targets))
        if g.move_toward(*g.target.work_spot(), dt):
            g.start_install()

    def _scavenge(self, g: Gremlin, dt: float) -> None:
        """Grab a loose disk if there is one; otherwise chew a cable to knock one loose, then wait."""
        loot = self._claim_loot(g)
        if loot is not None:
            if g.move_toward(loot.x, loot.y, dt):
                self._steal(g, loot)
            return
        if g.cable is not None:
            if g.move_toward(*g.cable_spot(), dt):
                g.start_sabotage()
            return
        g.timer += dt  # already chewed its cable: linger in case a disk pops out
        if g.timer >= SCAVENGE_WAIT:
            g.leave(nearest_exit(g.x, g.y))

    def _usable(self, disk: Disk) -> bool:
        """Could the player put this disk back right now? (Not while its machine is still rebooting.)"""
        return any(c.accepts(disk.kind) for c in self.computers)

    def _claim_loot(self, g: Gremlin) -> Disk | None:
        """The floor disk this scavenger is after: keep its current one, or claim the nearest free one.

        Only disks the player could already put back count, so a scavenger never snatches a disk
        during the reboot, when the player has no way to use it yet.
        """
        if g.loot is not None and g.loot in self.disks and self._usable(g.loot):
            return g.loot
        g.loot = None
        free = [d for d in self.disks if self._usable(d)
                and (d.claimed_by is None or not d.claimed_by.is_alive or d.claimed_by.loot is not d)]
        if not free:
            return None
        g.loot = min(free, key=lambda d: distance((g.x, g.y), (d.x, d.y)))
        g.loot.claimed_by = g
        return g.loot

    def _steal(self, g: Gremlin, disk: Disk) -> None:
        self.disks.remove(disk)
        g.loot = None
        g.carry = disk.kind
        g.speed *= CARRIER_SPEED_FACTOR  # runs for it, like any thief
        g.leave(nearest_exit(g.x, g.y))
        self.bus.emit(Event.DISK_STOLEN, x=disk.x, y=disk.y)

    def _install(self, g: Gremlin, dt: float) -> None:
        g.timer += dt
        computer = g.target
        computer.install = min(1.0, g.timer / self.config.install_time)
        if g.timer >= self.config.install_time:
            g.carry = computer.os
            g.speed *= CARRIER_SPEED_FACTOR  # runs for it with the stolen OS
            computer.os = BLOAT
            computer.install = 0.0
            computer.targeted = None
            g.leave(nearest_exit(g.x, g.y))
            self.bus.emit(Event.COMPUTER_INFECTED, computer=computer)

    @property
    def cables_about_to_spark(self) -> list[tuple[Computer, Computer]]:
        """Cables being chewed that will spark within SURGE_WARNING_TIME (drawn flashing, like a warning)."""
        if self.is_shielded:
            return []
        return [g.cable for g in self.alive_gremlins
                if g.state is GremlinState.SABOTAGE and g.timer >= SABOTAGE_TIME - SURGE_WARNING_TIME]

    def _sabotage(self, g: Gremlin, dt: float) -> None:
        g.timer += dt
        if not g.warned and not self.is_shielded and g.timer >= SABOTAGE_TIME - SURGE_WARNING_TIME:
            g.warned = True
            src, dst = g.cable
            self.bus.emit(Event.SURGE_WARNING, src=src, dst=dst)
        if g.timer < SABOTAGE_TIME:
            return
        x, y = g.cable_spot()
        cable = g.cable
        g.chews_left -= 1
        next_cable = self._next_cable(g) if g.chews_left > 0 else None
        if g.kind.scavenges:
            g.finish_sabotage()  # sticks around to grab whatever the surge knocks loose
        elif next_cable is not None:
            g.finish_sabotage()
            g.assign_cable(next_cable)  # on to the next cable
        else:
            g.leave(nearest_exit(g.x, g.y))
        if self.is_shielded or len(self.surges) >= self.config.max_surges + 2:
            return  # the cable is protected, or the network is already as busy as it gets
        src, dst = cable if self.rng.random() < 0.5 else cable[::-1]
        self.spawn_surge(src, dst, 0.5)
        self.bus.emit(Event.CABLE_SABOTAGED, x=x, y=y)

    def _next_cable(self, g: Gremlin) -> tuple[Computer, Computer] | None:
        """The nearest other cable for a saboteur to chew next."""
        others = [c for c in self.cables if c != g.cable]
        if not others:
            return None
        here = g.cable_spot()

        def middle(cable):
            (ax, ay), (bx, by) = (c.cable_anchor() for c in cable)
            return (ax + bx) / 2, (ay + by) / 2

        return min(others, key=lambda c: distance(here, middle(c)))

    def _update_surges(self, dt: float) -> None:
        self.surge_timer -= dt
        wave_active = self.to_spawn > 0 or bool(self.alive_gremlins)
        if (self.cables and wave_active and not self.scripted and self.surge_timer <= 0 and not self.is_shielded
                and len(self.surges) + len(self.surge_warnings) < self.config.max_surges):
            src, dst = self.rng.choice(self.cables)
            if self.rng.random() < 0.5:
                src, dst = dst, src
            self.warn_surge(src, dst, self.rng.uniform(0.1, 0.35))
            self.surge_timer = self.config.surge_interval * self.rng.uniform(0.7, 1.3)
        for warning in list(self.surge_warnings):
            if warning.advance(dt):
                self.surge_warnings.remove(warning)
                self.spawn_surge(warning.src, warning.dst, warning.progress)
        for surge in list(self.surges):
            if surge.advance(dt):
                self.surges.remove(surge)
                self._fry(surge.dst)
                self._maybe_chain(surge)

    def _maybe_chain(self, surge: Surge) -> None:
        if self.rng.random() >= self.config.surge_chain or len(self.surges) >= self.config.max_surges + 2:
            return
        onward = [c for c in self.neighbours(surge.dst) if c is not surge.src]
        if onward:
            self.spawn_surge(surge.dst, self.rng.choice(onward), chained=True)

    def _update_disks(self, dt: float) -> None:
        for disk in self.disks:
            disk.age += dt
        self.disks = [d for d in self.disks if not d.expired]

    def _check_outcome(self) -> None:
        clean = self.clean_count
        restorable = any(self._disk_is_needed(d) for d in self.disks)
        rebooting = any(c.is_rebooting for c in self.computers)
        if clean == 0 and not restorable and not rebooting:
            self._fail()
            return
        busy = self.gremlins or self.surges or self.dragging or restorable or rebooting
        if self.to_spawn == 0 and not busy:
            if clean < self.required_clean:
                self._fail()
            else:
                self._clear(clean)

    def _clear(self, clean: int) -> None:
        self.level_bonus = clean * Points.CLEAN_PER_LEVEL * self.level
        self.score += self.level_bonus
        if clean == len(self.computers):
            self.perfect_bonus = Points.PERFECT_PER_LEVEL * self.level
            self.score += self.perfect_bonus
            self.earned_safety = PERFECT_SAFETY
            self.bus.emit(Event.PERFECT_LEVEL, bonus=self.perfect_bonus)
        self.outcome = Outcome.CLEARED
        self.bus.emit(Event.LEVEL_CLEARED, bonus=self.level_bonus)

    def end_run(self) -> None:
        """The player chose to stop: the run ends here, keeping its score."""
        self.outcome = Outcome.QUIT
        self.bus.emit(Event.GAME_OVER, score=self.score)

    def _fail(self) -> None:
        self.outcome = Outcome.FAILED
        self.bus.emit(Event.GAME_OVER, score=self.score)

    # ---------------------------------------------------------------- outcomes
    def _award(self, points: int, x: float, y: float) -> None:
        self.score += points
        self.bus.emit(Event.SCORED, points=points, x=x, y=y)

    def _award_hit(self, points: int, x: float, y: float) -> None:
        """Award points for a swat or zap, building and applying the combo multiplier."""
        self.combo = min(COMBO_MAX, self.combo + 1)
        self.combo_timer = COMBO_WINDOW
        if self.combo > 1:
            self.bus.emit(Event.COMBO, count=self.combo, x=x, y=y)
        self._award(points * self.combo, x, y)

    def _squash(self, g: Gremlin) -> None:
        if g.hp > 1:  # armour takes the first swat
            g.hp -= 1
            self.bus.emit(Event.GREMLIN_HIT, x=g.x, y=g.y)
            return
        carried = g.carry
        close_call = carried is not None and g.escape_progress >= 1 - LATE_CATCH_FRACTION
        g.carry = None
        g.die()
        if carried is not None:
            self.disks.append(Disk(carried, g.x, g.y - 10))
        self.bus.emit(Event.GREMLIN_SQUASHED, x=g.x, y=g.y, carrier=carried is not None, kind=g.kind)
        if g.kind.splits:
            self._split(g)
        self._award_hit(Points.SQUASH_CARRIER if carried is not None else Points.SQUASH, g.x, g.y)
        if close_call:
            self.bus.emit(Event.CLOSE_CALL, x=g.x, y=g.y)
            self._award(Points.LATE_CATCH, g.x, g.y - 24)

    def _split(self, g: Gremlin) -> None:
        """A swatted splitter leaves smaller, faster gremlins behind."""
        targets = self.available_targets()
        self.rng.shuffle(targets)
        for i, target in enumerate(targets[:g.kind.splits]):
            self.spawn_gremlin(target, Gremlins.SPRINTER, pos=(g.x + (i * 2 - 1) * 14, g.y))
        self.bus.emit(Event.GREMLIN_SPLIT, x=g.x, y=g.y)

    def _zap(self, surge: Surge) -> None:
        self.surges.remove(surge)
        x, y = surge.pos
        self.bus.emit(Event.SURGE_ZAPPED, x=x, y=y, chained=surge.chained)
        self._award_hit(Points.ZAP_SURGE, x, y)

    def _detonate_kill9(self) -> None:
        """Terminate every gremlin on screen: no armour, no splitting, stolen disks dropped.
        Each one scores its plain swat value, without the combo multiplier."""
        bomb, self.kill9 = self.kill9, None
        victims = self.alive_gremlins
        for g in victims:
            carried, g.carry = g.carry, None
            g.die()
            if carried is not None:
                self.disks.append(Disk(carried, g.x, g.y - 10))
            self.bus.emit(Event.GREMLIN_TERMINATED, x=g.x, y=g.y)
            self._award(Points.SQUASH_CARRIER if carried is not None else Points.SQUASH, g.x, g.y)
        self.spawn_timer = max(self.spawn_timer, KILL9_SPAWN_PAUSE)
        self.bus.emit(Event.KILL9_DETONATED, x=bomb.x, y=bomb.y, count=len(victims))

    def _collect_powerup(self) -> None:
        powerup, self.powerup = self.powerup, None
        self._award(Points.POWERUP_PER_LEVEL * self.level, powerup.x, powerup.y)
        text = choose_powerup(self, self.rng).apply(self)
        self.bus.emit(Event.POWERUP_COLLECTED, x=powerup.x, y=powerup.y, text=text)

    def _fry(self, computer: Computer) -> None:
        was_clean = computer.is_clean
        computer.fried = FRY_TIME
        self.bus.emit(Event.COMPUTER_FRIED, computer=computer)
        gremlin = computer.targeted
        if gremlin is not None:
            gremlin.release_target()
            if gremlin.state is GremlinState.INSTALL:  # caught mid-install
                gremlin.die()
                self.bus.emit(Event.GREMLIN_ZAPPED, x=gremlin.x, y=gremlin.y)
        if was_clean:
            side = self.rng.choice((-1, 1))
            self.disks.append(Disk(computer.os, computer.x + side * self.rng.uniform(30, 55), computer.y + 52))
            computer.os = None
            self.bus.emit(Event.OS_EJECTED, computer=computer)
