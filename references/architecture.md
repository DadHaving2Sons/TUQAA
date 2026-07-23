# Architecture

## Contents

- Recommended boundary
- Interaction state
- Perception pipeline
- Freshness and causality
- Time-sensitive overlays
- Why this minimizes errors

## Recommended boundary

Use three cooperating layers:

```text
AI planner and analyst
        |
        | validated test plan and UI Pack
        v
Deterministic local runner
        |
        +-- remote_input adapter (TV command 1)
        +-- capture_screen adapter (TV command 2)
        +-- perception pipeline
        +-- state belief and safety guards
        |
        v
TV under test
```

The AI selects a test, resolves semantic transitions, analyzes unexpected
evidence, and writes the report. The runner owns all timing-sensitive behavior:
single-flight command dispatch, capture scheduling, state-machine transitions,
deadlines, retries, and evidence logging. The perception pipeline produces
evidence and candidate states; it does not press keys.

Only `remote_input` and `capture_screen` cross the device-facing command
boundary. Perception, planning, state belief, logging, and the atomic runner
operation are internal services, not additional TV commands. Bind the two
external commands in `config/control-commands.json`; keep device identity and
local perception latency in `config/device.json`.

`SKILL.md` alone is not a sufficient control mechanism. Prose is useful for
workflow and judgment, but it cannot enforce timing, reference integrity,
single-flight execution, or risk rules. Keep those items in executable guards
and schema-validated configuration.

## Interaction state

Do not model the TV as only a screen name. Track:

```text
base screen
+ overlay or modal stack
+ focused node
+ observed setting values
+ device context
+ last confirmed action epoch
+ conservative menu lease
+ ranked candidate states
```

An arrow or `OK` command is unsafe if the overlay or focus is unknown, even
when the coarse screen category is correct.

## Perception pipeline

1. Detect the TV panel, normalize perspective, and map it to canonical
   coordinates.
2. Gate capture quality for crop, blur, exposure, glare, occlusion, and
   resolution.
3. Mask video, clock, animation, and other dynamic regions.
4. Perform coarse classification such as content, home, overlay, settings, and
   dialog.
5. Evaluate fixed ROIs with multiple evidence channels:
   layout, template, local feature, restricted OCR, focus highlight, color, and
   masked structural change.
6. Evaluate required landmarks and forbidden hard negatives.
7. Rank only states reachable from the last confirmed belief.
8. Require a calibrated top score, runner-up margin, and agreement from
   distinct frames.

Use reference examples as a versioned dataset, not as arbitrary prompt images.
Cover model, firmware, locale, theme, resolution, every focus state, adjacent
screens, and dialogs. Add blur, compression, brightness, and perspective
variants to offline validation. Keep a held-out set for threshold calibration.

Use a vision-language model only to suggest candidate states, describe
unexpected screens, or help curate a UI Pack. It must not be the sole execution
oracle. Its verbal confidence is not a calibrated probability.

## Freshness and causality

Prefer capture metadata containing a monotonic acquisition time, frame ID,
request ID, and buffer-flush result. A receive timestamp alone does not prove
when the image was acquired.

When trusted acquisition metadata is unavailable:

- Save a pre-action fingerprint and detector bundle.
- Discard exact duplicate frames.
- Require an expected, localized change after the command.
- Require the post-state in at least two distinct frames.
- Mark unchanged or unexplainable observations as timing-inconclusive.

If an operation has no observable postcondition, it is not safely automatable
with capture-only evidence. Add a visible oracle or require manual verification.

## Time-sensitive overlays

Measure tail latency on each device/firmware combination. Before every action,
require:

```text
remaining conservative lease
  > remote p99
  + render settle p99
  + capture p99
  + recognition p99
  + safety margin
```

Start the lease from a verified menu-open or timer-reset command's send time,
not from the later moment when a capture happens to show the menu.

If a fully observed one-key loop cannot meet the lease, move the entire runner
closer to the device or enable only a prevalidated bounded sequence of
reversible navigation keys. If neither is possible, classify that UI as not
reliably automatable under the available transport.

## Why this minimizes errors

The architecture fails closed. Unknown state stops action; transport ambiguity
stops retry; menu expiry invalidates focus; weak images do not become defect
reports; and UI-specific details cannot override the common safety gate.
