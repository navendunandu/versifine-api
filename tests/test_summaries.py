import pytest


def test_monthly_returns_twelve_months_with_totals(alice, bob):
    alice.add("10.00", spent_on="2026-01-01")
    alice.add("5.25", spent_on="2026-01-31")
    alice.add("7.00", spent_on="2026-12-31")
    alice.add("1000.00", spent_on="2025-12-31")
    alice.add("1000.00", spent_on="2027-01-01")
    bob.add("500.00", spent_on="2026-01-15")

    body = alice.get("/summaries/monthly", params={"year": 2026}).json()
    assert [row["month"] for row in body] == [f"2026-{m:02d}" for m in range(1, 13)]
    by_month = {row["month"]: (row["total"], row["count"]) for row in body}
    assert by_month.pop("2026-01") == ("15.25", 2)
    assert by_month.pop("2026-12") == ("7.00", 1)
    assert set(by_month.values()) == {("0.00", 0)}


@pytest.mark.parametrize("params", [{}, {"year": "abc"}, {"year": 1}, {"year": 9999}])
def test_monthly_rejects_a_bad_year(alice, params):
    assert alice.get("/summaries/monthly", params=params).status_code == 422


def test_categories_totals_shares_and_order(alice, bob):
    food, transport = alice.category("Food"), alice.category("Transport")
    alice.add("30.00", category_id=food)
    alice.add("20.00", category_id=food)
    alice.add("25.00", category_id=transport)
    alice.add("25.50")
    bob.add("500.00", category_id=bob.category("Food"))

    body = alice.get("/summaries/categories").json()
    assert body == [
        {
            "category_id": food,
            "category": "Food",
            "total": "50.00",
            "count": 2,
            "share_percent": "49.75",
        },
        {
            "category_id": None,
            "category": "Uncategorized",
            "total": "25.50",
            "count": 1,
            "share_percent": "25.37",
        },
        {
            "category_id": transport,
            "category": "Transport",
            "total": "25.00",
            "count": 1,
            "share_percent": "24.88",
        },
    ]


def test_a_real_category_named_uncategorized_stays_separate(alice):
    named = alice.post("/categories", json={"name": "Uncategorized"}).json()["id"]
    alice.add("2.00", category_id=named)
    alice.add("1.00")
    body = alice.get("/summaries/categories").json()
    assert [(row["category_id"], row["total"]) for row in body] == [(named, "2.00"), (None, "1.00")]


def test_categories_date_range_is_inclusive(alice):
    for day, amount in (("01", "1.00"), ("02", "2.00"), ("03", "4.00"), ("04", "8.00")):
        alice.add(amount, spent_on=f"2026-03-{day}")
    params = {"date_from": "2026-03-02", "date_to": "2026-03-03"}
    body = alice.get("/summaries/categories", params=params).json()
    assert [(row["total"], row["count"]) for row in body] == [("6.00", 2)]


def test_categories_with_no_expenses(alice):
    assert alice.get("/summaries/categories").json() == []


def test_categories_rejects_a_reversed_range(alice):
    params = {"date_from": "2026-03-02", "date_to": "2026-03-01"}
    assert alice.get("/summaries/categories", params=params).status_code == 422
