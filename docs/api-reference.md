# API 레퍼런스 — 지농 AI Agent (⑧)

- Base URL: `https://jinong-stt-report-generation.jinongservice.co.kr` (지농서버 내부: `http://127.0.0.1:7003`)
- 인증: `/healthz` 를 제외한 모든 요청에 `Authorization: Bearer <AGENT_API_KEY>` (또는 `X-API-Key: <KEY>`). 실패 → `401 {"detail":"invalid or missing API key"}`
- 오류 형식: `{"detail": {"code": "<CODE>", "message": "..."}}` (검증 오류는 FastAPI 기본 422)
- 시각은 ISO-8601(타임존 포함). 오디오는 **바이트가 아니라 S3 참조(bucket/key)** 로 받는다.

## 상태 어휘

| 필드 | 값 | 뜻 |
|---|---|---|
| `state` | `OPEN` → `ENDED` | 통화 수명주기(종료 이벤트 수신 여부) |
| `status` | `NONE` / `PROCESSING` / `COMPLETED` / `EMPTY` / `FAILED` | 결과 상태. 앱의 `sttStatus`/`aiSummaryStatus` 와 같은 어휘 |
| `audio[].status` | `PENDING` / `TRANSCRIBING` / `TRANSCRIBED` / `FAILED` | 녹음별 STT 상태 |
| `error.code` | `NO_AUDIO` `NO_TRANSCRIPT` `NO_CONTENT` `STT_FAILED` `GENERATION_FAILED` | terminal 사유 (`STT_TIMEOUT` 은 call 레벨이 아니라 `audio[].last_error` 에만 나타남) |

흐름: `POST /v1/calls` → `POST /v1/calls/{id}/audio` ×N (즉시 STT 큐잉) → `POST /v1/calls/{id}/end` (202, `PROCESSING`) → 모든 STT 완료 시 생성 → `GET /v1/calls/{id}` 로 `COMPLETED` 확인.

## `POST /v1/calls` — 전화 시작

```json
{
  "call_id": "20260819_Qmf1D0X",
  "started_at": "2026-08-19T10:12:00+09:00",
  "participants": [
    {"role": "farmer", "user_id": "u123", "engn_id": "18", "name": "홍길동"},
    {"role": "consultant", "user_id": "c9", "name": "김상담"}
  ],
  "farm_access_token": "eyJ…",
  "farm": {"farm_id": "f1", "farm_nm": "…"},
  "num_speakers": 2,
  "language": "ko",
  "metadata": {"hints": {"prdlst_code": "0804MM", "prdlst_nm": "딸기"}}
}
```

- `call_id`: `[A-Za-z0-9_.:-]{1,128}` — kafka-gateway 의 callId 그대로.
- `participants[]`: `{role, user_id, engn_id, name}` — 농가 구분은 `engn_id`(영농체 ID)+`user_id` **복합 키**(user_id 단독 식별 금지). farmer 항목의 `engn_id`는 daily FARM_MISMATCH 검사에 사용.
- `farm_access_token`: 농가 JWT. 영농일지 작성용 farmos **읽기** 조회(`/m/diary/*`)에만 사용, 응답/로그에 절대 노출하지 않고 terminal 시 삭제. 없으면 farmos 조회 없이 전사만으로 생성.
- `metadata.hints` (선택): `prdlst_code`, `prdlst_nm`, `farmer_crops[]`, `diary_date`, `topic`,
  `farmer_engn_id`·`farmer_user_id` — farmos 조회가 없거나 실패할 때 대체. 뒤 두 개는 농가 복합 키로,
  `participants` 의 farmer 항목에 `engn_id` 가 비었을 때 AP 백엔드 research API 조회에 쓴다.
- 응답 `200`(재전송)에서 통화가 이미 terminal 이어도 **`participants`/`farm`/`metadata` 는 갱신한다**
  (백엔드가 누락된 `engn_id` 를 같은 `call_id` 로 재등록해 보정하는 규약). 산출물·상태는 그대로이고,
  갱신된 필드는 `note` 에 나온다(`"call already finalized — updated participants, metadata"`).
- `callback_url`: 통화 terminal 시 agent-callback 을 이 URL 로도 발사한다(`CALL_AGENT_CALLBACK_ENABLED`, 기본 켬). 날짜별 일지에도 같은 필드를 쓴다. 콜백 절 참조.
- 응답: `201` 신규 / `200` 재전송(참가자·토큰·메타 upsert; terminal 후엔 변경 없이 `note`). 본문은 `CallDetail`.

## `POST /v1/calls/{call_id}/audio` — 녹음파일 수신

```json
{"bucket": "jinong-agri-stt", "key": "voicetalk/2026/08/19/….ogg", "seq": 1,
 "recorded_at": "2026-08-19T10:12:05+09:00", "duration_sec": 183.4, "speaker_hint": null, "force": false}
```

