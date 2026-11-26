# Changelog

All notable changes to ASCIICRAFT are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Expanded the default world to 1536 × 384 × 96 voxels (56 million cells),
  keeping the same procedural terrain, biomes and cave density so the larger
  map feels like more of the same world rather than a new one.
- Floating sky islands: grassy platforms with dirt and stone undersides and
  small trees, including one placed near the spawn vista. They only fill air,
  so they never cut through a mountain.
- Wandering surface creatures (grazers, boars and beetles) with deterministic
  homes and time-driven movement, mirrored in both engines.
- Treasure chests hidden on cave floors, with deterministic placement mirrored
  in both engines. `E` opens the nearest chest when no creature is in reach;
  the HUD tracks how many have been looted.
- A two-level cave system near spawn: glowing down/up stairways teleport with
  the same `E` key, with a HUD hint when one is within reach. The layout is
  mirrored in the browser engine and covered by the gameplay regressions.
- Four surface biomes — plains, forest, savanna and desert — driven by a
  low-frequency heat/moisture map. Biomes tint the grass and control tree and
  cactus density.
- Cabins and ruins as explorable landmarks. The HUD points to the nearest one,
  counts sites as you reach them, and turns the counter over on a reseed.
- Cacti with ridged stems and arms in the desert biome.
- Cave decoration: stalagmites, stalactites and exposed gold ore veins.
- `tools/profile_render.py` reports per-stage world generation, raycast and
  ANSI-encode timings; `tools/check_repo.py` runs it as part of the checks.
- The browser intro card now holds for at least 2.2 seconds, even though world
  generation finishes in a fraction of that time.

### Changed

- Grass tops now mix per-voxel grain with broad low-frequency patches, so the
  larger map keeps the mottled, detailed look instead of reading as one flat
  green. A regression test samples real grass and checks the palette spread.
- `E` is now the action key: it attacks the closest creature within reach with
  a short cooldown, and will open chests or use stairs as those are added.
  Sprinting moved to Shift, and the HUD gained a `slain N` counter.
- Regression tests cover the E attack (range, nearest target, cooldown),
  Shift sprint and deterministic creature placement in both engines.
- Desktop mouse clicks are contextual: click a creature to attack it, a chest
  or stairway to interact, or empty space to take a short step that way. Touch
  pointers ignore the click path so they can use the mobile controls instead.
- Touch-only mobile controls: a movement joystick and one attack/interact
  button. They are hidden behind a coarse-pointer media query, so desktop and
  laptop players never see on-screen movement or attack buttons.
- `tools/profile_render.py` and `tools/screenshot.py` now use the full
  1536 × 384 × 96 default world; the performance table and all three README
  captures were regenerated from it.
- Macro occupancy and the sky-top map are built in one top-down pass using
  byte-slice row tests; 16³ chunks are no longer built at startup (they are
  available on demand through `World.chunk_at`). The 56M-voxel default world
  generates in about 2.2 s.
- World generation is roughly twice as fast: noise evaluation reuses one floor
  per axis, inline fade polynomial and a gradient coefficient table; terrain
  columns are written with strided slice copies; height-field columns and cave
  stamps run on forked workers and merge deterministically. Seed 1337 produces
  the same voxels and frames as before.
- The renderer interleaves scanlines across workers instead of handing out
  contiguous bands, so each worker gets a similar mix of sky and foreground.
  A 9-worker 160 × 48 benchmark rose from about 77 to about 99 FPS with
  byte-identical frames in every mode.
- The ANSI encoder caches escape strings, emits a single background sequence
  per row and writes through a byte buffer, cutting encode time by roughly a
  quarter.
- Cave carving samples a 3-voxel lattice instead of testing every voxel,
  shortening the cave stage without changing the tunnel shapes.
- Camera movement uses an exponential velocity response in both builds; arrow
  key look ramps in over about a tenth of a second and glides on release.
- Brighter, more saturated in-game colours: raised face-light levels, an
  exposure/vibrance grade before fog, and a stronger ANSI glyph lift. The new
  palette applies to the terminal and browser builds in every render mode.
- Regenerated the README screenshots with the new palette.

### Fixed

- Removed the projected bird overlay: its near-white 1–3-cell blobs read as
  random floating letters in the sky. The sky is now just the sky and fog.
- `tools/screenshot.py` used a stale glyph lift constant, so README captures
  were darker than the real renderer. It now matches `ansi.py` exactly.

## [1.0.0] - 2026-11-14

The first public release: a zero-dependency terminal renderer and a matching
static browser build.

### Added

- Procedural 1024 × 256 × 80 voxel world with hills, water, beaches, caves,
  forests and snow-capped ridges.
- Hierarchical voxel DDA raycaster with an 8³ macro-cell skip pass.
- Truecolor ASCII renderer with a 70-glyph density ramp, Rec. 709 luminance,
  mid-tone lift and per-cell foreground colour.
- Stylised six-face lighting, hash-based material grain, ambient occlusion,
  animated water and exponential sky fog.
- Three render modes: `ascii-color`, `half` (independent top/bottom colours) and
  `ascii-mono`.
- Interactive terminal app with WASD movement, arrow-key look, sprint, flight,
  live mode cycling, quality controls and instant reseeding.
- Snapshot and benchmark modes for non-interactive use.
- Fork-based scanline renderer with automatic serial fallback.
- Dependency-free browser port sharing the same MT19937, Perlin, terrain,
  camera, traversal and shader code.
- Seed, mode, FOV and look sensitivity stored in the browser URL.
- MIT licensing, launch scripts, optional packaging and GitHub Actions CI.
- Reproducible screenshot renderer and README gallery.
- Full ASCII pipeline documentation with constants and worked examples.

### Changed

- Look sensitivity defaults to a calmer speed and can be scaled with `--look`
  in the terminal or `?look=` in the browser.
- User-facing branding is ASCIICRAFT; the engine package remains `voxelterm`.
- Added `asciicraft` as a console entry point alongside `voxelterm`.

### Fixed

- Held keys now reach the movement loop instead of only firing on the first
  keypress, and a lone Escape is flushed correctly.
- `Q` and Escape quit cleanly, and the raw terminal is always restored.
- The web build guards `history.replaceState` when opened from `file://`.

### Performance

- 160 × 48 `ascii-color`: about 60 FPS on an arm64 macOS laptop with six workers.
- 160 × 96 `half`: about 31 FPS under the same conditions.
- Full Python world generation: about 7 seconds; browser generation about 0.2 s.
