---
name: tv-ui-qa
description: Plan, configure, execute, and review capture-driven TV UI QA using exactly two device-facing commands, remote_input and capture_screen. Use for command binding, delayed-screen recognition, guarded menu navigation, focus or setting verification, expiring overlays, UI Pack customization, capture replay, and evidence classification without live video.
---

# TV UI QA

Use an AI planner with a deterministic runner. Captures are delayed, partial
observations; free-form visual reasoning never directly authorizes a key press.

## Keep context small

Default context is this file plus the two outputs below; preload no reference.

1. Validate:

   ```bash
   python3 "<skill-dir>/scripts/validate_project.py" /path/to/qa-project
   ```

2. Read configuration through the snapshot, not the project tree:

   ```bash
   python3 "<skill-dir>/scripts/project_snapshot.py" /path/to/qa-project
   ```

   Add `--ui UI_ID` only for UI authoring. Add `--case CASE_ID` only when
   compiling or executing one case; use its resolved slice instead of opening
   case, graph, profile, and policy files.
3. If a reference is needed, use `rg -n '^## '` and read only its relevant
   section. Add another only for an explicitly cross-cutting task.
4. Never load whole capture, fixture, schema, or example directories. Use
   path/hash and inspect only decision-relevant frames.
5. Reuse these facts; do not repeat policies or payloads in prompts/reports.

Resolve `<skill-dir>` from this `SKILL.md`, not the caller's working directory.

## Read only for the current task

- [Usage guide](references/usage-guide.md): §3 install/create; §§2,4 command
  location/binding; §§5,7 calibration/readiness.
- Diagnose one failure: the matching section of
  [troubleshooting.md](references/troubleshooting.md)
- [Architecture](references/architecture.md): system boundaries/components.
- [Control loop](references/control-loop.md): live timing, uncertainty/recovery.
- [Adapter contract](references/adapter-contract.md): remote §§1–4,6–8;
  capture §§1–3,5–8.
- [UI Packs](references/customizing-ui-packs.md): UI/menu/landmark/case/assets.

Routine validation and result review require none of these references.

## Safety invariants

- Only `remote_input` and `capture_screen`, bound in
  `config/control-commands.json`, may face the TV.
- Use the deterministic runner, keep one remote request in flight, and treat
  transport acceptance as no proof of a visual effect.
- Confirm the full state (screen, overlay/modal, focus, relevant value) with
  two independent evidence channels across two distinct fresh frames.
- Low-quality, stale, duplicate, or causal-ambiguous captures are inconclusive;
  never compensate with blind keys.
- Send one declared transition only after verifying its source, risk, deadline,
  and full calibrated p99 lease budget. If a menu may have expired, reacquire a
  declared anchor and replan.
- Never blindly retry an unknown effect or use undeclared `BACK`, `HOME`, or
  repeated directionals.
- Block irreversible effects unless both policy and explicit caller
  authorization permit them.
- Read evidence only from the configured canonical `evidence_root`; reject
  symlinks and path escape. Require the five pinned control-schema hashes.
- Verify cleanup through the same loop; otherwise report `CLEANUP_REQUIRED`.

## Gate and compile

Any validator `[ERROR]` stops the task. Any `[BLOCK]` stops device interaction.
Immediately before live control, require:

```bash
python3 "<skill-dir>/scripts/validate_project.py" \
  --device-ready /path/to/qa-project
```

Do not call either TV command unless it exits 0. Compile the exact device/UI
variant, semantic transition path, expected evidence, cleanup path, risk, and
tail-latency budget. Freeze resolved configuration and asset hashes. Raw
repeated-key test steps must be rewritten as guarded semantic transitions.

## Execute one closed-loop transition

1. Capture a pre-action burst; reject unqualified frames.
2. Confirm the exact pre-state and freshness from reachable candidates only.
3. Recheck policy and conservative menu lease immediately before dispatch.
4. Send one registered key with a deadline and new action epoch.
5. Capture a post-action burst and confirm causal change plus stable post-state.
6. Continue only after confirmation. For an ambiguous send/effect, enter
   `EFFECT_UNKNOWN`, prohibit retry, then observe or follow declared recovery.
7. Apply the same observation discipline to assertions and cleanup.

A precompiled micro-sequence may contain only policy-enabled reversible
navigation, start from a fresh verified state, and fit wholly inside the lease.
Never include `OK`, toggle, commit, power, reset, purchase, or delete.

## Report

Use only: `PASS`, `FAIL_CONFIRMED`, `INCONCLUSIVE_VISUAL`,
`INCONCLUSIVE_TIMING`, `INFRA_ERROR`, `SAFETY_ABORT`, or
`CLEANUP_REQUIRED`. A product failure needs qualifying contradictory evidence
and the configured reproduction rule; automation uncertainty is not a defect.
Store evidence paths/hashes, timing, detector facts, belief/transition
decisions, recovery, resolved hashes, and verdict without embedding every image
or schema in the report.

## Add a UI Pack

Start from `assets/project-template`, then:

```bash
python3 "<skill-dir>/scripts/new_ui.py" \
  /path/to/qa-project ui-id "Display name"
```

Edit only that pack, its graph entries, and required reference captures; then
validate again. Use the customization reference for the authoring contract.
