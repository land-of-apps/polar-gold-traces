"""Focused tests for the OAuth state token, driven through the endpoints.

They read the state the authorize endpoint hands out and feed states back to
the callback, so the same file runs on both revisions: it never calls
polar.kit.jwt directly, whose signature changes between them.
"""

import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import boto3
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from httpx import AsyncClient

from polar.auth.scope import Scope
from polar.config import Environment, settings
from polar.kit import signer as signer_module
from polar.kit.signer import get_signer, sign_jws
from polar.models import Organization, SlackApp, User, UserOrganization
from tests.fixtures.auth import AuthSubjectFixture
from tests.fixtures.database import SaveFixture

pytestmark = pytest.mark.asyncio

STATE_TYPE = "slack_integration_oauth"


async def _integration(
    save_fixture: SaveFixture, organization: Organization
) -> SlackApp:
    organization.feature_settings = {
        **organization.feature_settings,
        "slack_benefit_enabled": True,
    }
    await save_fixture(organization)

    integration = SlackApp(
        organization_id=organization.id,
        display_name="Test",
        slack_app_id="A0TESTAPPID",
        client_id="100.200",
        client_secret="cs-test-secret",
        signing_secret="ss-test-secret",
    )
    integration.id = SlackApp.generate_id()
    integration.client_secret_encrypted = await SlackApp.encrypt_client_secret(
        integration.id, integration.client_secret
    )
    integration.signing_secret_encrypted = await SlackApp.encrypt_signing_secret(
        integration.id, "ss-test-secret"
    )
    await save_fixture(integration)
    return integration


async def _authorize_state(
    client: AsyncClient, integration: SlackApp, return_to: str = "/"
) -> str:
    response = await client.get(
        "/v1/integrations/slack/authorize",
        params={"integration_id": str(integration.id), "return_to": return_to},
    )
    assert response.status_code == 303
    slack_url = urlparse(response.headers["location"])
    return parse_qs(slack_url.query)["state"][0]


def _symmetric_state(claims: dict[str, Any]) -> str:
    return pyjwt.encode(claims, settings.SECRET, algorithm="HS256")


