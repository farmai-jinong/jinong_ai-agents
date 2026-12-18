# 지농 AI Agent (⑧) — 통화 기반 영농일지·컨설팅 보고서 생성. 모델/GPU 없음(STT·LLM 은 ⑥ 게이트웨이 경유).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080 \
    DB_PATH=/data/agent.db

WORKDIR /app

# 보안: 베이스 스냅샷 이후의 Debian 보안 업데이트 반영 (trivy HIGH, 2026-12-02 libzstd1)
# 이 층은 빌드 캐시에 남는다 — 점검이 수정판 있는 OS 패키지를 지적하면 날짜를 올려 새로 만든다.
ARG DEBIAN_SECURITY_REFRESH=2026-12-18
RUN echo "Debian security refresh ${DEBIAN_SECURITY_REFRESH}" \
    && apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*

# deps first for layer caching (ffmpeg 불필요 — 게이트웨이가 오디오를 정규화한다)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# 배포 커밋 식별 — deploy.sh 가 build arg 로 넘기고 /healthz 가 `commit` 으로 노출한다(스모크가 배포본 일치 판정).
ARG GIT_SHA=unknown
ENV GIT_SHA=$GIT_SHA

VOLUME ["/data"]
EXPOSE 8080

# liveness — no upstream calls
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=3).status==200 else 1)"

# --workers 1 필수: 워커 폴러/세마포어가 프로세스 로컬
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
