"""Focused tests for connecting a Stripe key to a merchant migration.

They drive the real endpoint against the real database with the real
StripeAdapter, and fake only Stripe itself, one level below the adapter, so the
scope probes the adapter issues are visible and countable. The same file runs on
both revisions.
"""

import pytest
import stripe as stripe_lib
from httpx import AsyncClient
from pytest_mock import MockerFixture

from polar.auth.scope import Scope
from polar.merchant_migration.repository import MerchantMigrationRepository
from polar.models import MerchantMigration, Organization, UserOrganization
from polar.postgres import AsyncSession
from tests.fixtures.auth import AuthSubjectFixture
from tests.fixtures.database import SaveFixture

ACCOUNT_ID = "acct_focused"
COUNTRY = "US"


class _Recorder:
    """Records every Stripe call the adapter makes, and answers the way Stripe
    answers a restricted key for the calls named in `denied`."""

    def __init__(self, denied: set[str]) -> None:
        self.calls: list[str] = []
        self._denied = denied

    def record(self, call: str) -> None:
        self.calls.append(call)
        if call in self._denied:
            raise stripe_lib.PermissionError(f"key lacks {call}")


class _Page:
    def __init__(self, data: list[object]) -> None:
        self.data = data


class _Account:
    def __init__(self, id: str, country: str) -> None:
        self.id = id
        self.country = country


class _ListResource:
    def __init__(self, recorder: _Recorder, name: str) -> None:
        self._recorder = recorder
        self._name = name

    async def list_async(self, params: dict[str, object] | None = None) -> _Page:
        self._recorder.record(f"{self._name}.list")
        return _Page([])


class _Subscriptions(_ListResource):
    async def cancel_async(self, subscription_id: str) -> None:
        self._recorder.record("subscriptions.cancel")
        raise stripe_lib.InvalidRequestError("no such subscription", "id")


class _Accounts(_ListResource):
    def __init__(self, recorder: _Recorder, name: str, connected_accounts: int) -> None:
        super().__init__(recorder, name)
        self._connected_accounts = connected_accounts

    async def list_async(self, params: dict[str, object] | None = None) -> _Page:
        self._recorder.record("accounts.list")
        return _Page(
            [
                _Account(f"acct_connected_{i}", COUNTRY)
                for i in range(self._connected_accounts)
            ]
        )

    async def retrieve_current_async(self) -> _Account:
        self._recorder.record("accounts.retrieve_current")
        return _Account(ACCOUNT_ID, COUNTRY)


class _V1:
    def __init__(self, recorder: _Recorder, connected_accounts: int) -> None:
        self.accounts = _Accounts(recorder, "accounts", connected_accounts)
        self.customers = _ListResource(recorder, "customers")
        self.products = _ListResource(recorder, "products")
        self.prices = _ListResource(recorder, "prices")
        self.payment_methods = _ListResource(recorder, "payment_methods")
        self.subscriptions = _Subscriptions(recorder, "subscriptions")


class FakeStripe:
    """Stands in for stripe_lib.StripeClient, one level below the adapter, so
    the scope probes the adapter issues are visible and countable."""

    def __init__(self, denied: set[str], connected_accounts: int = 0) -> None:
        self._recorder = _Recorder(denied)
        self.v1 = _V1(self._recorder, connected_accounts)

    @property
    def calls(self) -> list[str]:
        return self._recorder.calls


def _body(organization: Organization) -> dict[str, object]:
    return {
        "source_platform": "stripe",
        "api_key": "rk_test_focused",
        "organization_id": str(organization.id),
    }


async def _enable_feature(
    save_fixture: SaveFixture, organization: Organization
) -> None:
    organization.feature_settings = {
        **organization.feature_settings,
        "merchant_migration_enabled": True,
    }
    await save_fixture(organization)


def _stripe(
    mocker: MockerFixture,
    denied: set[str] | None = None,
    connected_accounts: int = 0,
) -> FakeStripe:
    fake = FakeStripe(denied or set(), connected_accounts)
    mocker.patch(
        "polar.merchant_migration.adapters.stripe.stripe_lib.StripeClient",
        return_value=fake,
    )
    return fake


async def _migrations(
    session: AsyncSession, organization: Organization
) -> list[MerchantMigration]:
    repository = MerchantMigrationRepository.from_session(session)
    statement = repository.get_base_statement().where(
        repository.model.organization_id == organization.id
    )
    return list(await repository.get_all(statement))


