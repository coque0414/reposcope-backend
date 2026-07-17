"""
routers/chat.py
----------------
POST /api/chat 라우터.
ChromaDB에서 관련 코드 청크를 검색(RAG)한 뒤, Claude API에 Tool Use 기능을 넣어
호출해서 사용자의 코드베이스 질문에 답변한다. 실제 로직은 app.claude_agent에 있다.
"""

import logging

import anthropic
from fastapi import APIRouter, HTTPException

from app.models import ChatRequest, ChatResponse
from app import claude_agent

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("", response_model=ChatResponse)
def chat(payload: ChatRequest) -> ChatResponse:
    try:
        answer, tool_calls, retrieved_chunks = claude_agent.run_chat(
            repo_name=payload.repo_name, user_message=payload.message
        )
    except ValueError as exc:
        # 저장소 미인덱싱 등 사용자 입력 문제
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except anthropic.AuthenticationError as exc:
        logger.error("Claude API 인증 실패: %s", exc)
        raise HTTPException(status_code=500, detail="Claude API 인증에 실패했습니다. ANTHROPIC_API_KEY를 확인해주세요.") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return ChatResponse(
        repo_name=payload.repo_name,
        answer=answer,
        tool_calls=tool_calls,
        retrieved_chunks=retrieved_chunks,
    )
