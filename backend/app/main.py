from contextlib import asynccontextmanager
import threading

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import admin, auth, chat, documents, feedback
from .api.documents import compute_chunk_highlight
from .config import settings
from .db import get_conn
from .security import CurrentUser, get_current_user


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.run_embedded_worker:
        from .services.ingestion.embeddings import get_embedder
        from .worker import main as worker_main

        get_embedder()
        threading.Thread(target=worker_main, name="embedded-worker", daemon=True).start()
    yield


app = FastAPI(title="Project Document Assistant", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,  # auth is a bearer header, never cookies
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(documents.router, prefix="/api/documents", tags=["documents"])
app.include_router(chat.router, prefix="/api/chat", tags=["chat"])
app.include_router(feedback.router, prefix="/api/feedback", tags=["feedback"])
app.include_router(admin.router, prefix="/api/admin", tags=["admin"])


@app.get("/api/chunks/{chunk_id}/highlight", tags=["documents"])
def chunk_highlight_alias(chunk_id: int, user: CurrentUser = Depends(get_current_user)):
    with get_conn() as conn:
        return compute_chunk_highlight(conn, chunk_id, user)


@app.get("/api/health")
def health():
    return {"ok": True}
