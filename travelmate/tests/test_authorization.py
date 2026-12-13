"""Authorization: the policy engine (RBAC, ABAC, ReBAC, PBAC) and the routes that use it."""

import json
from datetime import date, timedelta

import pytest
from test_accounts import env, make_trip, signup  # noqa: F401  (env is a fixture)

from app.trust.policy import CONDITIONS, OPERATOR, Resource, Subject, authorize, load_policies

ADMIN = Subject(id="a", role="admin")
USER = Subject(id="u", role="user")
OWNER, EDITOR, VIEWER, STRANGER = (Subject(id=i, role="user") for i in ("o", "e", "v", "s"))


def trip(end=None, shares=None):
    end = end or (date.today() + timedelta(days=5))
    return Resource("trip", {"owner_id": "o", "end_date": end.isoformat(),
                             "shares": {"e": "editor", "v": "viewer"} if shares is None else shares})


# --- PBAC: the rules are data, checked when loaded ---------------------------------------------

def test_every_rule_names_a_model_and_only_known_conditions():
    rules = load_policies()
    assert {r["model"] for r in rules} == {"RBAC", "ABAC", "ReBAC"}
    assert all(c in CONDITIONS for r in rules for c in r.get("when", []))


def test_a_typo_in_the_policy_file_stops_the_app(tmp_path):
    bad = tmp_path / "p.json"
    bad.write_text(json.dumps({"policies": [{"id": "x", "effect": "allow", "actions": ["*"], "when": ["rol:admin"]}]}))
    with pytest.raises(ValueError, match="rol:admin"):
        load_policies(bad)


def test_nothing_matching_is_a_deny_and_a_deny_beats_an_allow():
    assert authorize(USER, "something:new") == authorize(USER, "something:new")  # stable
    assert not authorize(USER, "something:new").allowed and authorize(USER, "something:new").policy is None
    rules = (
        {"id": "allow-all", "effect": "allow", "actions": ["*"]},
        {"id": "no-delete", "effect": "deny", "actions": ["trip:delete"]},
    )
    assert authorize(USER, "trip:read", trip(), rules).allowed
    assert authorize(USER, "trip:delete", trip(), rules).policy == "no-delete"


# --- RBAC: roles -------------------------------------------------------------------------------

def test_roles_decide_the_admin_console_and_unlimited_ai():
    assert authorize(ADMIN, "admin:users").allowed and not authorize(USER, "admin:users").allowed
    assert authorize(ADMIN, "ai:unlimited").allowed and authorize(OPERATOR, "ai:unlimited").allowed
    assert not authorize(USER, "ai:unlimited").allowed and not authorize(Subject.of(None), "ai:unlimited").allowed
    assert authorize(ADMIN, "place:read_hidden").allowed and not authorize(USER, "place:read_hidden").allowed


# --- ABAC: attributes --------------------------------------------------------------------------

def test_a_locked_account_is_denied_everything_even_as_admin():
    locked = Subject(id="o", role="admin", status="locked")
    assert authorize(locked, "admin:users").policy == "locked-account"
    assert not authorize(locked, "trip:read", trip()).allowed


def test_after_a_trip_ends_only_its_owner_may_change_it():
    ended = trip(end=date.today() - timedelta(days=1))
    assert authorize(EDITOR, "trip:edit", trip()).allowed
    assert authorize(EDITOR, "trip:edit", ended).policy == "ended-trip-frozen-for-guests"
    assert authorize(OWNER, "trip:edit", ended).allowed
    assert authorize(EDITOR, "trip:read", ended).allowed  # still readable


def test_a_trip_is_shared_with_at_most_ten_people():
    full = trip(shares={f"p{i}": "viewer" for i in range(10)})
    assert authorize(OWNER, "trip:share", trip()).allowed
    assert authorize(OWNER, "trip:share", full).policy == "share-limit"


# --- ReBAC: relations to the trip ----------------------------------------------------------------

@pytest.mark.parametrize(("who", "allowed"), [
    (OWNER, {"trip:read", "trip:edit", "trip:delete", "trip:share", "trip:leave"}),
    (EDITOR, {"trip:read", "trip:edit", "trip:leave"}),
    (VIEWER, {"trip:read", "trip:leave"}),
    (STRANGER, set()),
    (ADMIN, set()),  # being admin gives no access to someone's private trip
])
def test_what_each_relation_may_do_with_a_trip(who, allowed):
    actions = {"trip:read", "trip:edit", "trip:delete", "trip:share", "trip:leave"}
    assert {a for a in actions if authorize(who, a, trip()).allowed} == allowed


