import pytest


def test_create_rename_delete(alice):
    created = alice.post("/categories", json={"name": "  Travel "})
    assert created.status_code == 201
    assert created.json()["name"] == "Travel"
    url = f"/categories/{created.json()['id']}"

    renamed = alice.patch(url, json={"name": "Trips"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Trips"

    assert alice.delete(url).status_code == 204
    assert alice.delete(url).status_code == 404


def test_list_is_sorted_by_name(alice):
    names = [c["name"] for c in alice.get("/categories").json()]
    assert names == sorted(names)


def test_duplicate_name_is_409_ignoring_case(alice):
    assert alice.post("/categories", json={"name": "FOOD"}).status_code == 409
    url = f"/categories/{alice.category('Health')}"
    assert alice.patch(url, json={"name": "food"}).status_code == 409


def test_changing_only_the_case_is_allowed(alice):
    url = f"/categories/{alice.category('Food')}"
    assert alice.patch(url, json={"name": "FOOD"}).status_code == 200


def test_two_users_can_share_a_name(alice, bob):
    assert alice.post("/categories", json={"name": "Travel"}).status_code == 201
    assert bob.post("/categories", json={"name": "Travel"}).status_code == 201


@pytest.mark.parametrize("name", ["", "   ", "x" * 51, "a\x00b", None])
def test_bad_names_are_422(alice, name):
    assert alice.post("/categories", json={"name": name}).status_code == 422


def test_category_in_use_cannot_be_deleted(alice):
    food = alice.category("Food")
    expense = alice.add(category_id=food)
    assert alice.delete(f"/categories/{food}").status_code == 409

    alice.delete(f"/expenses/{expense['id']}")
    assert alice.delete(f"/categories/{food}").status_code == 204


def test_another_users_category_is_404(alice, bob):
    url = f"/categories/{alice.category('Food')}"
    assert bob.patch(url, json={"name": "Mine"}).status_code == 404
    assert bob.delete(url).status_code == 404
    assert alice.category("Food")


def test_an_id_too_large_for_the_database_is_422(alice):
    assert alice.delete(f"/categories/{2**63}").status_code == 422
