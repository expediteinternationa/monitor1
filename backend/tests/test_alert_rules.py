import asyncio
from datetime import datetime, timedelta, timezone

import live_server
from file_store import FileStore


def _settings():
    return {
        "enabled": True,
        "recipients": ["ops@example.com"],
        "notify_cpu": True,
        "notify_memory": True,
        "notify_source_offline": True,
        "notify_vm_offline": True,
        "notify_website_down": True,
        "notify_tls_expiry": True,
        "notify_recovery": True,
        "cpu_threshold": 150,
        "cpu_minutes": 1,
        "memory_threshold": 85,
        "memory_minutes": 1,
        "source_offline_minutes": 1,
        "website_down_checks": 2,
        "tls_expiry_days": 30,
    }


def _configure(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    monkeypatch.setattr(live_server, "file_store", store)
    monkeypatch.setattr(live_server, "_alert_settings", _settings())
    sent = []
    monkeypatch.setattr(live_server, "send_email", lambda *args: sent.append(args))
    return store, sent


def test_sustained_cpu_above_100_percent_sends_alert_and_recovery(tmp_path, monkeypatch):
    store, sent = _configure(tmp_path, monkeypatch)
    fixed_now = datetime.now(timezone.utc).replace(microsecond=0)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(live_server, "datetime", FixedDateTime)
    source_id = "agent-test"
    for offset in (61, 30, 0):
        store.append_record("host-metrics", {
            "ts": (fixed_now - timedelta(seconds=offset)).isoformat(),
            "key": source_id,
            "cpu": 160,
        })

    asyncio.run(live_server.evaluate_host_metric_alert(source_id, "test-vm", "cpu", 160))
    assert [alert["type"] for alert in store.alerts()] == ["cpu"]
    assert len(sent) == 1

    asyncio.run(live_server.evaluate_host_metric_alert(source_id, "test-vm", "cpu", 140))
    assert [alert["type"] for alert in store.alerts()] == ["cpu_recovered", "cpu"]
    assert len(sent) == 2


def test_source_and_agent_vm_offline_alerts_recover(tmp_path, monkeypatch):
    store, _sent = _configure(tmp_path, monkeypatch)
    fixed_now = datetime.now(timezone.utc).replace(microsecond=0)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(live_server, "datetime", FixedDateTime)
    old = fixed_now - timedelta(minutes=2)
    agents = [{"id": "agent-id", "name": "test-vm", "last_seen": old.isoformat()}]
    monkeypatch.setattr(store, "agents", lambda: agents)
    monkeypatch.setattr(live_server, "_snapshot", {
        "host": {"hostname": "docker-host"},
        "containers": [],
        "updated_at": old,
        "error": None,
    })

    asyncio.run(live_server.evaluate_fleet_source_status())
    assert {alert["type"] for alert in store.alerts()} == {"source_offline", "vm_offline"}

    agents[0]["last_seen"] = fixed_now.isoformat()
    monkeypatch.setattr(live_server, "_snapshot", {
        "host": {"hostname": "docker-host"},
        "containers": [],
        "updated_at": fixed_now,
        "error": None,
    })
    asyncio.run(live_server.evaluate_fleet_source_status())
    assert {alert["type"] for alert in store.alerts()} == {
        "source_offline", "source_recovered", "vm_offline", "vm_recovered",
    }


def test_gcp_vm_offline_alert_recovers_when_running(tmp_path, monkeypatch):
    store, _sent = _configure(tmp_path, monkeypatch)

    asyncio.run(live_server.evaluate_gcp_vm_status([{
        "id": "vm-id",
        "name": "test-vm",
        "status": "TERMINATED",
    }]))
    asyncio.run(live_server.evaluate_gcp_vm_status([{
        "id": "vm-id",
        "name": "test-vm",
        "status": "RUNNING",
    }]))

    assert [alert["type"] for alert in store.alerts()] == ["vm_recovered", "vm_offline"]


def test_website_and_tls_alert_thresholds_are_configurable(tmp_path, monkeypatch):
    store, _sent = _configure(tmp_path, monkeypatch)
    site = {"id": "site-id", "name": "Main site", "url": "https://example.com"}
    live_server._alert_settings["website_down_checks"] = 3
    live_server._alert_settings["tls_expiry_days"] = 15

    asyncio.run(live_server.evaluate_website_alerts(
        site, {"up": False, "error": "connection failed"}, 2,
    ))
    asyncio.run(live_server.evaluate_website_alerts(
        site, {
            "up": True,
            "tls": {"days_remaining": 16, "expires_at": "2027-01-01T00:00:00+00:00"},
        }, 0,
    ))
    assert store.alerts() == []

    asyncio.run(live_server.evaluate_website_alerts(
        site, {"up": False, "error": "connection failed"}, 3,
    ))
    asyncio.run(live_server.evaluate_website_alerts(
        site, {
            "up": True,
            "tls": {"days_remaining": 15, "expires_at": "2027-01-01T00:00:00+00:00"},
        }, 0,
    ))

    assert [alert["type"] for alert in store.alerts()] == [
        "tls_expiry", "website_recovered", "website_down",
    ]
