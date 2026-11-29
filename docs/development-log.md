# Development log

## World expansion pass

- World grid grew to 1536 x 384 x 96 while keeping the original biome and cave density.
- Chunk construction moved from startup to an on-demand World.chunk_at call.
- Macro occupancy and sky-top maps now share one top-down byte-slice pass.
- A fixed sky island near the map centre gives the spawn vista something to look up at.
- Seed-driven sky islands are clamped to the small-world bounds used by tests.
- Grass colour mixes per-voxel grain with six-voxel low-frequency patches.
- A colour test samples 6000 grass tops and fails if the palette goes flat.
- Creature homes are deterministic functions of the seed rather than RNG state.
- Creatures wander on time-driven circuits and render parent-side after terrain.
- E attacks the nearest creature within five metres with a 0.28 s cooldown.
- Sprinting moved from E to Shift so E stays the single interaction key.
- Chests sit only on cave floors with headroom and a clear side approach.
- Chest placement uses the same scatter hash in Python and JavaScript.
- Two linked stair shafts near spawn provide a surface and two cave levels.
- Stair portals are placed after all carving so no shaft can erase a stair block.
- Desktop clicks attack, interact, or step, and ignore touch pointers.
- Touch controls are limited to a joystick and one action button.
- Mobile controls stay hidden behind a coarse-pointer media query.
- Web parity now compares islands, mobs, chests and stair portals.
- README captures and performance numbers were regenerated from the expanded world.
- Web parity checks RNG output, grid hashes, island lists, mob homes, chests and stairs.
- Terminal regressions exercise E attack priority, range, cooldown and Shift sprint.
- Headless DOM tests drive keyboard, click, joystick and action-button paths.
- Small-world PTY tests confirm mode cycling and camera movement still work.
- Benchmarks were measured with six forked workers at 160 x 48 character cells.
- The live Pages URL was checked after push to confirm the new build was served.
