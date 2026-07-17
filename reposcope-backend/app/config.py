"""
config.py
---------
.env 파일 및 환경변수를 읽어서 앱 전역에서 쓸 설정값(Settings)을 구성하는 모듈.
FastAPI 라우터/서비스 코드에서는 이 모듈의 get_settings()를 호출해서
필요한 값(토큰, 경로, 모델명 등)을 가져다 쓴다.
"""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # GitHub API 관련 설정
    github_token: str = ""  # 없어도 동작은 하지만 rate limit이 60회/시간으로 제한됨

    # Anthropic(Claude) API 관련 설정
    anthropic_api_key: str
    claude_model: str = "claude-sonnet-4-6"

    # ChromaDB 저장 경로
    chroma_persist_dir: str = "./chroma_db"

    # 원본 파일 저장 경로 (도구 호출 시 실제 파일 내용을 돌려주기 위해 필요)
    raw_store_dir: str = "./data/raw"

    # 청킹 옵션
    chunk_max_tokens: int = 500

    # 인덱싱 시 안전장치 (너무 큰 저장소로 인한 시간초과/비용 폭증 방지)
    max_files_per_repo: int = 300
    max_file_size_bytes: int = 200_000

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    """설정 객체를 매번 새로 만들지 않도록 캐싱해서 반환."""
    return Settings()
