from typing import Any
from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models.chunk import Chunk
from app.repositories.base import UserScopedRepository, _require_uuid

_EMBEDDING_DIM = 768
_MAX_K = 50


class ChunkRepository(UserScopedRepository[Chunk]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, Chunk)

    def search(
        self,
        user_id: UUID,
        embedding: list[float],
        k: int = 8,
        *,
        embedding_model: str,
        source_type: str | None = None,
    ) -> list[tuple[Chunk, float]]:
        if len(embedding) != _EMBEDDING_DIM:
            raise ValueError(f"embedding must have {_EMBEDDING_DIM} dimensions")
        if not 1 <= k <= _MAX_K:
            raise ValueError(f"k must be between 1 and {_MAX_K}")

        distance = Chunk.embedding.cosine_distance(embedding).label("distance")
        stmt = (
            self._scoped(user_id)
            .add_columns(distance)
            .where(Chunk.embedding_model == embedding_model)
        )
        if source_type is not None:
            stmt = stmt.where(Chunk.source_type == source_type)
        stmt = stmt.order_by(distance).limit(k)

        rows = self.session.execute(stmt).all()
        return [(chunk, float(dist)) for chunk, dist in rows]

    def delete_by_source(
        self, user_id: UUID, source_type: str, source_id: str
    ) -> int:
        stmt = delete(Chunk).where(
            Chunk.user_id == _require_uuid(user_id),
            Chunk.source_type == source_type,
            Chunk.source_id == source_id,
        )
        return self.session.execute(stmt).rowcount

    def add_many(self, user_id: UUID, rows: list[dict[str, Any]]) -> int:
        uid = _require_uuid(user_id)
        objs: list[Chunk] = []
        for row in rows:
            if "user_id" in row:
                raise ValueError("user_id is set by the repository, not the caller")
            objs.append(Chunk(user_id=uid, **row))
        self.session.add_all(objs)
        self.session.flush()
        return len(objs)
