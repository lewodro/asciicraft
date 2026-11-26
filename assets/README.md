# Screenshot assets

These are real 123 × 34 ASCII-color frames produced by the engine, rasterised
with a terminal-style monospace font. They are not mockups or concept art.

| File | Seed | Camera | Mode |
| --- | ---: | --- | --- |
| `asciicraft-highlands.png` | 1337 | `x760 y62 z220`, yaw 2.48, pitch 0.16 | `ascii-color` |
| `asciicraft-valley.png` | 1337 | `x760 y58 z220`, yaw 3.73, pitch −0.30 | `ascii-color` |
| `asciicraft-snowline.png` | 600970973 | `x1224 y67 z41`, yaw 1.374, pitch −0.30 | `ascii-color` |

The world is 1536 × 384 × 96 voxels in each image. The HUD line is part of the
renderer output; the FPS value is illustrative.

## Regenerate

`tools/screenshot.py` renders a frame with the real raycaster and uses headless
Chrome to draw the glyph/colour cells to a PNG. Chrome is the only external
requirement, and only for this development tool.

```bash
python3 tools/screenshot.py --seed 1337 --x 760 --y 62 --z 220 \
  --yaw 2.48 --pitch 0.16 --fps 61.3 \
  --out assets/asciicraft-highlands.png

python3 tools/screenshot.py --seed 1337 --x 760 --y 58 --z 220 \
  --yaw 3.73 --pitch -0.30 --fps 58.7 \
  --out assets/asciicraft-valley.png

python3 tools/screenshot.py --seed 600970973 --x 1224 --y 67 --z 41 \
  --yaw 1.374 --pitch -0.30 --fps 59.1 \
  --out assets/asciicraft-snowline.png
```

On Linux, set `CHROME=/usr/bin/google-chrome` (or the equivalent) if Chrome is
not in a standard location.
