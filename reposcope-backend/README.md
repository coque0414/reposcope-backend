# RepoScope Backend

GitHub 저장소 URL을 입력받아 파일을 수집 → 청킹 → 임베딩 → ChromaDB에 저장하고,
Claude API의 **Tool Use**를 이용해 사용자와 대화하며 코드베이스를 설명해주는 FastAPI 기반 RAG 에이전트 서버입니다.

## 1. 아키텍처 개요

```
POST /api/repos/index
  GitHub REST API (github_client.py)
    → 파일 목록/내용 수집 (바이너리·node_modules·.env 등 제외)
  → 청킹 (chunker.py, 파일 단위 + ~500토큰 재분할)
  → 임베딩 + ChromaDB 저장 (vector_store.py)
  → 원본 파일 전체를 로컬 JSON에 저장 (repo_store.py) — Tool Use 응답용

POST /api/chat
  ChromaDB 벡터 검색으로 관련 코드 청크 조회 (1차 RAG)
  → Claude API 호출 (claude_agent.py, system prompt에 RAG 컨텍스트 주입)
  → Claude가 필요 시 tool_use로 search_code / get_file_content 호출
  → 도구 실행 결과를 다시 Claude에 전달 → 최종 답변 생성
```

### 임베딩 관련 참고사항
Anthropic API는 별도의 임베딩(embedding) 엔드포인트를 제공하지 않습니다.
따라서 이 프로젝트는 ChromaDB에 내장된 `SentenceTransformerEmbeddingFunction`
(`all-MiniLM-L6-v2`, 로컬에서 무료로 동작하는 모델)을 사용해 임베딩을 생성합니다.
**최초 인덱싱 시 이 모델이 자동으로 다운로드**되므로 인터넷 연결이 필요합니다.

## 2. 프로젝트 구조

```
reposcope-backend/
├── app/
│   ├── main.py            # FastAPI 앱 엔트리포인트, 라우터 등록
│   ├── config.py           # .env 기반 설정(Settings)
│   ├── logging_config.py   # 공통 로깅 설정
│   ├── models.py            # 요청/응답 Pydantic 스키마
│   ├── github_client.py    # GitHub REST API 호출 (파일 수집, rate limit 처리)
│   ├── chunker.py           # 파일 단위 + 토큰 기준 청킹
│   ├── vector_store.py     # ChromaDB 임베딩 저장/검색 래퍼
│   ├── repo_store.py        # 원본 파일 저장 + 인덱싱 레지스트리(메타데이터) 관리
│   ├── claude_agent.py     # Claude Tool Use 대화 루프 (search_code, get_file_content)
│   └── routers/
│       ├── repos.py         # POST /api/repos/index, GET /api/repos
│       └── chat.py          # POST /api/chat
├── data/raw/                # (자동 생성) 저장소별 원본 파일 JSON + 레지스트리
├── chroma_db/                # (자동 생성) ChromaDB persist 디렉토리
├── requirements.txt
├── .env.example
└── README.md
```

## 3. 실행 방법

