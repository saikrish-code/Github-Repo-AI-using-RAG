import os, re, shutil, stat, logging, tarfile, urllib.request
from pathlib import Path
from tempfile import mkdtemp
from sqlalchemy import delete
from .db import SessionLocal
from .models import Repository, CodeChunk
from .services import IGNORED, chunks_for_file, VectorStore
from qdrant_client.models import Filter, FieldCondition, MatchValue

def _remove_readonly(func, path, excinfo):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception:
        pass

def _download_tarball(url: str, branch: str | None, dest: Path) -> tuple[Path, str | None, str | None]:
    """Fetch a public GitHub repo as a tarball (no git binary needed, works on serverless hosts).
    Returns (source_dir, branch, short_commit)."""
    m = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?", url)
    if not m: raise ValueError("unsupported repository URL")
    owner, name = m.groups()
    candidates = [f"https://codeload.github.com/{owner}/{name}/tar.gz/refs/heads/{branch}"] if branch else []
    candidates.append(f"https://api.github.com/repos/{owner}/{name}/tarball")  # default branch
    archive = dest / "repo.tar.gz"; last_error = None
    for candidate in candidates:
        try:
            req = urllib.request.Request(candidate, headers={"User-Agent": "reposage-indexer"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(archive, "wb") as out:
                shutil.copyfileobj(resp, out)
            used_branch = branch if "refs/heads" in candidate else None
            break
        except Exception as e:
            last_error = e
    else:
        raise RuntimeError(f"could not download repository: {last_error}")
    extract = dest / "extract"; extract.mkdir()
    with tarfile.open(archive) as tar:
        tar.extractall(extract, filter="data")
    top = next(extract.iterdir())
    sha = top.name.rsplit("-", 1)[-1] if used_branch is None else None
    return top, used_branch, sha

def index(repository_id: str) -> dict:
    db, temp = SessionLocal(), Path(mkdtemp(prefix="reposage-"))
    cloned = None
    try:
        repo = db.get(Repository, repository_id)
        if not repo: return {"error": "repository not found"}
        repo.status = "indexing"; db.commit()
        db.execute(delete(CodeChunk).where(CodeChunk.repository_id == repo.id)); db.commit()
        try:
            VectorStore().get_client().delete(VectorStore.collection, points_selector=Filter(must=[FieldCondition(key="repository_id", match=MatchValue(value=repo.id))]))
        except Exception:
            pass
        
        branch_to_try = repo.default_branch or None
        try:
            from git import Repo  # local/docker path: full clone gives exact branch + commit
            source = temp / "source"
            try:
                cloned = Repo.clone_from(repo.url, source, depth=1, branch=branch_to_try or "main")
            except Exception:
                shutil.rmtree(source, onerror=_remove_readonly, ignore_errors=True)
                cloned = Repo.clone_from(repo.url, source, depth=1)
            try: repo.default_branch = cloned.active_branch.name
            except Exception: pass
            repo.commit_hash = cloned.head.commit.hexsha
        except Exception as e:
            # No git binary (e.g. Vercel) or clone failed: fall back to the GitHub tarball.
            logging.info("git clone unavailable (%s); downloading tarball", e)
            if cloned:
                try: cloned.close()
                except Exception: pass
                cloned = None
            source, used_branch, sha = _download_tarball(repo.url, branch_to_try, temp)
            if used_branch: repo.default_branch = used_branch
            repo.commit_hash = sha
        total = 0; languages = {}; vector_store = VectorStore(); pending: list[CodeChunk] = []
        for file in source.rglob("*"):
            if not file.is_file() or any(part in IGNORED for part in file.parts): continue
            for data in chunks_for_file(file, source) or []:
                chunk = CodeChunk(repository_id=repo.id, branch=repo.default_branch, commit_hash=repo.commit_hash, **data)
                pending.append(chunk); total += 1; languages[data["language"]] = languages.get(data["language"], 0) + 1
                if len(pending) >= 100:
                    db.add_all(pending); db.flush()
                    try: vector_store.upsert_many(pending)
                    except Exception as e: logging.error(f"Vector upsert failed: {e}")
                    db.commit(); pending.clear()
        if pending:
            db.add_all(pending); db.flush()
            try: vector_store.upsert_many(pending)
            except Exception as e: logging.error(f"Vector upsert failed: {e}")
        repo.status = "ready"; repo.stats = {"chunks": total, "languages": languages}; db.commit()
        return repo.stats
    except Exception:
        if 'repo' in locals() and repo: repo.status = "failed"; db.commit()
        raise
    finally:
        if cloned:
            try: cloned.close()
            except Exception: pass
        db.close()
        shutil.rmtree(temp, onerror=_remove_readonly, ignore_errors=True)
