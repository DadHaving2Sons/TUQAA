# TV control adapter contract

Runner가 TV에 사용할 수 있는 외부 command는 정확히 두 개다.

1. `remote_input`: 등록된 remote key 하나 전송
2. `capture_screen`: frame 하나 또는 bounded burst 획득

Schema·예제 원문은 프로젝트의 `schemas/`와 `examples/control/`에 있다.
이 문서는 behavioral rule만 정의한다. 구현 시 관련 schema와 예제 한 쌍만
열고, 디렉터리 전체를 읽지 않는다.

## 1. 권한과 위치

`project.json.control_commands`가 보통 다음 catalog를 가리킨다.

```text
config/control-commands.json
```

Catalog는 `schema_version: 1`, `contract_version: "tv-control-v1"`이며
`commands` 아래에 `remote_input`, `capture_screen`만 포함한다. 다음 다섯
Draft 2020-12 schema는 undeclared field를 거부하고 validator에 SHA-256이
고정되어 있다.

```text
schemas/control-commands.schema.json
schemas/remote-input.request.schema.json
schemas/remote-input.response.schema.json
schemas/capture-screen.request.schema.json
schemas/capture-screen.response.schema.json
```

요청은 dispatch 전에, 응답은 어떤 필드도 사용하기 전에 schema validation
한다. Schema만으로 확인할 수 없는 request correlation, frame count,
timestamp ordering, file/hash도 runner가 교차 검증한다.

세 번째 command, alias, command ID 변경, schema 완화는 금지한다. 호환되지
않는 변경은 새 contract version과 schema·validator·시험을 함께 배포한다.

## 2. Catalog 설정

두 command마다 실제 runner registry ID, measured p99, timeout과 capability를
설정한다. 서로 다른 binding을 사용하고 conformance 시험 후에만
`enabled: true`로 둔다.

### Remote catalog

- `supports_deadline`은 실제 동작과 일치해야 한다.
- `key_catalog`의 key는 uppercase atomic ID, 설명, immutable risk,
  enabled를 가진다.
- 한 호출은 key 하나만 전송한다. 배열, `DOWN x 3`, vendor macro는
  계약 밖이다.
- Transition은 enabled key만 참조하며 catalog risk를 낮출 수 없다.

Risk 순서:

```text
reversible-navigation < setting-change < commit < destructive
```

Runner는 catalog, transition, safety policy 중 가장 엄격한 값을 적용한다.

### Capture catalog

- `evidence_root`는 프로젝트 내부의 정규화된 상대 경로다.
- 프로젝트 root, 절대 경로, `..`, symlink traversal은 거부한다.
- `provides_frame_id`, `provides_acquired_at`,
  `supports_buffer_flush`는 실제 capability와 일치해야 한다.
- `default_burst`의 count, interval, flush 값은 runner가 매 request에
  명시적으로 복사하며 hidden adapter default로 사용하지 않는다.

Runner는 evidence root를 symlink 없이 만들고, 반환 경로가 canonical
strict descendant인지 확인하기 전에는 capture 파일을 읽지 않는다.

## 3. 공통 요청·응답 규칙

모든 요청:

- `command_id`: catalog member와 정확히 일치
- `run_id`: immutable run record ID
- `request_id`: run 안에서 유일하며 dispatch 전에 기록
- `not_after_monotonic_ms`: 합의된 monotonic clock domain의 절대 deadline

Wall clock/Unix epoch, unknown field, 누락, wrong type, non-finite/out-of-range
값은 거부한다. Dispatch 직전에 command enabled, 실제 binding, schema,
미래 deadline, single-flight와 남은 menu lease를 재확인한다.

모든 응답은 정확한 `command_id`와 `request_id`를 반복한다. 다른 request,
다른 binding, malformed/status-inconsistent 응답은 contract violation으로
분류하되 raw response는 trace에 보존한다.

## 4. `remote_input`

정확한 요청 예:

```text
examples/control/remote-input.request.json
```

추가 필드:

| 필드 | 규칙 |
|---|---|
| `action_epoch` | run 안에서 새 remote action마다 엄격히 증가하는 양의 정수 |
| `key` | enabled catalog key이며 confirmed transition/policy가 허용 |

