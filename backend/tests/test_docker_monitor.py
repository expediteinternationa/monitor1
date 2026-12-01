# Docker Monitor dashboard API regression tests
import os
import time
import uuid
import pytest

from docker_utils import is_monitor_container
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
TOKEN = os.environ.get("AGENT_TOKEN")
API = f"{BASE_URL}/api"


@pytest.fixture(scope="module")
def s():
    return requests.Session()


def test_monitor_containers_are_identified_without_hiding_inventory():
    assert is_monitor_container({"name": "monitor1-docker-api-1", "image": "tecnativa/docker-socket-proxy:latest"})
    assert is_monitor_container({"name": "monitor1-frontend-1", "image": "monitor1-frontend"})
    assert not is_monitor_container({"name": "nginx", "image": "nginx:latest"})


@pytest.fixture(scope="module")
def created_sources():
    ids = []
    yield ids
    for sid in ids:
        requests.delete(f"{API}/sources/{sid}")


AGENT_NAME = f"TEST_agent_{uuid.uuid4().hex[:6]}"
AGENT_SID = "agent-" + AGENT_NAME.lower()


def report(s, containers, token=TOKEN, name=AGENT_NAME):
    return s.post(f"{API}/agent/report", headers={"X-Agent-Token": token}, json={
        "name": name,
        "host": {"hostname": "testhost", "cpus": 4, "cpu": 33.3, "mem_total": 1000, "mem_used": 500,
                 "mem_pct": 50.0, "load1": 1.0, "load5": 0.5, "load15": 0.2},
        "containers": containers})


def ctr(cid, name, rx, tx, state="running"):
    return {"id": cid, "name": name, "image": "nginx:latest", "state": state, "status": "Up", "created": 1,
            "ports": [{"private": 80, "public": 8080, "type": "tcp", "ip": "0.0.0.0"}],
            "cpu": 5.0, "mem_used": 100, "mem_limit": 1000, "net_rx": rx, "net_tx": tx,
            "traffic": {"connections": 3, "remote_ips": 2, "top_ips": []}}


# Overview / self monitoring
class TestOverviewSelf:
    def test_overview(self, s):
        r = s.get(f"{API}/overview")
        assert r.status_code == 200
        d = r.json()
        for k in ("containers", "running", "stopped", "live_visitors", "logged_in", "cpu", "mem_pct", "sources"):
            assert k in d
        assert d["containers"] == d["running"] + d["stopped"]

    def test_self_source_and_container(self, s):
        srcs = s.get(f"{API}/sources").json()
        me = [x for x in srcs if x["id"] == "self"]
        assert me and me[0]["name"] == "Dashboard (self)" and me[0]["online"] is True
        cs = s.get(f"{API}/containers").json()
        assert any(c["name"] == "monitor-dashboard" and c["source_id"] == "self" for c in cs)
        assert all("_id" not in c for c in cs)

    def test_settings(self, s):
        d = s.get(f"{API}/settings").json()
        assert d["agent_token"] == TOKEN


# Agent ingestion
class TestAgent:
    def test_bad_token(self, s):
        assert report(s, [], token="wrong").status_code == 401
        assert s.post(f"{API}/agent/report", json={"name": "x", "host": {}, "containers": []}).status_code == 401

    def test_ingest_rates_and_removal(self, s, created_sources):
        created_sources.append(AGENT_SID)
        r = report(s, [ctr("aaa111", "TEST_web", 1000, 500), ctr("bbb222", "TEST_db", 0, 0, "exited")])
        assert r.status_code == 200
        cs = [c for c in s.get(f"{API}/containers").json() if c["source_id"] == AGENT_SID]
        assert {c["name"] for c in cs} == {"TEST_web", "TEST_db"}
        web = next(c for c in cs if c["name"] == "TEST_web")
        assert web["mem_pct"] == 10.0 and web["source_name"] == AGENT_NAME
        time.sleep(2)
        r = report(s, [ctr("aaa111", "TEST_web", 3000, 1500)])
        assert r.status_code == 200
        cs = [c for c in s.get(f"{API}/containers").json() if c["source_id"] == AGENT_SID]
        assert [c["name"] for c in cs] == ["TEST_web"], "removed container should disappear"
        assert 500 < cs[0]["rx_rate"] <= 1000, cs[0]["rx_rate"]
        assert 250 < cs[0]["tx_rate"] <= 500
        src = next(x for x in s.get(f"{API}/sources").json() if x["id"] == AGENT_SID)
        assert src["online"] and src["kind"] == "agent" and src["host"]["cpu"] == 33.3

    def test_container_history_and_host_history(self, s):
        key = f"{AGENT_SID}:aaa111"
        h = s.get(f"{API}/containers/{key}/history", params={"minutes": 15}).json()
        assert len(h) >= 2 and "cpu" in h[0] and "ts" in h[0]
        hh = s.get(f"{API}/hosts/history", params={"source_id": AGENT_SID, "minutes": 15}).json()
        assert len(hh) >= 2 and hh[-1]["cpu"] == 33.3
        assert s.get(f"{API}/hosts/history").status_code == 422

    def test_malformed_container_missing_id(self, s):
        r = report(s, [{"name": "noid"}])
        print("missing id status:", r.status_code)
        assert r.status_code in (400, 422), f"expected validation error, got {r.status_code}"

    def test_agent_script(self, s):
        r = s.get(f"{API}/agent/script.py", params={"token": TOKEN, "api_url": "https://x.example.com"})
        assert r.status_code == 200
        assert 'os.environ.get("DM_API_URL", "https://x.example.com")' in r.text
        assert f'"{TOKEN}"' in r.text and "__TOKEN__" not in r.text
        assert s.get(f"{API}/agent/script.py", params={"token": "bad"}).status_code == 401


