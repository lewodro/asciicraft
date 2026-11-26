#!/usr/bin/env python3
"""Regression tests for the E action and wandering creatures.

Covers the behaviour the controls promise: E attacks the closest creature in
reach, respects a short cooldown so terminal key auto-repeat cannot clear a
herd in one press, ignores creatures that are too far away, and Shift (not E)
is what makes the camera run.  Creature homes must also be deterministic so
the terminal and browser builds show the same herd.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from voxelterm.app import Game  # noqa: E402
from voxelterm.camera import Camera  # noqa: E402
from voxelterm.terminal import Keyboard  # noqa: E402
from voxelterm.world import World  # noqa: E402


def _rig(world: World, x: int, z: int):
    """Bind the real Game action methods to a tiny stand-in object."""
    ground = world.height_map[x + world.width * z]
    rig = types.SimpleNamespace()
    rig.world = world
    rig.camera = Camera(x + 0.5, ground + 0.85, z + 0.5)
    rig.defeated = 0
    rig.last_action = 0.0
    rig._nearest_mob = types.MethodType(Game._nearest_mob, rig)
    rig._nearest_chest = types.MethodType(Game._nearest_chest, rig)
    rig._action = types.MethodType(Game._action, rig)
    return rig


def _flat_spot(world: World) -> tuple[int, int]:
    width, depth = world.width, world.depth
    for z in range(20, depth - 20, 3):
        for x in range(20, width - 20, 3):
            h = world.height_map[x + width * z]
            if h <= world.sea_level + 2:
                continue
            if all(abs(world.height_map[(x + ox) + width * (z + oz)] - h) <= 1
                   for ox, oz in ((2, 0), (-2, 0), (0, 2), (0, -2))):
                return x, z
    raise AssertionError("no flat dry spot found")


def main() -> int:
    world = World(1337, 256, 128, 80).generate()
    reference_mobs = [list(m) for m in world.mobs]
    reference_chests = [list(c) for c in world.chests]
    x, z = _flat_spot(world)
    rig = _rig(world, x, z)
    cam = rig.camera

    # One creature right next to the camera, one just beyond the 5 m reach.
    near_home = [cam.x + 2.0, cam.z, 0.0, 0.0, 0.0, 0.0, 1.0]
    far_home = [cam.x + 20.0, cam.z, 0.0, 0.0, 0.0, 0.0, 1.0]
    world.mobs = [far_home, near_home]

    assert rig._nearest_mob(100.0, 5.0) == 1, "closest mob should win"
    assert rig._nearest_mob(100.0, 1.0) is None, "reach must be respected"

    rig._action(100.0)
    if rig.defeated != 1 or near_home[6] != 0.0:
        raise AssertionError("E did not defeat the nearby creature")
    if far_home[6] != 1.0:
        raise AssertionError("E reached a creature beyond its range")

    # Auto-repeat cooldown: a second mob in reach survives a rapid re-press.
    second = [cam.x - 2.0, cam.z, 0.0, 0.0, 0.0, 0.0, 1.0]
    world.mobs.append(second)
    rig._action(100.1)
    if second[6] != 1.0:
        raise AssertionError("cooldown did not suppress a rapid second press")
    rig._action(100.4)
    if second[6] != 0.0 or rig.defeated != 2:
        raise AssertionError("E failed after the cooldown elapsed")

    # Chests open with E when no creature is in reach, and a creature always
    # takes priority over a chest standing in the same spot.
    world.mobs = [near_home]
    near_home[6] = 1.0
    chest = [cam.x, cam.y - 0.5, cam.z, 1.0]
    far_chest = [cam.x + 30.0, cam.y - 0.5, cam.z, 1.0]
    world.chests = [far_chest, chest]
    rig.opened = 0
    rig.last_action = 0.0
    rig._action(200.0)
    if rig.opened != 0 or near_home[6] != 0.0:
        raise AssertionError("a creature should take priority over a chest")

    near_home[6] = 0.0
    rig.last_action = 0.0
    rig._action(201.0)
    if rig.opened != 1 or chest[3] != 0.0 or far_chest[3] != 1.0:
        raise AssertionError("E did not open the nearest chest")

    # Shift runs; E is an action key and must not report sprint.
    kb = Keyboard()
    kb.press("e", 10.0)
    if kb.shift_held(10.0):
        raise AssertionError("E should not start a sprint")
    kb.shift_until = 12.0
    if not kb.shift_held(11.9) or kb.shift_held(12.1):
        raise AssertionError("Shift sprint window is wrong")

    # Homes are a pure function of the seed, so both engines agree.
    from voxelterm import blocks
    grid_chests = sum(1 for v in world.grid if v == blocks.CHEST)
    if grid_chests != len(reference_chests) or not reference_chests:
        raise AssertionError("chest blocks and chest list disagree")

    again = World(1337, 256, 128, 80).generate()
    if again.mobs != reference_mobs or again.chests != reference_chests:
        raise AssertionError("mob homes or chest placement are not deterministic")
    if not reference_mobs:
        raise AssertionError("no creatures were placed")

    print(f"OK: {len(reference_mobs)} creatures, {len(reference_chests)} chests, "
          "E attack/chest priority/cooldown and Shift sprint verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