- 서버가 `HEAD s3://bucket/key` 검증: 없음 → `422 S3_OBJECT_NOT_FOUND`, 권한 → `422 S3_ACCESS_DENIED`, `MAX_AUDIO_MB`(200) 초과 → `422 AUDIO_TOO_LARGE`, 그 밖의 S3 오류 → `422 S3_ERROR`.
- 멱등 `(call_id, bucket, key)`: 신규 `202` / 진행·완료 `200`(no-op, `note`) / FAILED 또는 `force:true` `202` 재큐.
- 통화가 아직 없으면 자동 생성(`AUDIO_AUTOCREATE_CALL`). 종료·확정된 통화에 오면 큐잉만 하고 `stale:true` (재생성 필요).
- 순서: `seq` → `recorded_at` → 도착순. 오프셋은 병합 시 앞 파일 길이 누적.
- 응답 `AudioAck`: `{call_id, audio:{id,bucket,key,seq,status,attempts,...}, call_status, call_state, stt_progress:{total,transcribed,failed,pending}, note}`

## `POST /v1/calls/{call_id}/end` — 전화 종료

Body(선택) `{"ended_at": "...", "duration_sec": 900}` → `202` (`state=ENDED, status=PROCESSING`). 이미 종료면 `200`. 미존재 `404 CALL_NOT_FOUND`. 오디오 0건이면 곧 `EMPTY/NO_AUDIO`.

## `GET /v1/calls/{call_id}` — 상태/결과 (`CallDetail`)

`?inline=false` 로 markdown/structured 본문 생략(폴링용).

```json
{
  "call_id": "…", "state": "ENDED", "status": "COMPLETED",
  "started_at": "…", "ended_at": "…", "duration_sec": 900.0, "created_at": "…", "updated_at": "…",
  "participants": [...], "farm": {...}, "metadata": {...}, "stale": false, "note": null,
  "stt_progress": {"total": 2, "transcribed": 2, "failed": 0, "pending": 0},
  "audio": [{"id": 17, "bucket": "…", "key": "…", "seq": 1, "status": "TRANSCRIBED", "attempts": 1,
             "duration_sec": 183.4, "stt_seconds": 183.0, "offset_sec": 0.0,
             "stt_raw_key": "agents/voicecall/<id>/stt/17-ab12cd34.json", "segments_count": 42, "last_error": null}],
  "generation": {"run": 1, "attempts": 1, "state": "IDLE", "started_at": "…", "finished_at": "…",
                 "model": "gemini-3.5-flash", "warnings": [], "usage": {...}},
  "error": null,
  "result": {
    "transcript_key": "agents/voicecall/<id>/transcript/merged.json",
    "speaker_map": {"f0:A": "farmer", "f0:B": "consultant"},
    "diaries": [{"prdlst_code": "0804MM", "prdlst_nm": "딸기", "diary_date": "2026-08-19", "status": "OK",
                 "markdown": "> 📝 **통화 요약** · …\n> 💬 …\n\n## 주요 농작업\n…\n| 항목 | 값 |\n…",
                 "structured": {"prefill": {"diaryId": null, "diaryDate": "2026-08-19", "prdlstCode": "0804MM", "...": "PutDiaryDTO"},
                                "prefill_ready": true, "mapping": {...}, "gsNm": "…", "warnings": []},
                 "s3_key_md": "agents/voicecall/<id>/artifacts/diary/0804MM.md",
                 "s3_key_json": "agents/voicecall/<id>/artifacts/diary/0804MM.json",
                 "s3_key_md_internal": "agents/voicecall/<id>/artifacts/internal/diary/0804MM.md"}],
    "report": {"markdown": "# 컨설팅 보고서 …", "structured": {"summary": "…", "keywords": [], "action_items": [], "sections": {}},
               "s3_key_md": "agents/voicecall/<id>/artifacts/report.md",
               "s3_key_json": "agents/voicecall/<id>/artifacts/report.json",
               "s3_key_md_internal": "agents/voicecall/<id>/artifacts/internal/report.md"},
    "summary": {"markdown": "- 주제: 딸기 잿빛곰팡이병 방제 상담\n- 조치: 환기 관리 권고\n- 후속: 화요일 방문 예정",
                "structured": {"topic": "…", "actions": ["…"], "follow_ups": ["…"], "model": "…", "source": "llm"},
                "s3_key_md": "agents/voicecall/<id>/artifacts/summary.md",
                "s3_key_json": "agents/voicecall/<id>/artifacts/summary.json"},
    "result_key": "agents/voicecall/<id>/artifacts/result.json"
  },
  "callback_status": null
}
```

