"""
claude_agent.py
----------------
ChromaDB에서 검색한 RAG 컨텍스트를 시스템 프롬프트에 넣고,
Claude API의 Tool Use(함수 호출) 기능을 이용해 사용자와 대화하며
코드베이스를 설명해주는 에이전트 로직.

제공 도구:
- search_code(keyword): 저장소 내에서 특정 키워드가 포함된 파일/라인을 검색
- get_file_content(path): 특정 파일의 전체 내용을 반환

동작 흐름:
1. 사용자 질문으로 ChromaDB 벡터 검색을 수행해 관련 청크를 가져온다. (1차 RAG 컨텍스트)
2. 그 컨텍스트 + 도구 목록을 시스템 프롬프트에 넣어 Claude를 호출한다.
3. Claude가 tool_use 블록을 반환하면, 실제로 해당 도구를 로컬에서 실행하고
   결과를 tool_result로 다시 넣어 Claude를 재호출한다. (필요한 만큼 반복)
4. 최종 텍스트 응답과, 중간에 호출된 도구 이력을 함께 반환한다.
"""

import logging

import anthropic

from app.config import get_settings
from app.models import ToolCallLog
from app import repo_store, vector_store

logger = logging.getLogger(__name__)

MAX_TOOL_ITERATIONS = 5  # 무한 루프 방지용 안전장치

TOOLS = [
    {
        "name": "search_code",
        "description": (
            "저장소 내의 모든 파일에서 특정 키워드(함수명, 변수명, 문자열 등)가 포함된 "
            "파일 경로와 해당 줄 번호, 줄 내용을 검색한다. 어떤 파일에 특정 코드가 있는지 "
            "모를 때 사용한다."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "검색할 키워드 (대소문자 구분 없음)"}
            },
            "required": ["keyword"],
        },
    },
    {
        "name": "get_file_content",
        "description": "저장소 내 특정 파일의 전체 내용을 반환한다. 파일 경로를 정확히 알고 있을 때 사용한다.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "저장소 루트 기준 파일 경로 (예: app/main.py)"}
            },
            "required": ["path"],
        },
    },
]


def _tool_search_code(repo_name: str, keyword: str, max_matches: int = 30) -> str:
    """저장소의 모든 원본 파일에서 키워드가 포함된 줄을 찾아 텍스트로 정리해서 반환."""
    files = repo_store.load_raw_files(repo_name)
    keyword_lower = keyword.lower()
    matches: list[str] = []

    for path, content in files.items():
        for line_no, line in enumerate(content.splitlines(), start=1):
            if keyword_lower in line.lower():
                matches.append(f"{path}:{line_no}: {line.strip()}")
                if len(matches) >= max_matches:
                    break
        if len(matches) >= max_matches:
            break

    if not matches:
        return f"'{keyword}'를 포함하는 코드를 찾지 못했습니다."

    header = f"'{keyword}' 검색 결과 (최대 {max_matches}건 표시, 총 {len(matches)}건):\n"
    return header + "\n".join(matches)


def _tool_get_file_content(repo_name: str, path: str) -> str:
    files = repo_store.load_raw_files(repo_name)
    if path not in files:
        # 정확히 일치하지 않으면 유사 경로를 후보로 제시
        candidates = [p for p in files if path.lower() in p.lower()]
        if candidates:
            return f"'{path}' 파일을 정확히 찾지 못했습니다. 혹시 이 파일들을 찾으시나요?\n" + "\n".join(candidates[:10])
        return f"'{path}' 파일을 저장소에서 찾을 수 없습니다."
    return files[path]


def _execute_tool(repo_name: str, tool_name: str, tool_input: dict) -> str:
    try:
        if tool_name == "search_code":
            return _tool_search_code(repo_name, tool_input.get("keyword", ""))
        if tool_name == "get_file_content":
            return _tool_get_file_content(repo_name, tool_input.get("path", ""))
        return f"알 수 없는 도구입니다: {tool_name}"
    except FileNotFoundError as exc:
        logger.error("도구 실행 실패(원본 파일 없음): %s", exc)
        return f"도구 실행 중 오류: {exc}"
    except Exception as exc:  # noqa: BLE001
        logger.exception("도구 실행 중 예상치 못한 오류: tool=%s", tool_name)
        return f"도구 실행 중 예상치 못한 오류가 발생했습니다: {exc}"


