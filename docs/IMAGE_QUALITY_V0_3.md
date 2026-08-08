# KADE Image Quality v0.3

This update focuses on catalogue composition quality without changing the working
Monterey/Intel dependency stack.

## Changes

- Balanced mode uses `isnet-general-use`.
- Fast mode uses `u2netp`.
- Premium mode uses `u2net`.
- rembg sessions are cached instead of recreated for every image.
- Transparent-mask crop ignores very faint halo pixels.
- Subject receives configurable padding before fitting to canvas.
- Product fill ratio is slightly reduced to protect sleeves/edges.
- Automatic soft shadow is added after extraction.
- Brightness correction is more conservative to protect garment colour.

## First test

Do not run the full catalogue yet.

Use the same JPEG test image:
1. Scan
2. Balanced
3. Background removal ON
4. Choose Kiditors background
5. Preview sample

The first use of a new rembg model may download its model file and can take longer.
