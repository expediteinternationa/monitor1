# Expedite International iteration 2: alerts, container controls/logs, visitor map
import os
import time
import uuid
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
TOKEN = os.environ.get("AGENT_TOKEN")
API = f"{BASE_URL}/api"
NGINX = "agent-test-server:abc123abc123"
REDIS = "agent-test-server:def456def456"

AGENT_NAME = f"TEST_alert_{uuid.uuid4().hex[:6]}"
AGENT_SID = "agent-" + AGENT_NAME.lower()


@pytest.fixture(scope="module")
def s():
    return requests.Session()


@pytest.fixture(scope="module", autouse=True)
def restore_settings():
    orig = requests.get(f"{API}/alerts/settings").json()
    original_profiles = orig.get("profiles") or []
    yield
    requests.delete(f"{API}/alerts/settings")
    if original_profiles:
        settings_keys = (
            "recipients", "notify_stopped", "notify_cpu", "notify_memory",
            "notify_source_offline", "notify_vm_offline", "notify_website_down",
            "notify_tls_expiry", "notify_recovery", "cpu_threshold", "cpu_minutes",
            "memory_threshold", "memory_minutes", "source_offline_minutes",
            "website_down_checks", "tls_expiry_days",
        )
        for profile in sorted(original_profiles, key=lambda item: item["number"]):
            requests.put(f"{API}/alerts/settings", json={
                key: profile[key] for key in settings_keys if key in profile
            })
    elif orig.get("enabled") and orig.get("recipients"):
        orig.pop("smtp_configured", None)
        requests.put(f"{API}/alerts/settings", json=orig)
    requests.delete(f"{API}/sources/{AGENT_SID}")


def report(s, containers):
    return s.post(f"{API}/agent/report", headers={"X-Agent-Token": TOKEN}, json={
        "name": AGENT_NAME, "host": {"cpu": 10, "mem_pct": 10, "load1": 0, "load5": 0, "load15": 0},
        "containers": containers})


def ctr(state="running", cpu=1.0):
    return {"id": "TESTc1", "name": "TEST_web", "image": "x", "state": state,
            "status": "Up" if state == "running" else "Exited (1)", "cpu": cpu,
            "mem_used": 1, "mem_limit": 10, "net_rx": 0, "net_tx": 0}


def alerts_for(s, key):
    return [a for a in s.get(f"{API}/alerts?limit=500").json() if a.get("key") == key]


# Alert settings CRUD
class TestAlertSettings:
    def test_get_settings(self, s):
        d = s.get(f"{API}/alerts/settings").json()
        for k in ("enabled", "recipients", "notify_stopped", "notify_cpu", "notify_recovery",
                  "cpu_threshold", "cpu_minutes", "smtp_configured"):
            assert k in d
        assert d["smtp_configured"] is False

    def test_save_and_persist(self, s):
        body = {"enabled": True, "recipients": [" TEST_a@example.com ", "TEST_b@example.com", ""],
                "notify_stopped": True, "notify_cpu": True, "notify_recovery": True,
                "cpu_threshold": 50, "cpu_minutes": 1}
        r = s.put(f"{API}/alerts/settings", json=body)
        assert r.status_code == 200
        assert r.json()["recipients"] == ["TEST_a@example.com", "TEST_b@example.com"]
        d = s.get(f"{API}/alerts/settings").json()
        assert d["cpu_threshold"] == 50 and d["cpu_minutes"] == 1
        assert d["recipients"] == ["TEST_a@example.com", "TEST_b@example.com"]

    def test_invalid_email(self, s):
        r = s.put(f"{API}/alerts/settings", json={"recipients": ["notanemail"]})
        assert r.status_code == 400 and "Invalid email" in r.json()["detail"]

    def test_out_of_range(self, s):
        assert s.put(f"{API}/alerts/settings", json={"cpu_minutes": 0}).status_code == 422
        assert s.put(f"{API}/alerts/settings", json={"cpu_threshold": 0}).status_code == 422

    def test_send_test_not_configured(self, s):
        r = s.post(f"{API}/alerts/test")
        assert r.status_code == 400 and r.json()["detail"] == "SMTP is not configured"


