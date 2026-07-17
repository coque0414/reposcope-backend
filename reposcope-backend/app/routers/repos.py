"""
routers/repos.py
-----------------
저장소 인덱싱(POST /api/repos/index)과 인덱싱된 저장소 목록 조회(GET /api/repos)를 담당하는 라우터.

인덱싱 파이프라인:
GitHub URL 파싱 -> 파일 목록/내용 수집(github_client) -> 청킹(chunker)
-> 임베딩 + ChromaDB 저장(vector_store) -> 원본 파일/메타데이터 저장(repo_store)
"""

import logging

from fastapi import APIRouter, HTTPException

from app.config import get_settings
from app.models import IndexRepoRequest, IndexRepoResponse, RepoListResponse, RepoSummary
from app import chunker, github_client, repo_store, vector_store

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/repos", tags=["repos"])


@router.post("/index", response_model=IndexRepoResponse)
def index_repo(payload: IndexRepoRequest) -> IndexRepoResponse:
    settings = get_settings()

    # 1) URL 파싱
    try:
        owner, repo = github_client.parse_repo_url(payload.repo_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    repo_name = repo_store.repo_name_for(owner, repo)
    logger.info("저장소 인덱싱 시작: %s/%s", owner, repo)

    # 2) GitHub에서 파일 수집
    try:
        repo_files = github_client.fetch_repo_files(
            owner=owner,
            repo=repo,
            max_files=settings.max_files_per_repo,
            max_file_size_bytes=settings.max_file_size_bytes,
        )
    except github_client.GitHubRateLimitError as exc:
        # rate limit은 사용자가 바로 원인을 파악할 수 있도록 429로 응답
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except github_client.GitHubAPIError as exc:
        raise HTTPException(status_code=502, detail=f"GitHub API 오류: {exc}") from exc

    if not repo_files:
        raise HTTPException(status_code=404, detail="인덱싱할 텍스트 파일을 찾지 못했습니다. 저장소가 비어있거나 모두 제외 대상일 수 있습니다.")

    file_map = {f.path: f.content for f in repo_files}

    # 3) 청킹
    chunks = chunker.chunk_files(file_map, max_tokens=settings.chunk_max_tokens)
    logger.info("청킹 완료: files=%d chunks=%d", len(file_map), len(chunks))

    # 4) 임베딩 + ChromaDB 저장
    try:
        indexed_count = vector_store.index_chunks(owner, repo, chunks)
    except vector_store.EmbeddingIndexError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    # 5) 원본 파일 + 레지스트리 저장 (Tool Use 및 목록 조회용)
    try:
        repo_store.save_raw_files(repo_name, file_map)
        repo_store.upsert_registry_entry(
            repo_name=repo_name, owner=owner, repo=repo, file_count=len(file_map), chunk_count=indexed_count
        )
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"원본 파일 저장 실패: {exc}") from exc

    return IndexRepoResponse(
        repo_name=repo_name,
        owner=owner,
        repo=repo,
        indexed_files=len(file_map),
        indexed_chunks=indexed_count,
        skipped_files=0,
        message=f"'{owner}/{repo}' 인덱싱이 완료되었습니다.",
    )


@router.get("", response_model=RepoListResponse)
def list_repos() -> RepoListResponse:
    entries = repo_store.list_registry()
    return RepoListResponse(
        repos=[
            RepoSummary(
                repo_name=e["repo_name"],
                owner=e["owner"],
                repo=e["repo"],
                file_count=e["file_count"],
                chunk_count=e["chunk_count"],
                indexed_at=e["indexed_at"],
            )
            for e in entries
        ]
    )