- `result.summary` 는 통화 단순요약 — **콜백으로 보낸 `content` 와 같은 본문**이다(콜백을 놓쳤을 때 재조회용). `structured.source` ∈ `llm`|`report_fallback`|`fake`.
- `result` 는 `COMPLETED` 일 때만. `diaries[]` 는 통화에서 다룬 **작물별** 1건씩(`prdlst_code` = farmos 품목코드; 확정 불가 시 `null`, S3 키는 `unresolved` — 한 결과에 미확정이 여럿이면 두 번째부터 `unresolved-2`, `unresolved-3` …). `status` ∈ `OK|PARTIAL|EMPTY|UNRESOLVED_CROP` (`EMPTY` 는 규칙 판정 + 검수 LLM 패스가 실질 내용 없음으로 본 경우; 판정 근거는 `structured.verify`).
- 통화에서 언급됐지만 **농가 등록 작물이 아닌** 작물도 `diaries[]` 에 1건으로 나온다(2026-09-14). `prdlst_code` 는 AP 백엔드 표준 품목에서 이름이 정확히 일치할 때만 채워지고 아니면 `null`. 별도 필드는 없고, 마크다운 메타 표 `작물` 행에 `(미등록 작물)` 이 붙는 것 외에 등록 작물과 동일하다.
- 에이전트는 farmos 에 **저장하지 않는다**. `structured.prefill` 은 앱 `PUT /m/diary` 의 `fields` 와 같은 모양의 초안 — 농가 확인 후 저장용.
- 마크다운 본문이 `RESULT_INLINE_MAX_KB` 를 넘으면 인라인 생략(S3 키만).
- **마크다운은 두 벌**이다. `markdown`/`s3_key_md` 는 **전달용(public)** — `(근거: #N)` 인라인 근거, `## 근거 발화`, `## 참고`,
  작물 코드 `(0804MM)`, 통화 ID 행, 모델·프롬프트 버전을 뺀 본문(보고서는 화자 식별 신뢰도·통화 ID 행도 뺀다).
  `s3_key_md_internal` 은 **근거 포함 정본(internal)** 으로 `…/artifacts/internal/` 아래에 저장되며 응답에 본문은 인라인하지
  않는다 — 필요하면 artifact 엔드포인트에 `?view=internal`. 두 벌은 같은 구조화 데이터의 렌더 결과라 내용(항목·판정 문구
  `[표준 목록 미매핑]`·`※ 확인 필요` 등)은 동일하다. `.json`(`structured`, prefill 포함)은 한 벌뿐이다.
  인라인 `markdown` 과 artifact 엔드포인트의 **기본 view 는 인스턴스 설정 `API_MARKDOWN_VIEW`**(기본 `public`)를 따른다 —
  **운영(prod)은 `internal`** 로 두어 백엔드가 두 벌 전환을 받기 전까지 이전과 같은 근거 포함 본문을 돌려준다(S3 키는 동일).

## 산출물 · 목록 · 재생성

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/v1/calls/{id}/transcript` | 병합 전사 JSON(`MergedTranscript`, 화자 역할 + **판정 작물 `crops[]`** 포함). 미준비 `404 NOT_READY` |
| GET | `/v1/calls/{id}/artifacts/summary[?format=json]` | 통화 단순요약 md / JSON (콜백 `content` 와 동일) |
| GET | `/v1/calls/{id}/artifacts/report[?format=json][&view=public\|internal]` | 보고서 `text/markdown` / JSON. `view` 는 `public`(근거 제거) / `internal`(근거 포함 정본), 생략 시 `API_MARKDOWN_VIEW`(dev `public`, prod `internal`); `format=json` 이면 무시. 그 외 값 `400 INVALID_VIEW` |
| GET | `/v1/calls/{id}/artifacts/diary/{prdlst_code}[?format=json][&view=public\|internal]` | 작물별 영농일지 md / JSON (`unresolved`, 다건이면 `unresolved-2` … 가능). `view` 규칙 동일 |
| GET | `/v1/calls?status=&state=&limit=50&cursor=` | 운영용 목록 `{items:[{call_id,state,status,updated_at,stt_progress}], next_cursor}` (`limit` 1..200, 기본 50) |
| POST | `/v1/calls/{id}/regenerate` | `{"retranscribe": false, "reason": "…", "farm_access_token": "…"}` → `202`. 토큰을 주면 purge 된 농가 JWT 재공급(daily 와 동일 계약). `409 CALL_NOT_ENDED` / `409 ALREADY_PROCESSING`. 산출물 같은 S3 키에 덮어쓰기, `generation.run` +1 |
| GET | `/healthz` | 무인증 `{status: "ok"\|"degraded", version, commit, worker:{running,pending_stt,pending_gen,pending_daily}}`. DB ping 실패 시 `status:"degraded"` 이고 `pending_*` 는 모두 `null`. `commit` 은 배포 시 주입된 git sha(`GIT_SHA` build arg, 미주입 `"unknown"`, 워킹트리 변경 시 `-dirty` 접미) |
| GET | `/v1/upstream/health` | STT / LLM(openai·jinong: `/models`, gemini: Vertex publisher model 조회) / S3(head_bucket) / farmos 도달성 + `pipeline` + **`config`**(비밀 아닌 유효 설정: `api_markdown_view, s3_prefix, storage_impl, public_base_url, callback_enabled, summary_callback_set, summary_callback_url, call_agent_callback_enabled, callback_include_artifact_keys, term_fix_enabled, verify_diary_enabled` — 배포 스모크가 환경 드리프트 판정에 씀). `AP_BACKEND_BASE_URL` 이 설정돼 있으면 `ap_backend` 항목도 포함 |

### 화자 역할 (`role` / `speaker_map`)

STT 화자 글자(`A`/`B`…)는 **그 요청 안의 등장 순서**일 뿐이다 — 발신/수신도, 농가/컨설턴트도 아니고,
파일이 나뉘면 뒤집힌다(게이트웨이 계약 `jinong_ai-gateway/docs/api-reference.md` §3). 역할은 생성
파이프라인의 `assign_speaker_roles` 가 **내용으로** 추정하고, 생성이 끝나면 `merged.json`/`merged.md`
를 같은 키에 다시 써서 전사에 되먹인다.

```json
{"call_id": "…", "speakers": ["f0:A", "f0:B"],
 "speaker_map": {"f0:A": "consultant", "f0:B": "farmer"},
 "crops": [{"prdlst_code": "0804MM", "prdlst_nm": "딸기", "status": "OK"},
           {"prdlst_code": null, "prdlst_nm": "콩", "status": "EMPTY"}],
 "segments": [{"file_index": 0, "speaker": "A", "speaker_key": "f0:A", "role": "consultant",
               "start": 0.0, "end": 2.1, "abs_start": 0.0, "abs_end": 2.1, "text": "…"}]}
