import pytest

STATEMENT = """Date,Description,Amount
2026-01-02,Grocery store,-450.75
2026-01-03,Salary,50000.00
2026-01-04,"Dinner, two people",-1200
"""


def upload(api, content: str | bytes):
    if isinstance(content, str):
        content = content.encode()
    return api.post("/expenses/import", files={"file": ("statement.csv", content, "text/csv")})


def rows(*lines: str) -> str:
    return "\n".join(["date,description,amount", *lines])


def test_imports_debits_and_skips_credits(alice):
    response = upload(alice, STATEMENT)
    assert response.status_code == 200
    assert response.json() == {
        "rows": 3,
        "imported": 2,
        "duplicates": 0,
        "skipped_credits": 1,
        "errors": [],
    }
    items = alice.get("/expenses", params={"sort": "spent_on"}).json()["items"]
    assert [(i["spent_on"], i["description"], i["amount"], i["category_id"]) for i in items] == [
        ("2026-01-02", "Grocery store", "450.75", None),
        ("2026-01-04", "Dinner, two people", "1200.00", None),
    ]


def test_uploading_the_same_file_again_adds_nothing(alice):
    upload(alice, STATEMENT)
    again = upload(alice, STATEMENT).json()
    assert (again["imported"], again["duplicates"], again["skipped_credits"]) == (0, 2, 1)
    assert alice.get("/expenses").json()["total"] == 2


def test_overlapping_statements_import_only_the_new_rows(alice):
    upload(alice, rows("2026-01-01,A,-1.00", "2026-01-02,B,-2.00"))
    result = upload(alice, rows("2026-01-02,B,-2.00", "2026-01-03,C,-3.00")).json()
    assert (result["imported"], result["duplicates"]) == (1, 1)


def test_identical_rows_in_one_file_are_separate_purchases(alice):
    content = rows("2026-01-02,Coffee,-80.00", "2026-01-02,Coffee,-80.00")
    assert upload(alice, content).json()["imported"] == 2
    assert upload(alice, content).json()["duplicates"] == 2


def test_formatting_differences_still_count_as_duplicates(alice):
    upload(alice, rows("2026-01-02,Coffee Shop,-80.00"))
    result = upload(alice, rows("2026-01-02,  coffee   shop ,-80")).json()
    assert (result["imported"], result["duplicates"]) == (0, 1)


def test_users_can_import_the_same_file(alice, bob):
    assert upload(alice, STATEMENT).json()["imported"] == 2
    assert upload(bob, STATEMENT).json()["imported"] == 2
    assert alice.get("/expenses").json()["total"] == 2


def test_bad_rows_are_reported_and_good_rows_still_import(alice):
    result = upload(
        alice,
        rows(
            "2026-01-01,Good,-1.00",
            "01/02/2026,Wrong date format,-1.00",
            "2026-02-30,No such day,-1.00",
            "20260103,Compact date,-1.00",
            "2026-01-04,,-1.00",
            f"2026-01-05,{'x' * 256},-1.00",
            "2026-01-06,Zero,0.00",
            "2026-01-07,Not a number,abc",
            "2026-01-08,NaN,NaN",
            "2026-01-09,Three decimals,-1.234",
            "2026-01-10,Exponent,-1e3",
            "2026-01-11,Too big,-10000000000.00",
            "2026-01-12,Missing column",
            "2026-01-13,Extra column,-1.00,x",
            "2026-01-14,Nul\x00byte,-1.00",
            "",
            "2026-01-15,Also good,-2.00",
        ),
    ).json()
    assert result["imported"] == 2
    assert [error["line"] for error in result["errors"]] == list(range(3, 17))
    # Every row is accounted for exactly once; the blank line is not a row.
    accounted = result["imported"] + result["duplicates"] + result["skipped_credits"]
    assert result["rows"] == 16 == accounted + len(result["errors"])


def test_excel_bom_and_crlf_are_accepted(alice):
    content = b"\xef\xbb\xbf" + STATEMENT.replace("\n", "\r\n").encode()
    assert upload(alice, content).json()["imported"] == 2


def test_header_only_file_is_fine(alice):
    assert upload(alice, "date,description,amount\n").json()["rows"] == 0


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"2026-01-01,No header,-1.00\n",
        b"date,amount,description\n2026-01-01,-1.00,Swapped\n",
        b"date,description,amount\n2026-01-01,Caf\xe9,-1.00\n",
        b'date,description,amount\n2026-01-01,"Unclosed,-1.00\n',
    ],
)
def test_unreadable_files_are_422(alice, content):
    assert upload(alice, content).status_code == 422
    assert alice.get("/expenses").json()["total"] == 0


def test_row_limit(alice):
    line = "2026-01-01,Bulk,-1.00"
    assert upload(alice, rows(*[line] * 5001)).status_code == 422
    assert upload(alice, rows(*[line] * 5000)).json()["imported"] == 5000


def test_size_limit(alice):
    assert upload(alice, b"x" * (2 * 1024 * 1024 + 1)).status_code == 413


def test_missing_file_is_422(alice):
    assert alice.post("/expenses/import").status_code == 422


def test_import_requires_a_token(client):
    response = client.post("/expenses/import", files={"file": ("s.csv", STATEMENT)})
    assert response.status_code == 401
