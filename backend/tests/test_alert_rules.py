import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

import live_server
from file_store import FileStore


def _settings():
    return {
        "id": "test-profile",
        "number": 1,
        "enabled": True,
        "recipients": ["ops@example.com"],
        "notify_stopped": True,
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
    settings = _settings()
    monkeypatch.setattr(live_server, "file_store", store)
    monkeypatch.setattr(live_server, "_alert_settings", settings)
    monkeypatch.setattr(live_server, "_alert_profiles", [settings])
    sent = []
    monkeypatch.setattr(live_server, "send_email", lambda *args: sent.append(args))
    return store, sent


def test_saving_alert_settings_enables_emails_and_delete_preserves_history(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    monkeypatch.setattr(live_server, "file_store", store)
    monkeypatch.setattr(live_server, "_alert_settings", dict(live_server._default_alert_settings))
    monkeypatch.setattr(live_server, "_alert_profiles", [])
    monkeypatch.setattr(live_server, "_alert_next_profile_number", 1)
    monkeypatch.setattr(live_server, "smtp_configured", lambda: True)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(live_server.update_alert_settings(live_server.AlertSettings()))
    assert exc_info.value.status_code == 400

    first = asyncio.run(live_server.update_alert_settings(
        live_server.AlertSettings(
            recipients=["ops@example.com"],
            notify_cpu=True,
            notify_memory=False,
        )
    ))
    second = asyncio.run(live_server.update_alert_settings(
        live_server.AlertSettings(
            recipients=["admin@example.com"],
            notify_cpu=False,
            notify_memory=True,
        )
    ))
    assert first["enabled"] is True
    assert [profile["number"] for profile in second["profiles"]] == [1, 2]
    assert second["profiles"][0]["notify_cpu"] is True
    assert second["profiles"][0]["notify_memory"] is False
    assert second["profiles"][1]["notify_cpu"] is False
    assert second["profiles"][1]["notify_memory"] is True

    activity = {"id": "alert-1", "message": "Test alert", "emailed": True}
    store.append_alert(activity)
    deleted = asyncio.run(live_server.delete_alert_profile(first["created_profile"]["id"]))

    assert deleted["enabled"] is True
    assert [profile["number"] for profile in deleted["profiles"]] == [2]
    assert store.alerts() == [activity]

    deleted_all = asyncio.run(live_server.delete_alert_settings())
    assert deleted_all["enabled"] is False
    assert deleted_all["profiles"] == []
    assert store.alerts() == [activity]


def test_sustained_cpu_above_100_percent_sends_alert_and_recovery(tmp_path, monkeypatch):
    store, sent = _configure(tmp_path, monkeypatch)
    second_profile = {**_settings(), "id": "second-profile", "number": 2, "notify_cpu": False}
    monkeypatch.setattr(live_server, "_alert_profiles", [live_server._alert_profiles[0], second_profile])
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
    assert store.alerts()[0]["emailed"] is True
    assert store.alerts()[0]["alert_profile_id"] == "test-profile"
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


def test_container_stop_remove_and_recovery_alerts_are_profile_scoped(tmp_path, monkeypatch):
    store, _sent = _configure(tmp_path, monkeypatch)
    asyncio.run(live_server.evaluate_container_status_alerts(
        "agent-test",
        "test-vm",
        [],
        [{"id": "container-id", "name": "web", "state": "running"}],
    ))
    asyncio.run(live_server.evaluate_container_status_alerts(
        "agent-test",
        "test-vm",
        [{"id": "container-id", "name": "web", "state": "running"}],
        [],
    ))
    asyncio.run(live_server.evaluate_container_status_alerts(
        "agent-test",
        "test-vm",
        [],
        [{"id": "container-id", "name": "web", "state": "running"}],
    ))
    asyncio.run(live_server.evaluate_container_status_alerts(
        "agent-test",
        "test-vm",
        [{"id": "container-id", "name": "web", "state": "running"}],
        [{"id": "container-id", "name": "web", "state": "exited"}],
    ))

    assert [alert["type"] for alert in store.alerts()] == ["stopped", "recovered", "stopped"]
    assert "removed" in store.alerts()[2]["message"]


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
    live_server._alert_profiles[0]["website_down_checks"] = 3
    live_server._alert_profiles[0]["tls_expiry_days"] = 15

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


def test_smtp_test_uses_unsaved_recipients_and_deduplicates(monkeypatch):
    sent = []
    settings = _settings()
    monkeypatch.setattr(live_server, "_alert_settings", settings)
    monkeypatch.setattr(live_server, "send_email", lambda *args: sent.append(args))
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "monitor@example.com")
    monkeypatch.delenv("SMTP_USER", raising=False)
    monkeypatch.delenv("SMTP_USERNAME", raising=False)
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)

    result = asyncio.run(live_server.test_alert(
        live_server.AlertTestRequest(recipients=[" ops@example.com ", "ops@example.com"]),
    ))

    assert result == {"ok": True, "sent_to": ["ops@example.com"]}
    assert len(sent) == 1
    assert sent[0][0] == "ops@example.com"


def test_smtp_test_rejects_invalid_submitted_recipient(monkeypatch):
    monkeypatch.setattr(live_server, "_alert_settings", _settings())
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "monitor@example.com")

    try:
        asyncio.run(live_server.test_alert(
            live_server.AlertTestRequest(recipients=["not-an-email"]),
        ))
    except live_server.HTTPException as exc:
        assert exc.status_code == 400
        assert "valid" in exc.detail.lower()
    else:
        raise AssertionError("Invalid recipient should be rejected")


def test_website_down_email_includes_billing_totals(tmp_path, monkeypatch):
    store, sent = _configure(tmp_path, monkeypatch)
    site = {"id": "site-id", "name": "Main site", "url": "https://example.com"}
    start = datetime.now(timezone.utc) - timedelta(minutes=5)
    entry = store.create_billing_entry(site, start.isoformat(), None, 1000, "INR")
    store.record_billing_check(site["id"], {
        "checked_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
        "up": True,
        "consecutive_failures": 0,
    }, down_threshold=2)

    asyncio.run(live_server.evaluate_website_alerts(
        site,
        {"up": False, "error": "connection failed"},
        consecutive_failures=2,
    ))

    assert len(sent) == 1
    assert "Website billing totals" in sent[0][2]
    assert "live" in sent[0][2]
    assert "downtime" in sent[0][2]
    assert "estimated payable INR" in sent[0][2]
