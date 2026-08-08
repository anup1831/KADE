# KADE Image Quality v0.3.4

Adds three live controls:

- Highlights: -100 to +100, default 0
- Shadows: -100 to +100, default 0
- Rotation: -20° to +20°, default 0°

Highlights and Shadows affect the garment using luminance masks and preserve hue by applying
one gain value to all RGB channels for each pixel.

Rotation is applied to the extracted garment before final scaling and positioning, so the
selected Kiditors background remains stationary.

All controls are used by both preview and batch processing.
