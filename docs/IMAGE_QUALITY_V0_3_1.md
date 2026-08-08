# KADE Image Quality v0.3.1

Focus: speed, brightness/colour preservation and positioning.

## Improvements

- Balanced mode now uses lightweight `u2netp` for much faster iteration.
- Preview segmentation downsizes source images before inference.
- rembg session remains cached.
- Brightness correction is applied to the garment before compositing, not to the final background.
- Default garment brightness is increased.
- Automatic contrast changes are effectively neutralized to preserve fabric colour.
- User controls:
  - Product scale
  - Vertical position
  - Brightness
- The same tuning values are used by batch processing.

## Recommended test

Start with:
- Mode: Balanced
- Product scale: 100%
- Vertical position: 0%
- Brightness: +8%

Then change one control at a time and click Refresh preview.
