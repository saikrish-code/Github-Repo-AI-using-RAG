# Architecture

```mermaid
flowchart LR
  UI[Next.js web app] --> API[FastAPI /api/v1]
  API --> DB[(PostgreSQL or SQLite)]
  API --> Q[(Qdrant, optional)]
  API --> R[(Redis, optional)]
  R --> W[Celery worker]
  W --> GH[GitHub]
  W --> DB
  W --> Q
  API --> LLM[LLM provider]
```

Redis and Qdrant are optional. Without Redis the API indexes in its own process. Without Qdrant it compares vectors in memory. On Vercel indexing always runs inside the request, because background work does not outlive the response.

## Data model

```mermaid
erDiagram
  USERS ||--o{ REPOSITORIES : owns
  REPOSITORIES ||--o{ CODE_CHUNKS : contains
```

A code chunk stores its branch, path, language, symbol, line range, imports, exports, commit hash and text. Qdrant holds the vector with the repository id, path, line range and symbol. Chat messages are not stored.

## Search

`hybrid_search` in `backend/app/services.py` builds two rankings:

- **Keywords:** inverse document frequency times the log of the term count, plus a bonus when the term appears in the path or symbol name. This runs in Python over all chunks of the repository, not in the database.
- **Vectors:** cosine similarity of 64-dimensional hashed word counts.

Each list adds `1 / (60 + rank)` to a chunk's score, and the highest totals win.

## Chat stream

`POST /repositories/{id}/chat` returns server-sent events: one `citations` event, then `token` events, then `done`. A number like `[2]` in the answer refers to the second citation.
