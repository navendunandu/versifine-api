import pytest
from sqlalchemy.exc import IntegrityError

from app.models import Expense

BODY = {"amount": "12.50", "description": "Lunch", "spent_on": "2026-01-15"}


def descriptions(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["description"] for item in response.json()["items"]]


# CRUD


def test_create_and_get(alice):
    food = alice.category("Food")
    created = alice.post("/expenses", json={**BODY, "category_id": food})
    assert created.status_code == 201
    expense = created.json()
    assert expense["amount"] == "12.50"
    assert expense["category_id"] == food
    assert created.headers["Location"] == f"/expenses/{expense['id']}"
    assert "Idempotent-Replayed" not in created.headers
    assert alice.get(created.headers["Location"]).json() == expense


@pytest.mark.parametrize(
    "change",
    [
        {"amount": "0"},
        {"amount": "-5"},
        {"amount": "1.234"},
        {"amount": "10000000000.00"},
        {"amount": "NaN"},
        {"amount": "Infinity"},
        {"amount": None},
        {"description": ""},
        {"description": "   "},
        {"description": "x" * 256},
        {"description": "a\x00b"},
        {"spent_on": "2026-02-30"},
        {"spent_on": None},
        {"category_id": 0},
        {"category_id": 2**63},
        {"category_id": 999_999_999},
        {"ammount": "5"},
    ],
)
def test_create_rejects_bad_input(alice, change):
    assert alice.post("/expenses", json={**BODY, **change}).status_code == 422


@pytest.mark.parametrize(
    "raw",
    [
        rb'{"amount": "1.00", "description": "\ud800", "spent_on": "2026-01-15"}',
        rb'{"amount": "1.00", "description": "x", "spent_on": "2026-01-15", "\ud800": 1}',
        rb'{"amount": NaN, "description": "x", "spent_on": "2026-01-15"}',
        rb"not json",
    ],
)
def test_unencodable_input_is_422_not_500(alice, raw):
    headers = {"Content-Type": "application/json"}
    assert alice.post("/expenses", content=raw, headers=headers).status_code == 422


def test_largest_amount_is_stored_exactly(alice):
    assert alice.add(amount="9999999999.99")["amount"] == "9999999999.99"


def test_patch_changes_only_the_given_fields(alice):
    expense = alice.add(category_id=alice.category("Food"))
    response = alice.patch(f"/expenses/{expense['id']}", json={"amount": "99.99"})
    assert response.status_code == 200
    changed = response.json()
    assert changed["amount"] == "99.99"
    for field in ("description", "spent_on", "category_id"):
        assert changed[field] == expense[field]


def test_patch_null_clears_the_category(alice):
    expense = alice.add(category_id=alice.category("Food"))
    response = alice.patch(f"/expenses/{expense['id']}", json={"category_id": None})
    assert response.json()["category_id"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"amount": None},
        {"description": None},
        {"spent_on": None},
        {"amount": "0"},
        {"category_id": 999_999_999},
        {"unknown": 1},
    ],
)
def test_patch_rejects_bad_input(alice, change):
    expense = alice.add()
    url = f"/expenses/{expense['id']}"
    assert alice.patch(url, json=change).status_code == 422
    assert alice.get(url).json() == expense


def test_delete(alice):
    url = f"/expenses/{alice.add()['id']}"
    assert alice.delete(url).status_code == 204
    assert alice.get(url).status_code == 404
    assert alice.delete(url).status_code == 404


# Isolation between users


def test_another_users_expense_is_404(alice, bob):
    expense = alice.add()
    url = f"/expenses/{expense['id']}"
    assert bob.get(url).status_code == 404
    assert bob.patch(url, json={"amount": "1.00"}).status_code == 404
    assert bob.delete(url).status_code == 404
    assert bob.get("/expenses").json()["total"] == 0
    assert alice.get(url).json() == expense


def test_another_users_category_cannot_be_used(alice, bob):
    food = alice.category("Food")
    assert bob.post("/expenses", json={**BODY, "category_id": food}).status_code == 422
    url = f"/expenses/{bob.add()['id']}"
    assert bob.patch(url, json={"category_id": food}).status_code == 422


def test_the_database_itself_rejects_another_users_category(alice, bob, new_session):
    food = alice.category("Food")
    expense_id = bob.add()["id"]
    with new_session() as session:
        session.get(Expense, expense_id).category_id = food
        with pytest.raises(IntegrityError):
            session.flush()


# Filters


@pytest.fixture
def populated(alice):
    food, transport = alice.category("Food"), alice.category("Transport")
    alice.add("10.00", "Coffee beans", "2026-01-05", category_id=food)
    alice.add("250.00", "Train ticket", "2026-01-20", category_id=transport)
    alice.add("40.00", "Coffee shop", "2026-02-01", category_id=food)
    alice.add("99.00", "100% cotton_shirt", "2026-02-10")
    return alice


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"uncategorized": True}, ["100% cotton_shirt"]),
        ({"date_from": "2026-02-01"}, ["100% cotton_shirt", "Coffee shop"]),
        ({"date_to": "2026-01-20"}, ["Train ticket", "Coffee beans"]),
        ({"date_from": "2026-01-20", "date_to": "2026-01-20"}, ["Train ticket"]),
        ({"min_amount": "99.00"}, ["100% cotton_shirt", "Train ticket"]),
        ({"max_amount": "40.00"}, ["Coffee shop", "Coffee beans"]),
        ({"min_amount": "40", "max_amount": "99"}, ["100% cotton_shirt", "Coffee shop"]),
        ({"q": "COFFEE"}, ["Coffee shop", "Coffee beans"]),
        ({"q": "%"}, ["100% cotton_shirt"]),
        ({"q": "_"}, ["100% cotton_shirt"]),
        ({"q": "coffee", "min_amount": "20"}, ["Coffee shop"]),
        ({"q": "nothing"}, []),
    ],
)
def test_filters(populated, params, expected):
    assert descriptions(populated.get("/expenses", params=params)) == expected


