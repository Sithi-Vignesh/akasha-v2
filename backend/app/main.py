from typing import Annotated

from fastapi import Depends, FastAPI

from app.core.auth import CurrentUser, get_current_user
from app.core.config import get_settings

get_settings()  # fail fast: refuse to start if any env var is missing

app = FastAPI(title="Akasha V2")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/me")
async def me(user: Annotated[CurrentUser, Depends(get_current_user)]):
    return {"id": user.id, "email": user.email}