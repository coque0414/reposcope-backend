"""
chunker.py
----------
파일 내용을 청크(chunk) 단위로 쪼개는 모듈.
1차로 "파일 단위"를 기본 청크로 삼되, 파일이 너무 길면 지정된 토큰 수(기본 500)를
넘지 않도록 줄(line) 경계를 기준으로 재분할한다.

토큰 카운팅은 tiktoken(cl100k_base)을 사용하고, 설치/로딩에 실패하면
"글자 수 / 4 ≈ 토큰 수"로 근사하는 방식으로 자동 폴백한다.
"""

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

try:
    import tiktoken

    _ENCODER = tiktoken.get_encoding("cl100k_base")
except Exception as exc:  # noqa: BLE001 - 인코더 로딩 실패는 폴백으로 처리
    logger.warning("tiktoken 인코더를 로드하지 못해 근사 토큰 계산으로 폴백합니다: %s", exc)
    _ENCODER = None


def count_tokens(text: str) -> int:
    """텍스트의 토큰 수를 계산(가능하면 tiktoken, 아니면 근사치)."""
    if _ENCODER is not None:
        return len(_ENCODER.encode(text, disallowed_special=()))
    # 대략 영문 4글자 = 1토큰 근사
    return max(1, len(text) // 4)


@dataclass
class Chunk:
    path: str
    chunk_index: int
    text: str
    token_count: int


def chunk_file(path: str, content: str, max_tokens: int) -> list[Chunk]:
    """
    파일 하나를 청크 리스트로 변환한다.
    - 파일 전체가 max_tokens 이하면 청크 1개로 유지 (파일 단위 청킹).
    - 초과하면 줄 단위로 누적하다가 max_tokens를 넘기기 직전에 새 청크로 분리한다.
    """
    lines = content.splitlines(keepends=True)
    if not lines:
        return []

    chunks: list[Chunk] = []
    buffer: list[str] = []
    buffer_tokens = 0
    chunk_index = 0

    def flush():
        nonlocal buffer, buffer_tokens, chunk_index
        if not buffer:
            return
        text = "".join(buffer)
        chunks.append(Chunk(path=path, chunk_index=chunk_index, text=text, token_count=buffer_tokens))
        chunk_index += 1
        buffer = []
        buffer_tokens = 0

    for line in lines:
        line_tokens = count_tokens(line)

        # 한 줄 자체가 max_tokens보다 긴 극단적인 경우(긴 minified 라인 등) 강제로 분리
        if line_tokens > max_tokens:
            flush()
            chunks.append(Chunk(path=path, chunk_index=chunk_index, text=line, token_count=line_tokens))
            chunk_index += 1
            continue

        if buffer_tokens + line_tokens > max_tokens:
            flush()

        buffer.append(line)
        buffer_tokens += line_tokens

    flush()
    return chunks


def chunk_files(files: dict[str, str], max_tokens: int) -> list[Chunk]:
    """{경로: 내용} 딕셔너리를 받아 전체 청크 리스트로 변환."""
    all_chunks: list[Chunk] = []
    for path, content in files.items():
        try:
            all_chunks.extend(chunk_file(path, content, max_tokens))
        except Exception as exc:  # noqa: BLE001 - 파일 하나의 청킹 실패가 전체를 막지 않도록
            logger.error("청킹 실패, 해당 파일 스킵: %s (%s)", path, exc)
    return all_chunks
