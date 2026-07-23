# TV UI QA 사용 가이드

처음 프로젝트를 만들고 두 TV command를 연결한 뒤, 안전한 첫 검증까지
진행하는 운영 설명서다. 정확한 adapter payload는
`adapter-contract.md`, UI 작성 규칙은 `customizing-ui-packs.md`에서만
확인한다. 이 문서와 그 문서들을 한꺼번에 읽지 않는다.

## 1. 제공 범위

이 skill은 다음을 제공한다.

- delayed capture 기반 closed-loop QA 절차와 안전 규칙
- QA 프로젝트 템플릿과 JSON Schema
- 정확히 두 command의 고정 계약과 예제
- device, perception, safety, menu, fixture, UI Pack 형식
- 정적/live-ready validator, 새 UI Pack 생성기, compact snapshot 도구

다음은 환경별 구현이 필요하다.

- 제조사별 리모컨 송신 adapter
- 카메라·캡처 카드·장치 API별 화면 capture adapter
- 두 adapter를 등록하는 deterministic runner
- detector, OCR, image classifier와 evidence 저장소

`tool`은 셸 경로가 아니라 runner registry의 식별자다. AI는 semantic
transition을 계획하고 증거를 해석하지만, timing·single-flight·deadline과
실제 command 호출은 runner가 강제한다.

## 2. 파일 위치

Skill 디렉터리:

```text
tv-ui-qa/
├── SKILL.md
├── scripts/
│   ├── validate_project.py
│   ├── project_snapshot.py
│   └── new_ui.py
├── references/
└── assets/project-template/
```

프로젝트에서 TV를 직접 다루는 두 command의 유일한 정의 위치:

```text
<qa-project>/config/control-commands.json
└── commands
    ├── remote_input
    └── capture_screen
```

`project.json`의 `control_commands`가 이 파일을 가리킨다. 요청/응답 계약과
예제는 다음 위치에 있다.

```text
schemas/control-commands.schema.json
schemas/remote-input.request.schema.json
schemas/remote-input.response.schema.json
schemas/capture-screen.request.schema.json
schemas/capture-screen.response.schema.json
examples/control/remote-input.*.json
examples/control/capture-screen.*.json
```

다섯 command schema의 SHA-256은 validator에 고정되어 있다. 프로젝트
복사본을 느슨하게 수정하지 않는다. 계약 변경은 contract version, schema,
validator, conformance test를 함께 개정하는 별도 작업이다.

QA 작성자가 주로 편집할 위치:

```text
project.json
config/device.json
config/perception-policy.json
config/safety-policy.json
menu/menu-tree.json
ui/<ui-id>/{profile.json,cases.json,qa-notes.md}
fixtures/reference-screens/manifest.json
```

## 3. 설치와 프로젝트 생성

Python 3.10 이상을 사용한다. `<skill-dir>`는 이 문서 상위의
`tv-ui-qa` 디렉터리이며, `<qa-project>`는 새 프로젝트 위치다.

Codex 개인 skill 경로를 쓰는 환경에서는 원본을 유지한 채 symlink로
등록할 수 있다. 기존 동명 skill은 덮어쓰지 않는다.

```bash
test -f "<skill-dir>/SKILL.md"
test ! -e "<codex-home>/skills/tv-ui-qa"
ln -s "<skill-dir>" "<codex-home>/skills/tv-ui-qa"
```

새 프로젝트를 만든다. 대상이 이미 있으면 중단하고 다른 이름을 사용한다.

```bash
test ! -e "<qa-project>"
cp -R "<skill-dir>/assets/project-template" "<qa-project>"
python3 "<skill-dir>/scripts/validate_project.py" "<qa-project>"
```

템플릿은 의도적으로 placeholder, disabled command, 미보정 threshold와 빈
fixture를 포함한다. 정적 오류가 0이어도 `[BLOCK]`이 남는 초기 상태가
정상이며 아직 TV를 제어할 수 없다.

## 4. 두 command 연결

`config/control-commands.json`에서 다음 항목을 실제 환경과 맞춘다.

| 설정 | 의미 |
|---|---|
| `commands.remote_input.tool` | remote adapter registry ID |
| `commands.capture_screen.tool` | capture adapter registry ID |
| `enabled` | 계약·capability 시험 완료 여부 |
| `timeout_ms` | runner 호출 제한 |
| `p99_latency_ms` | 실제 측정 tail latency |
| `key_catalog` | 허용 key, immutable risk, enabled 상태 |
| `evidence_root` | capture 파일의 프로젝트 내 허용 루트 |
| capability flags | deadline, frame ID, acquisition time, flush 지원 사실 |

두 `tool` ID는 서로 달라야 한다. `replace-with-*` placeholder를 실제
registry ID로 교체하고, 다음 순서로 준비한다.

