import json, logging, os, re
from contextlib import asynccontextmanager
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from .core import settings
from .db import Base, engine, get_db
from .indexer import index
from .models import Repository, User
from .schemas import ChatRequest, LoginRequest, RegisterRequest, RepoCreate, RepoOut, SearchResult, TokenResponse
from .security import create_token, current_user, hash_password, verify_password
from .services import hybrid_search, VectorStore
from qdrant_client.models import Filter, FieldCondition, MatchValue
from .worker import index_repository

# Fixed id so a demo token stays valid across serverless instances that each have their own SQLite file.
DEMO_USER_ID = "00000000-0000-4000-8000-000000000001"

def _init_db():
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        if not db.scalar(select(User).where(User.email == "demo@example.com")):
            db.add(User(id=DEMO_USER_ID, email="demo@example.com", password_hash=hash_password("demopassword123")))
            db.commit()

_init_db()

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        if not db.scalar(select(User).where(User.email == "demo@example.com")):
            demo_user = User(id=DEMO_USER_ID, email="demo@example.com", password_hash=hash_password("demopassword123"))
            db.add(demo_user)
            db.commit()
    yield
app = FastAPI(title="RepoSage API", version="1.0.0", lifespan=lifespan, openapi_url="/api/v1/openapi.json", docs_url="/docs")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

def get_llm_configs() -> list[dict]:
    """Return every configured provider, the explicitly chosen one first, so chat can fall back."""
    cfg = settings()
    provider = (cfg.llm_provider or "auto").lower().strip()

    openrouter_key = (cfg.openrouter_api_key or "").strip()
    openai_key = (cfg.openai_api_key or "").strip()
    gemini_key = (cfg.gemini_api_key or "").strip()
    groq_key = (cfg.groq_api_key or "").strip()
    deepseek_key = (cfg.deepseek_api_key or "").strip()
    generic_key = (cfg.llm_api_key or "").strip()
    base_url_val = (cfg.llm_base_url or "").strip()

    is_gemini_key = lambda k: k.startswith("AIzaSy") or k.startswith("AQ.")
    # LLM_MODEL overrides the model only for the explicitly selected provider; fallbacks use their own defaults.
    def model_for(name: str, default: str) -> str:
        return (cfg.llm_model or default) if provider in (name, "auto", "custom") else default

    configs: dict[str, dict] = {}

    key = groq_key or next((k for k in (openai_key, generic_key) if k.startswith("gsk_")), "")
    if key:
        configs["groq"] = {"name": "Groq", "api_key": key, "base_url": "https://api.groq.com/openai/v1", "model": model_for("groq", cfg.groq_model or "openai/gpt-oss-20b"), "headers": {}}

    key = gemini_key or next((k for k in (openai_key, generic_key) if is_gemini_key(k)), "")
    if key:
        model = model_for("gemini", cfg.gemini_model or "gemini-flash-latest")
        endpoint = base_url_val if "generativelanguage" in base_url_val else "https://generativelanguage.googleapis.com/v1beta/openai/"
        configs["gemini"] = {"name": "Google Gemini", "api_key": key, "base_url": endpoint, "model": model, "headers": {}}

    key = openrouter_key or next((k for k in (openai_key, generic_key) if k.startswith("sk-or-")), "")
    if key:
        configs["openrouter"] = {"name": "OpenRouter", "api_key": key, "base_url": "https://openrouter.ai/api/v1", "model": model_for("openrouter", cfg.openrouter_model or "meta-llama/llama-3.3-70b-instruct:free"), "headers": {"HTTP-Referer": "http://localhost:3000", "X-Title": "RepoSage"}}

    key = deepseek_key or (generic_key if provider == "deepseek" else "")
    if key:
        configs["deepseek"] = {"name": "DeepSeek", "api_key": key, "base_url": "https://api.deepseek.com/v1", "model": model_for("deepseek", cfg.deepseek_model or "deepseek-chat"), "headers": {}}

    if provider == "ollama":
        configs["ollama"] = {"name": "Ollama (Local)", "api_key": "ollama", "base_url": cfg.ollama_base_url or "http://host.docker.internal:11434/v1", "model": model_for("ollama", cfg.ollama_model or "llama3"), "headers": {}}

    if base_url_val and "generativelanguage" not in base_url_val:
        configs["custom"] = {"name": f"Custom ({base_url_val})", "api_key": generic_key or openai_key or "not-needed", "base_url": base_url_val, "model": cfg.llm_model or "gpt-4o-mini", "headers": {}}

    if openai_key and not (openai_key.startswith(("sk-or-", "gsk_")) or is_gemini_key(openai_key)):
        configs["openai"] = {"name": "OpenAI", "api_key": openai_key, "base_url": None, "model": model_for("openai", cfg.openai_model or "gpt-4o-mini"), "headers": {}}
    elif generic_key and not configs and not base_url_val:
        configs["openai"] = {"name": "OpenAI-compatible", "api_key": generic_key, "base_url": None, "model": cfg.llm_model or "gpt-4o-mini", "headers": {}}

    ordered = [configs.pop(provider)] if provider in configs else []
    return ordered + list(configs.values())

