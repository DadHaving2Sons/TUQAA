# Closed-loop control and recovery

## Contents

- Runtime states
- Pre-action guard
- Post-action verification
- Retry policy
- Menu expiry
- Failure and recovery
- Verdict integrity

## Runtime states

```text
PREFLIGHT
  -> CAPTURE_SCREEN_PRESTATE
  -> BUILD_BELIEF
  -> PLAN_TRANSITION
  -> CHECK_GUARDS
  -> REMOTE_INPUT_ONE
  -> CAPTURE_SCREEN_POSTSTATE
  -> VERIFY_POSTSTATE
       | success -> BUILD_BELIEF
       | low quality -> OBSERVE_ONLY
       | expired -> REENTER
       | known alternate -> REPLAN_OR_RECOVER
       | unknown effect -> EFFECT_UNKNOWN
       | unsafe or exhausted -> SAFE_ABORT
```

`OBSERVE_ONLY` and `EFFECT_UNKNOWN` prohibit remote commands until a state is
reconfirmed or the run stops.

## Pre-action guard

Authorize a transition only when all conditions hold:

- The exact project, device, UI, and asset versions are frozen.
- The last capture passes the quality gate.
- Screen, overlay or modal, focus, and relevant values are confirmed.
- Two or more independent detector channels support the state.
- The configured number of distinct frames agree.
- The leading state clears both its threshold and runner-up margin.
- The observation is within `max_observation_age_ms`.
- The transition exists from the confirmed state.
- The action risk is allowed.
- No previous command is in flight or effect-unknown.
- The remaining menu lease exceeds the full tail-latency budget.
- Command and recovery limits remain.

Re-run the fast ROI and freshness checks immediately before dispatch to reduce
the observe-to-act race.

## Post-action verification

Create a new action epoch and call `remote_input` once with one key and a
monotonic deadline. Call `capture_screen` for a burst after the expected
minimum render delay. Keep the baseline frame and evaluate:

- whether frames are new,
- whether expected ROIs changed,
- whether forbidden dialogs appeared,
- whether the target state's landmarks and focus are present,
- whether the state is stable in multiple distinct frames, and
- whether a different known state is a better explanation.

Do not infer UI success from the remote adapter's acknowledgement.

## Retry policy

Use these defaults:

| Condition | Remote retry |
| --- | --- |
| Low-quality or duplicate capture | No; recapture only |
| Ambiguous state | No; recapture or reacquire anchor |
| Remote timeout with unknown effect | Never blindly |
| Reversible navigation with source reconfirmed | At most policy limit |
| Toggle, `OK`, apply, commit, delete | Never blindly |
| Menu expired | Never continue the old sequence |

Repeated directional commands are separate transitions, not a retry shortcut.

## Menu expiry

When a transient menu may have expired:

1. Invalidate overlay and focus immediately.
2. Cancel queued actions.
3. Capture without sending a key.
4. If the observed state has a declared recovery edge, execute one guarded
   recovery transition.
5. Confirm the safe anchor visually.
6. Re-enter the UI and create a new lease.
7. Replan from the new confirmed state.

Do not send `BACK` merely to discover where the TV is. When the overlay has
already vanished, the same key may affect the underlying content.

## Failure and recovery

Use the least active recovery first:

1. Additional capture burst.
2. State-specific safe refresh declared by the UI Pack.
3. Guarded transition to a parent or safe anchor.
4. Confirmed re-entry from the anchor.
5. Safe abort when limits are exhausted.

Do not blind-roll back an uncertain setting change. Reopen the setting, observe
its actual value, and then execute a declared restore transition. If the value
cannot be read, stop with `CLEANUP_REQUIRED`.

## Verdict integrity

Issue `FAIL_CONFIRMED` only when a qualifying observation clearly contradicts
the expected postcondition. Apply the case's reproduction requirement from a
fresh anchor when safe. Use an inconclusive verdict for low-quality images,
untrusted timing, stale frames, ambiguous candidates, or expired menus.

Always retain:

- raw and normalized captures plus content hashes,
- capture request, acquisition, and receive timing,
- remote request, acknowledgement, and deadline timing,
- detector scores and OCR text,
- required and forbidden evidence,
- top candidate states and margin,
- action epochs and expected transitions,
- retries, recovery, cleanup, and final verdict.