# --- API: the same rules through the routes ------------------------------------------------------

def test_sharing_a_trip_through_the_api(env):  # noqa: F811
    client, _ = env
    owner, _ = signup(client)
    friend, friend_user = signup(client, "b@example.com", "B")
    stranger, _ = signup(client, "c@example.com", "C")
    saved = make_trip(client, owner)
    url = f"/api/v1/me/trips/{saved['id']}"

    assert client.get(url, headers=friend).status_code == 404  # not shared yet: cannot tell it exists
    shared = client.post(f"{url}/shares", json={"email": "B@example.com", "role": "viewer"}, headers=owner)
    assert shared.status_code == 200 and shared.json()[0]["role"] == "viewer"

    listed = client.get("/api/v1/me/trips", headers=friend).json()
    assert [(t["id"], t["access"], t["owner_name"]) for t in listed] == [(saved["id"], "viewer", "An")]
    view = client.get(url, headers=friend)
    assert view.status_code == 200 and view.json()["access"] == "viewer" and view.json()["result"]
    assert client.patch(url, json={"title": "Đổi tên"}, headers=friend).status_code == 403
    assert client.delete(url, headers=friend).status_code == 403
    assert client.post(f"{url}/shares", json={"email": "c@example.com"}, headers=friend).status_code == 403
    assert client.get(url, headers=stranger).status_code == 404

    client.post(f"{url}/shares", json={"email": "b@example.com", "role": "editor"}, headers=owner)
    renamed = client.patch(url, json={"title": "Huế cùng B"}, headers=friend)
    assert renamed.status_code == 200 and renamed.json()["access"] == "editor"
    assert client.get(url, headers=owner).json()["title"] == "Huế cùng B"

    assert client.delete(f"{url}/shares/{friend_user['id']}", headers=friend).status_code == 200  # B leaves
    assert client.get(url, headers=friend).status_code == 404


def test_share_mistakes_get_clear_answers(env):  # noqa: F811
    client, _ = env
    owner, _ = signup(client)
    url = f"/api/v1/me/trips/{make_trip(client, owner)['id']}/shares"
    assert client.post(url, json={"email": "nobody@example.com"}, headers=owner).status_code == 404
    assert client.post(url, json={"email": "an@example.com"}, headers=owner).status_code == 400
    assert client.post(url, json={"email": "x@example.com", "role": "owner"}, headers=owner).status_code == 422


def test_only_admins_reach_the_admin_console(env):  # noqa: F811
    client, _ = env
    user, _ = signup(client)
    admin, _ = signup(client, "admin@example.com", "Admin")
    assert client.get("/api/v1/admin/users", headers=user).status_code == 403
    assert client.get("/api/v1/admin/users", headers=admin).status_code == 200
    client.cookies.clear()  # signup left the admin signed in by cookie
    assert client.get("/api/v1/admin/users").status_code == 401


# --- Wiring: the policy file is read when the app is built, and the operator goes through it too ----

def test_a_bad_policy_file_stops_the_app_when_it_is_built(tmp_path, monkeypatch):
    import app.main

    bad = tmp_path / "p.json"
    bad.write_text(json.dumps({"policies": [{"id": "x", "effect": "allow", "actions": ["*"], "when": ["rol:admin"]}]}))
    monkeypatch.setattr(app.main, "load_policies", lambda: load_policies(bad))
    with pytest.raises(ValueError, match="rol:admin"):
        app.main.create_app()


async def test_the_operator_token_is_unlimited_by_policy_not_by_an_if(monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials

    import app.trust.policy as policy
    from app.api.deps import ApiDeps

    settings = SimpleNamespace(travelmate_api_token="op-token", travelmate_daily_plans=3, travelmate_daily_chats=3)
    deps, token = ApiDeps(settings, store=None), HTTPAuthorizationCredentials(scheme="Bearer", credentials="op-token")
    assert await deps.quota_owner(None, token, "plan") is None  # rule operator-ai: not limited, nobody charged

    without = tuple(r for r in load_policies() if r["id"] != "operator-ai")
    monkeypatch.setattr(policy, "load_policies", lambda: without)
    with pytest.raises(HTTPException) as denied:
        await deps.quota_owner(None, token, "plan")
    assert denied.value.status_code == 403
