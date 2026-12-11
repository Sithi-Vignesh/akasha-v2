from fastapi import FastAPI

from app.core.config import get_settings

get_settings()  # fail fast: refuse to start if any env var is missing

app = FastAPI(title="Akasha V2")


@app.get("/health")
def health():
    return {"status": "ok"}