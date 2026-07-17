"""
repo_store.py
-------------
1) 인덱싱된 저장소의 "원본 파일 전체 내용"을 로컬 디스크(JSON)에 저장/조회하는 기능.
   -> Claude가 Tool Use로 search_code / get_file_content를 호출할 때
      GitHub API를 다시 호출하지 않고 바로 응답하기 위해 필요하다.
2) 인덱싱된 저장소들의 메타데이터(레지스트리)를 관리하는 기능.
   -> GET /api/repos 응답 및 컬렉션명 <-> owner/repo 매핑에 사용한다.

저장 형식: data/raw/{repo_name}.json  (repo_name = "owner__repo")
레지스트리: data/raw/_registry.json
"""

import json
import logging
import os
from datetime import datetime, timezone

from app.config import get_settings

logger = logging.getLogger(__name__)

_REGISTRY_FILENAME = "_registry.json"


def repo_name_for(owner: str, repo: str) -> str:
    """owner/repo를 저장소 식별자로 변환 (컬렉션명과 동일 규칙 사용)"""
    return f"{owner}__{repo}"


def _raw_dir() -> str:
    settings = get_settings()
    os.makedirs(settings.raw_store_dir, exist_ok=True)
    return settings.raw_store_dir


def _raw_path(repo_name: str) -> str:
    return os.path.join(_raw_dir(), f"{repo_name}.json")


def _registry_path() -> str:
    return os.path.join(_raw_dir(), _REGISTRY_FILENAME)


def save_raw_files(repo_name: str, files: dict[str, str]) -> None:
    """{경로: 내용} 딕셔너리를 그대로 JSON으로 저장한다."""
    try:
        with open(_raw_path(repo_name), "w", encoding="utf-8") as f:
            json.dump(files, f, ensure_ascii=False)
    except OSError as exc:
        logger.error("원본 파일 저장 실패: %s (%s)", repo_name, exc)
        raise


def load_raw_files(repo_name: str) -> dict[str, str]:
    path = _raw_path(repo_name)
    if not os.path.exists(path):
        raise FileNotFoundError(f"'{repo_name}'에 대한 원본 파일 저장소를 찾을 수 없습니다. 먼저 인덱싱해주세요.")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _load_registry() -> dict[str, dict]:
    path = _registry_path()
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save_registry(registry: dict[str, dict]) -> None:
    with open(_registry_path(), "w", encoding="utf-8") as f:
        json.dump(registry, f, ensure_ascii=False, indent=2)


def upsert_registry_entry(repo_name: str, owner: str, repo: str, file_count: int, chunk_count: int) -> None:
    registry = _load_registry()
    registry[repo_name] = {
        "repo_name": repo_name,
        "owner": owner,
        "repo": repo,
        "file_count": file_count,
        "chunk_count": chunk_count,
        "indexed_at": datetime.now(timezone.utc).isoformat(),
    }
    _save_registry(registry)


def list_registry() -> list[dict]:
    registry = _load_registry()
    return list(registry.values())


def get_registry_entry(repo_name: str) -> dict | None:
    return _load_registry().get(repo_name)
