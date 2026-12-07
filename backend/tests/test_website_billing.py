from datetime import datetime, timedelta, timezone

from file_store import FileStore


def test_billing_tracks_confirmed_down_interval_and_additive_backfill(tmp_path):
    store = FileStore(tmp_path)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now - timedelta(minutes=10)
    end = start + timedelta(minutes=5)
    site = {
        "id": "a" * 32,
        "name": "Main site",
        "url": "https://example.com",
    }
    entry = store.create_billing_entry(
        site,
        start.isoformat(),
        end.isoformat(),
        600,
        "INR",
    )

    def check(offset, *, up, failures=0, first_failure_at=None):
        store.record_billing_check(site["id"], {
            "checked_at": (start + timedelta(minutes=offset)).isoformat(),
            "up": up,
            "consecutive_failures": failures,
            "first_failure_at": first_failure_at,
        }, down_threshold=2)

    check(1, up=True)
    check(2, up=False, failures=1, first_failure_at=(start + timedelta(minutes=2)).isoformat())
    check(3, up=False, failures=2, first_failure_at=(start + timedelta(minutes=2)).isoformat())
    check(4, up=False, failures=3, first_failure_at=(start + timedelta(minutes=2)).isoformat())

    updated = store.add_billing_backfill(entry["id"], live_hours=1, downtime_hours=0.5)

    assert updated["live_hours"] == 1 + (60 / 3600)
    assert updated["downtime_hours"] == 0.5 + (180 / 3600)
    assert updated["amount"] == 610
    assert updated["currency"] == "INR"


def test_billing_check_gap_does_not_assume_monitor_outage_is_live(tmp_path):
    store = FileStore(tmp_path)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now - timedelta(hours=8)
    site = {"id": "b" * 32, "name": "Other site", "url": "https://example.org"}
    entry = store.create_billing_entry(site, start.isoformat(), None, 100, "USD")

    store.record_billing_check(site["id"], {
        "checked_at": (start + timedelta(minutes=1)).isoformat(),
        "up": True,
        "consecutive_failures": 0,
    }, down_threshold=2)
    store.record_billing_check(site["id"], {
        "checked_at": (start + timedelta(hours=5)).isoformat(),
        "up": True,
        "consecutive_failures": 0,
    }, down_threshold=2)
    after_gap = store.billing_summary_for_site(site["id"])[0]

    assert after_gap["live_hours"] == (60 + 90) / 3600
    assert after_gap["downtime_hours"] == 0
    assert store.add_billing_backfill(entry["id"], 2, 1)["live_hours"] > after_gap["live_hours"]


def test_removing_monitored_site_stops_its_active_billing(tmp_path):
    store = FileStore(tmp_path)
    site = store.add_site("Temporary site", "https://example.net")
    now = datetime.now(timezone.utc)
    entry = store.create_billing_entry(site, (now - timedelta(minutes=5)).isoformat(), None, 100, "USD")
    store.record_billing_check(site["id"], {
        "checked_at": (now - timedelta(minutes=1)).isoformat(),
        "up": True,
        "consecutive_failures": 0,
    }, down_threshold=2)

    assert store.delete_site(site["id"]) is True

    saved = next(row for row in store.billing_entries() if row["id"] == entry["id"])
    assert saved["active"] is False
    assert saved["ends_at"] is not None
