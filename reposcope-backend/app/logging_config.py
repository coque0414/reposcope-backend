"""
logging_config.py
------------------
앱 전체에서 공통으로 사용할 로거 설정.
- GitHub API rate limit, 임베딩 실패 등 주요 이벤트를 어디서든 같은 포맷으로 로깅하기 위해
  setup_logging()을 main.py의 앱 시작 시점에 한 번 호출한다.
"""

import logging
import sys


def setup_logging(level: int = logging.INFO) -> None:
    """루트 로거를 표준 출력으로 포맷팅해서 설정한다."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    # 너무 시끄러운 서드파티 라이브러리 로그는 레벨을 낮춰서 조용히 함
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("chromadb").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
