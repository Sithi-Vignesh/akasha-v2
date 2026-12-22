from contextlib import asynccontextmanager
from typing import Annotated

from dotenv import load_dotenv
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.entries import router as entries_router
from app.api.job_targets import router as job_targets_router
from app.api.profile import router as profile_router
from app.api.repos import router as repos_router
from app.core.auth import CurrentUser, get_current_user
from app.core.config import ENV_FILE, get_settings
from app.services import ingest_worker

load_dotenv(ENV_FILE, override=False)
get_settings()  # fail fast: refuse to start if any env var is missing


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if get_settings().INGEST_WORKER_ENABLED:
        ingest_worker.start()
    try:
        yield
    finally:
        ingest_worker.stop()


app = FastAPI(title="Akasha V2", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)
app.include_router(profile_router)
app.include_router(entries_router)
app.include_router(repos_router)
app.include_router(job_targets_router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/me")
async def me(user: Annotated[CurrentUser, Depends(get_current_user)]):
    return {"id": user.id, "email": user.email}