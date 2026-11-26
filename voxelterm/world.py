"""Procedural voxel world with chunked storage and a cache-friendly ray grid."""

from __future__ import annotations

import math
import multiprocessing as mp
import os
import random
from array import array

from . import blocks
from .noise import PerlinNoise

CHUNK = 16
MACRO = 8
WORLD_WIDTH = 1536
WORLD_DEPTH = 384
WORLD_HEIGHT = 96
SEA_LEVEL = 34

# Surface biomes.  The climate fields are low-frequency, so they are sampled
# on a coarse lattice and stamped into the per-column map; the block edges are
# well below one terminal cell at play resolution.
BIOME_PLAINS = 0
BIOME_FOREST = 1
BIOME_SAVANNA = 2
BIOME_DESERT = 3
BIOME_NAMES = ("plains", "forest", "savanna", "desert")
BIOME_STRIDE = 4


def _scatter(x: int, y: int, z: int, salt: int = 0) -> float:
    """Deterministic hash -> [0, 1), used for decoration without RNG state."""
    n = (x * 374761393 + y * 668265263 + z * 1442695041
         + salt * 2654435761) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n ^= n >> 16
    return (n & 0xFFFFFF) / 16777216.0


def _generation_workers() -> int:
    override = os.environ.get("VOXELTERM_GEN_WORKERS")
    if override:
        try:
            return max(1, int(override))
        except ValueError:
            pass
    if not hasattr(os, "fork"):
        return 1
    return max(1, min(6, os.cpu_count() or 1))


def _z_bands(depth: int, workers: int) -> list[tuple[int, int]]:
    count = max(1, min(workers, depth))
    step = (depth + count - 1) // count
    return [(z0, min(depth, z0 + step))
            for z0 in range(0, depth, step)]


def _generate_surface(job) -> tuple[bytes, bytes]:
    """Build the heightfield and filled columns for one z band.

    Each band is a pure function of (seed, biome map, band bounds), so the
    bands can be generated in forked workers and merged without changing a
    single voxel.  Returns (height map slice, voxel slab).
    """
    seed, width, depth, height, sea, biomes, z0, z1 = job
    noise = PerlinNoise(seed)
    band_depth = z1 - z0
    local_stride = width * band_depth
    heights = bytearray(width * band_depth)
    piece = bytearray(local_stride * height)
    water_block = bytes((blocks.WATER,))
    profiles: dict[tuple[int, int], bytes] = {}

    for z in range(z0, z1):
        lz = z - z0
        for x in range(width):
            wx = x + noise.noise2(x * 0.019 + 7.1, z * 0.019 - 2.3) * 9.0
            wz = z + noise.noise2(x * 0.019 - 4.7, z * 0.019 + 8.9) * 9.0
            continental = noise.fbm2(wx * 0.0074 + 11.2, wz * 0.0074 - 3.7, 5)
            hills = noise.fbm2(x * 0.029 - 8.0, z * 0.029 + 4.0, 4)
            ridge_field = noise.fbm2(x * 0.0112 + 21.3, z * 0.0112 - 9.1, 3)
            ridge = max(0.0, (1.0 - abs(ridge_field)) - 0.65) / 0.35
            mountain = (ridge ** 1.8) * 28.0
            detail = noise.noise2(x * 0.13 + 3.0, z * 0.13 - 6.0)
            h = (sea - 6.0 + continental * 24.0 + hills * 4.0
                 + mountain + detail * 0.8)
            h = max(6, min(height - 10, int(round(h))))
            heights[x + width * lz] = h

            top_block = blocks.GRASS
            if h >= 50:
                top_block = blocks.SNOW
            elif h <= sea + 1 or biomes[x + width * z] == BIOME_DESERT:
                top_block = blocks.SAND

            # Each column's vertical profile depends only on its height and
            # top material, so build it once per combination and copy it in
            # with a strided slice.  This moves the per-voxel loop into C.
            key = (top_block, h)
            profile = profiles.get(key)
            if profile is None:
                column = bytearray(h + 1)
                for y in range(0, h + 1):
                    if y == h:
                        block = top_block
                    elif top_block == blocks.SNOW:
                        block = blocks.SNOW if y >= h - 2 else blocks.STONE
                    elif top_block == blocks.SAND:
                        block = blocks.SAND if y >= h - 2 else blocks.STONE
                    elif y >= h - 3:
                        block = blocks.DIRT
                    else:
                        block = blocks.STONE
                    column[y] = block
                profile = bytes(column)
                profiles[key] = profile

            start = x + width * lz
            piece[start:start + (h + 1) * local_stride:local_stride] = profile

            # Fill lakes and the surrounding ocean.
            if h < sea:
                fill = sea - h
                piece[start + (h + 1) * local_stride:
                      start + (h + 1 + fill) * local_stride:local_stride] = (
                    water_block * fill)
    return bytes(heights), bytes(piece)


# Cave workers only read the surface grid and height map.  They are handed over
# by fork inheritance rather than pickled: the full grid is 20 MB, so sending a
# copy per worker would cost more than the carving itself.
_CAVE_GRID = None
_CAVE_HEIGHTS = None


