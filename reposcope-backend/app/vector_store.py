"""
vector_store.py
----------------
ChromaDB를 감싸는 벡터 저장소 모듈.
- 로컬 디스크(chroma_db/)에 persist하는 PersistentClient를 사용한다.
- 임베딩 함수는 별도의 외부 임베딩 API 없이 ChromaDB에 내장된
  SentenceTransformer 기반 all-MiniLM-L6-v2 모델을 사용한다.
  (Anthropic API는 별도의 임베딩 엔드포인트를 제공하지 않으므로, 여기서는
   로컬에서 무료로 동작하는 임베딩 함수를 사용해 "임베딩 → ChromaDB 저장" 요구사항을 만족시킨다.)
- 컬렉션명은 "repo_{owner}__{repo}" 형태로, 저장소별로 분리해서 관리한다.
"""

import logging

import chromadb
from chromadb.utils import embedding_functions

from app.chunker import Chunk
from app.config import get_settings

logger = logging.getLogger(__name__)

_client: chromadb.ClientAPI | None = None
_embedding_fn = None


def collection_name_for(owner: str, repo: str) -> str:
    """owner/repo를 ChromaDB 컬렉션명 규칙에 맞게 변환 (영문/숫자/-/_만 허용)."""
    raw = f"repo_{owner}__{repo}"
    safe = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in raw)
    return safe[:63]  # ChromaDB 컬렉션명 최대 길이 제한


def _get_client() -> chromadb.ClientAPI:
    global _client
    if _client is None:
        settings = get_settings()
        _client = chromadb.PersistentClient(path=settings.chroma_persist_dir)
    return _client


def _get_embedding_fn():
    global _embedding_fn
    if _embedding_fn is None:
        # 최초 호출 시 모델을 다운로드하므로 네트워크가 필요하다 (README 참고)
        _embedding_fn = embedding_functions.SentenceTransformerEmbeddingFunction(
            model_name="all-MiniLM-L6-v2"
        )
    return _embedding_fn


class EmbeddingIndexError(Exception):
    """임베딩 생성 또는 ChromaDB 저장 과정에서 발생하는 오류."""


def index_chunks(owner: str, repo: str, chunks: list[Chunk]) -> int:
    """청크 리스트를 임베딩해서 ChromaDB 컬렉션에 저장(upsert)한다. 저장된 개수를 반환."""
    if not chunks:
        return 0

    client = _get_client()
    name = collection_name_for(owner, repo)

    try:
        # 재인덱싱 시 예전 데이터를 깨끗하게 지우고 새로 만든다.
        try:
            client.delete_collection(name)
        except Exception:  # noqa: BLE001 - 컬렉션이 없던 경우는 무시
            pass

        collection = client.create_collection(name=name, embedding_function=_get_embedding_fn())

        ids = [f"{c.path}::{c.chunk_index}" for c in chunks]
        documents = [c.text for c in chunks]
        metadatas = [{"path": c.path, "chunk_index": c.chunk_index, "token_count": c.token_count} for c in chunks]

        # ChromaDB는 한 번에 넣을 수 있는 배치 크기에 제한이 있을 수 있어 나눠서 upsert
        batch_size = 128
        for i in range(0, len(ids), batch_size):
            collection.upsert(
                ids=ids[i : i + batch_size],
                documents=documents[i : i + batch_size],
                metadatas=metadatas[i : i + batch_size],
            )

        logger.info("ChromaDB 인덱싱 완료: collection=%s chunks=%d", name, len(ids))
        return len(ids)

    except Exception as exc:  # noqa: BLE001
        logger.exception("임베딩/저장 중 오류 발생: collection=%s", name)
        raise EmbeddingIndexError(f"임베딩 또는 ChromaDB 저장에 실패했습니다: {exc}") from exc


def query(owner_repo_name: str, query_text: str, n_results: int = 5) -> list[dict]:
    """저장된 컬렉션에서 질의문과 유사한 청크를 검색한다."""
    client = _get_client()
    try:
        collection = client.get_collection(name=owner_repo_name, embedding_function=_get_embedding_fn())
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"'{owner_repo_name}' 컬렉션을 찾을 수 없습니다. 먼저 인덱싱을 진행해주세요.") from exc

    result = collection.query(query_texts=[query_text], n_results=n_results)

    hits = []
    docs = result.get("documents", [[]])[0]
    metas = result.get("metadatas", [[]])[0]
    dists = result.get("distances", [[]])[0]
    for doc, meta, dist in zip(docs, metas, dists):
        hits.append({"text": doc, "path": meta.get("path"), "chunk_index": meta.get("chunk_index"), "distance": dist})
    return hits


def collection_stats(name: str) -> int:
    """컬렉션에 저장된 청크(문서) 개수를 반환."""
    client = _get_client()
    try:
        collection = client.get_collection(name=name, embedding_function=_get_embedding_fn())
        return collection.count()
    except Exception:  # noqa: BLE001
        return 0


def list_collections() -> list[str]:
    client = _get_client()
    return [c.name for c in client.list_collections()]
