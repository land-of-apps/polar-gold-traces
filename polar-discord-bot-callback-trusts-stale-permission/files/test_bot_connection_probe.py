from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient
from pytest_mock import MockerFixture
from sqlalchemy import select

from polar.config import settings
from polar.kit import jwt
from polar.models import DiscordGuildConnection, Organization, User, UserOrganization
from polar.postgres import AsyncSession
from tests.fixtures.auth import AuthSubjectFixture

GUILD_ID = "778901234567890123"
RETURN_TO = "http://127.0.0.1:3000/dashboard/benefits"


def state_from_redirect(location: str) -> str:
    return parse_qs(urlparse(location).query)["state"][0]


def mock_discord_token_exchange(mocker: MockerFixture) -> None:
    mocker.patch(
        "polar.integrations.discord.endpoints.oauth.bot_client.get_access_token",
        return_value={"access_token": "discord-token", "guild": {"id": GUILD_ID}},
    )


async def guild_rows(
    session: AsyncSession, organization_id: object
) -> list[DiscordGuildConnection]:
    result = await session.execute(
        select(DiscordGuildConnection).where(
            DiscordGuildConnection.organization_id == organization_id,
            DiscordGuildConnection.deleted_at.is_(None),
        )
    )
    return list(result.scalars().all())


@pytest.mark.asyncio
class TestBotAuthorize:
    @pytest.mark.auth
    async def test_organization_member_is_sent_to_discord(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        response = await client.get(
            "/v1/integrations/discord/bot/authorize",
            params={"return_to": RETURN_TO, "organization_id": str(organization.id)},
        )

        assert response.status_code == 303
        location = response.headers["location"]
        assert location.startswith("https://discord.com/")
        state = jwt.decode(
            token=state_from_redirect(location),
            secret=settings.SECRET,
            type="discord_oauth",
        )
        assert state["organization_id"] == str(organization.id)

    @pytest.mark.auth(AuthSubjectFixture(subject="user_second"))
    async def test_non_member_is_refused(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        response = await client.get(
            "/v1/integrations/discord/bot/authorize",
            params={"return_to": RETURN_TO, "organization_id": str(organization.id)},
        )

        assert response.status_code == 403


@pytest.mark.asyncio
class TestBotCallback:
    @pytest.mark.auth
    async def test_records_the_guild_for_the_organization(
        self,
        mocker: MockerFixture,
        client: AsyncClient,
        session: AsyncSession,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        mock_discord_token_exchange(mocker)
        authorize = await client.get(
            "/v1/integrations/discord/bot/authorize",
            params={"return_to": RETURN_TO, "organization_id": str(organization.id)},
        )
        state = state_from_redirect(authorize.headers["location"])

        response = await client.get(
            "/v1/integrations/discord/bot/callback",
            params={"state": state, "code": "discord-code"},
        )

        assert response.status_code == 303
        assert f"guild_id={GUILD_ID}" in response.headers["location"]
        rows = await guild_rows(session, organization.id)
        assert [row.guild_id for row in rows] == [GUILD_ID]

    @pytest.mark.auth
    async def test_connecting_the_same_guild_twice_keeps_one_row(
        self,
        mocker: MockerFixture,
        client: AsyncClient,
        session: AsyncSession,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        mock_discord_token_exchange(mocker)
        authorize = await client.get(
            "/v1/integrations/discord/bot/authorize",
            params={"return_to": RETURN_TO, "organization_id": str(organization.id)},
        )
        state = state_from_redirect(authorize.headers["location"])

        for _ in range(2):
            response = await client.get(
                "/v1/integrations/discord/bot/callback",
                params={"state": state, "code": "discord-code"},
            )
            assert response.status_code == 303

        rows = await guild_rows(session, organization.id)
        assert len(rows) == 1

    @pytest.mark.auth
    async def test_state_minted_before_the_change_still_completes(
        self,
        mocker: MockerFixture,
        client: AsyncClient,
        user: User,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        mock_discord_token_exchange(mocker)
        state = jwt.encode(
            data={"auth_type": "bot", "user_id": str(user.id), "return_to": RETURN_TO},
            secret=settings.SECRET,
            type="discord_oauth",
        )

        response = await client.get(
            "/v1/integrations/discord/bot/callback",
            params={"state": state, "code": "discord-code"},
        )

        assert response.status_code == 303
        assert f"guild_id={GUILD_ID}" in response.headers["location"]

    @pytest.mark.auth
    async def test_member_removed_after_authorize_cannot_finish(
        self,
        mocker: MockerFixture,
        client: AsyncClient,
        session: AsyncSession,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        mock_discord_token_exchange(mocker)
        authorize = await client.get(
            "/v1/integrations/discord/bot/authorize",
            params={"return_to": RETURN_TO, "organization_id": str(organization.id)},
        )
        state = state_from_redirect(authorize.headers["location"])

        await session.delete(user_organization)
        await session.flush()

        response = await client.get(
            "/v1/integrations/discord/bot/callback",
            params={"state": state, "code": "discord-code"},
        )

        rows = await guild_rows(session, organization.id)
        assert rows == []
        assert response.status_code in (401, 403)
