"""
models.py
---------
API 요청(request)과 응답(response)에 쓰이는 Pydantic 스키마 모음.
FastAPI는 이 스키마를 기준으로 자동 검증 + OpenAPI 문서(/docs)를 생성한다.
"""

from typing import Any
from pydantic import BaseModel, Field


# ---------- POST /api/repos/index ----------

class IndexRepoRequest(BaseModel):
    repo_url: str = Field(..., description="예: https://github.com/owner/repo")


class IndexRepoResponse(BaseModel):
    repo_name: str
    owner: str
    repo: str
    indexed_files: int
    indexed_chunks: int
    skipped_files: int
    message: str


# ---------- GET /api/repos ----------

class RepoSummary(BaseModel):
    repo_name: str
    owner: str
    repo: str
    file_count: int
    chunk_count: int
    indexed_at: str


class RepoListResponse(BaseModel):
    repos: list[RepoSummary]


# ---------- POST /api/chat ----------

class ChatRequest(BaseModel):
    repo_name: str = Field(..., description="인덱싱 시 등록된 저장소 식별자 (owner__repo 형태)")
    message: str = Field(..., description="사용자 질문")


class ToolCallLog(BaseModel):
    """대화 중 Claude가 호출한 도구 호출 이력 (디버깅/투명성을 위해 응답에 포함)"""
    tool_name: str
    tool_input: dict[str, Any]


class ChatResponse(BaseModel):
    repo_name: str
    answer: str
    tool_calls: list[ToolCallLog] = []
    retrieved_chunks: int
