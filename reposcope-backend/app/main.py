"""
main.py
-------
FastAPI 앱의 엔트리포인트.
- 로깅 초기화
- CORS 설정 (로컬 프론트엔드 개발 편의를 위해 전체 허용, 운영 배포 시에는 좁혀야 함)
- 라우터(repos, chat) 등록
- 헬스체크 엔드포인트 제공

실행: uvicorn app.main:app --reload --port 8000
"""

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.logging_config import setup_logging
from app.routers import chat, repos

setup_logging()
logger = logging.getLogger(__name__)

app = FastAPI(
    title="RepoScope Backend",
    description="GitHub 저장소를 인덱싱하고 Claude Tool Use로 대화형 설명을 제공하는 RAG 에이전트 서버",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 운영 환경에서는 프론트엔드 도메인으로 좁혀서 설정할 것
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(repos.router)
app.include_router(chat.router)


@app.get("/health", tags=["health"])
def health_check() -> dict:
    """서버 생존 확인용 엔드포인트."""
    return {"status": "ok"}


@app.on_event("startup")
def on_startup() -> None:
    logger.info("RepoScope Backend 서버가 시작되었습니다.")
