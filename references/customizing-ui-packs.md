# Customizing UI Packs

## Contents

- Editable boundary
- Add one UI
- Design recognition evidence
- Curate references
- Express menu behavior
- Write QA cases
- Mark non-automatable cases

## Editable boundary

Keep common safety and runner code fixed. A QA owner normally edits only:

```text
project.json
config/device.json
config/control-commands.json
config/perception-policy.json
menu/menu-tree.json
ui/<ui-id>/profile.json
ui/<ui-id>/cases.json
ui/<ui-id>/qa-notes.md
fixtures/reference-screens/
```

`profile.json` describes what a state looks like. `menu-tree.json` describes
which single key can move between confirmed states. `cases.json` describes
which guarded transitions and assertions form a QA test. `qa-notes.md` holds
human product detail that should not directly authorize keys.

Edit `config/control-commands.json` only when binding the two device tools,
changing measured command latency or capture capability, or deliberately
registering a remote key. UI owners must not add tool bindings inside a UI Pack.

## Add one UI

1. Run `scripts/new_ui.py`.
2. Declare applicability by model, firmware, locale, theme, and resolution.
3. Enumerate atomic states. Include screen, overlay or modal, focus, and
   relevant values in the state ID when they change key meaning.
4. Add required and forbidden evidence for each state.
5. Add one-key transitions, conservative timing, expiry, effect class, risk,
   and retry rule to the menu graph. Register every referenced key in
   `commands.remote_input.key_catalog`; an unregistered or disabled key is an
   error.
6. Add positive captures, adjacent-screen and wrong-focus hard negatives, and
   dynamic masks to the fixture manifest.
7. Write cases with transition IDs, visible postconditions, and verified
   cleanup.
8. Validate, then replay stored captures before using a device.

## Design recognition evidence

Use normalized `[x, y, width, height]` ROIs relative to the corrected TV panel.
Prefer small stable regions. Mask video, clocks, ads, animations, thumbnails,
and user-specific content.

Use at least two independent channels:

- `layout`: panel location, geometry, or relative placement;
- `template`: stable icon or artwork at a known ROI;
- `feature`: local keypoints for scale or perspective variation;
- `ocr`: restricted text within an expected ROI and language dictionary;
- `focus`: highlight border, fill, underline, or local contrast;
- `value`: selected label, numeric field, toggle, or slider;
- `ssim`: masked local structural change, never an unmasked video background.

Provide forbidden evidence for similar screens and dialogs. Require a margin
over the second-best state; a high score alone is insufficient.

## Curate references

For each positive state, collect:

- all supported models and firmware variants,
- every locale and theme,
- every focus state used by a transition,
- more than one capture quality and camera angle,
- the same UI over different underlying content.

For hard negatives, collect adjacent menu items, the same panel with different
focus, expired overlay, modal dialogs, disabled states, and visually similar
UIs. Split calibration and validation fixtures; do not tune and evaluate on the
same images. Record every asset's hash and applicability in the manifest.

## Express menu behavior

Never encode `DOWN x 3`. Declare three atomic edges, each with a confirmed source
and target. For conditional menus, use separate states and edges for the
observed condition. Do not infer a list index when a disabled or hidden item can
change navigation.

For an ephemeral state, declare:

- `conservative_timeout_ms`: a measured lower bound, not the average;
- `expiry_state`: the best known state after automatic dismissal;
- a recovery transition from a confirmed state;
- timing values on every outgoing transition.

The runner starts the lease from a verified entry or timer-reset command's send
time. Merely observing the menu does not renew the lease.

## Write QA cases

Keep cases semantic and observable:

- start from a declared anchor,
- reference transition IDs rather than raw key macros,
- give every step a visible expected state and deadline,
- distinguish reversible navigation from setting changes,
- declare forbidden dialogs or values,
- restore mutated settings from an observed value,
- require cleanup confirmation.

Put product intent, equivalence classes, boundary values, persistence
requirements, and known limitations in `qa-notes.md`. Put machine-enforceable
states, timing, and assertions in JSON.

## Mark non-automatable cases

Mark a case manual or timing-inconclusive when:

- focus cannot be distinguished at the available image quality,
- the action has no visible postcondition,
- capture freshness cannot be established,
- the full tail-latency budget exceeds the menu lifetime,
- recovery has no visually verifiable safe anchor, or
- a destructive effect would be required without explicit authorization.