def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"

class _ThinkFilter:
    """Strips <think>...</think> reasoning blocks that some models (Qwen, DeepSeek-R1) emit inline."""
    def __init__(self): self.buf = ""; self.inside = False
    def feed(self, text: str) -> str:
        self.buf += text; out = []
        while self.buf:
            if self.inside:
                end = self.buf.find("</think>")
                if end == -1: self.buf = self.buf[-8:]; break
                self.buf = self.buf[end + 8:]; self.inside = False
            else:
                start = self.buf.find("<think>")
                if start == -1:
                    # hold back a possible partial "<think" tag at the end
                    cut = self.buf.rfind("<")
                    if cut != -1 and "<think>".startswith(self.buf[cut:]):
                        out.append(self.buf[:cut]); self.buf = self.buf[cut:]
                    else:
                        out.append(self.buf); self.buf = ""
                    break
                out.append(self.buf[:start]); self.buf = self.buf[start + 7:]; self.inside = True
        return "".join(out)
    def flush(self) -> str:
        rest = "" if self.inside else self.buf
        self.buf = ""; return rest

def _describe_llm_error(provider_name: str, err: Exception) -> str:
    err_str = str(err)
    if "User not found" in err_str or "invalid_api_key" in err_str or "Incorrect API key" in err_str or "401" in err_str:
        return f"> **{provider_name}:** authentication failed (401). Check the API key in `.env`."
    if "model_not_found" in err_str or "does not exist" in err_str or "404" in err_str:
        return f"> **{provider_name}:** model not found. Check the model name in `.env`."
    if "insufficient_quota" in err_str or "credit" in err_str or "429" in err_str or "rate" in err_str.lower():
        return f"> **{provider_name}:** quota or rate limit reached (429). Retry later or configure another provider."
    if "413" in err_str or "context_length" in err_str or "too large" in err_str.lower():
        return f"> **{provider_name}:** request too large for this model. Try a narrower question or a larger-context model."
    if "503" in err_str or "UNAVAILABLE" in err_str:
        return f"> **{provider_name}:** service busy (503). Retry in a moment."
    return f"> **{provider_name} error:** {err_str[:300]}"

SYSTEM_PROMPT = (
    "You are RepoSage, an expert assistant that answers questions about a code repository. "
    "You are given numbered excerpts [1], [2], ... retrieved from the repository. "
    "Answer using only these excerpts. Cite sources inline as [n] together with the file path and line range. "
    "If the excerpts do not contain enough information, say so plainly instead of guessing. "
    "Be concise and technical. Use markdown, and fenced code blocks for code."
)
MAX_CONTEXT_CHARS = 12000  # keeps prompt + answer under Groq free-tier 8k tokens/min
MAX_CHUNK_CHARS = 3000

@app.get("/health")
def health(): return {"status": "ok"}