def _build_system_prompt(repo_name: str, rag_context: list[dict]) -> str:
    context_text = "\n\n".join(
        f"### {hit['path']} (chunk #{hit['chunk_index']})\n```\n{hit['text']}\n```" for hit in rag_context
    )
    if not context_text:
        context_text = "(관련 청크를 찾지 못했습니다)"

    return f"""당신은 GitHub 저장소 '{repo_name}'의 코드베이스를 설명해주는 시니어 개발자 어시스턴트입니다.

아래는 사용자의 질문과 벡터 검색(RAG)으로 찾은 관련 코드 조각들입니다. 이 컨텍스트를 우선 참고해서 답변하세요.
컨텍스트만으로 부족하면 search_code, get_file_content 도구를 사용해 저장소의 다른 부분을 직접 조회한 뒤 답변하세요.
확실하지 않은 내용을 추측해서 단정적으로 말하지 말고, 근거가 된 파일 경로를 답변에 함께 언급하세요.

[벡터 검색으로 찾은 관련 코드 컨텍스트]
{context_text}
"""


def run_chat(repo_name: str, user_message: str) -> tuple[str, list[ToolCallLog], int]:
    """
    RAG + Tool Use 대화 흐름을 실행하고 (최종 답변, 도구 호출 이력, 검색된 청크 수)를 반환한다.
    """
    settings = get_settings()
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    # 1) 저장소 등록 여부 확인
    entry = repo_store.get_registry_entry(repo_name)
    if entry is None:
        raise ValueError(f"'{repo_name}' 저장소가 인덱싱되어 있지 않습니다. 먼저 /api/repos/index를 호출해주세요.")

    collection_name = vector_store.collection_name_for(entry["owner"], entry["repo"])

    # 2) 1차 RAG 검색
    try:
        rag_hits = vector_store.query(collection_name, user_message, n_results=5)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc

    system_prompt = _build_system_prompt(repo_name, rag_hits)
    messages: list[dict] = [{"role": "user", "content": user_message}]
    tool_call_log: list[ToolCallLog] = []

    for _ in range(MAX_TOOL_ITERATIONS):
        try:
            response = client.messages.create(
                model=settings.claude_model,
                max_tokens=2000,
                system=system_prompt,
                tools=TOOLS,
                messages=messages,
            )
        except anthropic.APIStatusError as exc:
            logger.error("Claude API 호출 실패: status=%s message=%s", exc.status_code, exc.message)
            raise RuntimeError(f"Claude API 호출에 실패했습니다: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            logger.error("Claude API 연결 실패: %s", exc)
            raise RuntimeError("Claude API 서버에 연결할 수 없습니다. 네트워크 상태를 확인해주세요.") from exc

        if response.stop_reason != "tool_use":
            # 도구 호출 없이 최종 답변이 온 경우 -> 텍스트만 추출해서 종료
            final_text = "".join(block.text for block in response.content if block.type == "text")
            return final_text, tool_call_log, len(rag_hits)

        # tool_use 블록들을 모두 실행하고 결과를 messages에 이어붙인다
        messages.append({"role": "assistant", "content": response.content})

        tool_results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            logger.info("Claude 도구 호출: name=%s input=%s", block.name, block.input)
            tool_call_log.append(ToolCallLog(tool_name=block.name, tool_input=block.input))
            result_text = _execute_tool(repo_name, block.name, block.input)
            tool_results.append({"type": "tool_result", "tool_use_id": block.id, "content": result_text})

        messages.append({"role": "user", "content": tool_results})

    logger.warning("도구 호출 반복 횟수(%d)를 초과해 대화를 종료합니다.", MAX_TOOL_ITERATIONS)
    return "죄송합니다. 도구 호출이 너무 많이 반복되어 답변을 완성하지 못했습니다. 질문을 조금 더 구체적으로 나눠서 다시 시도해주세요.", tool_call_log, len(rag_hits)