```

- `role` ∈ `farmer` | `consultant` | `unknown`. `speaker_map` 은 같은 값을 `speaker_key` 별로 모은 것이고
  `GET /v1/calls/{id}` 의 `result.speaker_map` 과 항상 일치한다.
- **신뢰도 0.6 미만이면 `unknown`** — 두 화자가 같은 역할로 나오거나 LLM 이 실패한 경우도 마찬가지다. 찍지 않는다.
- 생성 **전**(STT 직후)에 조회하면 `role` 은 전부 `unknown` 이다. `EMPTY`/`FAILED` 로 끝난 통화도 마찬가지 —
  역할 추정은 일지 생성 파이프라인 안에서만 돈다.

### 판정 작물 (`crops[]`, 2026-09-16)

전사만 보고도 그 통화가 **어떤 작물로 판정됐는지** 알 수 있게, 생성이 끝나면 `merged.json` 에 `crops[]` 를 같이
되먹인다(`services/transcripts.apply_crops`). `merged.md` 헤더에도 `판정 작물: 딸기(0804MM, OK) · 콩(코드 없음, EMPTY)` 한 줄.

- 항목 = `{prdlst_code, prdlst_nm, status}`. **`GET /v1/calls/{id}` 의 `result.diaries[]` 와 순서·값이 항상 같다**
  (같은 결과에서 쓴다). 미확정 작물은 `prdlst_code: null`(S3 키의 `unresolved` 는 저장용 표기).
- `status` 는 그 작물 일지의 상태 `OK | PARTIAL | EMPTY | UNRESOLVED_CROP`.
- 생성 **전**(STT 직후)·`EMPTY`·`FAILED` 통화는 `[]`. 날짜별 일지의 `/transcript` 도 동일.
- 기존 필드는 변경 없음(추가만) — 백엔드는 모르는 필드를 무시해도 되고, 콜백에는 싣지 않는다.

목록 커서(`/v1/calls` · `/v1/daily-diaries` 공통): 최신 생성순(`created_at DESC, id DESC`) keyset.
`next_cursor` 는 **불투명 토큰** — 그대로 `cursor=` 로 되돌리면 다음 페이지, `null` 이면 마지막.
형식이 깨진 커서는 `422 INVALID_CURSOR`.

## 날짜별 영농일지 `/v1/daily-diaries` (멀티콜 집계)

특정 날짜에 통화가 여러 건일 때, **백엔드가 call_id 목록을 지정해 명시적으로 트리거**하면 그 통화들의
전사를 합쳐 **하나의 날짜별 영농일지(작물별)** 를 생성한다. 기존 통화별 산출물과 **별도 리소스로 공존**하며
(통화별 플로우는 그대로), 산출물은 작물별 일지뿐이다(컨설팅 보고서 없음 — 보고서는 통화 단위 유지).

### `POST /v1/daily-diaries` — 트리거

```json
{"diary_id": "daily_u1_20260820", "diary_date": "2026-08-20",
 "call_ids": ["c1", "c2", "c3"],
 "farm_access_token": "eyJ…",          // 선택 — 매 트리거마다 새로 보내야 함(아래 참고)
 "callback_url": "https://…", "language": "ko",
 "metadata": {"hints": {"prdlst_code": "…"}},
 "crop": {"prdlst_code": "0804MM", "prdlst_nm": "딸기"}}   // 선택 — 작물 고정 모드(아래). 없으면 자동 판정
