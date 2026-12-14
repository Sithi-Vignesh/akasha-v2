import logging
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.db import get_session_factory

logger = logging.getLogger("akasha.github_identity")


class GithubNotLinked(Exception):
    pass


class GithubIdentityUnavailable(Exception):
    pass


def resolve_github_account_id(user_id: UUID) -> int:
    session = get_session_factory()()
    try:
        stmt = text(
            'select "accountId" from neon_auth.account '
            'where "userId" = :uid and "providerId" = :provider limit 1'
        )
        account_id = session.scalar(stmt, {"uid": user_id, "provider": "github"})
    except SQLAlchemyError as exc:
        logger.warning("Failed to resolve GitHub account: %s", type(exc).__name__)
        raise GithubIdentityUnavailable("Could not verify your GitHub account") from exc
    finally:
        session.close()

    if account_id is None:
        raise GithubNotLinked("GitHub account is not linked")

    try:
        return int(account_id)
    except (TypeError, ValueError) as exc:
        logger.warning("Invalid GitHub accountId type: %s", type(exc).__name__)
        raise GithubIdentityUnavailable("Could not verify your GitHub account") from exc
