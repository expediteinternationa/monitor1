import asyncio
from datetime import datetime, timedelta, timezone

import live_server
from file_store import FileStore


def _settings():
    return {
        "id": "test-profile",
        "number": 1,
        "enabled": True,
        "recipients": ["ops@example.com"],
        "notify_memory": True,
        "notify_recovery": True,
        "memory_threshold": 85,
        "memory_minutes": 1,
    }


def test_sustained_host_memory_sends_one_alert_and_recovery(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    settings = _settings()
    monkeypatch.setattr(live_server, "file_store", store)
    monkeypatch.setattr(live_server, "_alert_settings", settings)
    monkeypatch.setattr(live_server, "_alert_profiles", [settings])
    sent = []
    monkeypatch.setattr(live_server, "send_email", lambda *args: sent.append(args))

    fixed_now = datetime.now(timezone.utc).replace(microsecond=0)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(live_server, "datetime", FixedDateTime)
    source_id = "agent-test"
    store.append_record("host-metrics", {
        "ts": (fixed_now - timedelta(seconds=61)).isoformat(),
        "key": source_id,
        "mem_pct": 90,
    })
    store.append_record("host-metrics", {
        "ts": (fixed_now - timedelta(seconds=30)).isoformat(),
        "key": source_id,
        "mem_pct": 90,
    })
    store.append_record("host-metrics", {
        "ts": fixed_now.isoformat(),
        "key": source_id,
        "mem_pct": 90,
    })

    asyncio.run(live_server.evaluate_host_memory_alert(source_id, "test-vm", 90))
    asyncio.run(live_server.evaluate_host_memory_alert(source_id, "test-vm", 90))

    alerts = store.alerts()
    assert [alert["type"] for alert in alerts] == ["memory"]
    assert len(sent) == 1
    assert alerts[0]["emailed"] is True
    assert alerts[0]["source"] == "test-vm"

    store = FileStore(tmp_path)
    monkeypatch.setattr(live_server, "file_store", store)
    asyncio.run(live_server.evaluate_host_memory_alert(source_id, "test-vm", 90))
    assert len(store.alerts()) == 1

    store.append_record("host-metrics", {
        "ts": fixed_now.isoformat(),
        "key": source_id,
        "mem_pct": 75,
    })
    asyncio.run(live_server.evaluate_host_memory_alert(source_id, "test-vm", 75))

    assert [alert["type"] for alert in store.alerts()] == ["memory_recovered", "memory"]
    assert len(sent) == 2


def test_host_memory_alert_waits_for_configured_duration(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    settings = _settings()
    monkeypatch.setattr(live_server, "file_store", store)
    monkeypatch.setattr(live_server, "_alert_settings", settings)
    monkeypatch.setattr(live_server, "_alert_profiles", [settings])
    sent = []
    monkeypatch.setattr(live_server, "send_email", lambda *args: sent.append(args))

    fixed_now = datetime.now(timezone.utc).replace(microsecond=0)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(live_server, "datetime", FixedDateTime)
    source_id = "agent-test"
    store.append_record("host-metrics", {
        "ts": (fixed_now - timedelta(seconds=30)).isoformat(),
        "key": source_id,
        "mem_pct": 90,
    })
    store.append_record("host-metrics", {
        "ts": fixed_now.isoformat(),
        "key": source_id,
        "mem_pct": 90,
    })

    asyncio.run(live_server.evaluate_host_memory_alert(source_id, "test-vm", 90))

    assert store.alerts() == []
    assert sent == []
