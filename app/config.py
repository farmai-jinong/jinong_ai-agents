"""런타임 설정 — 환경변수(12-factor)에서 로드. jinong_ai-gateway `app/config.py` 패턴.

이 서비스(⑧ AI Agent)는 모델/GPU를 갖지 않는다. STT·LLM 호출은 전부 ⑥ 게이트웨이를 경유하고,
오디오는 S3 참조(bucket/key)로만 받는다. 값의 SSOT는 `.env.example` 주석 참조.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", env_file=".env", extra="ignore")

    # --- auth (fail-closed; 게이트웨이와 동일) --------------------------------
    agent_api_key: str = ""            # 콤마 구분 다중 키 (클라이언트별 발급/회수)
    allow_no_auth: bool = False        # 로컬 개발 전용 탈출구

    # --- server ---------------------------------------------------------------
    host: str = "0.0.0.0"
    port: int = 8080
    log_level: str = "info"
    public_base_url: str = "https://jinong-stt-report-generation.jinongservice.co.kr"   # 콜백 result_url 조립용

    # --- storage --------------------------------------------------------------
    db_path: str = "/data/agent.db"
    # 산출물 버킷 — 백엔드 MinIO(S3_ENDPOINT_URL)에 동명 생성(2026-08). AWS 동명 버킷(audio_labeler SSOT:
    # audio_labeler-web/config.prd.yaml)과는 별개 인스턴스. 입력 녹음은 호출자 참조(voice-recordings)로만 읽는다.
    s3_bucket: str = "jinong-agri-stt"
    s3_prefix: str = "agents/voicecall"
    aws_region: str = "ap-northeast-2"
    s3_endpoint_url: str | None = None
    s3_head_on_ingest: bool = True
    max_audio_mb: int = 200            # 게이트웨이 MAX_UPLOAD_MB 와 정합
    storage_impl: str = "s3"           # s3 | local — local 은 로컬 개발 전용(boto3 미사용, 파일시스템)
    local_storage_dir: str = "./data/storage"   # local: 산출물 루트 (S3_PREFIX 레이아웃 그대로 미러)
    local_audio_dir: str = "./data/audio-in"    # local: 입력 오디오 루트 (bucket != S3_BUCKET 인 참조)

    # --- STT (⑥ 게이트웨이) --------------------------------------------------
    stt_base_url: str = "https://jinong-stt.jinongservice.co.kr"
    stt_api_key: str = ""
    stt_timeout: float = 1800.0        # 게이트웨이 upstream_timeout·nginx(1800)와 같게 — 900 은 긴 통화를 먼저 끊었다(2026-12-04)
    stt_connect_timeout: float = 10.0
    stt_max_concurrency: int = 2       # capacity.md: 단일 GPU 실질 ~2
    stt_max_attempts: int = 4

    # --- LLM (provider 전환은 env 몇 개) ---------------------------------------
    # openai | jinong : OpenAI 호환(ChatOpenAI) — LLM_BASE_URL/LLM_API_KEY/LLM_MODEL
    # gemini          : Vertex AI(ChatGoogleGenerativeAI(vertexai=True)) — LLM_MODEL + GCP_PROJECT_ID/GCP_LOCATION + GOOGLE_APPLICATION_CREDENTIALS(SA 키)
    llm_provider: str = "openai"       # openai | jinong | gemini
    llm_base_url: str = "https://api.openai.com/v1"   # jinong: https://jinong-stt.jinongservice.co.kr/v1 (gemini 는 미사용)
    llm_api_key: str = ""              # gemini 는 미사용(SA 키 파일)
    llm_model: str = "gpt-4.1"         # jinong: exaone45 / gemini: gemini-3.5-flash
    llm_extra_body: str = ""           # JSON(OpenAI 호환 전용). jinong 기본 {"chat_template_kwargs":{"enable_thinking":false}}
    gcp_project_id: str = ""           # gemini: Vertex 프로젝트(예: jinong-lab-llm). 비우면 SA 키의 프로젝트
    gcp_location: str = "global"       # gemini: Vertex location
    google_application_credentials: str = ""   # gemini: SA 키 경로. .env 로만 주면 팩토리가 os.environ 에 주입(ADC 용)
    gemini_thinking_level: str = ""    # gemini 3+: minimal|low|medium|high. 비우면 모델 기본(동적). 비용/지연 조절용
    llm_structured_mode: str = "auto"  # auto | json_schema | json_mode | prompt
    llm_temperature: float = 0.0
    llm_seed: int = 42
    llm_timeout: float = 120.0
    llm_max_retries: int = 2

    # --- generation / pipeline ------------------------------------------------
    pipeline_impl: str = "langgraph"   # langgraph | fake
    gen_max_concurrency: int = 2
    gen_max_attempts: int = 2
    gen_timeout_sec: float = 600.0
    node_timeout_s: float = 180.0
    extract_max_input_tokens: int = 14000
    chunk_tokens: int = 8000
    chunk_overlap_turns: int = 6
    prompt_dump_dir: str = ""          # 비어있지 않으면 프롬프트/응답 덤프 (디버그)
    # 일지 검수 패스 — 렌더된 초안을 독립 LLM 이 다시 보고 실질 내용이 없으면 EMPTY 로 강등(작물당 1콜)
    verify_diary_enabled: bool = True
    verify_diary_min_confidence: float = 0.6   # 확신이 이 값 미만이면 강등하지 않는다
    # STT 용어 오청 복구(app/agents/term_fix) — 전사 turn + 카탈로그(품종 제외)를 LLM 에 주고 치환 목록만 받아 결정적으로
    # 적용한다(통화당 1콜, ~22k 토큰). 카탈로그는 jinong_gpu/stt-serve/catalog/catalog.jsonl 을 경로로 읽는다(복사 금지).
    # 근거·판정: docs/stt-term-fix-2026-09-06.md → docs/stt-term-fix-calls-2026-09-08.md(실통화 84통화 재측정)
    # → docs/catalog-prescriptions-2026-09-08.md(카탈로그 처방으로 사전 등록 기준 통과). 기본 off — 카탈로그 경로가 비어도 off.
    term_fix_enabled: bool = False
    term_fix_catalog_path: str = ""
    term_fix_stopwords_path: str = ""          # 비우면 카탈로그 옆 stopwords_v3top5k.txt
    term_fix_min_confidence: float = 0.9       # 0.8 → 0.9 는 용어 recall 손실 0 에 오탐 28→8 (실통화 84통화)
    term_fix_max_per_segment: int = 3
    # 아래 셋이 카탈로그 처방(ALL) — 켜면 precision(lenient) .8298 → .9464, ΔCER −.00142 [−.00239,−.00059].
    # jinong_gpu 카탈로그가 같은 처방을 받으면 여기서 끄고 파일만 따라가면 된다.
    term_fix_company_prefix: bool = True       # 농약상표 회사명 접두 87건을 맨 표기로(전사 규약과 맞춘다)
    term_fix_gaps_path: str = ""               # 비우면 app/agents/voice_eval/term_fix/catalog_gaps.tsv
    term_fix_reject_catalog_originals: bool = True   # 원문이 카탈로그의 다른 용어면 거부(`마세트`→`마세트300`)

    # --- 평가 하네스 judge (app/agents/voice_eval; 런타임 서비스와 무관) ----------
    # 파이프라인과 다른 모델로 채점한다 — 같은 모델이 자기 산출물을 채점하면 점수가 후해진다.
    judge_provider: str = "gemini"     # openai | jinong | gemini (비우면 LLM_PROVIDER 를 그대로)
    judge_model: str = "gemini-2.5-pro"
    judge_thinking_level: str = ""     # 비움 = 모델 기본. gemini-2.5-* 는 thinking_level 자체를 거부한다
    judge_repeat: int = 1              # >1 이면 반복 채점 후 축별 중앙값 (자기일관성)

    # --- farmos (kafka-gateway) 읽기 전용 -------------------------------------
    farmos_base_url: str = "https://dev.jinongservice.co.kr"
    farmos_timeout: float = 10.0

    # --- AP 백엔드 research API (농가 JWT 없이 조회) ---------------------------
    # 계약 SSOT: 백엔드 전달 문서 "AI 영농일지 연동 변경사항" §3·§4.
    # 인증은 콜백과 같은 키(`X-API-Key: CALLBACK_API_KEY` = VOICETALK_EXTERNAL_CALLBACK_API_KEY).
    # 비우면 비활성 — 토큰도 없으면 기존대로 hints 로 강등된다.
    ap_backend_base_url: str = ""
    ap_backend_timeout: float = 10.0

    # --- 백엔드 PostgreSQL 직접 조회 (dev 전용, 읽기 전용) ------------------------
    # 통화 참여자·농가 등록 작물을 통화 시작 payload 스냅샷 대신 백엔드 DB 에서 읽는다 — STT 잡 시작과 **재생성(run ≥ 2)**
    # 에서만. 첫 생성(run 1)은 무관. 비우면 비활성(prod). 연결 정보 SSOT 는 Hatchery_serving/.env(사설 IP 172.31.1.109).
    # 계정이 superuser 라 읽기 전용은 우리 세션(default_transaction_read_only=on)으로만 보장 — SELECT 외 금지.
    backend_db_url: str = ""           # postgresql+asyncpg://user:pw@host:port/db — 비밀, 로그·응답에 절대 노출 금지
    backend_db_timeout: float = 5.0
    backend_db_pool_size: int = 2

    # --- callback (선택) -----------------------------------------------------
    callback_enabled: bool = False
    callback_api_key: str = ""
    callback_timeout: float = 10.0
    # 통화 단위 결과 콜백 = 백엔드 통화요약 콜백 (`.../voicetalk/public/call-summary-callback`).
    # content 는 통화 단순요약(app/agents/summarize.py). 비어 있으면 미발사.
    # 날짜별 일지는 요청 body 의 callback_url 을 계속 사용한다.
    summary_callback_url: str = ""
    summary_engine_version: str = "jinong-summary-v1"   # 콜백 engine_version (모델명이 붙어 최대 100자로 컷)
    # 통화 terminal 시 통화 시작 payload 의 `callback_url`(= `.../voicetalk/public/agent-callback`) 로도 통보한다.
    # 백엔드는 **이 콜백을 받을 때만** 결과를 끌어간다(fetchAndSaveResult). 통화요약 콜백만 보내면 요약만 저장되고
    # 일지 본문은 백엔드의 30분 주기 누락 복구 배치가 주울 때까지 남는다(2026-09-08 실측). 끌 때만 0.
    call_agent_callback_enabled: bool = True
    # 통화요약 콜백에 화자 역할표(speaker_key → farmer|consultant|unknown)를 같이 싣는다.
    # 백엔드 DTO 가 미지 필드를 거부(4xx)하면 0 으로 내려 끄면 된다 — 같은 값은 GET /v1/calls/{id}
    # 의 result.speaker_map 과 GET /v1/calls/{id}/transcript 에도 그대로 있다.
    callback_include_speaker_map: bool = True
    # 통화요약 콜백(COMPLETED)·날짜별 agent-callback(COMPLETED)에 산출물 S3 키를 싣는다:
    # diaries[]{prdlst_code, prdlst_nm, status, s3_key_md, s3_key_md_internal}, report{s3_key_md, s3_key_md_internal}.
    # s3_key_md 는 근거 제거 전달용, s3_key_md_internal 은 근거 포함 정본(artifacts/internal/). 본문은 싣지 않는다.
    # 백엔드 DTO 가 미지 필드를 거부하면 0 으로 끈다 — 같은 키는 GET 응답 result 에도 있다.
    callback_include_artifact_keys: bool = True
    # GET 응답에 인라인하는 `markdown` 과 artifact 엔드포인트의 기본 `view` — "public"(근거·코드·내부 메타 제거, 전달용)
    # 또는 "internal"(근거 포함 정본). S3 에는 두 벌이 항상 저장되고 `s3_key_md`/`s3_key_md_internal` 키는 그대로다.
    # 운영(prod)은 백엔드가 두 벌 전환을 받기 전까지 "internal"(이전 응답과 동일 본문) — docs/ops.md §7.
    api_markdown_view: str = "public"

    # --- worker ---------------------------------------------------------------
    worker_poll_sec: float = 5.0
    end_stt_deadline_sec: int = 3600
    shutdown_grace_sec: float = 20.0
    audio_autocreate_call: bool = True
    token_purge_on_terminal: bool = True
    result_inline_max_kb: int = 512
    tz: str = "Asia/Seoul"

    @field_validator("llm_provider")
    @classmethod
    def _provider(cls, v: str) -> str:
        v = (v or "openai").strip().lower()
        if v not in ("openai", "jinong", "gemini"):
            raise ValueError("LLM_PROVIDER must be openai|jinong|gemini")
        return v

    @field_validator("storage_impl")
    @classmethod
    def _storage(cls, v: str) -> str:
        v = (v or "s3").strip().lower()
        if v not in ("s3", "local"):
            raise ValueError("STORAGE_IMPL must be s3|local")
        return v

    @property
    def api_keys(self) -> list[str]:
        return [k.strip() for k in self.agent_api_key.split(",") if k.strip()]

    @property
    def auth_enabled(self) -> bool:
        return bool(self.api_keys)

    @property
    def llm_extra_body_dict(self) -> dict[str, Any] | None:
        if self.llm_provider == "gemini":
            return None
        if self.llm_extra_body.strip():
            return json.loads(self.llm_extra_body)
        if self.llm_provider == "jinong":
            return {"chat_template_kwargs": {"enable_thinking": False}}
        return None

    @property
    def db_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.db_path}"

    @property
    def backend_db_enabled(self) -> bool:
        return bool(self.backend_db_url.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