1. remote와 capture adapter를 서로 다른 ID로 runner에 등록한다.
2. 두 command는 `enabled: false` 상태에서 각각 계약 시험을 수행한다.
3. 실제 지원 key와 capability만 설정에 기록한다.
4. 대표 표본으로 p99를 측정하고 `timeout_ms >= p99_latency_ms`로 둔다.
5. runner startup에서 binding 존재, schema version, capability를 preflight한다.
6. 통과한 command만 `enabled: true`로 변경한다.

`remote_input`은 등록된 key 하나, request ID, action epoch, monotonic
deadline을 받는다. `accepted`는 전송 계층 확인일 뿐 화면 변화의 증거가
아니다. timeout 뒤에는 같은 key를 자동 재전송하지 않는다.

`capture_screen`은 burst count/interval/flush 의도를 받고, 각 frame의
절대 경로·SHA-256·크기·MIME과 가능한 freshness metadata를 반환한다.
일부 frame만 얻었으면 `complete`가 아닌 typed partial이어야 한다.

정확한 필드, 상태·오류 코드, 예제, negative conformance 목록이 필요한
adapter 작업에서만 `adapter-contract.md`를 읽는다.

### Evidence root

`commands.capture_screen.evidence_root`는 프로젝트 기준 상대 경로이며 기본은
`evidence`다. 절대 경로, `..`, 프로젝트 루트 자체, symlink는 허용하지
않는다. Runner는 adapter가 반환한 경로를 canonicalize하고, 허용 루트의
strict descendant인지 확인하기 전에는 파일을 열거나 hash하지 않는다.

## 5. 장치와 perception 보정

`config/device.json`의 ID, model, firmware, locale, theme, resolution을
실제 TV와 일치시킨다. 서로 다른 variant를 묵시적으로 공유하지 않는다.

최소 30개의 대표 표본으로 다음 p99를 기록한다.

- remote transport: `control-commands.json`
- capture burst: `control-commands.json`
- render settle: `device.json`
- perception processing: `device.json`

한 transition의 최소 atomic budget:

```text
remote p99
+ max(transition settle max, render settle p99)
+ capture p99
+ perception p99
+ safety margin
```

평균이나 최선값을 사용하지 않는다. ephemeral menu의 보수적 남은 lease가
이 전체 budget보다 짧으면 key를 보내지 않는다.

`config/perception-policy.json`에서 panel crop/perspective, canonical
resolution, dynamic mask, sharpness·노출·glare·coverage, freshness,
distinct-frame 수, 독립 evidence channel 수를 held-out fixture로 보정한다.
보정과 검증 이미지 집합을 분리한 후에만 `quality_gate.calibrated`를
`true`로 바꾼다.

Frame ID, acquisition time, buffer flush를 실제 source가 제공하지 않으면
capability를 거짓으로 선언하지 않는다. Distinct hash와 expected localized
change로 causality가 충분하지 않다면 live run을 차단한다.

## 6. UI Pack 준비

새 UI Pack:

```bash
python3 "<skill-dir>/scripts/new_ui.py" \
  "<qa-project>" picture-settings "Picture Settings"
```

그 UI만 작업할 때는 compact snapshot을 제한해서 읽는다.

```bash
python3 "<skill-dir>/scripts/project_snapshot.py" \
  --ui picture-settings "<qa-project>"
```

작성 순서:

1. `profile.json`에 정확한 variant와 atomic state를 선언한다.
2. 각 state에 required/forbidden evidence와 focus/value oracle을 둔다.
3. `menu-tree.json`에 source/target이 분명한 one-key transition을 추가한다.
4. risk, deadline, settle, lease, retry와 recovery를 선언한다.
5. positive와 인접-screen hard-negative fixture를 hash와 함께 등록한다.
6. `cases.json`에는 raw `DOWN x N` 대신 transition ID, assertion, cleanup을 쓴다.
7. `qa-notes.md`에는 제품 의도, 경계값, 수동 확인·자동화 불가 조건을 쓴다.

번들 Quick Settings는 형식 예시일 뿐이다. ROI, label, focus, timeout,
menu order를 실측값으로 교체해야 한다. 상세 규칙은 UI Pack 작업에서만
`customizing-ui-packs.md`를 읽는다.

## 7. 검증과 live-ready 판정

```bash
python3 "<skill-dir>/scripts/validate_project.py" "<qa-project>"
python3 "<skill-dir>/scripts/project_snapshot.py" "<qa-project>"
python3 "<skill-dir>/scripts/validate_project.py" \
  --device-ready "<qa-project>"
```