Epoch는 transport retry ID가 아니다. Timeout/ambiguous 전송 뒤 기존 epoch를
재사용하지 않으며 adapter는 duplicate/consumed epoch를 거부한다.

응답 status:

| Status | 필드 규칙 | Runner 의미 |
|---|---|---|
| `accepted` | acceptance time non-null, error null | transport 확인만 됨 |
| `rejected` | acceptance null, error non-null | 요청이 안전하게 거부됨 |
| `timeout` | acceptance null, error non-null | effect unknown 가능 |
| `transport_error` | acceptance null, error non-null | effect unknown 가능 |

Accepted timestamp는 deadline 이전의 동일 monotonic domain 값이어야 한다.
TV 수신·render·post-state 성공은 qualifying capture로만 확인한다.

허용 error code:

| Code | Status/의미 |
|---|---|
| `expired-deadline` | rejected: 시작 전에 deadline 경과 |
| `busy` | rejected: single-flight 보장 불가 |
| `unsupported-key` | rejected: binding이 key 미지원 |
| `duplicate-epoch` | rejected: 새 action epoch가 아님 |
| `invalid-request` | rejected: adapter-side 계약 위반 |
| `transport-timeout` | timeout: 전송 결과 불명 |
| `transport-error` | transport_error: 결과를 신뢰할 수 없음 |

`error.retryable`은 adapter 정보일 뿐 runner 재전송 권한이 아니다.
Timeout/transport error는 즉시 `EFFECT_UNKNOWN`으로 전환하고 key 없이
관찰한다.

관련 예:

```text
examples/control/remote-input.accepted.response.json
examples/control/remote-input.timeout.response.json
```

## 5. `capture_screen`

정확한 요청 예:

```text
examples/control/capture-screen.request.json
```

추가 필드:

| 필드 | 범위/규칙 |
|---|---|
| `count` | 1..10 |
| `interval_ms` | 0..5000 |
| `flush_before` | capability가 true일 때만 요청 |

Flush 요청은 실제 source buffer 비우기 요청이며 freshness를 자동 보장하지
않는다.

### Status와 frame 수

| Status | Frames | Error |
|---|---|---|
| `complete` | 요청 count와 정확히 같아야 함 | null |
| `partial` | 1개 이상, 요청 count보다 적음 | `partial-capture` |
| `rejected` | 없음 | non-null |
| `timeout` | 없음 | `capture-timeout` |
| `transport_error` | 없음 | non-null |

Schema가 complete의 non-empty 배열만 확인하므로 runner는 originating
request의 count와 반드시 비교한다. Partial frame은 개별 검증 후 증거로
보존할 수 있지만 distinct-frame 기준이 부족하면 state를 확정하지 않는다.

### Frame 검증 순서

각 frame에는 receive monotonic time, absolute path, lowercase SHA-256,
`image/png` 또는 `image/jpeg`, width, height가 필요하다.

1. Configured evidence root와 반환 path를 canonicalize한다.
2. 둘 중 symlink가 있거나 path가 root의 strict descendant가 아니면 파일을
   열지 않고 거부한다.
3. File 존재, bytes hash, decoded MIME/dimension을 확인한다.
4. Acquisition time이 있으면 receive time보다 늦지 않은지 확인한다.
5. Frame ID, acquisition time, content hash의 duplicate/stale 여부를 확인한다.

`frame_id`, `acquired_at_monotonic_ms`만 null일 수 있다. Source가 제공하지
않는 값을 receive time, mtime, 순번으로 합성하지 않는다.

- Capability true이면 모든 frame의 해당 metadata가 trusted non-null이어야 한다.
- Capability false이면 null을 허용하되 freshness/causality 신뢰를 낮춘다.
- 명확한 이미지라도 인과관계가 부족하면 timing-inconclusive다.

`flush_performed`:

- `true`: acquisition 전 실제 flush 확인
- `false`: flush하지 않음 확인
- `null`: adapter가 확인 불가