### 3.1 사전 준비
- Python 3.11 이상
- GitHub Personal Access Token (public repo만 쓸 경우 없어도 되지만, 없으면 GitHub API rate limit이 60회/시간으로 매우 낮아짐 — https://github.com/settings/tokens 에서 발급)
- Anthropic API Key — https://console.anthropic.com

### 3.2 설치

```bash
cd reposcope-backend
python3 -m venv .venv
source .venv/bin/activate      # Windows는 .venv\Scripts\activate
pip install -r requirements.txt
```

### 3.3 환경변수 설정

```bash
cp .env.example .env
```

`.env` 파일을 열어 아래 값을 채워넣으세요.

| 변수명 | 필수 | 설명 |
|---|---|---|
| `GITHUB_TOKEN` | 권장 | GitHub Personal Access Token. 없으면 API 요청이 60회/시간으로 제한됨 |
| `ANTHROPIC_API_KEY` | **필수** | Claude API 키 |
| `CLAUDE_MODEL` | 아니오 | 사용할 Claude 모델명 (기본값: `claude-sonnet-4-6`) |
| `CHROMA_PERSIST_DIR` | 아니오 | ChromaDB 저장 경로 (기본값: `./chroma_db`) |
| `RAW_STORE_DIR` | 아니오 | 원본 파일 저장 경로 (기본값: `./data/raw`) |
| `CHUNK_MAX_TOKENS` | 아니오 | 청크 하나의 최대 토큰 수 (기본값: `500`) |
| `MAX_FILES_PER_REPO` | 아니오 | 저장소당 최대 인덱싱 파일 수 (기본값: `300`) |
| `MAX_FILE_SIZE_BYTES` | 아니오 | 파일 하나당 최대 읽기 바이트 수 (기본값: `200000`) |

### 3.4 서버 실행

```bash
uvicorn app.main:app --reload --port 8000
```

실행 후 브라우저에서 `http://localhost:8000/docs`로 접속하면 Swagger UI로 바로 테스트해볼 수 있습니다.

## 4. API 명세

### 4.1 `POST /api/repos/index` — 저장소 인덱싱

**Request**
```json
{
  "repo_url": "https://github.com/owner/repo"
}
```

**Response 200**
```json
{
  "repo_name": "owner__repo",
  "owner": "owner",
  "repo": "repo",
  "indexed_files": 87,
  "indexed_chunks": 312,
  "skipped_files": 0,
  "message": "'owner/repo' 인덱싱이 완료되었습니다."
}
```

**에러 응답**
| status | 상황 |
|---|---|
| 400 | `repo_url` 형식이 잘못됨 |
| 404 | 저장소가 없거나 인덱싱할 텍스트 파일이 없음 |
| 429 | GitHub API rate limit 도달 |
| 502 | GitHub API 통신 오류 |
| 500 | 임베딩/ChromaDB 저장 실패, 원본 파일 저장 실패 |

### 4.2 `GET /api/repos` — 인덱싱된 저장소 목록

**Response 200**
```json
{
  "repos": [
    {
      "repo_name": "owner__repo",
      "owner": "owner",
      "repo": "repo",
      "file_count": 87,
      "chunk_count": 312,
      "indexed_at": "2026-07-18T10:00:00+00:00"
    }
  ]
}
```

### 4.3 `POST /api/chat` — 코드베이스와 대화

**Request**
```json
{
  "repo_name": "owner__repo",
  "message": "이 프로젝트의 인증 로직은 어디에 있어?"
}
```

**Response 200**
```json
{
  "repo_name": "owner__repo",
  "answer": "인증 로직은 app/auth/middleware.py의 verify_token 함수에 구현되어 있습니다...",
  "tool_calls": [
    { "tool_name": "search_code", "tool_input": { "keyword": "verify_token" } },
    { "tool_name": "get_file_content", "tool_input": { "path": "app/auth/middleware.py" } }
  ],
  "retrieved_chunks": 5
}
```

`tool_calls`는 Claude가 답변을 생성하는 과정에서 실제로 호출한 도구 이력입니다(디버깅/투명성 목적).

**에러 응답**
| status | 상황 |
|---|---|
| 404 | `repo_name`이 인덱싱되어 있지 않음 |
| 500 | Claude API 인증 실패 (`ANTHROPIC_API_KEY` 확인 필요) |
| 502 | Claude API 호출/연결 실패 |

### 4.4 `GET /health` — 헬스체크
```json
{ "status": "ok" }
```

## 5. Tool Use로 제공되는 도구

| 도구 | 설명 |
|---|---|
| `search_code(keyword)` | 저장소 내 모든 파일에서 키워드가 포함된 줄을 `path:line: 내용` 형식으로 최대 30건 검색 |
| `get_file_content(path)` | 특정 파일의 전체 내용을 반환. 경로가 정확하지 않으면 유사 경로 후보를 제시 |

두 도구 모두 GitHub API를 다시 호출하지 않고, 인덱싱 시 `data/raw/`에 저장해둔 원본 파일을 사용합니다.

## 6. 알려진 제한사항

- 하나의 저장소를 다시 인덱싱하면 기존 ChromaDB 컬렉션과 원본 파일이 덮어써집니다(최신 상태 유지 목적).
- `MAX_FILES_PER_REPO`를 초과하는 대형 저장소는 앞부분 파일만 인덱싱됩니다(시간/비용 보호 목적). 필요 시 `.env`에서 늘릴 수 있습니다.
- GitHub API의 git tree 응답이 매우 큰 저장소에서 `truncated: true`로 잘리는 경우 일부 파일이 누락될 수 있으며, 이 경우 로그에 경고가 남습니다.
- 인메모리 대화 히스토리를 유지하지 않는 **단발성 질의응답** 구조입니다(요청마다 새 대화). 멀티턴 히스토리가 필요하면 `ChatRequest`에 히스토리 필드를 추가하고 `claude_agent.run_chat`을 확장하면 됩니다.