@app.post("/api/v1/auth/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing:
        if payload.email == "demo@example.com":
            existing.password_hash = hash_password(payload.password)
            db.commit()
            return TokenResponse(access_token=create_token(existing.id))
        raise HTTPException(409, "Email is already registered")
    user = User(email=str(payload.email), password_hash=hash_password(payload.password)); db.add(user); db.commit()
    return TokenResponse(access_token=create_token(user.id))

@app.post("/api/v1/auth/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email))
    if not user:
        if payload.email == "demo@example.com":
            user = User(id=DEMO_USER_ID, email="demo@example.com", password_hash=hash_password(payload.password))
            db.add(user)
            db.commit()
            db.refresh(user)
        else:
            raise HTTPException(401, "Invalid email or password")
    elif not verify_password(payload.password, user.password_hash):
        if payload.email == "demo@example.com":
            user.password_hash = hash_password(payload.password)
            db.commit()
        else:
            raise HTTPException(401, "Invalid email or password")
    return TokenResponse(access_token=create_token(user.id))

@app.get("/api/v1/auth/me")
def me(user: User = Depends(current_user)): return {"id": user.id, "email": user.email, "is_admin": user.is_admin}

@app.get("/api/v1/repositories", response_model=list[RepoOut])
def repositories(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(Repository).where(Repository.owner_id == user.id).order_by(Repository.created_at.desc())).all()

_redis_checked = None

def dispatch_indexing(repo_id: str, background_tasks: BackgroundTasks):
    global _redis_checked
    if os.environ.get("VERCEL"):
        # Serverless: no worker and no lasting background work, so index inside the request.
        try: index(repo_id)
        except Exception as e: logging.error("Indexing failed: %s", e)
        return
    if _redis_checked is None:
        try:
            import redis
            r = redis.from_url(settings().redis_url, socket_connect_timeout=0.1, socket_timeout=0.1)
            _redis_checked = bool(r.ping())
        except Exception:
            _redis_checked = False

    if _redis_checked:
        try:
            index_repository.delay(repo_id)
            return
        except Exception:
            pass
    background_tasks.add_task(index, repo_id)

@app.post("/api/v1/repositories", response_model=RepoOut, status_code=201)
def create_repository(payload: RepoCreate, background_tasks: BackgroundTasks, user: User = Depends(current_user), db: Session = Depends(get_db)):
    url = str(payload.url).rstrip("/")
    match = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+)", url)
    if not match: raise HTTPException(422, "Only canonical public GitHub repository URLs are supported")
    existing = db.scalar(select(Repository).where(Repository.url == url, Repository.owner_id == user.id))
    if existing:
        if existing.status in {"queued", "failed"}:
            existing.status = "queued"; db.commit()
            dispatch_indexing(existing.id, background_tasks)
        return existing
    repo = Repository(owner_id=user.id, url=url, name=match.group(2), default_branch=payload.branch or "main")
    db.add(repo); db.commit(); db.refresh(repo)
    dispatch_indexing(repo.id, background_tasks)
    db.refresh(repo)
    return repo

@app.get("/api/v1/repositories/{repository_id}", response_model=RepoOut)
def repository(repository_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = db.get(Repository, repository_id)
    if not repo or repo.owner_id != user.id: raise HTTPException(404, "Repository not found")
    return repo

@app.delete("/api/v1/repositories/{repository_id}", status_code=204)
def delete_repository(repository_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = db.get(Repository, repository_id)
    if not repo or repo.owner_id != user.id: raise HTTPException(404, "Repository not found")
    try:
        VectorStore().get_client().delete(VectorStore.collection, points_selector=Filter(must=[FieldCondition(key="repository_id", match=MatchValue(value=repo.id))]))
    except Exception:
        pass
    db.delete(repo); db.commit()

@app.post("/api/v1/repositories/{repository_id}/index")
def reindex(repository_id: str, background_tasks: BackgroundTasks, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = db.get(Repository, repository_id)
    if not repo or repo.owner_id != user.id: raise HTTPException(404, "Repository not found")
    repo.status = "queued"; db.commit()
    dispatch_indexing(repo.id, background_tasks)
    return {"status": "queued"}

@app.get("/api/v1/repositories/{repository_id}/search", response_model=list[SearchResult])
def search(repository_id: str, q: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = db.get(Repository, repository_id)
    if not repo or repo.owner_id != user.id: raise HTTPException(404, "Repository not found")
    return [SearchResult(content=c.content, score=s, citation={"path": c.path, "start_line": c.start_line, "end_line": c.end_line, "symbol": c.symbol_name}) for c, s in hybrid_search(db, repo.id, q)]

@app.post("/api/v1/repositories/{repository_id}/chat")
def chat(repository_id: str, request: ChatRequest, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = db.get(Repository, repository_id)
    if not repo or repo.owner_id != user.id: raise HTTPException(404, "Repository not found")
    if repo.status != "ready" and not repo.stats:
        raise HTTPException(409, f"Repository is {repo.status}; wait until indexing finishes.")
    # Materialise rows now: the DB session closes before the streaming body runs.
    results = [
        {"path": c.path, "start_line": c.start_line, "end_line": c.end_line, "symbol": c.symbol_name,
         "kind": c.symbol_kind, "content": c.content, "imports": list(c.imports or [])}
        for c, _ in hybrid_search(db, repo.id, request.question, limit=8)
    ]
    parts, used = [], []
    total = 0
    for r in results:
        body = r["content"] if len(r["content"]) <= MAX_CHUNK_CHARS else r["content"][:MAX_CHUNK_CHARS] + "\n... (truncated)"
        block = f"[{len(used)+1}] {r['path']}:{r['start_line']}-{r['end_line']} ({r['symbol'] or 'module'})\n```\n{body}\n```"
        if used and total + len(block) > MAX_CONTEXT_CHARS: break
        parts.append(block); used.append(r); total += len(block)
    context = "\n\n".join(parts)
    citations = [{"path": r["path"], "start_line": r["start_line"], "end_line": r["end_line"], "symbol": r["symbol"]} for r in used]
    question = request.question.strip()

    async def stream():
        yield _sse("citations", citations)
        if not used:
            yield _sse("token", "No indexed code matched this question. Try re-indexing the repository or rephrasing the question.")
            yield _sse("done", {})
            return

        from openai import AsyncOpenAI
        notices: list[str] = []
        for llm_config in get_llm_configs():
            emitted = False
            try:
                client = AsyncOpenAI(api_key=llm_config["api_key"], base_url=llm_config["base_url"],
                                     default_headers=llm_config.get("headers") or None, timeout=90, max_retries=1)
                response = await client.chat.completions.create(
                    model=llm_config["model"],
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": f"Repository: {repo.name}\n\nExcerpts:\n{context}\n\nQuestion: {question}"},
                    ],
                    temperature=0.2,
                    max_tokens=1024,
                    stream=True,
                )
                think = _ThinkFilter()
                async for chunk in response:
                    if not chunk.choices: continue
                    # Only the answer is streamed; reasoning fields are deliberately ignored.
                    text = think.feed(chunk.choices[0].delta.content or "")
                    if text:
                        if not emitted: text = text.lstrip()
                        if text:
                            emitted = True
                            yield _sse("token", text)
                tail = think.flush()
                if tail:
                    emitted = True; yield _sse("token", tail)
                if emitted:
                    yield _sse("done", {})
                    return
                notices.append(f"> **{llm_config['name']}:** returned an empty answer.")
            except Exception as e:
                logging.warning("LLM provider %s failed: %s", llm_config["name"], e)
                if emitted:
                    # Partial answer already shown: append a note instead of mixing in the fallback summary.
                    yield _sse("token", "\n\n" + _describe_llm_error(llm_config["name"], e) + " (answer cut off)")
                    yield _sse("done", {})
                    return
                notices.append(_describe_llm_error(llm_config["name"], e))

        # Offline fallback: no provider configured, or every provider failed before answering.
        text = ""
        if notices: text += "\n\n".join(notices) + "\n\nShowing the retrieved code sections instead:\n\n"
        text += f"### Relevant code for: \"{question}\"\n\n"
        for i, r in enumerate(used, 1):
            symbol_label = f" - `{r['symbol']}` ({r['kind']})" if r["symbol"] else ""
            snippet = "\n".join(r["content"].strip().splitlines()[:12])
            text += f"#### [{i}] `{r['path']}` (lines {r['start_line']}-{r['end_line']}){symbol_label}\n```\n{snippet}\n```\n\n"
        if not notices:
            text += "---\n\n> **Note:** configure an LLM provider (Groq, Gemini, OpenRouter, DeepSeek, Ollama or OpenAI) in `.env` to get written answers."
        yield _sse("token", text)
        yield _sse("done", {})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