```

- **멱등성**: `diary_id` 가 멱등성 키다(형식 `[\w.:-]{1,128}` — call_id 와 달리 한글 등 유니코드 글자·숫자 허용, 실농가 userId 가 한글 이름이라서. `/`·공백·`|` 는 거부. 정규화 없이 받은 문자열 그대로 저장·콜백). 백엔드가
  농가 복합 키/날짜에서 결정적으로 만들어 보낸다 — 확정 규칙 `daily_{engnId}_{userId}_{yyyyMMdd}`
  (예: `daily_18_u123_20260819`, 2026-08-25 백엔드 확정). 재전송이 안전하다.
  신규 → `201` + 생성 큐잉. **재-POST 는 새 생성 회차를 돌린다**(백엔드 자동 배치가 통화별 COMPLETED
  콜백마다 그 날짜의 전체 `call_ids` 를 재전송하는 규약):
  - terminal(`gen_state=IDLE`) → `200 "regeneration queued"`, `call_ids` 를 요청값으로 교체하고 재큐잉
    (`generation.run` 은 워커 클레임 시 +1).
  - 큐 대기 중(`QUEUED`, 아직 클레임 전) → `200 "already queued — call_ids updated"`. 대기 중인 실행이
    새 목록을 읽으므로 회차는 늘지 않는다.
  - 실행 중(`RUNNING`) → `200 "generation in progress — re-POST after it finishes"`. 진행 중 실행이 이미
    `call_ids` 를 읽었으므로 **목록을 바꾸지 않는다** — 다음 트리거나 보정 배치가 잡는다.

  `metadata`/`callback_url`/`language` 는 재-POST 값으로 갱신하고, `farm_access_token` 은 보냈을 때만
  갱신한다(자동 배치는 JWT 를 보내지 않는다). `diary_date` 는 `diary_id` 에 이미 박혀 있으므로 불변이다.
- **`farm_access_token` 은 매 트리거·재생성마다 새로 보내야 한다**: 멤버 call 들의 토큰은 terminal 시
  purge 되므로 재사용할 수 없다. 생략하면 farmos 조회 없이(기존 일지 참조 없이) 전사·힌트만으로 생성한다.
  이 토큰도 daily terminal 시 purge 된다.
- **검증(동기)**: 멤버 call 은 전부 terminal `COMPLETED`/`EMPTY` 여야 한다(같은 farmer 인지는 백엔드 책임).
  | 코드 | HTTP | 조건 |
  |---|---|---|
  | `CALLS_NOT_FOUND` | 422 | 존재하지 않는 call 포함 |
  | `CALLS_NOT_READY` | 409 | `NONE`/`PROCESSING`/`FAILED` call 포함 (FAILED 는 먼저 call regenerate) |
  | `NO_TRANSCRIBED_CALLS` | 422 | `COMPLETED` call 이 하나도 없음 |
  | `FARM_MISMATCH` | 422 | call 들의 `farm.farm_id` 또는 farmer 복합 키 `(engn_id, user_id)` 가 2개 이상 서로 다름 (값이 있는 콜만 검사 — `engn_id` 없는 farmer 는 복합 키 검사에서 제외) |
  | `CROP_MISMATCH` | 422 | 같은 `diary_id` 재-POST 의 `crop` 이 최초 생성값과 다름(또는 자동 모드 diary 에 `crop` 추가) — 작물 고정 모드 참고 |
- 병합 전사: 통화를 `started_at` 순으로 이어붙인다. 시간축은 각 통화 길이의 누적(통화 사이 실제 공백은
  표현하지 않음). `transcript.files[].call_id` 로 원본 통화를 식별한다.
- 산출물 날짜는 요청의 `diary_date` 로 고정된다.

#### 작물 고정 모드 (`crop`, 2026-09-16)

농가가 앱에서 **작물·날짜를 고른** 경우 — 자동 판정 대신 그 작물 일지 **1건만** 만든다.

- `crop: {prdlst_code?, prdlst_nm?}` — 둘 중 **하나 이상**(둘 다 비면 422). `prdlst_code` 는 `[A-Za-z0-9_.:-]{1,64}`,
  `prdlst_nm` 은 1..64자(NFKC·trim). 응답 `DailyDiaryDetail.crop` 으로 정규화된 요청값을 되돌려 준다(자동 모드는 `null`).
- **`diary_id` 는 자동 배치와 달라야 한다** — 권장 규칙 `daily_{engnId}_{userId}_{yyyyMMdd}_{prdlstCode}`
  (예: `daily_18_u123_20260916_0804MM`). 코드 없이 이름만 줄 때는 이름을 그대로 붙여도 된다(`diary_id` 는 한글 허용, 2026-11-26) — 예: `daily_18_u123_20260916_딸기`.
- **불변**: 같은 `diary_id` 재-POST 에 다른 `crop`(코드가 다르거나, 코드 없이 이름이 다름) → `422 CROP_MISMATCH`
  (상태와 무관 — RUNNING 이어도). 자동 모드로 만든 `diary_id` 에 `crop` 을 붙여도 같은 오류(모드 전환은 새 `diary_id` 로).
  `crop` 을 **생략**한 재-POST 는 기존 값을 유지한다(자동 배치처럼 `metadata` 를 통째로 다시 보내도 살아남는다).
- `metadata.hints.prdlst_code/prdlst_nm` 과 같이 오면 **`crop` 이 이긴다**(hints 는 자동 모드에서만 "추가 힌트").
- 파이프라인(`select_crops` 고정 분기, `docs/agent-flow.md` §2.5): 코드는 **농가 등록 목록(코드 일치 → 이름 매칭) → AP 표준
  품목(이름 정확 일치) → 요청값 그대로** 순으로 채우고, 등록 목록에 없으면 경고 + 메타 표 `(미등록 작물)`. 통화에서
  **다른 작물로 명시된 사실은 제외**하고 `generation.warnings` 에 `"파프리카 관련 항목 3건 제외(작물 고정: 딸기)"` 로 남긴다.
  작물이 안 붙은 사실(및 후속·조치)은 고정 작물로 귀속.
- 결과: `result.diaries` 는 항상 **1건**, `prdlst_code` 는 채워진 코드(못 찾으면 `null`, S3 키 `unresolved`).
  통화 내용이 전부 다른 작물이면 **`COMPLETED` + `diaries[0].status = "EMPTY"`**(빈 골격), 잡담 통화면 daily 자체가
  `EMPTY/NO_CONTENT` — 두 경우 모두 정상 종료다.

### 조회·산출물·재생성

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/v1/daily-diaries/{diary_id}[?inline=false]` | 상태/결과 (`DailyDiaryDetail` — `result.diaries` 만, report 없음) |
| GET | `/v1/daily-diaries/{diary_id}/transcript` | 병합 전사 JSON. 미준비 `404 NOT_READY` |
| GET | `/v1/daily-diaries/{diary_id}/artifacts/diary/{prdlst_code}[?format=json][&view=public\|internal]` | 작물별 일지 md / JSON (`view` 규칙은 통화와 동일) |
| GET | `/v1/daily-diaries?diary_date=&status=&limit=50&cursor=` | 목록 `{items:[{diary_id,diary_date,status,updated_at}], next_cursor}` (`limit` 1..200, 기본 50) |
| POST | `/v1/daily-diaries/{diary_id}/regenerate` | `{"farm_access_token": "…", "reason": "…"}` → `202`. `409 ALREADY_PROCESSING` / `404 DAILY_NOT_FOUND`. 같은 S3 키 덮어쓰기, `generation.run` +1 |