@pytest.mark.asyncio
class TestConnectKey:
    @pytest.mark.auth(AuthSubjectFixture(scopes={Scope.organizations_write}))
    async def test_fully_scoped_key_connects(
        self,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
        mocker: MockerFixture,
    ) -> None:
        await _enable_feature(save_fixture, organization)
        fake = _stripe(mocker)

        response = await client.post(
            "/v1/merchant-migrations/", json=_body(organization)
        )

        assert response.status_code == 201
        migrations = await _migrations(session, organization)
        assert len(migrations) == 1
        assert migrations[0].source_credentials["stripe_user_id"] == ACCOUNT_ID
        assert fake.calls.count("accounts.retrieve_current") == 1

    @pytest.mark.auth(AuthSubjectFixture(scopes={Scope.organizations_write}))
    async def test_stripe_reads_per_connection(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
        mocker: MockerFixture,
    ) -> None:
        await _enable_feature(save_fixture, organization)
        fake = _stripe(mocker)

        await client.post("/v1/merchant-migrations/", json=_body(organization))

        assert sorted(fake.calls) == [
            "accounts.list",
            "accounts.retrieve_current",
            "customers.list",
            "payment_methods.list",
            "prices.list",
            "products.list",
            "subscriptions.cancel",
            "subscriptions.list",
        ]

    @pytest.mark.auth(AuthSubjectFixture(scopes={Scope.organizations_write}))
    async def test_key_without_account_read_is_a_client_error(
        self,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
        mocker: MockerFixture,
    ) -> None:
        await _enable_feature(save_fixture, organization)
        _stripe(mocker, denied={"accounts.retrieve_current"})

        response = await client.post(
            "/v1/merchant-migrations/", json=_body(organization)
        )

        assert response.status_code == 400
        assert "All accounts" in response.text
        assert await _migrations(session, organization) == []

    @pytest.mark.auth(AuthSubjectFixture(scopes={Scope.organizations_write}))
    async def test_key_without_account_read_persists_nothing(
        self,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
        mocker: MockerFixture,
    ) -> None:
        await _enable_feature(save_fixture, organization)
        _stripe(mocker, denied={"accounts.retrieve_current"})

        await client.post("/v1/merchant-migrations/", json=_body(organization))

        assert await _migrations(session, organization) == []

    @pytest.mark.auth(AuthSubjectFixture(scopes={Scope.organizations_write}))
    async def test_key_missing_two_permissions_reports_both(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
        mocker: MockerFixture,
    ) -> None:
        await _enable_feature(save_fixture, organization)
        _stripe(mocker, denied={"accounts.retrieve_current", "customers.list"})

        response = await client.post(
            "/v1/merchant-migrations/", json=_body(organization)
        )

        assert response.status_code == 400
        assert "Customers" in response.text
        assert "All accounts" in response.text, (
            "a key that is missing both should hear about both in one answer"
        )

    @pytest.mark.auth(AuthSubjectFixture(scopes={Scope.organizations_write}))
    async def test_key_without_subscription_write_is_rejected(
        self,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
        mocker: MockerFixture,
    ) -> None:
        await _enable_feature(save_fixture, organization)
        _stripe(mocker, denied={"subscriptions.cancel"})

        response = await client.post(
            "/v1/merchant-migrations/", json=_body(organization)
        )

        assert response.status_code == 400
        assert "Subscriptions (write)" in response.text
        assert await _migrations(session, organization) == []

    @pytest.mark.auth(AuthSubjectFixture(scopes={Scope.organizations_write}))
    async def test_source_with_connect_accounts_is_rejected(
        self,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
        mocker: MockerFixture,
    ) -> None:
        await _enable_feature(save_fixture, organization)
        _stripe(mocker, connected_accounts=1)

        response = await client.post(
            "/v1/merchant-migrations/", json=_body(organization)
        )

        assert response.status_code == 400
        assert await _migrations(session, organization) == []

    @pytest.mark.auth(AuthSubjectFixture(scopes={Scope.organizations_write}))
    async def test_connect_read_denied_hides_the_connect_blocker(
        self,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
        mocker: MockerFixture,
    ) -> None:
        """The same source as above, connected with a key that cannot list
        connected accounts. The blocker that rejected it is not reported."""
        await _enable_feature(save_fixture, organization)
        _stripe(mocker, denied={"accounts.list"}, connected_accounts=1)

        response = await client.post(
            "/v1/merchant-migrations/", json=_body(organization)
        )

        assert response.status_code == 400, (
            "a key that cannot see Connect accounts should not let a Connect "
            "source through the blocker that rejects it"
        )
        assert await _migrations(session, organization) == []