# Tracking
class TestTracking:
    SID = "TEST_sess_" + uuid.uuid4().hex[:8]
    SID2 = "TEST_sess_" + uuid.uuid4().hex[:8]
    SITE = "TEST_site_" + uuid.uuid4().hex[:4]

    def ev(self, s, sid, typ, user="", page="/home"):
        return s.post(f"{API}/track", data=__import__("json").dumps({
            "type": typ, "site": self.SITE, "container": "TEST_web", "session_id": sid, "visitor_id": "v_" + sid,
            "user": user, "page": page, "title": "Home", "referrer": "https://google.com"}),
            headers={"Content-Type": "text/plain", "User-Agent": "Mozilla/5.0 (iPhone; Mobile) Safari/604"})

    def test_tjs(self, s):
        r = s.get(f"{API}/t.js")
        assert r.status_code == 200 and "javascript" in r.headers["content-type"] and "/api/track" in r.text

    def test_track_invalid(self, s):
        assert s.post(f"{API}/track", data="not json").status_code == 400
        assert s.post(f"{API}/track", data="{}").status_code == 400

    def test_track_flow(self, s):
        assert self.ev(s, self.SID, "view", user="TEST_alice").status_code == 200
        assert self.ev(s, self.SID2, "view").status_code == 200
        assert self.ev(s, self.SID, "ping", user="TEST_alice").status_code == 200
        ss = s.get(f"{API}/traffic/sessions", params={"site": self.SITE}).json()
        assert {x["session_id"] for x in ss} == {self.SID, self.SID2}
        a = next(x for x in ss if x["session_id"] == self.SID)
        assert a["user"] == "TEST_alice" and a["device"] == "mobile" and a["os"] == "iOS" and a["pageviews"] == 1
        pages = [p for p in s.get(f"{API}/traffic/pages").json() if p["site"] == self.SITE]
        assert pages and pages[0]["live"] == 2 and pages[0]["logged_in"] == 1 and pages[0]["views"] == 2
        assert pages[0]["visitors"] == 2 and pages[0]["users"] == ["TEST_alice"]
        # containers live_visitors matched by container name (TEST_web from agent)
        web = [c for c in s.get(f"{API}/containers").json() if c["name"] == "TEST_web"]
        assert web and web[0]["live_visitors"] >= 2 and web[0]["logged_in"] >= 1
        ov = s.get(f"{API}/overview").json()
        assert ov["live_visitors"] >= 2 and ov["logged_in"] >= 1
        # leave
        assert self.ev(s, self.SID2, "leave").status_code == 200
        ss = s.get(f"{API}/traffic/sessions", params={"site": self.SITE}).json()
        assert [x["session_id"] for x in ss] == [self.SID]

    def test_history(self, s):
        h = s.get(f"{API}/traffic/history", params={"hours": 24}).json()
        assert len(h) == 25 and sum(x["views"] for x in h) >= 2
        assert s.get(f"{API}/traffic/history", params={"hours": 24, "site": self.SITE}).json()[-1]["views"] == 2
        assert s.get(f"{API}/traffic/history", params={"hours": 0}).status_code == 422
        lh = s.get(f"{API}/traffic/live-history", params={"minutes": 60}).json()
        assert isinstance(lh, list) and len(lh) > 0 and "live" in lh[-1]


# Direct sources
class TestSources:
    def test_test_unreachable(self, s):
        r = s.post(f"{API}/sources/test", json={"name": "TEST_x", "url": "tcp://127.0.0.1:1"})
        assert r.status_code == 400 and "Could not reach Docker" in r.json()["detail"]

    def test_add_and_delete_direct(self, s, created_sources):
        r = s.post(f"{API}/sources/direct", json={"name": "TEST_direct", "url": "tcp://127.0.0.1:1"})
        assert r.status_code == 200
        sid = r.json()["id"]
        created_sources.append(sid)
        time.sleep(3)
        src = next(x for x in s.get(f"{API}/sources").json() if x["id"] == sid)
        assert src["kind"] == "direct" and src["online"] is False and src.get("error")
        assert s.delete(f"{API}/sources/{sid}").status_code == 200
        assert not any(x["id"] == sid for x in s.get(f"{API}/sources").json())

    def test_delete_self(self, s):
        assert s.delete(f"{API}/sources/self").status_code == 400

    def test_cleanup_agent(self, s):
        assert s.delete(f"{API}/sources/{AGENT_SID}").status_code == 200
        assert not any(c["source_id"] == AGENT_SID for c in s.get(f"{API}/containers").json())