- 기본 validator exit `0`: 정적 오류 없음. `[BLOCK]`/`[WARN]`은 가능하다.
- 기본 validator exit `1`: 정적 오류가 있어 작업을 중단한다.
- `--device-ready` exit `0`: 정적 오류와 `[BLOCK]` 없음.
- `--device-ready` exit `1`: device interaction 금지.

다음 조건은 서로 다르며 모두 필요하다.

```text
static valid
+ device-ready configuration
+ registered and conformance-tested adapters
+ held-out perception replay
+ reviewed capture metadata warnings
+ exact device/UI variant
+ sufficient lease budget
+ verified anchor and cleanup
= live-ready
```

Validator는 registry 연결, 실제 TV 상태, 저장 공간, capture freshness를
실측하지 못한다. `--device-ready`가 통과해도 capture-only preflight를
생략하지 않는다.

## 8. 첫 reversible run

첫 case는 설정 변경, `OK`, toggle, commit, power, reset, purchase, delete가
없는 one-step navigation으로 제한한다.

Case 파일, 전체 menu graph, profile과 policy를 각각 읽지 말고 먼저 resolved
slice를 만든다.

```bash
python3 "<skill-dir>/scripts/project_snapshot.py" \
  --case CASE_ID "<qa-project>"
```

이 출력에는 해당 case, 참조 transition/state, compact recognition oracle,
safety policy와 metadata commitment만 들어간다. 12,000바이트를 넘으면
출력을 거부하므로 case를 더 작은 semantic case로 나눈다. Snapshot은 계획용
인덱스이며 validator, runtime preflight 또는 시각적 사전 상태 확인을
대신하지 않는다.

1. 프로젝트·설정·UI·fixture hash를 run record에 고정한다.
2. Runner가 두 binding, enabled, capability, deadline을 preflight한다.
3. Command 없이 capture burst를 얻고 품질·freshness를 통과한 frame만 쓴다.
4. 두 독립 channel과 두 distinct frame으로 stable anchor, focus, modal을
   확인한다.
5. Dispatch 직전 source freshness, risk와 전체 lease budget을 재확인한다.
6. 새 epoch/deadline으로 reversible transition key 하나를 한 번 전송한다.
7. Post-action burst에서 causal change와 stable target을 확인한다.
8. 모호하면 `EFFECT_UNKNOWN`으로 전환하고 재전송하지 않는다.
9. Declared cleanup을 수행하고 원래 anchor를 같은 방식으로 확인한다.

Live 실행·복구 판단에서만 `control-loop.md`를 읽는다.

## 9. 결과와 evidence

Verdict는 `PASS`, `FAIL_CONFIRMED`, `INCONCLUSIVE_VISUAL`,
`INCONCLUSIVE_TIMING`, `INFRA_ERROR`, `SAFETY_ABORT`,
`CLEANUP_REQUIRED` 중 하나다.

Run record에는 최소한 다음을 보관한다.

- capture path/hash와 acquisition/receive timing
- remote request ID, epoch, deadline와 acknowledgement
- quality, freshness, detector·OCR·forbidden evidence
- 후보 state, runner-up margin, 선택 belief
- transition/recovery/cleanup 결정
- 고정된 config/UI/fixture hash와 최종 근거

Agent prompt나 요약에 schema 원문과 모든 이미지를 넣지 않는다. 경로, hash,
state/transition ID와 판정에 필요한 frame만 사용한다. 자동화 불확실성은
TV 결함으로 바꾸지 않으며, 확인되지 않은 cleanup은
`CLEANUP_REQUIRED`다.

## 10. 운영 체크리스트

Adapter 담당:

- [ ] 정확히 두 adapter가 서로 다른 registry ID로 등록됐다.
- [ ] request/response schema와 typed failure 시험을 통과했다.
- [ ] deadline, epoch, single-flight와 unknown-effect no-retry가 강제된다.
- [ ] capture path containment, symlink 거부, file/hash 검증이 구현됐다.
- [ ] capability flag와 p99가 실측 사실과 일치한다.

QA 담당:

- [ ] project/device placeholder와 variant를 실제 값으로 교체했다.
- [ ] UI state가 screen, modal, focus, value를 충분히 구분한다.
- [ ] semantic one-key transition과 visible assertion/cleanup이 선언됐다.
- [ ] positive/hard-negative fixture와 held-out replay가 준비됐다.
- [ ] 기본 validator와 `--device-ready`가 통과했다.
- [ ] warning, timing budget, anchor, cleanup을 검토했다.

Live 승인:

- [ ] capture-only로 현재 anchor와 freshness를 확인했다.
- [ ] 첫 case는 reversible navigation 한 단계다.
- [ ] unknown effect 뒤 blind retry가 불가능하다.
- [ ] evidence 저장 권한·공간과 cleanup oracle을 확인했다.