def _carve_caves(job) -> "array":
    """Record the voxels one interleaved slice of cave stamps turns to air.

    Carving only ever writes AIR over non-water voxels, and water is never
    carved, so the final grid is the union of every stamp.  That makes the
    stamps order-independent: workers can read the untouched surface grid, emit
    index lists, and let the parent apply the union in one pass.
    """
    seed, width, depth, height, base_z, stop_z, step, index, count = job
    grid = _CAVE_GRID
    heights = _CAVE_HEIGHTS
    noise = PerlinNoise(seed)
    noise3 = noise.noise3
    water = blocks.WATER
    reach = step - 1
    carved = array("I")
    append = carved.append
    total = len(range(base_z, stop_z, step))
    for zi in range(index, total, count):
        z = base_z + zi * step
        z1 = z * 0.055
        z2 = z * 0.105 - 19.0
        z3 = z * 0.022 - 45.0
        for x in range(2, width - 3, step):
            h = heights[x + width * z]
            upper = min(h - 2, height - 2 - reach)
            top = min(h - 2, height - 2)
            x1 = x * 0.055
            x2 = x * 0.105 + 31.0
            x3 = x * 0.022 + 91.0
            for y in range(3, upper + 1, step):
                c1 = noise3(x1, y * 0.075, z1)
                c2 = noise3(x2, y * 0.135 + 17.0, z2)
                cavern = noise3(x3, y * 0.041, z3)
                if not (c1 * c1 + c2 * c2 * 1.35 < 0.0038 or cavern > 0.45):
                    continue
                for dy in range(step):
                    yy = y + dy
                    if yy > top:
                        continue
                    base = width * (z + depth * yy) + x
                    for dz in range(step):
                        start = base + width * dz
                        # The 3-wide stamp can cross into a neighbouring column
                        # whose lake surface sits above this one, so never
                        # erode water.
                        if (grid[start] == water
                                or grid[start + 1] == water
                                or grid[start + 2] == water):
                            if grid[start] != water:
                                append(start)
                            if grid[start + 1] != water:
                                append(start + 1)
                            if grid[start + 2] != water:
                                append(start + 2)
                        else:
                            append(start)
                            append(start + 1)
                            append(start + 2)
    return carved