@pytest.mark.auth(AuthSubjectFixture(scopes={Scope.organizations_write}))
class TestStateTokenIssued:
    async def test_header_and_claims(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        user: User,
    ) -> None:
        integration = await _integration(save_fixture, organization)

        state = await _authorize_state(client, integration)

        header = pyjwt.get_unverified_header(state)
        claims = pyjwt.decode(state, options={"verify_signature": False})
        assert claims["type"] == STATE_TYPE
        assert claims["subject_id"] == str(user.id)
        assert claims["integration_id"] == str(integration.id)
        assert claims["exp"] > time.time()
        assert header["alg"] in ("HS256", "RS256")
        assert (header["alg"] == "RS256") == (header.get("kid") is not None)

    async def test_verifiable_with_a_published_key(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
    ) -> None:
        integration = await _integration(save_fixture, organization)
        state = await _authorize_state(client, integration)
        kid = pyjwt.get_unverified_header(state).get("kid")
        if kid is None:
            pytest.skip("state is not signed with a published key on this revision")

        jwks = (await client.get("/.well-known/jwks.json")).json()
        key = next(k for k in jwks["keys"] if k["kid"] == kid)
        claims = pyjwt.decode(state, pyjwt.PyJWK(key).key, algorithms=["RS256"])
        assert claims["type"] == STATE_TYPE

    async def test_kms_calls_per_issued_token_in_a_hosted_environment(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Hosted environments sign through KMS, so count the calls the sign of
        one state token makes to it."""
        integration = await _integration(save_fixture, organization)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        calls: list[str] = []

        class FakeKMS:
            def sign(self, **kwargs: Any) -> dict[str, Any]:
                calls.append("sign")
                return {
                    "Signature": key.sign(
                        kwargs["Message"], padding.PKCS1v15(), hashes.SHA256()
                    )
                }

            def get_public_key(self, **kwargs: Any) -> dict[str, Any]:
                calls.append("get_public_key")
                return {
                    "PublicKey": key.public_key().public_bytes(
                        serialization.Encoding.DER,
                        serialization.PublicFormat.SubjectPublicKeyInfo,
                    )
                }

        monkeypatch.setattr(boto3, "client", lambda *a, **k: FakeKMS())
        monkeypatch.setattr(settings, "ENV", Environment.sandbox)
        monkeypatch.setattr(settings, "AWS_JWKS_KMS_KEY_ID", "state-token-key")
        signer_module._kms_signer.cache_clear()

        state = await _authorize_state(client, integration)

        kid = pyjwt.get_unverified_header(state).get("kid")
        if kid is None:
            pytest.skip("state is not signed with the JWKS key on this revision")
        assert calls == ["sign"]

    async def test_round_trip_through_the_callback(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
    ) -> None:
        integration = await _integration(save_fixture, organization)
        state = await _authorize_state(client, integration, return_to="/dashboard")

        response = await client.get(
            "/v1/integrations/slack/callback",
            params={"state": state, "error": "access_denied"},
        )

        assert response.status_code == 303
        assert "/dashboard" in response.headers["location"]


@pytest.mark.auth(AuthSubjectFixture(scopes={Scope.organizations_write}))
class TestStateTokenAccepted:
    async def test_token_signed_with_the_application_secret(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        user: User,
    ) -> None:
        integration = await _integration(save_fixture, organization)
        state = _symmetric_state(
            {
                "integration_id": str(integration.id),
                "subject_id": str(user.id),
                "return_to": "/legacy",
                "type": STATE_TYPE,
                "exp": int(time.time()) + 600,
            }
        )

        response = await client.get(
            "/v1/integrations/slack/callback",
            params={"state": state, "error": "access_denied"},
        )

        assert response.status_code == 303
        assert "/legacy" in response.headers["location"]

    async def test_token_signed_with_the_current_jwks_key(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        user: User,
    ) -> None:
        """A token of the shape this revision's successor issues: both
        revisions must take it, or a deploy or a rollback strands the state
        tokens already in flight."""
        integration = await _integration(save_fixture, organization)
        state = sign_jws(
            {
                "integration_id": str(integration.id),
                "subject_id": str(user.id),
                "return_to": "/jwks",
                "type": STATE_TYPE,
                "exp": int(time.time()) + 600,
            },
            get_signer(),
        )

        response = await client.get(
            "/v1/integrations/slack/callback",
            params={"state": state, "error": "access_denied"},
        )

        assert response.status_code == 303
        assert "/jwks" in response.headers["location"]

    async def test_token_of_another_type_rejected(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        user: User,
    ) -> None:
        integration = await _integration(save_fixture, organization)
        state = _symmetric_state(
            {
                "integration_id": str(integration.id),
                "subject_id": str(user.id),
                "return_to": "/",
                "type": "discord_oauth",
                "exp": int(time.time()) + 600,
            }
        )

        response = await client.get(
            "/v1/integrations/slack/callback",
            params={"state": state, "error": "access_denied"},
        )

        assert response.status_code == 400

    async def test_expired_token_rejected(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        user: User,
    ) -> None:
        integration = await _integration(save_fixture, organization)
        state = _symmetric_state(
            {
                "integration_id": str(integration.id),
                "subject_id": str(user.id),
                "return_to": "/",
                "type": STATE_TYPE,
                "exp": int(time.time()) - 5,
            }
        )

        response = await client.get(
            "/v1/integrations/slack/callback",
            params={"state": state, "error": "access_denied"},
        )

        assert response.status_code == 400

    async def test_token_signed_with_an_unpublished_key_rejected(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        user: User,
    ) -> None:
        integration = await _integration(save_fixture, organization)
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        state = pyjwt.encode(
            {
                "integration_id": str(integration.id),
                "subject_id": str(user.id),
                "return_to": "/",
                "type": STATE_TYPE,
                "exp": int(time.time()) + 600,
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "not-a-published-key"},
        )

        response = await client.get(
            "/v1/integrations/slack/callback",
            params={"state": state, "error": "access_denied"},
        )

        assert response.status_code == 400
