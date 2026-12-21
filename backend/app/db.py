from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from .core import settings

import os
# Vercel's filesystem is read-only except /tmp (data there is temporary, per instance).
DB_FILE = Path("/tmp/reposage.db") if os.environ.get("VERCEL") else Path(__file__).resolve().parent.parent / "reposage.db"

def _get_engine():
    db_url = settings().database_url
    # A relative SQLite path depends on the working directory; pin it to backend/reposage.db.
    if db_url.startswith("sqlite:///./") or db_url == "sqlite:///reposage.db":
        db_url = f"sqlite:///{DB_FILE.as_posix()}"
    try:
        eng = create_engine(db_url, pool_pre_ping=True)
        with eng.connect(): pass
        return eng
    except Exception:
        return create_engine(f"sqlite:///{DB_FILE.as_posix()}", connect_args={"check_same_thread": False})

engine = _get_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
class Base(DeclarativeBase): pass
def get_db():
    db = SessionLocal()
    try: yield db
    finally: db.close()