`DailyDiaryDetail` 은 `CallDetail` 보다 단순하다 — `state`/`stale`/`stt_progress`/`audio`/`participants`/`farm`/`started_at`/`duration_sec` 필드가 **없다**(STT 는 멤버 call 에서 이미 끝난 상태이므로). `crop` 은 작물 고정 모드의 요청값(자동 모드 `null`):

```json
{
  "diary_id": "daily_u1_20260820", "diary_date": "2026-08-20", "status": "COMPLETED",
  "call_ids": ["c1", "c2", "c3"], "crop": null, "created_at": "…", "updated_at": "…",
  "metadata": {...}, "note": null,
  "generation": {"run": 1, "attempts": 1, "state": "IDLE", "started_at": "…", "finished_at": "…",
                 "model": "gemini-3.5-flash", "warnings": [], "usage": {...}},
  "error": null,
  "result": {"transcript_key": "agents/voicecall/daily/<diary_id>/transcript/merged.json",
             "speaker_map": {...},
             "diaries": [{"prdlst_code": "0804MM", "...": "통화별 diaries[] 와 동일 모양"}],
             "result_key": "…/artifacts/result.json"},
  "callback_status": null
}
```

목록 아이템(`items[]`)은 `{diary_id, diary_date, status, updated_at}` 뿐이다.

상태 어휘·재시도 정책은 통화와 동일(`NONE/PROCESSING/COMPLETED/EMPTY/FAILED`, 생성 실패 60s 후 재시도).
S3 산출물은 `{S3_PREFIX}/daily/{diary_id}/…` 아래에 저장된다.