class World:
    """A finite, deterministic Perlin-noise voxel island.

    The authoritative world is split into 16x16x16 chunks.  A dense byte grid
    is kept alongside the chunks because the inner DDA loop accesses millions
    of voxels per second; the flat mirror removes dictionary lookups from the
    hot path while the chunks remain useful for inspection and future edits.
    """

    __slots__ = (
        "seed", "width", "depth", "height", "sea_level",
        "grid", "height_map", "chunks", "spawn", "generation_time",
        "macro", "macro_dims", "macro_size", "macro_top", "timings",
        "biomes", "structures", "sky_islands", "mobs", "chests", "stairs",
    )

    def __init__(self, seed: int,
                 width: int = WORLD_WIDTH,
                 depth: int = WORLD_DEPTH,
                 height: int = WORLD_HEIGHT):
        self.seed = int(seed) & 0xFFFFFFFF
        self.width = width
        self.depth = depth
        self.height = height
        self.sea_level = SEA_LEVEL
        self.grid = bytearray(width * depth * height)
        self.height_map = [0] * (width * depth)
        self.chunks: dict[tuple[int, int, int], bytearray] = {}
        self.spawn = (width * 0.5, height * 0.72, depth * 0.5, 0.0, 0.0)
        self.generation_time = 0.0
        self.macro = bytearray()
        self.macro_dims = (1, 1, 1)
        self.macro_size = MACRO
        self.macro_top = bytearray()
        self.timings: dict[str, float] = {}
        self.biomes = bytearray(width * depth)
        self.structures: list[tuple[int, int, str]] = []
        self.sky_islands: list[tuple[int, int, int, int, int]] = []
        self.mobs: list[list[float]] = []
        # [x, y, z, open] for treasure chests hidden in cave pockets.
        self.chests: list[list[float]] = []
        # [x, y, z, dest_x, dest_y, dest_z, kind] for E portals; kind is
        # STAIRS_DOWN or STAIRS_UP and decides which way the portal goes.
        self.stairs: list[list[float]] = []

    # ------------------------------------------------------------------ access
    def index(self, x: int, y: int, z: int) -> int:
        return x + self.width * (z + self.depth * y)

    def biome_at(self, x: int, z: int) -> int:
        if 0 <= x < self.width and 0 <= z < self.depth:
            return self.biomes[x + self.width * z]
        return BIOME_PLAINS

    def biome_name(self, x: int, z: int) -> str:
        return BIOME_NAMES[self.biome_at(int(x), int(z))]

    def in_bounds(self, x: int, y: int, z: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height and 0 <= z < self.depth

    def get_block(self, x: int, y: int, z: int) -> int:
        if 0 <= x < self.width and 0 <= y < self.height and 0 <= z < self.depth:
            return self.grid[x + self.width * (z + self.depth * y)]
        return blocks.AIR

    def is_occluder(self, x: int, y: int, z: int) -> bool:
        if 0 <= x < self.width and 0 <= y < self.height and 0 <= z < self.depth:
            return self.grid[x + self.width * (z + self.depth * y)] in blocks.OCCLUDERS
        return False

    def set_block(self, x: int, y: int, z: int, block: int) -> None:
        if self.in_bounds(x, y, z):
            self.grid[self.index(x, y, z)] = block

    def surface_height(self, x: int, z: int) -> int:
        if 0 <= x < self.width and 0 <= z < self.depth:
            return self.height_map[x + self.width * z]
        return 0

    # -------------------------------------------------------------- generation
    def generate(self) -> "World":
        import time
        started = time.perf_counter()
        mark = started
        self.timings = {}
        noise = PerlinNoise(self.seed)
        rng = random.Random(self.seed ^ 0x9E3779B9)
        self.grid = bytearray(self.width * self.depth * self.height)
        self.height_map = [0] * (self.width * self.depth)

        sea = self.sea_level
        width = self.width
        depth = self.depth
        height = self.height
        grid = self.grid
        heights = self.height_map

        # 0. Climate map.  Heat and moisture are independent low-frequency
        #    fields; their combination picks the surface material and the tree
        #    density later on.  Sampling every BIOME_STRIDE columns keeps this
        #    stage under a few milliseconds.
        biomes = self.biomes
        stride = BIOME_STRIDE
        for bz in range(0, depth, stride):
            for bx in range(0, width, stride):
                heat = noise.noise2(bx * 0.0046 + 61.0, bz * 0.0046 - 37.0)
                wet = noise.noise2(bx * 0.0063 - 23.0, bz * 0.0063 + 49.0)
                if heat > 0.20 and wet < 0.10:
                    biome = BIOME_DESERT
                elif wet > 0.20:
                    biome = BIOME_FOREST
                elif heat > 0.10:
                    biome = BIOME_SAVANNA
                else:
                    biome = BIOME_PLAINS
                z_end = min(bz + stride, depth)
                x_end = min(bx + stride, width)
                for zz in range(bz, z_end):
                    row = width * zz
                    for xx in range(bx, x_end):
                        biomes[row + xx] = biome

        self.timings["biome"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 1. Height field: domain-warped continents, rolling hills and a broad
        #    ridged mountain mask.  This is intentionally more interesting than
        #    a single fBm octave stack.  Bands of z columns are independent, so
        #    fork workers over them and merge the slabs afterwards.
        workers = _generation_workers()
        if workers > 1 and width * depth * height >= 500_000:
            bands = _z_bands(depth, workers)
        else:
            bands = [(0, depth)]
        jobs = [(self.seed, width, depth, height, sea, bytes(biomes), z0, z1)
                for z0, z1 in bands]
        if len(jobs) > 1:
            try:
                ctx = mp.get_context("fork")
                with ctx.Pool(len(jobs)) as pool:
                    results = pool.map(_generate_surface, jobs)
            except (OSError, RuntimeError, ValueError):
                results = [_generate_surface(job) for job in jobs]
        else:
            results = [_generate_surface(jobs[0])]
        for (z0, z1), (hbytes, piece) in zip(bands, results):
            heights[z0 * width:z1 * width] = list(hbytes)
            band_row = width * (z1 - z0)
            for y in range(height):
                src = y * band_row
                dst = y * width * depth + z0 * width
                grid[dst:dst + band_row] = piece[src:src + band_row]

        self.timings["height"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 2. Carve 3-D tunnels and occasional caverns.  Two intersecting
        #    isosurfaces produce connected worm-like caves rather than noisy
        #    swiss cheese.  A lower-frequency field adds room-sized pockets.
        #    Sampling on a 3-voxel lattice and carving 3x3x3 cells cuts the
        #    noise cost by roughly 4x; the fields are smooth enough that the
        #    carved volume stays almost identical at terminal resolution.
        #    Workers carve interleaved z slices and return index lists; the
        #    union is applied once because carving is idempotent.
        cave_step = 3
        cave_workers = _generation_workers()
        base_z = 2
        stop_z = depth - 3
        if cave_workers > 1 and width * depth * height >= 500_000:
            global _CAVE_GRID, _CAVE_HEIGHTS
            _CAVE_GRID = grid
            _CAVE_HEIGHTS = heights
            cave_jobs = [(self.seed, width, depth, height, base_z, stop_z,
                          cave_step, k, cave_workers)
                         for k in range(cave_workers)]
            try:
                ctx = mp.get_context("fork")
                with ctx.Pool(cave_workers) as pool:
                    carves = pool.map(_carve_caves, cave_jobs)
            except (OSError, RuntimeError, ValueError):
                carves = [_carve_caves(job) for job in cave_jobs]
            finally:
                _CAVE_GRID = None
                _CAVE_HEIGHTS = None
        else:
            _CAVE_GRID = grid
            _CAVE_HEIGHTS = heights
            carves = [_carve_caves((self.seed, width, depth, height, base_z,
                                    stop_z, cave_step, 0, 1))]
            _CAVE_GRID = None
            _CAVE_HEIGHTS = None
        for carved in carves:
            for index in carved:
                grid[index] = 0

        self.timings["caves"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 2b. Dripstone and ore.  Sparse decoration makes tunnels feel like
        #     places rather than smooth tubes: short stalagmites/stalactites
        #     and gold-flecked ore exposed on cave walls.
        self._decorate_caves()
        self.timings["cave_detail"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 2c. Treasure chests on solid cave floors, with room to stand in
        #     front of them.  The scatter hash keeps placement deterministic in
        #     both engines without carrying RNG state into the browser.
        self._place_chests()
        self.timings["chests"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 3. Trees.  A jittered lattice gives pleasing spacing without an
        #    expensive Poisson-disc pass.
        occupied: set[tuple[int, int]] = set()
        for gx in range(4, width - 4, 5):
            for gz in range(4, depth - 4, 5):
                x = gx + rng.randrange(-1, 2)
                z = gz + rng.randrange(-1, 2)
                if not (3 <= x < width - 3 and 3 <= z < depth - 3):
                    continue
                # Forests are dense, savanna is sparse and deserts are bare.
                biome = biomes[x + width * z]
                if biome == BIOME_FOREST:
                    density = 0.74
                elif biome == BIOME_SAVANNA:
                    density = 0.14
                elif biome == BIOME_DESERT:
                    density = 0.02
                else:
                    density = 0.30
                if rng.random() > density:
                    continue
                h = heights[x + width * z]
                if h <= sea + 1 or h >= height - 12:
                    continue
                if grid[x + width * (z + depth * h)] != blocks.GRASS:
                    continue
                # Reject steep ground.
                lo = hi = h
                for ox in (-1, 0, 1):
                    for oz in (-1, 0, 1):
                        hh = heights[(x + ox) + width * (z + oz)]
                        lo = min(lo, hh)
                        hi = max(hi, hh)
                if hi - lo > 2:
                    continue
                key = (x // 3, z // 3)
                if key in occupied:
                    continue
                occupied.add(key)
                self._grow_tree(x, h, z, rng)

        self.timings["trees"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 4. Cacti give the desert biome its own silhouette.  A jittered
        #    lattice keeps them sparse; arms are added on taller stems.
        for gx in range(6, width - 6, 9):
            for gz in range(6, depth - 6, 9):
                x = gx + rng.randrange(-2, 3)
                z = gz + rng.randrange(-2, 3)
                if biomes[x + width * z] != BIOME_DESERT:
                    continue
                h = heights[x + width * z]
                if h <= sea + 1 or h >= height - 12:
                    continue
                if grid[x + width * (z + depth * h)] != blocks.SAND:
                    continue
                if rng.random() > 0.35:
                    continue
                self._grow_cactus(x, h, z, rng)
        self.timings["cacti"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 5. Cabins and ruins on flat, dry ground.  Structures are placed
        #    after trees so they can clear the site, and before the macro
        #    pyramid so the raycaster sees them immediately.
        self._place_structures(rng)
        self.timings["structures"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 5b. Floating islands above the landscape.  One fixed island sits
        #     near the middle so it is visible from the spawn vista, then a
        #     few seed-driven islands fill the rest of the sky.
        self._place_sky_islands(rng)
        self.timings["sky"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 5c. Wandering surface creatures.  Their homes are deterministic and
        #     their positions are a pure function of time, so both engines can
        #     draw the same herd without syncing entity state.
        self._place_mobs()
        self.timings["mobs"] = time.perf_counter() - mark
        mark = time.perf_counter()

        self.spawn = self._choose_spawn()
        self.timings["spawn"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 6. A cave entrance and two descending levels near the spawn, with
        #    E portals so the player can reach the buried chests and climb out.
        self._place_stairs()
        self.timings["stairs"] = time.perf_counter() - mark
        mark = time.perf_counter()

        # 7. Build the coarse occupancy and sky-top pyramids used to skip
        #    empty air in the DDA.  Built last so stair shafts are included.
        #    Chunks are built on demand by chunk_at().
        self._build_macro()
        self.timings["macro"] = time.perf_counter() - mark
        mark = time.perf_counter()
        self.generation_time = time.perf_counter() - started
        return self

    def _place_sky_islands(self, rng: random.Random) -> None:
        """Float a handful of grassy islands above the terrain.

        The first island is fixed near the middle of the map so it reads from
        the spawn vista; the rest are seed-driven.  Islands only fill air, so
        they never punch through a mountain.
        """
        width, depth, height = self.width, self.depth, self.height
        grid = self.grid
        heights = self.height_map
        sea = self.sea_level
        islands = self.sky_islands

        def paint(cx: int, cz: int, base_y: int, rx: int, rz: int,
                  thickness: int) -> None:
            for dz in range(-rz, rz + 1):
                z = cz + dz
                if z < 2 or z >= depth - 2:
                    continue
                for dx in range(-rx, rx + 1):
                    x = cx + dx
                    if x < 2 or x >= width - 2:
                        continue
                    dist = (dx * dx) / (rx * rx) + (dz * dz) / (rz * rz)
                    if dist > 1.0:
                        continue
                    dome = 2 if dist < 0.22 else (1 if dist < 0.60 else 0)
                    top = min(height - 3, base_y + dome)
                    thick = thickness if dist < 0.70 else max(1, thickness - 2)
                    bottom = max(2, top - thick)
                    for y in range(bottom, top + 1):
                        i = x + width * (z + depth * y)
                        if grid[i] != blocks.AIR:
                            continue
                        if y == top and dist < 0.70:
                            block = blocks.GRASS
                        elif y >= top - 1:
                            block = blocks.DIRT
                        else:
                            block = blocks.STONE
                        grid[i] = block
            islands.append((cx, base_y, cz, rx, rz))

        def grow_tree(cx: int, cz: int, top_y: int) -> None:
            for h in range(4):
                y = top_y + 1 + h
                if y >= height - 2:
                    break
                i = cx + width * (cz + depth * y)
                if grid[i] == blocks.AIR:
                    grid[i] = blocks.WOOD
            crown = top_y + 5
            for dz in range(-2, 3):
                for dx in range(-2, 3):
                    if abs(dx) + abs(dz) > 3:
                        continue
                    x = cx + dx
                    z = cz + dz
                    if x < 2 or x >= width - 2 or z < 2 or z >= depth - 2:
                        continue
                    for dy in range(2):
                        y = crown + dy
                        if y >= height - 1:
                            continue
                        i = x + width * (z + depth * y)
                        if grid[i] == blocks.AIR:
                            grid[i] = blocks.LEAVES

        # Guaranteed island: lowest sampled ground near the map centre keeps
        # it clear of the tallest ridges.
        centre_x, centre_z = width // 2, depth // 2
        best_h = 1 << 30
        cx, cz = centre_x, centre_z
        for oz in range(-96, 97, 16):
            z = centre_z + oz
            if z < 1 or z >= depth - 1:
                continue
            for ox in range(-96, 97, 16):
                x = centre_x + ox
                if x < 1 or x >= width - 1:
                    continue
                h = heights[x + width * z]
                if h < best_h:
                    best_h = h
                    cx, cz = x, z
        ground = heights[cx + width * cz]
        base_y = min(height - 14, max(ground + 18, sea + 26))
        paint(cx, cz, base_y, 10, 8, 6)
        grow_tree(cx, cz, base_y + 2)

        count = max(4, (width * depth) // 140000)
        attempts = 0
        while len(islands) < count and attempts < count * 10:
            attempts += 1
            x = rng.randrange(50, width - 50)
            z = rng.randrange(50, depth - 50)
            ground = heights[x + width * z]
            if ground <= sea + 2:
                continue
            y = max(ground + 18, rng.randrange(58, height - 10))
            if y > height - 10:
                continue
            rx = rng.randrange(6, 12)
            rz = rng.randrange(6, 12)
            thickness = rng.randrange(4, 8)
            overlaps = False
            for ix, _iy, iz, irx, irz in islands:
                if abs(x - ix) < rx + irx + 8 and abs(z - iz) < rz + irz + 8:
                    overlaps = True
                    break
            if overlaps:
                continue
            paint(x, z, y, rx, rz, thickness)
            if rx >= 8 and rng.random() < 0.65:
                grow_tree(x, z, y + 2)

    def _place_stairs(self) -> None:
        """Build a two-level cave system with E portals near the spawn.

        A surface stairwell drops into a chamber, a short tunnel leads to a
        second stairwell dropping deeper, and each landing has an up-stair back
        toward the surface.  The layout is a pure function of the spawn and the
        voxel grid, so the browser build produces the exact same portals.
        """
        width, depth, height = self.width, self.depth, self.height
        grid = self.grid
        heights = self.height_map
        sea = self.sea_level
        stairs = self.stairs
        sx, sz = int(self.spawn[0]), int(self.spawn[2])

        def carve(x: int, z: int, top: int, bottom: int) -> None:
            for y in range(bottom + 1, top):
                i = x + width * (z + depth * y)
                if grid[i] != blocks.CHEST:
                    grid[i] = blocks.AIR
            for dz in range(-1, 2):
                for dx in range(-1, 2):
                    xx, zz = x + dx, z + dz
                    if not (2 <= xx < width - 2 and 2 <= zz < depth - 2):
                        continue
                    fi = xx + width * (zz + depth * (bottom - 1))
                    if grid[fi] != blocks.CHEST:
                        grid[fi] = blocks.STONE
                    for y in (bottom, bottom + 1):
                        i = xx + width * (zz + depth * y)
                        if grid[i] != blocks.CHEST:
                            grid[i] = blocks.AIR

        def portal(x: int, z: int, top: int, bottom: int,
                   kind: int) -> None:
            grid[x + width * (z + depth * top)] = kind
            dest = (x + 0.5, bottom + 1.7, z + 0.5)
            stairs.append([float(x), float(top), float(z),
                           dest[0], dest[1], dest[2], float(kind)])

        entrance = None
        for radius in range(0, 18):
            for dz in range(-radius, radius + 1):
                for dx in range(-radius, radius + 1):
                    if radius and max(abs(dx), abs(dz)) != radius:
                        continue
                    x, z = sx + dx, sz + dz
                    if not (8 <= x < width - 8 and 8 <= z < depth - 8):
                        continue
                    h = heights[x + width * z]
                    if h <= sea + 2 or h >= height - 24:
                        continue
                    surface = grid[x + width * (z + depth * h)]
                    if surface not in (blocks.GRASS, blocks.DIRT, blocks.SAND,
                                       blocks.SNOW, blocks.PLANK):
                        continue
                    if self.column_top(x, z) != h:
                        continue
                    y1 = max(11, h - 18)
                    y2 = max(6, y1 - 16)
                    if y1 - y2 < 8:
                        continue
                    occupied = False
                    for y in (h, y1, y2):
                        if grid[x + width * (z + depth * y)] == blocks.CHEST:
                            occupied = True
                    if occupied:
                        continue
                    entrance = (x, z, h, y1, y2)
                    break
                if entrance:
                    break
            if entrance:
                break
        if entrance is None:
            return

        x, z, h, y1, y2 = entrance
        carve(x, z, h, y1)

        # A short corridor at the first landing leads to the deeper shaft, so
        # arriving players have to walk to it instead of bouncing on one tile.
        x2 = x + 6 if x + 8 < width else x - 6
        z2 = z
        for xx in range(min(x, x2), max(x, x2) + 1):
            for y in (y1, y1 + 1):
                i = xx + width * (z2 + depth * y)
                if grid[i] != blocks.CHEST:
                    grid[i] = blocks.AIR
        carve(x2, z2, y1, y2)

        # Portals go in last so no carving can erase a stair block.
        portal(x, z, h, y1, blocks.STAIRS_DOWN)
        portal(x, z, y1, h, blocks.STAIRS_UP)
        portal(x2, z2, y1, y2, blocks.STAIRS_DOWN)
        portal(x2, z2, y2, y1, blocks.STAIRS_UP)

    def _place_chests(self) -> None:
        """Hide sparse treasure chests in cave pockets on solid floors."""
        width, depth, height = self.width, self.depth, self.height
        grid = self.grid
        heights = self.height_map
        stride = width * depth
        step = 7
        chests = self.chests
        for y in range(12, height - 9, step):
            for z in range(5, depth - 5, step):
                for x in range(5, width - 5, step):
                    # Keep them buried: no chest in the open sky or near the
                    # surface where a player would stumble over it walking.
                    if y > heights[x + width * z] - 5:
                        continue
                    if _scatter(x, y, z, 17) >= 0.10:
                        continue
                    i = x + width * (z + depth * y)
                    if grid[i] != blocks.AIR:
                        continue
                    floor = grid[i - stride]
                    if floor not in (blocks.STONE, blocks.DIRT):
                        continue
                    # Two voxels of headroom so the chest is approachable.
                    if grid[i + stride] != blocks.AIR:
                        continue
                    if grid[i + width] != blocks.AIR and grid[i - width] != blocks.AIR:
                        continue
                    grid[i] = blocks.CHEST
                    chests.append([float(x), float(y), float(z), 1.0])

    def _place_mobs(self) -> None:
        """Scatter deterministic surface creatures on flat, dry ground.

        Each entry is [home_x, home_z, wander_radius, speed, phase, kind,
        alive].  Positions are recomputed from time, so no entity state has to
        be replicated between the Python and browser builds.
        """
        width, depth, height = self.width, self.depth, self.height
        heights = self.height_map
        sea = self.sea_level
        target = max(12, (width * depth) // 6000)
        mobs = self.mobs
        for attempt in range(target * 3):
            if len(mobs) >= target:
                break
            x = 24 + ((attempt * 7919 + 104729) % (width - 48))
            z = 24 + ((attempt * 6271 + 8191) % (depth - 48))
            h = heights[x + width * z]
            if h <= sea + 1 or h >= height - 7:
                continue
            flat = True
            for ox, oz in ((3, 0), (-3, 0), (0, 3), (0, -3)):
                if abs(heights[(x + ox) + width * (z + oz)] - h) > 3:
                    flat = False
                    break
            if not flat:
                continue
            kind = attempt % 3
            radius = float(2 + (attempt % 4))
            speed = 0.12 + (attempt % 5) * 0.04
            phase = (attempt * 1.7) % 6.283185307179586
            mobs.append([float(x), float(z), radius, speed, phase,
                         float(kind), 1.0])

    def _place_structures(self, rng: random.Random) -> None:
        """Scatter a handful of cabins and ruins on buildable ground."""
        width, depth, height = self.width, self.depth, self.height
        grid = self.grid
        heights = self.height_map
        sea = self.sea_level

        for gz in range(28, depth - 28, 36):
            for gx in range(28, width - 28, 36):
                if rng.random() > 0.80:
                    continue
                cabin = rng.random() < 0.45
                half = 3 if cabin else 4
                cx = gx + rng.randrange(-9, 10)
                cz = gz + rng.randrange(-9, 10)

                lo = hi = heights[cx + width * cz]
                ok = True
                for oz in range(-half, half + 1):
                    for ox in range(-half, half + 1):
                        hh = heights[(cx + ox) + width * (cz + oz)]
                        if hh <= sea + 1 or hh >= height - 18:
                            ok = False
                            break
                        if hh < lo:
                            lo = hh
                        elif hh > hi:
                            hi = hh
                    if not ok:
                        break
                if not ok or hi - lo > 5:
                    continue

                floor = hi
                floor_block = blocks.PLANK if cabin else blocks.STONE
                # Clear and level the site (plus a one-voxel margin).  Water
                # at the margin is left alone so lakes keep their shoreline.
                for oz in range(-half - 1, half + 2):
                    for ox in range(-half - 1, half + 2):
                        x = cx + ox
                        z = cz + oz
                        hh = heights[x + width * z]
                        if hh <= sea:
                            continue
                        for y in range(hh + 1, floor + 11):
                            grid[x + width * (z + depth * y)] = blocks.AIR
                        for y in range(hh + 1, floor + 1):
                            grid[x + width * (z + depth * y)] = blocks.STONE
                        if floor > hh:
                            heights[x + width * z] = floor
                        if abs(ox) <= half and abs(oz) <= half:
                            grid[x + width * (z + depth * floor)] = floor_block

                if cabin:
                    self._build_cabin(cx, floor, cz, half)
                else:
                    self._build_ruin(cx, floor, cz, half, rng)
                self.structures.append((cx, cz, "cabin" if cabin else "ruin"))

    def _build_cabin(self, cx: int, floor: int, cz: int, half: int) -> None:
        width, depth = self.width, self.depth
        grid = self.grid
        top = floor + 4
        for y in range(floor + 1, top + 1):
            for oz in range(-half, half + 1):
                for ox in range(-half, half + 1):
                    ex = abs(ox) == half
                    ez = abs(oz) == half
                    if not (ex or ez):
                        continue
                    block = blocks.WOOD if (ex and ez) else blocks.PLANK
                    grid[(cx + ox) + width * ((cz + oz) + depth * y)] = block
        # Door on the -Z wall, windows centred on the other three.
        for y in (floor + 1, floor + 2):
            grid[cx + width * ((cz - half) + depth * y)] = blocks.AIR
        for sx in (-1, 1):
            grid[(cx + sx * half) + width * (cz + depth * (floor + 2))] = blocks.AIR
        grid[cx + width * ((cz + half) + depth * (floor + 2))] = blocks.AIR
        # Stepped pyramid roof; a stone chimney pokes through one corner.
        for step, radius in ((5, half), (6, half - 1), (7, max(1, half - 2))):
            for oz in range(-radius, radius + 1):
                for ox in range(-radius, radius + 1):
                    grid[(cx + ox) + width * ((cz + oz) + depth * (floor + step))] = blocks.PLANK
        for y in range(floor + 5, floor + 9):
            grid[(cx + half - 1) + width * ((cz + half - 1) + depth * y)] = blocks.STONE

    def _build_ruin(self, cx: int, floor: int, cz: int, half: int,
                    rng: random.Random) -> None:
        width, depth = self.width, self.depth
        grid = self.grid
        # Crumbling perimeter walls, taller toward the corners.
        for y in range(floor + 1, floor + 4):
            for oz in range(-half, half + 1):
                for ox in range(-half, half + 1):
                    if abs(ox) != half and abs(oz) != half:
                        continue
                    roll = rng.random()
                    if roll < 0.42:
                        continue
                    if roll < 0.62 and y > floor + 1:
                        continue
                    if roll < 0.78 and y > floor + 2:
                        continue
                    grid[(cx + ox) + width * ((cz + oz) + depth * y)] = blocks.STONE
        for sx in (-1, 1):
            for sz in (-1, 1):
                for y in range(floor + 1, floor + 5):
                    grid[(cx + sx * half) + width * ((cz + sz * half) + depth * y)] = blocks.STONE
        for y in (floor + 1, floor + 2):
            grid[cx + width * ((cz - half) + depth * y)] = blocks.AIR
        # Fallen rubble around the footprint.
        for _ in range(rng.randrange(5, 11)):
            ox = rng.randrange(-half - 1, half + 2)
            oz = rng.randrange(-half - 1, half + 2)
            i = (cx + ox) + width * ((cz + oz) + depth * (floor + 1))
            if grid[i] == blocks.AIR:
                grid[i] = blocks.STONE

    def _decorate_caves(self) -> None:
        width, depth, height = self.width, self.depth, self.height
        grid = self.grid
        heights = self.height_map
        step = 4
        for y in range(3, height - 3, step):
            for z in range(2, depth - 2, step):
                for x in range(2, width - 2, step):
                    if y >= heights[x + width * z] - 2:
                        continue
                    idx = x + width * (z + depth * y)
                    if grid[idx] != blocks.AIR:
                        continue
                    up = grid[x + width * (z + depth * (y + 1))]
                    down = grid[x + width * (z + depth * (y - 1))]

                    # Exposed ore veins on neighbouring stone.
                    if _scatter(x, y, z, 0) < 0.30:
                        for ox, oy, oz in ((1, 0, 0), (-1, 0, 0),
                                           (0, 1, 0), (0, -1, 0),
                                           (0, 0, 1), (0, 0, -1)):
                            nx = x + ox
                            ny = y + oy
                            nz = z + oz
                            nidx = nx + width * (nz + depth * ny)
                            if grid[nidx] != blocks.STONE:
                                continue
                            if _scatter(nx, ny, nz, 1) < 0.09:
                                grid[nidx] = blocks.ORE

                    h = _scatter(x, y, z, 2)
                    if down != blocks.AIR and up == blocks.AIR and h < 0.045:
                        grid[idx] = blocks.STONE
                        if h < 0.010 and grid[x + width * (z + depth * (y + 1))] == blocks.AIR:
                            grid[x + width * (z + depth * (y + 1))] = blocks.STONE
                    elif up != blocks.AIR and down == blocks.AIR and h < 0.040:
                        grid[idx] = blocks.STONE
                        if h < 0.009 and grid[x + width * (z + depth * (y - 1))] == blocks.AIR:
                            grid[x + width * (z + depth * (y - 1))] = blocks.STONE

    def _grow_cactus(self, x: int, ground: int, z: int,
                     rng: random.Random) -> None:
        width, depth, height = self.width, self.depth, self.height
        grid = self.grid
        tall = rng.randrange(2, 5)
        for y in range(ground + 1, ground + 1 + tall):
            if y < height:
                grid[x + width * (z + depth * y)] = blocks.CACTUS
        if tall >= 3 and rng.random() < 0.7:
            sx = 1 if rng.random() < 0.5 else -1
            ax = x + sx
            ay = ground + 2
            if 0 <= ax < width:
                i = ax + width * (z + depth * ay)
                if grid[i] == blocks.AIR:
                    grid[i] = blocks.CACTUS
                if ay + 1 < height:
                    i = ax + width * (z + depth * (ay + 1))
                    if grid[i] == blocks.AIR:
                        grid[i] = blocks.CACTUS

    def _grow_tree(self, x: int, ground: int, z: int, rng: random.Random) -> None:
        trunk_h = rng.randint(4, 7)
        if ground + trunk_h + 3 >= self.height:
            return
        top = ground + trunk_h
        # Canopy first, then trunk, so the trunk remains visible.
        for ly in range(top - 2, top + 2):
            radius = 2 if ly <= top else 1
            for dx in range(-radius, radius + 1):
                for dz in range(-radius, radius + 1):
                    if abs(dx) == radius and abs(dz) == radius and rng.random() < 0.7:
                        continue
                    if rng.random() < 0.16:
                        continue
                    self._set_if_air(x + dx, ly, z + dz, blocks.LEAVES)
        for ly in range(top - 1, top + 2):
            for dx, dz in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                if rng.random() < 0.55:
                    self._set_if_air(x + dx, ly, z + dz, blocks.LEAVES)
        for y in range(ground + 1, top + 1):
            self.set_block(x, y, z, blocks.WOOD)

    def _set_if_air(self, x: int, y: int, z: int, block: int) -> None:
        if self.in_bounds(x, y, z) and self.get_block(x, y, z) == blocks.AIR:
            self.set_block(x, y, z, block)

    def chunk_at(self, cx: int, cy: int, cz: int) -> bytearray:
        """Build one 16^3 chunk on demand (chunks are for inspection only)."""
        cs = CHUNK
        w, d, h = self.width, self.depth, self.height
        grid = self.grid
        chunk = bytearray(cs * cs * cs)
        ci = 0
        for ly in range(cs):
            y = cy * cs + ly
            for lz in range(cs):
                z = cz * cs + lz
                if y >= h or z >= d:
                    ci += cs
                    continue
                base = cx * cs + w * (z + d * y)
                take = min(cs, w - cx * cs)
                if take > 0:
                    chunk[ci:ci + take] = grid[base:base + take]
                ci += cs
        return chunk

    def _build_chunks(self) -> None:
        """Build every chunk.  Not used by the renderer or the main path."""
        cs = CHUNK
        chunks: dict[tuple[int, int, int], bytearray] = {}
        for cy in range(0, self.height, cs):
            for cz in range(0, self.depth, cs):
                for cx in range(0, self.width, cs):
                    chunks[(cx // cs, cy // cs, cz // cs)] = self.chunk_at(
                        cx // cs, cy // cs, cz // cs)
        self.chunks = chunks

    def _build_macro(self) -> None:
        """Mark occupied 8^3 cells and record the highest solid row per column.

        Both maps come from the same top-down scan, so startup pays for one
        pass instead of two.  Row tests run on byte slices so the inner loop
        stays in C rather than walking every voxel in Python.
        """
        ms = MACRO
        mw = (self.width + ms - 1) // ms
        md = (self.depth + ms - 1) // ms
        mh = (self.height + ms - 1) // ms
        macro = bytearray(mw * md * mh)
        top = bytearray(mw * md)
        grid = self.grid
        w, d, h = self.width, self.depth, self.height
        for my in range(mh):
            y0 = my * ms
            y1 = min(y0 + ms, h)
            for mz in range(md):
                z0 = mz * ms
                z1 = min(z0 + ms, d)
                for mx in range(mw):
                    x0 = mx * ms
                    x1 = min(x0 + ms, w)
                    take = x1 - x0
                    found = 0
                    highest = 0
                    for y in range(y1 - 1, y0 - 1, -1):
                        row_hit = False
                        for z in range(z0, z1):
                            base = x0 + w * (z + d * y)
                            if any(grid[base:base + take]):
                                row_hit = True
                                break
                        if row_hit:
                            found = 1
                            highest = y
                            break
                    idx = mx + mw * (mz + md * my)
                    macro[idx] = found
                    if highest > top[mx + mw * mz]:
                        top[mx + mw * mz] = highest
        self.macro = macro
        self.macro_dims = (mw, md, mh)
        self.macro_top = top

    def _choose_spawn(self) -> tuple[float, float, float, float, float]:
        w, d, sea = self.width, self.depth, self.sea_level
        cx, cz = w // 2, d // 2
        heights = self.height_map

        # Pick a high-ish vantage close to the middle, biased toward columns
        # whose neighbourhood is lower (a view over the landscape).
        best_x, best_z, best_score = cx, cz, -1e9
        for z in range(max(4, cz - 30), min(d - 4, cz + 30), 2):
            for x in range(max(4, cx - 30), min(w - 4, cx + 30), 2):
                h = heights[x + w * z]
                if h <= sea + 1:
                    continue
                around = 0.0
                for ox, oz in ((7, 0), (-7, 0), (0, 7), (0, -7)):
                    around += heights[(x + ox) + w * (z + oz)]
                canopy = 0
                for ox in (-2, 0, 2):
                    for oz in (-2, 0, 2):
                        canopy = max(canopy, self.column_top(x + ox, z + oz) - h)
                score = h * 1.5 + (around * 0.25 - h) * 0.5
                score -= canopy * 3.0
                score -= math.hypot(x - cx, z - cz) * 0.05
                if score > best_score:
                    best_x, best_z, best_score = x, z, score

        # Raise the eye above the local canopy and choose a heading that sees
        # a mixture of water, relief and open sky rather than a nearby trunk.
        local_top = 0
        for ox in range(-3, 4):
            for oz in range(-3, 4):
                local_top = max(local_top, self.column_top(best_x + ox, best_z + oz))
        cam_y = max(sea + 4.0,
                    heights[best_x + w * best_z] + 6.5,
                    local_top + 1.5)
        cam_y = min(cam_y, self.height - 3.0)

        best_yaw, best_view = 0.0, -1e9
        for k in range(32):
            angle = k * (2.0 * math.pi / 32.0)
            samples = []
            water = 0
            blocked = 0
            for dist in range(10, 105, 5):
                xx = int(best_x + math.sin(angle) * dist)
                zz = int(best_z + math.cos(angle) * dist)
                if not (0 <= xx < w and 0 <= zz < d):
                    break
                hh = heights[xx + w * zz]
                samples.append(hh)
                if hh < sea:
                    water += 1
                if dist < 34 and hh > cam_y - 1.5:
                    blocked += 1
            if not samples:
                continue
            mean = sum(samples) / len(samples)
            variance = sum((v - mean) ** 2 for v in samples) / len(samples)
            score = water * 1.35 + math.sqrt(variance) * 0.9 - blocked * 2.5
            if score > best_view:
                best_view = score
                best_yaw = angle

        return (best_x + 0.5, cam_y, best_z + 0.5, best_yaw, -0.12)

    # ---------------------------------------------------------------- helpers
    def column_top(self, x: int, z: int) -> int:
        for y in range(self.height - 1, -1, -1):
            b = self.get_block(x, y, z)
            if b not in (blocks.AIR, blocks.WATER):
                return y
        return 0