# Alert engine via a TEST_ agent
class TestAlertEngine:
    def test_stop_and_recover(self, s):
        key = f"{AGENT_SID}:TESTc1"
        assert report(s, [ctr("running")]).status_code == 200
        assert alerts_for(s, key) == []
        report(s, [ctr("exited")])
        a = alerts_for(s, key)
        assert [x["type"] for x in a] == ["stopped"]
        assert a[0]["emailed"] is False and a[0]["error"] == "SMTP is not configured"
        report(s, [ctr("exited")])  # no duplicate
        assert len(alerts_for(s, key)) == 1
        report(s, [ctr("running")])
        assert [x["type"] for x in alerts_for(s, key)] == ["recovered", "stopped"]

    def test_cpu_alert(self, s):
        key = f"{AGENT_SID}:TESTc1"
        s.put(f"{API}/alerts/settings", json={"recipients": ["TEST_a@example.com"], "cpu_threshold": 50, "cpu_minutes": 1})
        t0 = time.time()
        fired = False
        while time.time() - t0 < 75:
            report(s, [ctr("running", cpu=95)])
            if any(x["type"] == "cpu" for x in alerts_for(s, key)):
                fired = True
                break
            time.sleep(5)
        assert fired, "cpu alert did not fire within 75s"
        assert time.time() - t0 >= 40  # must wait ~0.8*cpu_minutes
        report(s, [ctr("running", cpu=2)])
        assert alerts_for(s, key)[0]["type"] == "cpu_recovered"

    def test_removed_container_alert(self, s):
        key = f"{AGENT_SID}:TESTc1"
        report(s, [])
        assert alerts_for(s, key)[0]["type"] == "stopped"
        assert "removed" in alerts_for(s, key)[0]["message"]

    def test_no_self_alerts(self, s):
        assert all(a.get("key") != "self:self" for a in s.get(f"{API}/alerts?limit=500").json())


# Container controls through the real agent + fake docker
class TestControls:
    def test_invalid_action(self, s):
        assert s.post(f"{API}/containers/{NGINX}/action", json={"action": "kill"}).status_code == 400

    def test_self_400(self, s):
        assert s.post(f"{API}/containers/self:self/action", json={"action": "stop"}).status_code == 400
        assert s.get(f"{API}/containers/self:self/logs").status_code == 400

    def test_unknown_404(self, s):
        assert s.post(f"{API}/containers/nope:nope/action", json={"action": "stop"}).status_code == 404
        assert s.get(f"{API}/containers/nope:nope/logs").status_code == 404

    def test_logs(self, s):
        r = s.get(f"{API}/containers/{NGINX}/logs?tail=50", timeout=40)
        assert r.status_code == 200
        assert r.json()["logs"].count("GET / 200") == 3
        assert "\x01" not in r.json()["logs"]

    def test_logs_tail_validation(self, s):
        assert s.get(f"{API}/containers/{NGINX}/logs?tail=5").status_code == 422

    def test_stop_start_restart(self, s):
        r = s.post(f"{API}/containers/{NGINX}/action", json={"action": "stop"}, timeout=60)
        assert r.status_code == 200 and r.json()["ok"] is True
        time.sleep(4)
        c = next(x for x in s.get(f"{API}/containers").json() if x["key"] == NGINX)
        assert c["state"] == "exited"
        r = s.post(f"{API}/containers/{NGINX}/action", json={"action": "start"}, timeout=60)
        assert r.status_code == 200
        time.sleep(4)
        c = next(x for x in s.get(f"{API}/containers").json() if x["key"] == NGINX)
        assert c["state"] == "running"
        assert s.post(f"{API}/containers/{NGINX}/action", json={"action": "restart"}, timeout=60).status_code == 200
        acts = s.get(f"{API}/containers/{NGINX}/actions").json()
        assert [a["action"] for a in acts[:3]] == ["restart", "start", "stop"] and all(a["ok"] for a in acts[:3])

    def test_agent_commands_auth(self, s):
        assert s.get(f"{API}/agent/commands?name=test-server").status_code == 401
        assert s.post(f"{API}/agent/commands/x/result", json={"ok": True}).status_code == 401


