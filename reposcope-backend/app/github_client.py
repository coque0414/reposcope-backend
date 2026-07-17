"""
github_client.py
-----------------
GitHub REST API를 직접 호출(requests)해서 저장소의 파일 목록과 내용을 가져오는 모듈.
- 저장소의 기본 브랜치를 확인하고, git tree API로 전체 파일 목록을 재귀적으로 받아온다.
- 바이너리/불필요 파일(node_modules, .env, 이미지 등)은 제외한다.
- 텍스트 파일 내용은 contents API를 통해 base64로 받아 디코딩한다.
- GitHub API의 rate limit(403 + X-RateLimit-Remaining: 0)을 감지해서 명확한 예외로 변환한다.
"""

import base64
import logging
from dataclasses import dataclass

import requests

from app.config import get_settings

logger = logging.getLogger(__name__)

GITHUB_API_BASE = "https://api.github.com"

# 텍스트로 취급해서 인덱싱할 확장자 화이트리스트
TEXT_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".kt", ".go", ".rs",
    ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".m",
    ".scala", ".sh", ".bash", ".sql", ".html", ".css", ".scss",
    ".md", ".mdx", ".rst", ".txt", ".json", ".yaml", ".yml", ".toml",
    ".ini", ".cfg", ".env.example", ".dockerfile", ".graphql", ".proto",
}

# 경로에 아래 문자열 중 하나라도 포함되면 제외 (디렉토리/파일 이름 기준)
EXCLUDE_PATTERNS = (
    "node_modules/", ".git/", "dist/", "build/", ".venv/", "venv/",
    "__pycache__/", ".next/", ".cache/", "vendor/", "coverage/",
    ".env", ".lock", "package-lock.json", "yarn.lock", "poetry.lock",
    ".min.js", ".min.css", ".png", ".jpg", ".jpeg", ".gif", ".ico",
    ".svg", ".woff", ".ttf", ".eot", ".pdf", ".zip", ".tar", ".gz",
    ".mp4", ".mp3", ".exe", ".dll", ".so", ".class", ".jar", ".bin",
)


class GitHubAPIError(Exception):
    """GitHub API 호출 관련 오류(rate limit, 404, 인증 실패 등)를 표현하는 커스텀 예외."""


class GitHubRateLimitError(GitHubAPIError):
    """GitHub API rate limit(요청 제한)에 걸렸을 때 발생시키는 예외."""


@dataclass
class RepoFile:
    path: str
    content: str


def _headers() -> dict:
    settings = get_settings()
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return headers


def parse_repo_url(repo_url: str) -> tuple[str, str]:
    """https://github.com/owner/repo(.git) 형태의 URL에서 owner, repo를 뽑아낸다."""
    cleaned = repo_url.strip().rstrip("/")
    if cleaned.endswith(".git"):
        cleaned = cleaned[: -len(".git")]
    parts = cleaned.split("/")
    if len(parts) < 2:
        raise ValueError(f"올바르지 않은 GitHub repo URL입니다: {repo_url}")
    owner, repo = parts[-2], parts[-1]
    if not owner or not repo:
        raise ValueError(f"올바르지 않은 GitHub repo URL입니다: {repo_url}")
    return owner, repo


def _request(url: str, params: dict | None = None) -> requests.Response:
    """공통 GET 요청 래퍼. rate limit / 404 등을 감지해서 예외로 변환한다."""
    resp = requests.get(url, headers=_headers(), params=params, timeout=15)

    if resp.status_code == 403 and resp.headers.get("X-RateLimit-Remaining") == "0":
        reset = resp.headers.get("X-RateLimit-Reset", "알 수 없음")
        logger.warning("GitHub API rate limit 도달. reset epoch=%s", reset)
        raise GitHubRateLimitError(
            "GitHub API 요청 한도를 초과했습니다. GITHUB_TOKEN을 설정했는지 확인하거나 "
            f"잠시 후 다시 시도해주세요. (reset epoch: {reset})"
        )

    if resp.status_code == 404:
        raise GitHubAPIError(f"GitHub 리소스를 찾을 수 없습니다: {url}")

    if not resp.ok:
        logger.error("GitHub API 오류 status=%s body=%s", resp.status_code, resp.text[:300])
        raise GitHubAPIError(f"GitHub API 호출 실패 (status={resp.status_code}): {resp.text[:200]}")

    return resp