`flush_before: true`인데 결과가 false/null이면 freshness 보장으로 사용하지
않는다. Policy와 deadline이 허용할 때 command 없는 새 capture request로
관찰할 수 있다.

허용 error code:

| Code | Status/의미 |
|---|---|
| `expired-deadline` | rejected |
| `busy` | rejected |
| `invalid-request` | rejected |
| `capture-timeout` | timeout |
| `partial-capture` | partial |
| `source-unavailable` | transport_error |
| `storage-error` | transport_error |
| `transport-error` | transport_error |

Capture retry는 관찰 재시도이며 remote action retry가 아니다. 매번 새
request ID/deadline을 사용한다. 약한 evidence를 product failure로 바꾸지
않는다.

관련 예:

```text
examples/control/capture-screen.complete.response.json
examples/control/capture-screen.partial.response.json
```

## 6. 시간, epoch, correlation

Runner와 두 adapter는 run마다 하나의 monotonic clock domain을 공유한다.
서로 다른 host/process origin 값을 비교하지 않는다. 안전한 local deadline을
지원할 수 없으면 deadline capability를 false로 선언하고 live 실행을 막는다.

Request마다:

1. 전체 closed-loop budget과 남은 menu lease 안에 deadline을 계산한다.
2. Dispatch 직전 state freshness와 미래 deadline을 다시 확인한다.
3. Adapter는 deadline 전에 안전하게 시작할 수 없는 작업을 거부한다.
4. Runner는 deadline 이후 success timestamp와 역전된 causal ordering을
   거부한다.

Runner correlation record는 run ID, command/binding, request ID, epoch,
dispatch/deadline, raw response와 classification을 보관한다. Response에
`run_id`가 없으므로 adapter 응답만으로 run을 추정하지 않는다.

## 7. Retry와 runner 경계

Remote response 처리:

- `accepted`: post-action capture 확인 전 다음 key 금지
- `timeout`/`transport_error`: `EFFECT_UNKNOWN`, 재전송 금지, capture-only
- `busy`/`expired-deadline`: state와 budget을 다시 확인한 뒤에만 새 action
- unsupported/duplicate/invalid: contract 또는 runner를 고치고 중단

Capture는 quality/freshness 개선을 위해 bounded 재관찰할 수 있다. 계속
부족하면 `INCONCLUSIVE_VISUAL` 또는 `INCONCLUSIVE_TIMING`이다.

Perception과 atomic transition orchestration은 내부 처리다. TV를 직접
접촉하지 않으며 catalog에 추가하지 않는다. Perception 결과 자체가 key를
승인하지 않고 runner guard를 통과해야 한다.

## 8. Conformance checklist

Startup:

- [ ] Catalog와 4 payload schema hash/version 검증
- [ ] 정확히 두 개의 distinct, non-placeholder, enabled binding 확인
- [ ] Measured p99, capability와 key risk/enable 상태 확인
- [ ] Evidence root containment와 symlink 거부 확인

Request:

- [ ] Exact schema, unique request ID와 persisted correlation
- [ ] Shared monotonic future deadline과 remaining lease 확인
- [ ] Remote epoch 증가, single-flight, hidden queue/macro 금지
- [ ] Capture count/interval/flush capability 적용

Response:

- [ ] Exact schema, command/request correlation과 status-field 규칙 확인
- [ ] Accepted를 transport acknowledgement로만 취급
- [ ] Ambiguous remote effect 자동 재전송 금지
- [ ] Complete frame count를 originating request와 비교
- [ ] Path containment 후 file/hash/MIME/dimension/timestamp 확인
- [ ] Duplicate/stale metadata와 flush mismatch 확인

필수 negative tests:

- [ ] 제3 command, unknown field, disabled/placeholder/shared binding
- [ ] 미등록 key, duplicate epoch, expired deadline
- [ ] Wrong command/request ID와 status별 null/error 위반
- [ ] Complete frame 부족, partial, zero-frame timeout, nullable metadata
- [ ] Missing file, bad digest/MIME/dimension, timestamp inversion
- [ ] Evidence-root 밖 절대 경로와 symlink traversal
- [ ] Remote timeout/transport ambiguity 후 자동 resend 없음
