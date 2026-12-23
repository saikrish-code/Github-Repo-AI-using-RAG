# RepoSage

Ask a public GitHub repository a question and get an answer that cites the files and lines it came from.

[Live demo](https://reposage-web-delta.vercel.app) · [Architecture](docs/architecture.md) · [Development](docs/development.md) · [Deployment](docs/deployment.md)

![An answer about authentication in the Cite repository, with linked line references and a source list](docs/images/answer.jpg)

Sign in to the demo with the prefilled account, paste a repository URL and ask. The demo keeps its database in temporary storage, so indexed repositories disappear when the server restarts. Add the URL again if yours is gone.

## What it does

- Indexes any public GitHub repository from its URL
- Finds relevant code by combining keyword and vector rankings
- Streams an answer from the LLM provider you choose
- Links every citation to the exact lines on GitHub
- Shows the matching code sections when no LLM is configured or the provider fails

## Run it locally

You need Python 3.12, Node 20 or newer, and an API key for one LLM provider. The defaults use SQLite and in-process indexing, so no other services are required.

1. Create `backend/.env` with a provider key. Groq has a free tier:

   ```ini
   LLM_PROVIDER=groq
   GROQ_API_KEY=gsk_...
   ```

2. Start the API on port 8000:

   ```bash
   cd backend
   pip install -r requirements.txt
   uvicorn app.main:app --port 8000
   ```

3. In a second terminal, start the web app:

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

Open http://localhost:3000. The API reference is at http://localhost:8000/docs.

### With Docker

Compose also starts PostgreSQL, Redis, Qdrant and a Celery worker.

```bash
cp .env.example .env    # then set JWT_SECRET and one provider key
docker compose up --build
```

The web app is at http://localhost:3002 and the API at http://localhost:8002.

## Choose an LLM

Set one of these in `backend/.env`, or in the root `.env` for Docker. If several are set, `LLM_PROVIDER` goes first and the others are tried when it fails before answering.

| Provider | Variables |
| :--- | :--- |
| Groq | `GROQ_API_KEY`, `GROQ_MODEL` |
| Google Gemini | `GEMINI_API_KEY`, `GEMINI_MODEL` |
| OpenRouter | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` |
| DeepSeek | `DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL` |
| OpenAI | `OPENAI_API_KEY`, `OPENAI_MODEL` |
| Ollama | `LLM_PROVIDER=ollama`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL` |
| Any OpenAI-compatible API | `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` |

## How it works

1. **Download.** The indexer makes a shallow clone, or downloads the GitHub archive when `git` is not available.
2. **Split.** Files are cut where a function or class starts, found with a regular expression. Long sections are split into overlapping pieces of up to 220 lines.
3. **Search.** A question is ranked two ways: by keywords, with rarer words and matches in the path or symbol name counting more, and by vector similarity. Reciprocal rank fusion merges the two lists.
4. **Answer.** The top sections, up to 8 within a 12,000 character limit, go to the LLM with instructions to use only that code. The answer streams back over server-sent events.

Vectors are 64-dimensional hashed word counts computed locally, not embeddings from a trained model. They need no API key, but they match words rather than meaning.

| Part | Built with |
| :--- | :--- |
| Web app | Next.js 15, React 19 |
| API | FastAPI, SQLAlchemy 2 |
| Storage | SQLite locally, PostgreSQL in Docker |
| Vector search | Qdrant in Docker, in memory otherwise |
| Background indexing | Celery and Redis in Docker, in process otherwise |

## API

All routes start with `/api/v1`. Everything except register and login needs an `Authorization: Bearer <token>` header.

| Method | Route | Purpose |
| :--- | :--- | :--- |
| POST | `/auth/register` | Create an account and return a token |
| POST | `/auth/login` | Return a token |
| GET | `/auth/me` | Current user |
| GET | `/repositories` | List your repositories |
| POST | `/repositories` | Add a repository and index it |
| GET | `/repositories/{id}` | Status and statistics |
| DELETE | `/repositories/{id}` | Remove a repository |
| POST | `/repositories/{id}/index` | Index again |
| GET | `/repositories/{id}/search?q=` | Ranked code sections as JSON |
| POST | `/repositories/{id}/chat` | Streamed answer with citations |

## Retrieval quality

Retrieval was weak when last measured: the right section was in the top 10 for 10% of questions. The test used 50 generated questions about `expressjs/express` and `psf/requests`.

| Setup | Hit rate at 10 | MRR | nDCG at 10 | P95 latency |
| :--- | ---: | ---: | ---: | ---: |
| Combined, split at symbols | 10% | 0.052 | 0.070 | 81 ms |
| Vector only, split at symbols | 8% | 0.042 | 0.060 | 53 ms |
| Keyword only, split at symbols | 16% | 0.049 | 0.092 | 30 ms |
| Combined, fixed 50-line pieces | 6% | 0.027 | 0.054 | 84 ms |

These numbers predate the current keyword ranking and have not been measured again. A hit means the right file and either overlapping lines or the same symbol. With 50 questions, one question moves the hit rate by 2 points. The script and raw results are in [backend/eval](backend/eval).

## Limitations

- Public GitHub repositories only
- Only the latest commit of one branch is indexed, so questions about history are not possible
- Links point to the branch, so line numbers can drift if the repository changes after indexing
- Files over 1 MB are skipped, while lockfiles are indexed and can crowd out better matches
- Each question is answered on its own, without earlier messages as context

## Tests

```bash
cd backend
python -m pytest tests
```