### 콜백

terminal 시 (형식은 통화 콜백과 동일한 전송 규칙):

```json
{"daily_diary_id": "daily_u1_20260820", "diary_date": "2026-08-20", "status": "COMPLETED", "error": null,
 "call_ids": ["c1", "c2", "c3"],
 "result_url": "https://jinong-stt-report-generation.jinongservice.co.kr/v1/daily-diaries/daily_u1_20260820",
 "generation_run": 1,
 "diaries": [{"prdlst_code": "0804MM", "prdlst_nm": "딸기", "status": "OK",
              "s3_key_md": "agents/voicecall/daily/daily_u1_20260820/artifacts/diary/0804MM.md",
              "s3_key_md_internal": "agents/voicecall/daily/daily_u1_20260820/artifacts/internal/diary/0804MM.md"}]}
```

`diaries[]`(산출물 S3 키, 본문 없음)는 `COMPLETED` 에만 붙는다(`CALLBACK_INCLUDE_ARTIFACT_KEYS`; report 는 daily 에 없다).

## 콜백

공통: 헤더 `X-API-Key: CALLBACK_API_KEY`, 타임아웃 10s, 최대 3회 시도(실패 시 10s·30s 뒤 재시도).
**4xx(429 제외)는 재시도하지 않는다** — 요청/설정을 고치기 전에는 결과가 같기 때문. `CALLBACK_ENABLED=true` 가 공통 스위치.

**통화 단위 — 통화요약 콜백**: terminal 마다 `POST SUMMARY_CALLBACK_URL`(전역 설정, 예 `…/voicetalk/public/call-summary-callback`). `content` 는 **통화 단순요약**(주제/조치/후속 불릿 3줄)이다 — 영농일지·컨설팅 보고서 마크다운은 싣지 않는다. 요약은 일지 파이프라인 산출물이 아니라 **전사에서 직접 뽑는 독립 LLM 패스**(`app/agents/summarize.py`)이고, 산출물 S3 저장(`persist_result`)이 끝난 뒤에만 발사한다. 본문은 `GET /v1/calls/{id}` 로 가져간다 — 그 조회를 트리거하는 건 아래 **통화 agent-callback** 이다(백엔드는 요약 콜백에서는 결과를 끌어가지 않는다).

```json
{"call_id": "…", "summary_type": "SUMMARY", "status": "COMPLETED",
 "content": "- 주제: 딸기 잿빛곰팡이병 방제 상담\n- 조치: 환기 관리 권고 / 병든 과실 제거\n- 후속: 화요일 방문 예정",
 "engine_version": "jinong-summary-v1/gemini-3.5-flash"}
```

- `status`: `COMPLETED`(+`content` 필수) / `EMPTY`(+`empty_reason`, content 없음) / `FAILED`(+`fail_reason`, 1000자 컷).
- `empty_reason` ∈ `NO_AUDIO` | `NO_TRANSCRIPT` | `NO_CONTENT` | `NO_DIARY_CONTENT` — 백엔드 허용값 4종만 보낸다.
  앞의 셋은 `Call.error_code` 그대로다. **`NO_DIARY_CONTENT` 판정은 콜백 content 가 아니라 저장되는
  `result.diaries[]` 기준** — 통화는 `COMPLETED` 인데 남길 일지가 전부 `EMPTY`/`UNRESOLVED_CROP`(검수 강등 포함)이면
  요약 LLM 을 호출하지 않고 이 사유로 보낸다. 일지는 있는데 요약이 폴백까지 실패한 드문 경우는 `NO_CONTENT` 로 접는다.
- 요약 LLM 이 실패하면 이미 만들어진 보고서 요약(`report.structured.summary` + `action_items`)으로 폴백하고
  `generation.warnings` 에 경고를 남긴다 — 통화 상태는 `COMPLETED` 를 유지한다.
- 같은 `(call_id, summary_type)` 은 백엔드에서 UPSERT — 재생성 시 덮어쓰기.
- 이 콜백만으로는 백엔드가 일지 본문을 가져가지 않는다 — `callback_url` 로 나가는 통화 agent-callback 이 조회 트리거다(아래).
- **`COMPLETED` 에는 산출물 S3 키를 같이 싣는다**(`CALLBACK_INCLUDE_ARTIFACT_KEYS`, 기본 켬; 본문은 싣지 않는다):
  ```json
  "diaries": [{"prdlst_code": "0804MM", "prdlst_nm": "딸기", "status": "OK",
               "s3_key_md": "agents/voicecall/<id>/artifacts/diary/0804MM.md",
               "s3_key_md_internal": "agents/voicecall/<id>/artifacts/internal/diary/0804MM.md"}],
  "report": {"s3_key_md": "agents/voicecall/<id>/artifacts/report.md",
             "s3_key_md_internal": "agents/voicecall/<id>/artifacts/internal/report.md"}
  ```
  `s3_key_md` 는 전달용(근거 제거), `s3_key_md_internal` 은 근거 포함 정본 — `GET /v1/calls/{id}` 의 `result` 와 같은 값.
  키는 `jinong-agri-stt` 버킷 기준이고 prefix 는 환경별(prod `agents/voicecall/`, dev `agents/voicecall-dev/`).
  `EMPTY`/`FAILED` 에는 싣지 않는다. 백엔드 DTO 가 미지 필드를 거부하면 `CALLBACK_INCLUDE_ARTIFACT_KEYS=false`.
  **운영(prod)은 백엔드가 이 필드를 받기로 하기 전까지 `false`** — 콜백 payload 가 이전과 동일하다(ops.md §7).

