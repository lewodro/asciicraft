#!/usr/bin/env python3
"""Guard the procedural surface palette against flat, solid-colour terrain.

The expanded world should still read as grass, dirt and stone with per-voxel
grain and broad colour patches.  This samples real grass tops from a generated
world and checks that they produce many distinct colours with a useful spread.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from voxelterm import blocks  # noqa: E402
from voxelterm.camera import Camera  # noqa: E402
from voxelterm.raycaster import RaycastRenderer  # noqa: E402
from voxelterm.world import World  # noqa: E402


def main() -> int:
    world = World(1337, 256, 128, 80).generate()
    renderer = RaycastRenderer(world, Camera(*world.spawn), 80, 24,
                               "ascii-color")
    width = world.width
    colours = []
    for z in range(8, world.depth - 8):
        for x in range(8, width - 8):
            h = world.height_map[x + width * z]
            if h + 1 >= world.height:
                continue
            if world.get_block(x, h, z) != blocks.GRASS:
                continue
            colours.append(tuple(
                int(round(c)) for c in renderer._surface_color(
                    blocks.GRASS, 0, 1, 0, 0.37, 0.61, x, h, z, 0.0)))
            if len(colours) >= 6000:
                break
        if len(colours) >= 6000:
            break

    if len(colours) < 500:
        print(f"FAIL: only sampled {len(colours)} grass tops")
        return 1
    unique = len(set(colours))
    spans = [max(c[i] for c in colours) - min(c[i] for c in colours)
             for i in range(3)]
    if unique < 250:
        print(f"FAIL: grass palette is nearly flat ({unique} unique colours)")
        return 1
    if min(spans) < 8:
        print(f"FAIL: channel spread too small: {spans}")
        return 1
    print(f"OK: {len(colours)} grass tops, {unique} unique colours, "
          f"channel spans {spans}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
