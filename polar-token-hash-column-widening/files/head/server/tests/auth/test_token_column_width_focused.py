"""Focused tests for polarsource/polar#14598, the token hash column widening.

Written for the gold trace review, one scenario per test, identical on both
revisions. Three of them drive the personal access token path, which is the
shortest real path through a widened column. The other two run the project's
own migrations against a scratch database and watch what the widening does to
a table that already has rows in it.
"""

import asyncio
import json
import pathlib
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import asyncpg
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy_utils import create_database, database_exists, drop_database

from polar.config import settings
from polar.kit.crypto import get_token_hash
from polar.kit.utils import utc_now
from polar.models import PersonalAccessToken, User
from polar.personal_access_token.service import (
    personal_access_token as personal_access_token_service,
)
from polar.postgres import AsyncSession
from tests.fixtures.database import SaveFixture

ALEMBIC_CONFIG_FILE = pathlib.Path(__file__).parent.parent.parent / "alembic.ini"

# The revision before the widening. On the revision under review the widening
# is the head that follows it. On the revision it was written against there is
# nothing after it, so the same upgrade is a no-op, which is the comparison.
REVISION_BEFORE_WIDENING = "d38387d01757"

SEEDED_SESSIONS = 200000

EVIDENCE_DIR = pathlib.Path(__file__).parent.parent.parent / "tmp" / "focused_14598"


def _record(name: str, evidence: dict[str, object]) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / f"{name}.json").write_text(json.dumps(evidence, indent=2))


async def _save_token(save_fixture: SaveFixture, user: User, token_hash: str) -> None:
    await save_fixture(
        PersonalAccessToken(
            comment="focused",
            token=token_hash,
            user_id=user.id,
            expires_at=utc_now() + timedelta(days=1),
            scope="openid",
        )
    )


async def _seed_user(connection: asyncpg.Connection) -> uuid.UUID:
    await connection.execute(
        "INSERT INTO users (id, email, email_verified, created_at, is_admin,"
        " identity_verification_status, meta)"
        " VALUES (gen_random_uuid(), 'widening@example.com', true, now(), false,"
        " 'unverified', '{}')"
    )
    user_id = await connection.fetchval("SELECT id FROM users LIMIT 1")
    assert isinstance(user_id, uuid.UUID)
    return user_id


@pytest.mark.asyncio
class TestPersonalAccessTokenHash:
    async def test_a_sixty_four_character_hash_authenticates(
        self, save_fixture: SaveFixture, session: AsyncSession, user: User
    ) -> None:
        token = "polar_pat_focused_64"
        await _save_token(
            save_fixture, user, get_token_hash(token, secret=settings.SECRET)
        )

        found = await personal_access_token_service.get_by_token(session, token)

        assert found is not None
        assert found.user_id == user.id

    async def test_a_hash_longer_than_sixty_four_characters_can_be_stored(
        self, save_fixture: SaveFixture, user: User
    ) -> None:
        long_hash = "a" * 72

        await _save_token(save_fixture, user, long_hash)

    async def test_a_hash_shorter_than_the_column_is_read_back_as_written(
        self, save_fixture: SaveFixture, session: AsyncSession, user: User
    ) -> None:
        short_hash = "0123456789abcdef"
        user_id = user.id
        await _save_token(save_fixture, user, short_hash)

        stored = (
            await session.execute(
                text("SELECT token FROM personal_access_tokens WHERE user_id = :id"),
                {"id": user_id},
            )
        ).scalar_one()

        assert stored == short_hash


@pytest_asyncio.fixture
async def scratch_database_url(
    worker_id: str, request: pytest.FixtureRequest
) -> AsyncIterator[str]:
    name = f"{settings.POSTGRES_DATABASE}_w_{worker_id}_{abs(hash(request.node.name))}"
    url = (
        f"postgresql+psycopg2://{settings.POSTGRES_USER}:{settings.POSTGRES_PWD}"
        f"@{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}/{name}"
    )
    if database_exists(url):
        drop_database(url)
    create_database(url)

    yield url

    drop_database(url)