**통화 단위 — agent-callback**: `POST /v1/calls` body 의 `callback_url` 로, terminal 마다 통화 ID만 알린다
(`CALL_AGENT_CALLBACK_ENABLED`, 기본 켬; URL 이 없으면 미발사). 백엔드는 **이 콜백을 받을 때만**
`GET /v1/calls/{id}` + `/transcript` 로 결과를 끌어간다(`VoiceTalkAgentCallbackController` →
`researchAiSttClient.fetchAndSaveResult`). 통화요약 콜백은 요약 텍스트만 저장하므로 이것이 없으면
일지 본문은 백엔드의 30분 주기 누락 복구 배치(`VoiceTalkSttScheduler`, `fixedDelay = 30분`)가 주울 때까지
남는다 — 2026-09-08 실측으로 30분 지연이 확인됐다. 본문·산출물 키는 싣지 않는다(백엔드 `AgentCallbackPayload` 필드에 없다).

```json
{"call_id": "…", "status": "COMPLETED", "result_url": "https://…/v1/calls/…", "generation_run": 1}
```

- `status`: `COMPLETED` / `EMPTY`(+`empty_reason`) / `FAILED`(+`error{code,message}`) — 백엔드는 terminal 상태만 수락한다.
- 통화요약 콜백보다 **먼저** 보낸다(조회를 먼저 풀어 주려고). 한쪽 재시도가 다른 쪽을 막지 않도록 순차 발사.
- `callback_status`/`callback_attempts` 는 통화요약 콜백의 것이고, 이 콜백은 `job_events.agent_callback` 으로만 남는다.

**날짜별 일지 — agent-callback**: `POST /v1/daily-diaries` body 의 `callback_url` 로, terminal 마다 마스터 ID만 알린다. 백엔드는 이 콜백을 받고 `GET /v1/daily-diaries/{id}?inline=true` 로 `diaries[]`(작물별 1건)를 가져가 저장한다.

```json
{"daily_diary_id": "daily_18_u123_20260819", "diary_date": "2026-08-19", "status": "COMPLETED",
 "error": null, "call_ids": ["…"], "result_url": "https://…/v1/daily-diaries/…", "generation_run": 1}
```

## 타이밍·재시도

- STT 는 게이트웨이 동기 호출(≈10s/오디오-분). 클라이언트 타임아웃 900s, 동시 2. `429` → `Retry-After`, `5xx/timeout` → 지수 백오프(15·2ⁿ ≤ 300s), `413/415/4xx` → 즉시 실패. `STT_MAX_ATTEMPTS`(4) 후 FAILED. 일부 실패 시 나머지로 생성 + `generation.warnings`.
- 종료(재전사 요청이 있으면 그 시각) 후 `END_STT_DEADLINE_SEC`(1h) 넘도록 STT 미종료 → 해당 오디오 `STT_TIMEOUT` 처리 후 부분 생성.
- 생성 실패는 60s 후 1회 재시도(`GEN_MAX_ATTEMPTS`) 후 `FAILED/GENERATION_FAILED`.

## cURL

```bash
K=…; B=https://jinong-stt-report-generation.jinongservice.co.kr
curl -X POST $B/v1/calls -H "Authorization: Bearer $K" -H 'Content-Type: application/json' \
  -d '{"call_id":"c1","participants":[{"role":"farmer","user_id":"u1","name":"홍길동"},{"role":"consultant","user_id":"c9","name":"김상담"}],"farm_access_token":"eyJ…"}'
curl -X POST $B/v1/calls/c1/audio -H "Authorization: Bearer $K" -H 'Content-Type: application/json' \
  -d '{"bucket":"jinong-agri-stt","key":"voicetalk/….ogg","seq":1}'
curl -X POST $B/v1/calls/c1/end -H "Authorization: Bearer $K" -H 'Content-Type: application/json' -d '{}'
curl $B/v1/calls/c1?inline=false -H "Authorization: Bearer $K"
curl $B/v1/calls/c1/artifacts/report -H "Authorization: Bearer $K"
```
