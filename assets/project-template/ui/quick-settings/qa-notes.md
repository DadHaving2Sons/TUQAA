# Quick Settings QA detail

This is an illustrative UI Pack. Replace every assumed label, ROI, timeout, and
transition with values measured on the target product.

## Product intent

- Opening Quick Settings must preserve the underlying content.
- Initial focus must be visually distinguishable.
- One directional command must move focus to the adjacent visible item only.
- The overlay must close without changing the selected setting.
- Automatic dismissal must not leave stale focus in the controller.

## Details to calibrate

- Exact entry key and initial focus for every firmware.
- Conservative lower-bound overlay lifetime.
- Whether directional movement renews that lifetime.
- Korean and English label variants.
- Focus border, fill, icon, and animation behavior.
- Behavior when an item is disabled, hidden, or reordered.
- Dialogs that can intercept `BACK`, arrows, or `OK`.
- A visually verifiable anchor and cleanup path.

## Reference capture checklist

- Picture-focused and sound-focused positives.
- Same states over bright, dark, moving, and static content.
- Expired-overlay captures.
- Wrong-focus and neighboring-item hard negatives.
- Confirmation and error dialogs.
- Supported locale, theme, resolution, model, and firmware variants.
- Degraded copies for blur, exposure, compression, crop, and perspective tests.

## Automation boundary

Mark this UI as not reliably automatable when the available capture cannot
distinguish focus, the measured latency budget exceeds the overlay lifetime, or
the cleanup anchor cannot be verified.
