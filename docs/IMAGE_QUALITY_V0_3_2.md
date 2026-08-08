# KADE Image Quality v0.3.2

Focus: uneven DSLR illumination and preview speed.

## Improvements

- Broad lighting falloff is corrected on the extracted garment only.
- The correction uses one luminance-derived gain map for all RGB channels to reduce hue shifts.
- Correction strength is intentionally bounded to avoid flattening fabric texture.
- Preview background-removal results are cached in memory.
- Adjusting brightness, vertical position, product scale, or background no longer reruns segmentation for the same sample/model.
- Full batch processing still uses full-resolution segmentation.

## Expected behaviour

The centre of a garment should no longer look noticeably brighter than its upper/lower edges.
Natural folds and local shadows remain; KADE corrects only broad illumination falloff.