def get_default_branch(owner: str, repo: str) -> str:
    """저장소의 기본 브랜치명(main/master 등)을 조회한다."""
    resp = _request(f"{GITHUB_API_BASE}/repos/{owner}/{repo}")
    return resp.json()["default_branch"]


def _should_include(path: str) -> bool:
    lower = path.lower()
    if any(pattern in lower for pattern in EXCLUDE_PATTERNS):
        return False
    # 확장자 화이트리스트 검사 (확장자가 없는 파일 중 흔한 텍스트 파일은 예외 허용)
    allowed_no_ext = {"dockerfile", "makefile", "readme", "license"}
    name = lower.rsplit("/", 1)[-1]
    if "." not in name:
        return name in allowed_no_ext
    ext = "." + name.rsplit(".", 1)[-1]
    return ext in TEXT_EXTENSIONS


def list_text_files(owner: str, repo: str, branch: str) -> list[str]:
    """git tree API로 저장소 전체 파일 목록을 재귀 조회하고, 텍스트 파일 경로만 필터링해서 반환."""
    resp = _request(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/trees/{branch}", params={"recursive": "1"})
    tree = resp.json().get("tree", [])

    if resp.json().get("truncated"):
        logger.warning("저장소 트리가 매우 커서 GitHub API 응답이 잘렸습니다(truncated). 일부 파일이 누락될 수 있습니다.")

    files = [item["path"] for item in tree if item.get("type") == "blob"]
    return [f for f in files if _should_include(f)]


def fetch_file_content(owner: str, repo: str, path: str, branch: str, max_size_bytes: int) -> str | None:
    """개별 파일의 내용을 contents API로 가져와 디코딩한다. 실패 시 None을 반환(개별 파일 실패가 전체를 막지 않도록)."""
    try:
        resp = _request(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/contents/{path}", params={"ref": branch})
        data = resp.json()

        if isinstance(data, list):
            # 디렉토리 경로가 잘못 들어온 경우 등 - 스킵
            return None

        if data.get("encoding") != "base64" or "content" not in data:
            logger.info("지원하지 않는 인코딩이라 스킵: %s", path)
            return None

        raw_bytes = base64.b64decode(data["content"])
        if len(raw_bytes) > max_size_bytes:
            raw_bytes = raw_bytes[:max_size_bytes]
            logger.info("파일이 너무 커서 %d바이트로 잘라서 저장: %s", max_size_bytes, path)

        try:
            return raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            logger.info("UTF-8로 디코딩할 수 없어 바이너리로 간주하고 스킵: %s", path)
            return None

    except GitHubRateLimitError:
        raise  # rate limit은 상위로 전파해서 인덱싱 자체를 중단시킴
    except GitHubAPIError as exc:
        logger.warning("파일 내용을 가져오지 못해 스킵: %s (%s)", path, exc)
        return None


def fetch_repo_files(owner: str, repo: str, max_files: int, max_file_size_bytes: int) -> list[RepoFile]:
    """저장소의 텍스트 파일들을 목록화하고 내용을 모두 가져와 RepoFile 리스트로 반환한다."""
    branch = get_default_branch(owner, repo)
    paths = list_text_files(owner, repo, branch)

    if len(paths) > max_files:
        logger.warning("파일 수(%d)가 제한(%d)을 초과해 앞에서부터 %d개만 인덱싱합니다.", len(paths), max_files, max_files)
        paths = paths[:max_files]

    results: list[RepoFile] = []
    for path in paths:
        content = fetch_file_content(owner, repo, path, branch, max_file_size_bytes)
        if content is not None and content.strip():
            results.append(RepoFile(path=path, content=content))

    return results
