# TV UI QA 문제 해결

오류가 발생한 항목만 읽는다. 먼저 validator와 compact snapshot을 다시
실행하고, 전체 프로젝트나 evidence 디렉터리를 프롬프트에 넣지 않는다.

```bash
python3 "<skill-dir>/scripts/validate_project.py" "<qa-project>"
python3 "<skill-dir>/scripts/project_snapshot.py" "<qa-project>"
```

## 설정과 binding

### Validator는 0인데 command가 실행되지 않는다

기본 exit 0은 정적 오류가 없다는 뜻이다. `[BLOCK]`을 확인하고
`--device-ready`도 실행한다. Runner registry에 snapshot의 두 tool ID가
각각 등록됐는지 runtime preflight로 확인한다.

### Placeholder binding을 enable할 수 없다

`replace-with-remote-input-tool`과 `replace-with-screen-capture-tool`을 실제
registry ID로 먼저 교체한다. 서로 같은 ID를 사용하지 않는다.

### Pinned control schema mismatch

프로젝트의 다섯 `tv-control-v1` schema가 skill 원본과 다르다. Validator를
느슨하게 바꾸지 말고 동일 skill 버전의 템플릿 schema를 복구한다. 의도적
계약 변경은 version, schema, validator와 conformance test를 함께 개정한다.

### `timeout_ms must be at least p99_latency_ms`

두 값의 단위가 ms인지 확인하고 실제 tail latency를 다시 측정한다. Warning을
숨기기 위해 timeout만 임의로 키우지 않는다.

### Key가 미등록 또는 disabled다

Transition key를 `commands.remote_input.key_catalog`와 대조한다. Adapter가
실제로 지원하고 계약 시험을 통과한 key만 enable한다.

### Transition risk가 key risk보다 낮다

Catalog risk를 불변 하한으로 사용한다. UI Pack에서 위험 등급을 낮추지
말고 transition을 같거나 더 높은 risk로 분류한다.

## Capture와 evidence

### Complete인데 요청 수보다 frame이 적다

Adapter 계약 위반이다. 일부만 획득했다면 typed `partial-capture`로
반환해야 한다.

### Capture path가 evidence root 밖이거나 symlink다

파일을 열지 말고 contract violation으로 거부한다. 문자열 prefix가 아니라
canonical strict-descendant 검사를 사용하고, root나 하위 경로의 symlink도
거부한다.

### Frame hash가 반복된다

Buffer/cache/source freeze를 조사한다. Duplicate는 distinct-frame 합의에서
제외한다. Command 없이 다시 관찰하고 freshness가 입증되지 않으면
`INCONCLUSIVE_TIMING`으로 종료한다.

### Frame ID 또는 acquisition time이 없다

응답은 `null`, capability는 `false`로 둔다. Baseline fingerprint, distinct
hash와 expected localized change가 causality를 충분히 입증하는지 검토한다.
부족하면 live run을 막는다.

### 화질이 계속 gate를 통과하지 못한다

원본 한 장에 맞춰 threshold를 낮추지 않는다. Panel crop, glare, exposure,
focus, source resolution을 고치고 held-out fixture로 재보정한다. 제품
`FAIL`이 아니라 `INCONCLUSIVE_VISUAL`이다.

## 실행과 복구

### Remote timeout 뒤 TV 상태를 모른다

같은 key를 재전송하지 않는다. `EFFECT_UNKNOWN`으로 전환하고 command 없는
capture로 known state를 재확인한다. 확인되지 않으면 안전 중단한다.

### Menu가 자동 종료됐을 수 있다

Focus/overlay belief와 queued action을 무효화한다. 기존 key sequence나 blind
`BACK`을 이어가지 말고, capture-only 관찰 후 선언된 anchor에서 재계획한다.

### Accepted인데 화면 변화가 없다

Accepted는 transport acknowledgement다. Post-action evidence가 없으면 성공도
제품 실패도 확정하지 않는다. Source가 다시 확인된 reversible transition만
정책에 따라 재계획할 수 있다.

### Quick Settings 예제가 인식되지 않는다

번들 label, ROI, theme, locale, focus 모양은 예시다. 정확한 variant의
positive/hard-negative fixture로 profile과 threshold를 다시 작성한다.

### Cleanup을 확인하지 못한다

반대 key나 toggle로 blind rollback하지 않는다. 현재 state/value를 다시
관찰하고 선언된 restore transition만 사용한다. 확인할 수 없으면
`CLEANUP_REQUIRED`로 끝낸다.

## 최소 진단 자료

지원 요청에는 전체 프로젝트 대신 다음만 제공한다.

- Validator의 해당 `[ERROR]`, `[BLOCK]`, `[WARN]` 줄
- Compact snapshot
- 문제 UI를 지정한 `project_snapshot.py --ui UI_ID` 출력
- 관련 request/response 한 쌍의 ID·status·code
- 판정에 사용된 최소 frame path/hash와 quality/freshness 지표
- 예상/관찰 state 및 transition ID

비밀 값, 전체 evidence 폴더, 모든 schema와 무관한 capture는 첨부하지 않는다.
