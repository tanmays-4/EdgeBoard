"""HTTP + WebSocket API against the demo provider."""

from fastapi.testclient import TestClient

from app.main import create_app


def test_matches_health_and_websocket():
    with TestClient(create_app()) as c:
        h = c.get("/api/health").json()
        assert {x["sport"] for x in h["sports"]} == {"football", "basketball", "cricket"}
        assert all(x["demo"] for x in h["sports"])  # no keys in tests -> demo everywhere

        r = c.get("/api/matches", params={"sport": "football", "tz": "Asia/Kolkata"})
        assert r.status_code == 200
        body = r.json()
        assert body["is_demo"] and body["total"] > 0
        assert all(m["state"] == "live" for m in body["live"])
        prios = [g["competition"]["priority"] for g in body["groups"]]
        assert prios == sorted(prios)

        mid = (body["live"] or body["groups"][0]["matches"])[0]["id"]
        d = c.get(f"/api/matches/{mid}").json()
        assert d["id"] == mid and "details" in d
        assert c.get("/api/matches/999999").status_code == 404

        with c.websocket_connect("/ws/live") as ws:
            assert ws.receive_json()["type"] == "snapshot"


def test_cricket_and_bad_date():
    with TestClient(create_app()) as c:
        assert c.get("/api/matches", params={"sport": "cricket"}).status_code == 200
        assert c.get("/api/matches", params={"sport": "darts"}).status_code == 422
        assert c.get("/api/matches", params={"date": "2020-01-01"}).status_code == 400


def test_leagues_and_teams():
    with TestClient(create_app()) as c:
        c.get("/api/matches", params={"sport": "football"})          # sync demo fixtures
        comps = c.get("/api/competitions", params={"sport": "football"}).json()["competitions"]
        assert comps and comps[0]["matches"] > 0
        detail = c.get(f"/api/competitions/{comps[0]['id']}").json()
        assert detail["fixtures"] or detail["results"]
        assert detail["table"] and detail["table"][0]["rows"]          # demo provider serves a table
        any_match = (detail["results"] or detail["fixtures"])[0]
        t = c.get(f"/api/teams/{any_match['home']['id']}").json()
        assert t["team"]["name"] == any_match["home"]["name"]
        assert set(t["record"]) == {"W", "D", "L"}
        assert c.get("/api/teams/999999").status_code == 404