def _alembic_config(scratch_database_url: str) -> Config:
    alembic_cfg = Config(ALEMBIC_CONFIG_FILE)
    alembic_cfg.attributes["sqlalchemy.url"] = scratch_database_url.replace(
        "postgresql+psycopg2", "postgresql+asyncpg"
    )
    return alembic_cfg


@pytest.mark.asyncio
class TestWideningMigration:
    async def test_the_widening_rewrites_the_table_rather_than_the_catalogue(
        self, scratch_database_url: str
    ) -> None:
        asyncpg_url = scratch_database_url.replace("postgresql+psycopg2", "postgresql")
        alembic_cfg = _alembic_config(scratch_database_url)
        await asyncio.to_thread(command.upgrade, alembic_cfg, REVISION_BEFORE_WIDENING)

        seeder = await asyncpg.connect(asyncpg_url)
        reader = await asyncpg.connect(asyncpg_url)
        try:
            user_id = await _seed_user(seeder)
            await seeder.execute(
                "INSERT INTO user_sessions (id, created_at, token, user_id,"
                " expires_at, user_agent, scopes)"
                " SELECT gen_random_uuid(), now(), md5(g::text)||md5((g+1)::text), $1,"
                " now() + interval '1 day', '', '{}' FROM generate_series(1, $2) g",
                user_id,
                SEEDED_SESSIONS,
            )
            filenode_before = await seeder.fetchval(
                "SELECT pg_relation_filenode('user_sessions')"
            )

            migrator = asyncio.create_task(
                asyncio.to_thread(command.upgrade, alembic_cfg, "head")
            )
            await asyncio.sleep(0.2)
            started = asyncio.get_running_loop().time()
            await reader.fetchval(
                "SELECT count(*) FROM user_sessions WHERE token = 'nothing'"
            )
            read_wait = asyncio.get_running_loop().time() - started
            await migrator

            filenode_after = await seeder.fetchval(
                "SELECT pg_relation_filenode('user_sessions')"
            )
            column_type = await seeder.fetchval(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute"
                " WHERE attrelid = 'user_sessions'::regclass AND attname = 'token'"
            )

            widened = column_type == "character varying(80)"
            rewritten = filenode_after != filenode_before

            _record(
                "table_rewrite",
                {
                    "column_type": column_type,
                    "rewritten": rewritten,
                    "rows": SEEDED_SESSIONS,
                    "concurrent_read_wait_seconds": round(read_wait, 3),
                },
            )
            assert rewritten == widened, (
                f"token is {column_type} and the upgrade"
                f" {'rewrote' if rewritten else 'did not rewrite'} user_sessions"
            )
        finally:
            await reader.close()
            await seeder.close()

    async def test_a_token_wider_than_sixty_four_characters_blocks_the_downgrade(
        self, scratch_database_url: str
    ) -> None:
        asyncpg_url = scratch_database_url.replace("postgresql+psycopg2", "postgresql")
        alembic_cfg = _alembic_config(scratch_database_url)
        await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

        connection = await asyncpg.connect(asyncpg_url)
        try:
            user_id = await _seed_user(connection)
            width = await connection.fetchval(
                "SELECT atttypmod - 4 FROM pg_attribute"
                " WHERE attrelid = 'user_sessions'::regclass AND attname = 'token'"
            )
            await connection.execute(
                "INSERT INTO user_sessions (id, created_at, token, user_id,"
                " expires_at, user_agent, scopes)"
                " VALUES (gen_random_uuid(), now(), $1, $2,"
                " now() + interval '1 day', '', '{}')",
                "b" * width,
                user_id,
            )
        finally:
            await connection.close()

        rollback_error: DBAPIError | None = None
        try:
            await asyncio.to_thread(
                command.downgrade, alembic_cfg, REVISION_BEFORE_WIDENING
            )
        except DBAPIError as error:
            rollback_error = error

        _record(
            "downgrade",
            {"column_width": width, "rollback_error": str(rollback_error or "")},
        )
        assert (rollback_error is not None) == (width > 64), (
            f"a token of {width} characters left the rollback"
            f" {'failing' if rollback_error else 'working'}"
        )
