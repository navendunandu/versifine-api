import os

# Set before anything from app is imported, because settings are read at import time.
# Environment variables win over .env, so a developer's .env cannot redirect the tests.
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://versifine:versifine@127.0.0.1:5433/versifine_test",
)
os.environ["JWT_SECRET"] = "test-secret-that-is-at-least-32-characters"
# Blank, so a developer's real key can never be used by the tests.
os.environ["GEMINI_API_KEY"] = ""

from collections.abc import Callable, Iterator  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from app.db import engine, get_db  # noqa: E402
from app.main import app  # noqa: E402

PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="session", autouse=True)
def _schema() -> None:
    if not (engine.url.database or "").endswith("_test"):
        pytest.exit("Refusing to run: the database name must end in _test", returncode=1)
    command.upgrade(Config("alembic.ini"), "head")


@pytest.fixture
def new_session() -> Iterator[Callable[[], Session]]:
    """Sessions on one connection whose outer transaction is always rolled back."""
    with engine.connect() as connection:
        transaction = connection.begin()
        # commit() inside the app releases a savepoint instead of really committing.
        yield sessionmaker(connection, join_transaction_mode="create_savepoint")
        transaction.rollback()


@pytest.fixture
def client(new_session: Callable[[], Session]) -> Iterator[TestClient]:
    def override() -> Iterator[Session]:
        with new_session() as session:
            yield session

    app.dependency_overrides[get_db] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


class Api:
    """A logged-in user."""

    def __init__(self, client: TestClient, email: str) -> None:
        self._client = client
        self.email = email
        registered = client.post("/auth/register", json={"email": email, "password": PASSWORD})
        assert registered.status_code == 201, registered.text
        login = client.post("/auth/login", data={"username": email, "password": PASSWORD})
        assert login.status_code == 200, login.text
        self.headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    def request(self, method: str, url: str, headers: dict | None = None, **kwargs):
        return self._client.request(
            method, url, headers={**self.headers, **(headers or {})}, **kwargs
        )

    def get(self, url: str, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs):
        return self.request("POST", url, **kwargs)

    def patch(self, url: str, **kwargs):
        return self.request("PATCH", url, **kwargs)

    def delete(self, url: str, **kwargs):
        return self.request("DELETE", url, **kwargs)

    def category(self, name: str) -> int:
        return next(c["id"] for c in self.get("/categories").json() if c["name"] == name)

    def add(self, amount="10.00", description="Lunch", spent_on="2026-01-15", **extra) -> dict:
        body = {"amount": amount, "description": description, "spent_on": spent_on, **extra}
        response = self.post("/expenses", json=body)
        assert response.status_code == 201, response.text
        return response.json()


@pytest.fixture
def alice(client: TestClient) -> Api:
    return Api(client, "alice@example.com")


@pytest.fixture
def bob(client: TestClient) -> Api:
    return Api(client, "bob@example.com")