def test_filter_by_category(populated):
    params = {"category_id": populated.category("Food")}
    assert descriptions(populated.get("/expenses", params=params)) == [
        "Coffee shop",
        "Coffee beans",
    ]


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        ("spent_on", ["Coffee beans", "Train ticket", "Coffee shop", "100% cotton_shirt"]),
        ("-spent_on", ["100% cotton_shirt", "Coffee shop", "Train ticket", "Coffee beans"]),
        ("amount", ["Coffee beans", "Coffee shop", "100% cotton_shirt", "Train ticket"]),
        ("-amount", ["Train ticket", "100% cotton_shirt", "Coffee shop", "Coffee beans"]),
        ("created_at", ["Coffee beans", "Train ticket", "Coffee shop", "100% cotton_shirt"]),
        ("-created_at", ["100% cotton_shirt", "Coffee shop", "Train ticket", "Coffee beans"]),
    ],
)
def test_sorting(populated, sort, expected):
    assert descriptions(populated.get("/expenses", params={"sort": sort})) == expected


@pytest.mark.parametrize(
    "params",
    [
        {"date_from": "2026-02-01", "date_to": "2026-01-01"},
        {"min_amount": "10", "max_amount": "5"},
        {"min_amount": "-1"},
        {"category_id": 1, "uncategorized": True},
        {"sort": "password_hash"},
        {"page": 0},
        {"page_size": 0},
        {"page_size": 101},
        {"q": ""},
        {"q": "a\x00b"},
        {"pagesize": 5},
    ],
)
def test_bad_query_is_422(alice, params):
    assert alice.get("/expenses", params=params).status_code == 422


# Pagination


def test_pages_cover_every_row_once(alice):
    # Same date on every row, so only the id tiebreaker gives a stable order.
    ids = [alice.add(description=f"Item {n}")["id"] for n in range(5)]
    seen = []
    for page in (1, 2, 3):
        body = alice.get("/expenses", params={"page": page, "page_size": 2}).json()
        assert (body["total"], body["pages"], body["page"]) == (5, 3, page)
        seen += [item["id"] for item in body["items"]]
    assert seen == ids[::-1]


def test_page_past_the_end_is_empty(alice):
    alice.add()
    body = alice.get("/expenses", params={"page": 9}).json()
    assert body["items"] == []
    assert (body["total"], body["pages"]) == (1, 1)


def test_no_expenses(alice):
    body = alice.get("/expenses").json()
    assert (body["items"], body["total"], body["pages"]) == ([], 0, 0)


# Idempotency


def test_same_key_and_body_creates_one_expense(alice):
    headers = {"Idempotency-Key": "abc"}
    first = alice.post("/expenses", json=BODY, headers=headers)
    second = alice.post("/expenses", json={**BODY, "amount": "12.5"}, headers=headers)
    assert first.status_code == second.status_code == 201
    assert "Idempotent-Replayed" not in first.headers
    assert second.headers["Idempotent-Replayed"] == "true"
    assert first.json() == second.json()
    assert alice.get("/expenses").json()["total"] == 1


def test_same_key_with_a_different_body_is_409(alice):
    headers = {"Idempotency-Key": "abc"}
    alice.post("/expenses", json=BODY, headers=headers)
    response = alice.post("/expenses", json={**BODY, "amount": "99.00"}, headers=headers)
    assert response.status_code == 409
    assert alice.get("/expenses").json()["total"] == 1


def test_replay_succeeds_after_the_category_is_gone(alice):
    travel = alice.post("/categories", json={"name": "Travel"}).json()["id"]
    body, headers = {**BODY, "category_id": travel}, {"Idempotency-Key": "abc"}
    expense = alice.post("/expenses", json=body, headers=headers).json()
    alice.patch(f"/expenses/{expense['id']}", json={"category_id": None})
    assert alice.delete(f"/categories/{travel}").status_code == 204
    replay = alice.post("/expenses", json=body, headers=headers)
    assert replay.status_code == 201
    assert replay.json()["id"] == expense["id"]


def test_without_a_key_duplicates_are_allowed(alice):
    alice.add()
    alice.add()
    assert alice.get("/expenses").json()["total"] == 2


def test_keys_are_scoped_to_the_user(alice, bob):
    headers = {"Idempotency-Key": "abc"}
    first = alice.post("/expenses", json=BODY, headers=headers).json()
    second = bob.post("/expenses", json=BODY, headers=headers).json()
    assert first["id"] != second["id"]


@pytest.mark.parametrize("key", ["", "x" * 256])
def test_bad_key_is_422(alice, key):
    headers = {"Idempotency-Key": key}
    assert alice.post("/expenses", json=BODY, headers=headers).status_code == 422
