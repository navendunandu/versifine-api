from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.config import get_settings
from tests.conftest import PASSWORD

SECRET = get_settings().jwt_secret.get_secret_value()


def make_token(secret=SECRET, algorithm="HS256", **overrides) -> str:
    claims = {"sub": "1", "exp": datetime.now(UTC) + timedelta(minutes=5), **overrides}
    claims = {key: value for key, value in claims.items() if value is not None}
    return jwt.encode(claims, secret, algorithm=algorithm)


def test_register_returns_user_without_password(client):
    response = client.post(
        "/auth/register", json={"email": "New.User@Example.com", "password": PASSWORD}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "new.user@example.com"
    assert set(body) == {"id", "email", "created_at"}


def test_register_creates_default_categories(alice):
    names = [c["name"] for c in alice.get("/categories").json()]
    assert len(names) == 8
    assert "Food" in names


def test_duplicate_email_is_409_ignoring_case(client, alice):
    response = client.post(
        "/auth/register", json={"email": "ALICE@example.com", "password": PASSWORD}
    )
    assert response.status_code == 409


@pytest.mark.parametrize(
    "body",
    [
        {"email": "not-an-email", "password": PASSWORD},
        {"email": "a@example.com", "password": "short"},
        {"email": "a@example.com"},
        {"email": "a@example.com", "password": PASSWORD, "is_admin": True},
    ],
)
def test_register_rejects_bad_input(client, body):
    assert client.post("/auth/register", json=body).status_code == 422


def test_a_rejected_password_is_not_echoed_back(client):
    response = client.post("/auth/register", json={"email": "bad", "password": "hunter2"})
    assert response.status_code == 422
    assert "hunter2" not in response.text


def test_login_is_case_insensitive_on_email(client, alice):
    response = client.post(
        "/auth/login", data={"username": "Alice@Example.com", "password": PASSWORD}
    )
    assert response.status_code == 200
    assert response.json()["token_type"] == "bearer"
    assert response.json()["expires_in"] == 3600


@pytest.mark.parametrize(
    ("username", "password"),
    [
        ("alice@example.com", "wrong-password"),
        ("nobody@example.com", PASSWORD),
        ("nul\x00@example.com", PASSWORD),
    ],
)
def test_bad_login_is_401_with_one_message(client, alice, username, password):
    response = client.post("/auth/login", data={"username": username, "password": password})
    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect email or password"


@pytest.mark.parametrize(
    "path", ["/categories", "/expenses", "/expenses/1", "/summaries/categories"]
)
def test_endpoints_require_a_token(client, path):
    response = client.get(path)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


def test_a_hand_made_valid_token_is_accepted(client, alice):
    """Guards the rejection tests below: make_token itself must be able to succeed."""
    user_id = jwt.decode(
        alice.headers["Authorization"].removeprefix("Bearer "), SECRET, algorithms=["HS256"]
    )["sub"]
    headers = {"Authorization": f"Bearer {make_token(sub=user_id)}"}
    assert client.get("/categories", headers=headers).status_code == 200

    expired = make_token(sub=user_id, exp=datetime.now(UTC) - timedelta(seconds=1))
    wrong_key = make_token(sub=user_id, secret="another-secret-that-is-32-characters-long")
    no_expiry = make_token(sub=user_id, exp=None)
    for token in (expired, wrong_key, no_expiry):
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/categories", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "token",
    [
        "garbage",
        make_token(sub="not-a-number"),
        make_token(sub="999999999"),
        jwt.encode({"sub": "1", "exp": 9999999999}, key=None, algorithm="none"),
    ],
)
def test_unusable_tokens_are_rejected(client, token):
    response = client.get("/categories", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}
