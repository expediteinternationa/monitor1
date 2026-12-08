import asyncio
import calendar
import json
import logging
import math
import os
import re
import smtplib
import ssl
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from docker_utils import (
    MAX_CONTAINER_FILE_BYTES,
    docker_action,
    docker_list_files,
    docker_logs,
    docker_read_text_file,
    docker_write_text_file,
    is_monitor_container,
    normalize_container_path,
    poll_docker,
)
from domain_monitor import (
    DomainMonitorError,
    configured_expiry_api_registrars,
    configured_registrar_apis,
    expiry_api_config,
    lookup_expiry_date,
    lookup_domain_resources,
    registrar_api_config,
    send_email,
    smtp_configured,
    validate_email,
    validate_email_list,
    normalize_domain,
)
from credential_store import (
    CredentialStoreError,
    credentials_key_configured,
    decrypt_credentials,
    encrypt_credentials,
)
from file_store import file_store, parse_time
from gcp_inventory import GcpInventoryError, list_gcp_firewalls, list_gcp_instances
from site_checks import _public_addresses, check_public_url, parse_public_url

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)

DOCKER_API_URL = os.environ.get("DOCKER_API_URL", "http://docker-api:2375")
POLL_INTERVAL = 10
SOURCE_ID = "docker-host"
MONITOR_SITE = "monitor-dashboard"
SUBSCRIPTION_REMINDER_TIMEZONE = timezone(timedelta(hours=5, minutes=30), "Asia/Kolkata")
SUBSCRIPTION_REMINDER_TIME = os.environ.get("SUBSCRIPTION_REMINDER_TIME", "11:00")


def _parse_subscription_reminder_time(value: str) -> tuple[int, int]:
    try:
        parsed = datetime.strptime(value, "%H:%M")
    except ValueError as exc:
        raise ValueError(
            "SUBSCRIPTION_REMINDER_TIME must use 24-hour HH:MM format, for example 11:00"
        ) from exc
    if parsed.strftime("%H:%M") != value:
        raise ValueError(
            "SUBSCRIPTION_REMINDER_TIME must use 24-hour HH:MM format, for example 11:00"
        )
    return parsed.hour, parsed.minute


SUBSCRIPTION_REMINDER_HOUR, SUBSCRIPTION_REMINDER_MINUTE = _parse_subscription_reminder_time(
    SUBSCRIPTION_REMINDER_TIME
)

_snapshot = {"host": {}, "containers": [], "updated_at": None, "error": None}
_domain_check_locks: dict[str, asyncio.Lock] = {}
_domain_schedule_changed = asyncio.Event()
_billing_schedule_changed = asyncio.Event()
_monitor_started_at = datetime.now(timezone.utc)


class ContainerActionRequest(BaseModel):
    action: Literal["start", "stop", "restart"]


class AgentRegistration(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class AgentContainer(BaseModel):
    id: str = Field(min_length=12, max_length=64, pattern=r"^[a-fA-F0-9]+$")
    name: str = Field(max_length=255)
    image: str | None = Field(default=None, max_length=500)
    state: str | None = Field(default=None, max_length=40)
    status: str | None = Field(default=None, max_length=255)
    created: int | None = None
    cpu: float = Field(default=0, ge=0, le=10000)
    mem_used: int = Field(default=0, ge=0)
    mem_limit: int = Field(default=0, ge=0)
    net_rx: int = Field(default=0, ge=0)
    net_tx: int = Field(default=0, ge=0)
    ports: list[dict] = Field(default_factory=list, max_length=64)
    port_health: list[dict] = Field(default_factory=list, max_length=64)


class AgentReport(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    host: dict = Field(max_length=64)
    containers: list[AgentContainer] = Field(max_length=500)


class AgentCommandResult(BaseModel):
    ok: bool
    output: str = Field(default="", max_length=32_000)


class SiteCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=1, max_length=2048)


class WebsiteBillingCreate(BaseModel):
    site_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    starts_at: datetime
    ends_at: datetime | None = None
    hourly_rate: float = Field(gt=0, le=1_000_000_000)
    currency: Literal["INR", "USD", "EUR", "GBP", "AUD", "CAD", "SGD"] = "INR"
    reminder_frequency: Literal["daily", "weekly", "every_15_days", "monthly"] | None = None
    reminder_time: str = Field(
        default="11:00",
        pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$",
    )
    reminder_recipients: str = Field(default="", max_length=2000)


class WebsiteBillingBackfill(BaseModel):
    live_hours: float = Field(default=0, ge=0, le=100_000)
    downtime_hours: float = Field(default=0, ge=0, le=100_000)


class WebsiteBillingAmount(BaseModel):
    amount: float = Field(gt=0, le=1_000_000_000)


class WebsiteBillingSchedule(BaseModel):
    frequency: Literal["daily", "weekly", "every_15_days", "monthly"] | None
    reminder_time: str = Field(
        default="11:00",
        pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$",
    )
    recipients: str = Field(default="", max_length=2000)


class BillingEmailRequest(BaseModel):
    recipients: str = Field(min_length=1, max_length=2000)


class DomainCreate(BaseModel):
    domain: str = Field(min_length=1, max_length=253)
    registrar: str = Field(default="", max_length=100)
    provider: Literal["godaddy", "cloudflare", "configured"] = "configured"
    api_key: str | None = Field(default=None, max_length=512)
    api_secret: str | None = Field(default=None, max_length=512)
    account_id: str | None = Field(default=None, max_length=128)
    zone_id: str | None = Field(default=None, max_length=128)
    api_token: str | None = Field(default=None, max_length=512)
    recipient_email: str = Field(min_length=1, max_length=2000)
    remind_days_before: int = Field(default=15, ge=0, le=365)
    reminder_time: str = Field(
        default=SUBSCRIPTION_REMINDER_TIME,
        pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$",
    )


class DomainUpdate(BaseModel):
    recipient_email: str | None = Field(default=None, max_length=2000)
    remind_days_before: int | None = Field(default=None, ge=0, le=365)
    reminder_time: str | None = Field(
        default=None,
        pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$",
    )


class DomainCredentialsUpdate(BaseModel):
    provider: Literal["godaddy", "cloudflare"]
    api_key: str | None = Field(default=None, max_length=512)
    api_secret: str | None = Field(default=None, max_length=512)
    account_id: str | None = Field(default=None, max_length=128)
    zone_id: str | None = Field(default=None, max_length=128)
    api_token: str | None = Field(default=None, max_length=512)


class ContainerFileWrite(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    content: str = Field(max_length=MAX_CONTAINER_FILE_BYTES)


_default_alert_settings = {
    "enabled": False,
    "recipients": [],
    "notify_stopped": True,
    "notify_cpu": True,
    "notify_memory": True,
    "notify_source_offline": True,
    "notify_vm_offline": True,
    "notify_website_down": True,
    "notify_tls_expiry": True,
    "notify_recovery": True,
    "cpu_threshold": 80.0,
    "cpu_minutes": 5,
    "memory_threshold": 85.0,
    "memory_minutes": 5,
    "source_offline_minutes": 1,
    "website_down_checks": 2,
    "tls_expiry_days": 30,
    "smtp_configured": False,
}
_loaded_alert_settings = file_store.load_alert_settings(_default_alert_settings)
_alert_settings = {
    key: _loaded_alert_settings.get(key, value)
    for key, value in _default_alert_settings.items()
}
_stored_alert_profiles = _loaded_alert_settings.get("profiles")
_alert_profiles = []
if isinstance(_stored_alert_profiles, list):
    _alert_profiles = [
        {**_default_alert_settings, **profile}
        for profile in _stored_alert_profiles
        if isinstance(profile, dict) and profile.get("id") and profile.get("number")
    ]
elif _loaded_alert_settings.get("enabled") and _loaded_alert_settings.get("recipients"):
    legacy_profile = {
        key: _loaded_alert_settings.get(key, value)
        for key, value in _default_alert_settings.items()
        if key != "smtp_configured"
    }
    legacy_profile.update({"id": uuid.uuid4().hex, "number": 1, "enabled": True})
    _alert_profiles.append(legacy_profile)

if _alert_profiles:
    latest_alert_profile = max(_alert_profiles, key=lambda profile: profile["number"])
    _alert_settings.update({
        key: latest_alert_profile.get(key, value)
        for key, value in _default_alert_settings.items()
    })
    _alert_settings["enabled"] = True
_alert_next_profile_number = max(
    int(_loaded_alert_settings.get("next_profile_number") or 1),
    max((profile["number"] for profile in _alert_profiles), default=0) + 1,
)


def _active_alert_profiles() -> list[dict]:
    return [profile for profile in _alert_profiles if profile.get("enabled")]


def _persist_alert_profiles():
    file_store.save_alert_settings({
        "enabled": bool(_alert_profiles),
        "profiles": _alert_profiles,
        "next_profile_number": _alert_next_profile_number,
    })


def _alert_settings_response() -> dict:
    return {
        **_alert_settings,
        "enabled": bool(_alert_profiles),
        "profiles": [dict(profile) for profile in _alert_profiles],
        "smtp_configured": smtp_configured(),
    }


def tracked_sessions(seconds: int):
    return [
        session
        for session in file_store.active_sessions(seconds)
        if session.get("site") != MONITOR_SITE
    ]


async def _record_fleet_alert(
    *,
    profile: dict,
    state_key: str,
    alert_type: str,
    source: str,
    entity: str,
    message: str,
    notify: bool = True,
    details: str | None = None,
):
    emailed = False
    error = None
    recipients = profile["recipients"]
    if notify:
        if not recipients:
            error = "No recipients set"
        else:
            failures = []
            detail_section = f"\n\n{details}" if details else ""
            for recipient in recipients:
                try:
                    await asyncio.to_thread(
                        send_email,
                        recipient,
                        f"[Expedite International] {message}",
                        (
                            f"{message}\n\n{entity}: {source}\n"
                            f"{detail_section}\n\n"
                            f"Time: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
                        ),
                    )
                except (DomainMonitorError, OSError, smtplib.SMTPException, ssl.SSLError) as exc:
                    logger.warning("Alert email failed for %s: %s", source, exc)
                    failures.append(str(exc)[:200])
            emailed = not failures
            if failures:
                error = "; ".join(failures)
    else:
        error = "Recovery email alerts are disabled"

    file_store.append_alert({
        "id": uuid.uuid4().hex,
        "ts": datetime.now(timezone.utc).isoformat(),
        "type": alert_type,
        "entity": entity,
        "container": entity,
        "source": source,
        "key": state_key,
        "alert_profile_id": profile["id"],
        "alert_profile_name": f"Alert {profile['number']}",
        "message": message,
        "details": details,
        "emailed": emailed,
        "error": error,
        "recipients": recipients,
    })


async def _transition_fleet_alert(
    profile: dict,
    state_key: str,
    state: bool | str,
    *,
    alert_type: str,
    source: str,
    entity: str,
    message: str,
    notify: bool = True,
    details: str | None = None,
) -> bool:
    profile_state_key = f"{profile['id']}:{state_key}"
    if not file_store.set_alert_state(profile_state_key, state):
        return False
    await _record_fleet_alert(
        profile=profile,
        state_key=profile_state_key,
        alert_type=alert_type,
        source=source,
        entity=entity,
        message=message,
        notify=notify,
        details=details,
    )
    return True


async def evaluate_container_status_alerts(
    source_id: str,
    source_name: str,
    previous_containers: list[dict],
    current_containers: list[dict],
):
    previous = {str(container["id"]): container for container in previous_containers}
    current = {str(container["id"]): container for container in current_containers}
    for container_id in previous.keys() | current.keys():
        container = current.get(container_id) or previous[container_id]
        running = container_id in current and container.get("state") == "running"
        name = container.get("name") or container_id
        for profile in _active_alert_profiles():
            if not profile["notify_stopped"]:
                continue
            await _transition_fleet_alert(
                profile,
                f"container:{source_id}:{container_id}:stopped",
                not running,
                alert_type="recovered" if running else "stopped",
                source=source_name,
                entity=f"Container {name}",
                message=(
                    f"Container {name} is running again on {source_name}"
                    if running
                    else (
                        f"Container {name} was removed from {source_name}"
                        if container_id not in current
                        else f"Container {name} stopped on {source_name}"
                    )
                ),
                notify=profile["notify_recovery"] if running else True,
            )


async def evaluate_host_metric_alert(source_id: str, source_name: str, metric: str, value: float):
    metric_settings = {
        "cpu": ("notify_cpu", "cpu_threshold", "cpu_minutes", "CPU"),
        "mem_pct": ("notify_memory", "memory_threshold", "memory_minutes", "Memory"),
    }
    if metric not in metric_settings or not math.isfinite(value) or value < 0:
        return
    if metric == "mem_pct" and value > 100:
        return
    if metric == "cpu" and value > 1000:
        return

    notify_key, threshold_key, duration_key, label = metric_settings[metric]
    state_key = f"{source_id}:{'memory' if metric == 'mem_pct' else metric}"
    for profile in _active_alert_profiles():
        if not profile[notify_key]:
            continue
        threshold = profile[threshold_key]
        duration = profile[duration_key]
        recovery_threshold = max(threshold - 5, 0)
        if value >= threshold:
            since = datetime.now(timezone.utc) - timedelta(minutes=duration * 2, seconds=30)
            samples = [
                row
                for row in file_store.records_since("host-metrics", since)
                if row.get("key") == source_id
                and isinstance(row.get(metric), (int, float))
                and math.isfinite(row[metric])
                and 0 <= row[metric] <= (100 if metric == "mem_pct" else 1000)
            ]
            samples.sort(key=lambda row: parse_time(row["ts"]))
            sustained_samples = []
            for row in reversed(samples):
                if row[metric] < threshold:
                    break
                sustained_samples.append(row)
            if len(sustained_samples) < 2:
                continue
            timestamps = sorted(parse_time(row["ts"]) for row in sustained_samples)
            sustained = (
                (timestamps[-1] - timestamps[0]).total_seconds() >= duration * 60
                and all(
                    (later - earlier).total_seconds() <= 60
                    for earlier, later in zip(timestamps, timestamps[1:])
                )
            )
            if not sustained:
                continue
            await _transition_fleet_alert(
                profile,
                state_key,
                True,
                alert_type="memory" if metric == "mem_pct" else "cpu",
                source=source_name,
                entity=f"VM {label}",
                message=f"VM {label.lower()} at {value:.1f}% (threshold {threshold:g}%) for {duration} min on {source_name}",
            )
        elif value <= recovery_threshold:
            await _transition_fleet_alert(
                profile,
                state_key,
                False,
                alert_type="memory_recovered" if metric == "mem_pct" else "cpu_recovered",
                source=source_name,
                entity=f"VM {label}",
                message=f"VM {label.lower()} recovered to {value:.1f}% on {source_name}",
                notify=profile["notify_recovery"],
            )


async def evaluate_host_memory_alert(source_id: str, source_name: str, mem_pct: float):
    await evaluate_host_metric_alert(source_id, source_name, "mem_pct", mem_pct)


async def evaluate_fleet_source_status():
    profiles = _active_alert_profiles()
    if not profiles:
        return

    now = datetime.now(timezone.utc)
    docker_name = _snapshot["host"].get("hostname") or "Local Docker Engine"
    sources = [{
        "id": SOURCE_ID,
        "name": docker_name,
        "last_seen": _snapshot["updated_at"] or _monitor_started_at,
        "agent": False,
    }]
    for agent in file_store.agents():
        sources.append({
            "id": f"agent-{agent['id']}",
            "name": agent["name"],
            "last_seen": agent.get("last_seen") or agent.get("created_at"),
            "agent": True,
        })

    for profile in profiles:
        monitor_sources = profile["notify_source_offline"]
        monitor_agent_vms = profile["notify_vm_offline"]
        if not monitor_sources and not monitor_agent_vms:
            continue
        offline_after = timedelta(minutes=profile["source_offline_minutes"])
        for source in sources:
            try:
                last_seen = (
                    source["last_seen"]
                    if isinstance(source["last_seen"], datetime)
                    else parse_time(source["last_seen"])
                )
            except (TypeError, ValueError):
                logger.warning("Skipping offline alert for %s with invalid last-seen timestamp", source["name"])
                continue
            offline_seconds = max(0, int((now - last_seen).total_seconds()))
            offline = now - last_seen >= offline_after
            if monitor_sources:
                await _transition_fleet_alert(
                    profile,
                    f"source:{source['id']}:offline",
                    offline,
                    alert_type="source_offline" if offline else "source_recovered",
                    source=source["name"],
                    entity="Fleet source",
                    message=(
                        f"Fleet source {source['name']} has been offline for {offline_seconds} seconds"
                        if offline
                        else f"Fleet source {source['name']} is online again"
                    ),
                    notify=profile["notify_recovery"] if not offline else True,
                )
            if source["agent"] and monitor_agent_vms:
                await _transition_fleet_alert(
                    profile,
                    f"agent-vm:{source['id']}:offline",
                    offline,
                    alert_type="vm_offline" if offline else "vm_recovered",
                    source=source["name"],
                    entity="Virtual machine (agent heartbeat)",
                    message=(
                        f"Virtual machine {source['name']} has stopped reporting for {offline_seconds} seconds"
                        if offline
                        else f"Virtual machine {source['name']} is reporting again"
                    ),
                    notify=profile["notify_recovery"] if not offline else True,
                )


async def evaluate_gcp_vm_status(instances: list[dict]):
    for profile in _active_alert_profiles():
        if not profile["notify_vm_offline"]:
            continue
        for instance in instances:
            name = instance.get("name") or instance.get("id") or "Unknown VM"
            state_key = f"gcp-vm:{instance.get('id', name)}:offline"
            status = str(instance.get("status") or "UNKNOWN").upper()
            offline = status != "RUNNING"
            await _transition_fleet_alert(
                profile,
                state_key,
                offline,
                alert_type="vm_offline" if offline else "vm_recovered",
                source=name,
                entity="GCP virtual machine",
                message=(
                    f"GCP virtual machine {name} is {status}"
                    if offline
                    else f"GCP virtual machine {name} is running again"
                ),
                notify=profile["notify_recovery"] if not offline else True,
            )


async def fleet_source_alert_loop():
    while True:
        await evaluate_fleet_source_status()
        await asyncio.sleep(15)


async def gcp_vm_alert_loop():
    project_id = os.environ.get("GCP_PROJECT_ID") or None
    while True:
        if any(profile["notify_vm_offline"] for profile in _active_alert_profiles()):
            try:
                inventory = await list_gcp_instances(project_id)
            except GcpInventoryError as exc:
                logger.warning("GCP VM alert check unavailable: %s", exc)
            else:
                await evaluate_gcp_vm_status(inventory["instances"])
        await asyncio.sleep(60)


def _website_billing_details(site_id: str) -> str | None:
    entries = file_store.billing_summary_for_site(site_id)
    if not entries:
        return None
    lines = ["Website billing totals:"]
    for entry in entries:
        lines.append(
            f"- {entry['website_name']}: live {entry['live_hours']:.2f} h, "
            f"downtime {entry['downtime_hours']:.2f} h, "
            f"estimated payable {entry['currency']} {entry['amount']:.2f}"
        )
    return "\n".join(lines)


def _billing_email_content(entry: dict) -> tuple[str, str]:
    subject = f"Website billing statement: {entry['website_name']}"
    lines = [
        f"Website: {entry['website_name']}",
        f"URL: {entry['website_url']}",
        f"Billing started: {entry['starts_at']}",
        f"Billing ended: {entry.get('ends_at') or 'Ongoing'}",
        f"Live time: {entry['live_hours']:.2f} hours",
        f"Downtime: {entry['downtime_hours']:.2f} hours",
        f"Hourly rate: {entry['currency']} {entry['hourly_rate']:.2f}",
        f"Previous amount: {entry['currency']} {entry.get('previous_amount', 0):.2f}",
        f"Estimated payable: {entry['currency']} {entry['amount']:.2f}",
    ]
    return subject, "\n".join(lines)


async def _send_billing_email(entry: dict, recipients: str | list[str]) -> list[str]:
    validated = validate_email_list(recipients)
    subject, body = _billing_email_content(entry)
    await asyncio.to_thread(send_email, validated, subject, body)
    return validated


def next_billing_reminder_at(entry: dict, after: datetime | None = None) -> datetime:
    schedule = entry.get("email_schedule") or {}
    frequency = schedule.get("frequency")
    if frequency not in {"daily", "weekly", "every_15_days", "monthly"}:
        raise ValueError("A valid billing email frequency is required")
    hour, minute = _parse_subscription_reminder_time(schedule.get("time", "11:00"))
    anchor = parse_time(entry["starts_at"]).astimezone(SUBSCRIPTION_REMINDER_TIMEZONE)
    anchor = anchor.replace(hour=hour, minute=minute, second=0, microsecond=0)
    reference = (after or parse_time(entry["starts_at"])).astimezone(
        SUBSCRIPTION_REMINDER_TIMEZONE
    )
    if frequency == "monthly":
        month_offset = max(0, (reference.year - anchor.year) * 12 + reference.month - anchor.month)
        for offset in range(month_offset, month_offset + 3):
            month_index = anchor.month - 1 + offset
            year = anchor.year + month_index // 12
            month = month_index % 12 + 1
            day = min(anchor.day, calendar.monthrange(year, month)[1])
            candidate = anchor.replace(year=year, month=month, day=day)
            if candidate > reference:
                return candidate
        raise ValueError("Unable to calculate the next monthly reminder")

    interval_days = {
        "daily": 1,
        "weekly": 7,
        "every_15_days": 15,
    }[frequency]
    interval = timedelta(days=interval_days)
    elapsed = (reference - anchor).total_seconds()
    occurrence = max(0, math.floor(elapsed / interval.total_seconds()) + 1)
    candidate = anchor + occurrence * interval
    while candidate <= reference:
        candidate += interval
    return candidate


async def billing_reminder_loop():
    while True:
        _billing_schedule_changed.clear()
        now_utc = datetime.now(timezone.utc)
        candidates = []
        due = []
        for entry in file_store.billing_entries():
            schedule = entry.get("email_schedule") or {}
            if not entry["active"] or not schedule.get("frequency"):
                continue
            previous_attempt = schedule.get("last_attempted_at")
            after = parse_time(previous_attempt) if previous_attempt else parse_time(entry["starts_at"])
            next_run = next_billing_reminder_at(entry, after)
            candidates.append(next_run)
            if next_run <= now_utc.astimezone(SUBSCRIPTION_REMINDER_TIMEZONE):
                due.append((entry, next_run))

        for entry, scheduled_at in due:
            error = None
            try:
                await _send_billing_email(
                    entry,
                    (entry.get("email_schedule") or {}).get("recipients", ""),
                )
            except (DomainMonitorError, OSError, smtplib.SMTPException, ssl.SSLError) as exc:
                error = str(exc)[:300] or exc.__class__.__name__
                logger.warning(
                    "Scheduled billing email failed for %s: %s",
                    entry["website_name"],
                    error,
                )
            file_store.record_billing_email_attempt(
                entry["id"],
                scheduled_at.astimezone(timezone.utc).isoformat(),
                error,
            )

        delay = 60.0
        if candidates:
            next_run = min(candidates)
            delay = min(delay, max(0.0, (next_run - datetime.now(timezone.utc)).total_seconds()))
        try:
            await asyncio.wait_for(_billing_schedule_changed.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass


async def evaluate_website_alerts(site: dict, result: dict, consecutive_failures: int):
    site_id = site["id"]
    site_name = site["name"]
    down_key = f"site:{site_id}:down"
    tls = result.get("tls")
    for profile in _active_alert_profiles():
        if profile["notify_website_down"]:
            if result.get("up"):
                billing_details = _website_billing_details(site_id)
                await _transition_fleet_alert(
                    profile,
                    down_key,
                    False,
                    alert_type="website_recovered",
                    source=site_name,
                    entity="Website",
                    message=f"Website {site_name} is responding again ({site['url']})",
                    notify=profile["notify_recovery"],
                    details=billing_details,
                )
            elif consecutive_failures >= profile["website_down_checks"]:
                reason = result.get("error") or f"HTTP {result.get('status_code') or 'check failed'}"
                billing_details = _website_billing_details(site_id)
                await _transition_fleet_alert(
                    profile,
                    down_key,
                    True,
                    alert_type="website_down",
                    source=site_name,
                    entity="Website",
                    message=f"Website {site_name} is down after {consecutive_failures} failed checks: {reason}",
                    details=billing_details,
                )

        if not profile["notify_tls_expiry"] or not isinstance(tls, dict):
            continue
        days_remaining = tls.get("days_remaining")
        expires_at = tls.get("expires_at")
        if not isinstance(days_remaining, (int, float)) or not isinstance(expires_at, str) or not expires_at:
            continue
        tls_key = f"site:{site_id}:tls-expiry"
        if days_remaining <= profile["tls_expiry_days"]:
            await _transition_fleet_alert(
                profile,
                tls_key,
                expires_at,
                alert_type="tls_expiry",
                source=site_name,
                entity="TLS certificate",
                message=(
                    f"TLS certificate for {site_name} expires in {int(days_remaining)} days "
                    f"({expires_at})"
                ),
            )
        else:
            await _transition_fleet_alert(
                profile,
                tls_key,
                False,
                alert_type="tls_recovered",
                source=site_name,
                entity="TLS certificate",
                message=f"TLS certificate for {site_name} is renewed; {int(days_remaining)} days remain",
                notify=profile["notify_recovery"],
            )


async def refresh_snapshot():
    global _snapshot
    try:
        result = await poll_docker(DOCKER_API_URL)
    except Exception as exc:
        logger.warning("Docker API poll failed: %s", exc)
        _snapshot = {**_snapshot, "error": str(exc)[:300]}
        return

    now = datetime.now(timezone.utc)
    previous = {container["id"]: container for container in _snapshot["containers"]}
    previous_time = _snapshot["updated_at"]
    elapsed = max((now - previous_time).total_seconds(), 0.001) if previous_time else 0
    containers = []
    for container in result["containers"]:
        old = previous.get(container["id"], {})
        container = {
            **container,
            "key": f"{SOURCE_ID}:{container['id']}",
            "source_id": SOURCE_ID,
            "source_name": result["host"].get("hostname") or "Local Docker Engine",
            "mem_pct": round(container["mem_used"] / container["mem_limit"] * 100, 2)
            if container["mem_limit"]
            else 0,
            "rx_rate": round(max(container["net_rx"] - old.get("net_rx", container["net_rx"]), 0) / elapsed, 1)
            if elapsed
            else 0,
            "tx_rate": round(max(container["net_tx"] - old.get("net_tx", container["net_tx"]), 0) / elapsed, 1)
            if elapsed
            else 0,
            "source_online": True,
            "read_only": is_monitor_container(container),
        }
        containers.append(container)
        file_store.append_record(
            "container-metrics",
            {
                "ts": now.isoformat(),
                "key": container["key"],
                "cpu": container["cpu"],
                "mem_pct": container["mem_pct"],
            },
        )

    file_store.append_record(
        "host-metrics",
        {
            "ts": now.isoformat(),
            "key": SOURCE_ID,
            "cpu": result["host"]["cpu"],
            "mem_pct": result["host"]["mem_pct"],
        },
    )
    source_name = result["host"].get("hostname") or "Local Docker Engine"
    await evaluate_host_metric_alert(SOURCE_ID, source_name, "cpu", float(result["host"]["cpu"]))
    await evaluate_host_memory_alert(SOURCE_ID, source_name, float(result["host"]["mem_pct"]))
    await evaluate_container_status_alerts(
        SOURCE_ID,
        source_name,
        list(previous.values()),
        containers,
    )
    _snapshot = {"host": result["host"], "containers": containers, "updated_at": now, "error": None}


async def poll_loop():
    while True:
        await refresh_snapshot()
        await asyncio.sleep(POLL_INTERVAL)


async def traffic_snapshot_loop():
    while True:
        grouped = {}
        for session in tracked_sessions(45):
            key = (session.get("site", ""), session.get("page", "/"))
            row = grouped.setdefault(key, {"visitors": set(), "users": set(), "sessions": 0})
            row["sessions"] += 1
            visitor_id = session.get("visitor_id") or session.get("session_id")
            if visitor_id:
                row["visitors"].add(visitor_id)
            if session.get("user"):
                row["users"].add(session["user"])
        timestamp = datetime.now(timezone.utc).isoformat()
        for (site, page), row in grouped.items():
            file_store.append_record(
                "traffic-metrics",
                {
                    "ts": timestamp,
                    "site": site,
                    "page": page,
                    "live": len(row["visitors"]),
                    "live_sessions": row["sessions"],
                    "users": len(row["users"]),
                },
            )
        await asyncio.sleep(15)


async def prune_loop():
    while True:
        await asyncio.sleep(3600)
        file_store.prune()


async def website_check_loop():
    while True:
        sites = file_store.sites()
        semaphore = asyncio.Semaphore(20)
        billing_down_checks = min(
            (
                profile["website_down_checks"]
                for profile in _active_alert_profiles()
                if profile["notify_website_down"]
            ),
            default=_default_alert_settings["website_down_checks"],
        )

        async def check(site):
            async with semaphore:
                result = await check_public_url(site["url"])
                previous = site.get("check") or {}
                checked_at = datetime.now(timezone.utc)
                if result.get("up"):
                    failures = 0
                    first_failure_at = None
                elif previous.get("up") is False:
                    failures = int(previous.get("consecutive_failures") or 1) + 1
                    first_failure_at = previous.get("first_failure_at") or previous.get("checked_at")
                else:
                    failures = 1
                    first_failure_at = checked_at.isoformat()
                result["consecutive_failures"] = failures
                result["checked_at"] = checked_at.isoformat()
                result["first_failure_at"] = first_failure_at
                return site, result

        for site, result in await asyncio.gather(*(check(site) for site in sites)):
            file_store.record_site_check(site["id"], result)
            file_store.record_billing_check(
                site["id"],
                result,
                billing_down_checks,
            )
            await evaluate_website_alerts(site, result, result["consecutive_failures"])
        await asyncio.sleep(60)


async def check_domain_renewal(domain: dict, *, send_reminders: bool = False):
    lock = _domain_check_locks.setdefault(domain["id"], asyncio.Lock())
    async with lock:
        await _check_domain_renewal_locked(
            domain,
            send_reminders=send_reminders,
        )


def _domain_provider_configs(domain: dict):
    provider = domain.get("provider")
    if not provider or provider == "configured":
        return None, None
    encrypted = domain.get("provider_credentials_encrypted")
    if not encrypted:
        raise DomainMonitorError(f"Add {domain['registrar']} API credentials for this domain")
    try:
        credentials = decrypt_credentials(encrypted)
    except CredentialStoreError as exc:
        raise DomainMonitorError(str(exc)) from exc
    if provider == "godaddy":
        api_key = credentials.get("api_key", "").strip()
        api_secret = credentials.get("api_secret", "").strip()
        if not api_key or not api_secret:
            raise DomainMonitorError("GoDaddy API key and secret are required")
        auth_value = f"sso-key {api_key}:{api_secret}"
    elif provider == "cloudflare":
        account_id = credentials.get("account_id", "").strip()
        zone_id = credentials.get("zone_id", "").strip()
        api_token = credentials.get("api_token", "").strip()
        if not account_id or not zone_id or not api_token:
            raise DomainMonitorError(
                "Cloudflare account ID, zone ID, and API token are required"
            )
        auth_value = f"Bearer {api_token}"
    else:
        raise DomainMonitorError("Unsupported registrar credential type")

    raw_profiles = os.environ.get("DOMAIN_EXPIRY_PROVIDERS_JSON", "").strip()
    if not raw_profiles:
        raise DomainMonitorError(
            f"Configure {domain['registrar']} API endpoints in DOMAIN_EXPIRY_PROVIDERS_JSON"
        )
    try:
        profiles = json.loads(raw_profiles)
    except json.JSONDecodeError as exc:
        raise DomainMonitorError(
            "DOMAIN_EXPIRY_PROVIDERS_JSON must contain valid JSON"
        ) from exc
    if not isinstance(profiles, dict):
        raise DomainMonitorError("DOMAIN_EXPIRY_PROVIDERS_JSON must contain a provider object")
    provider_key = re.sub(r"[^a-z0-9]", "", domain["registrar"].lower())
    profile = next(
        (
            value
            for name, value in profiles.items()
            if isinstance(name, str)
            and re.sub(r"[^a-z0-9]", "", name.lower()) == provider_key
        ),
        None,
    )
    if not isinstance(profile, dict):
        raise DomainMonitorError(
            f"No API endpoints are configured for {domain['registrar']} in DOMAIN_EXPIRY_PROVIDERS_JSON"
        )
    profile = dict(profile)
    profile["auth_header"] = "Authorization"
    profile["auth_value"] = auth_value
    if provider == "cloudflare":
        profile["zone_id_by_domain"] = {domain["domain"]: zone_id}

    for api_name in ("expiry", "dns", "nameservers", "subscriptions"):
        api_config = profile.get(api_name)
        if not isinstance(api_config, dict):
            continue
        api_config = dict(api_config)
        api_config.pop("auth_header", None)
        api_config.pop("auth_value", None)
        url_template = api_config.get("url_template")
        if isinstance(url_template, str):
            if provider == "cloudflare":
                url_template = url_template.replace("{account_id}", account_id)
                if "{zone_id}" in url_template:
                    api_config["zone_id_by_domain"] = {
                        domain["domain"]: zone_id
                    }
            api_config["url_template"] = url_template
        profile[api_name] = api_config
    if provider == "cloudflare" and isinstance(profile.get("url_template"), str):
        profile["url_template"] = profile["url_template"].replace(
            "{account_id}", account_id
        )

    environment = {
        "DOMAIN_EXPIRY_PROVIDERS_JSON": json.dumps({domain["registrar"]: profile})
    }
    return (
        expiry_api_config(environment, domain["registrar"]),
        registrar_api_config(environment, domain["registrar"]),
    )


def _domain_public_record(domain: dict) -> dict:
    return {
        key: value
        for key, value in domain.items()
        if key != "provider_credentials_encrypted"
    } | {
        "credentials_configured": bool(
            domain.get("provider_credentials_encrypted")
        ) or domain.get("provider") == "configured",
    }


async def _check_domain_renewal_locked(
    domain: dict,
    *,
    send_reminders: bool = False,
):
    domain_id = domain["id"]
    try:
        expiry_config, resource_config = _domain_provider_configs(domain)
        expiry_kwargs = {"registrar": domain["registrar"]}
        if expiry_config:
            expiry_kwargs["config"] = expiry_config
        expiry = await lookup_expiry_date(domain["domain"], **expiry_kwargs)
    except DomainMonitorError as exc:
        file_store.record_domain_check(domain_id, error=str(exc))
        logger.warning("Domain expiry check failed for %s: %s", domain["domain"], exc)
        resource_kwargs = {"registrar": domain["registrar"]}
        if resource_config:
            resource_kwargs["config"] = resource_config
        resources = await lookup_domain_resources(domain["domain"], **resource_kwargs)
        current = file_store.record_domain_resources(domain_id, resources)
        if current and send_reminders:
            await _check_domain_subscription_reminders(current)
        return

    expiry_text = expiry.isoformat()
    current = file_store.record_domain_check(domain_id, expiry_date=expiry_text)
    if not current:
        return
    resource_kwargs = {"registrar": domain["registrar"]}
    if resource_config:
        resource_kwargs["config"] = resource_config
    resources = await lookup_domain_resources(domain["domain"], **resource_kwargs)
    current = file_store.record_domain_resources(domain_id, resources) or current
    if send_reminders:
        await _check_domain_subscription_reminders(current)
    if not send_reminders:
        return
    days_remaining = (expiry - datetime.now(timezone.utc).date()).days
    if (
        days_remaining > current["remind_days_before"]
        or current.get("last_notified_expiry") == expiry_text
    ):
        return
    if not smtp_configured():
        error = "SMTP is not configured on the dashboard server"
        file_store.record_domain_notification_error(domain_id, error)
        logger.warning("Could not send renewal reminder for %s: %s", domain["domain"], error)
        return

    if days_remaining < 0:
        timing = f"expired {-days_remaining} days ago"
    elif days_remaining == 0:
        timing = "expires today"
    else:
        timing = f"expires in {days_remaining} days"
    subject = f"Domain renewal reminder: {domain['domain']} {timing}"
    body = (
        f"Renewal reminder for {domain['domain']}.\n\n"
        f"Registrar: {domain['registrar']}\n"
        f"Expiry date: {expiry_text}\n"
        f"Status: {timing}\n"
        f"Reminder threshold: {current['remind_days_before']} days before expiry\n"
    )
    try:
        await asyncio.to_thread(send_email, current["recipient_email"], subject, body)
    except (DomainMonitorError, OSError, smtplib.SMTPException, ssl.SSLError) as exc:
        error = str(exc)[:300] or exc.__class__.__name__
        file_store.record_domain_notification_error(domain_id, error)
        logger.warning("Could not send renewal reminder for %s: %s", domain["domain"], error)
        return
    file_store.mark_domain_notified(domain_id, expiry_text)


def next_subscription_reminder_at(
    now: datetime | None = None,
    reminder_time: str | None = None,
) -> datetime:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    local_now = current.astimezone(SUBSCRIPTION_REMINDER_TIMEZONE)
    hour, minute = (
        _parse_subscription_reminder_time(reminder_time)
        if reminder_time is not None
        else (SUBSCRIPTION_REMINDER_HOUR, SUBSCRIPTION_REMINDER_MINUTE)
    )
    scheduled = local_now.replace(
        hour=hour,
        minute=minute,
        second=0,
        microsecond=0,
    )
    if scheduled < local_now:
        scheduled += timedelta(days=1)
    return scheduled


async def _check_domain_subscription_reminders(domain: dict):
    threshold = domain["remind_days_before"]
    today = datetime.now(timezone.utc).astimezone(SUBSCRIPTION_REMINDER_TIMEZONE).date()
    today_text = today.isoformat()
    for subscription in domain.get("subscriptions", []):
        expiry_text = subscription.get("expiry_date")
        if expiry_text == domain.get("expiry_date"):
            continue
        try:
            expiry = date.fromisoformat(expiry_text)
        except (TypeError, ValueError):
            continue
        days_remaining = (expiry - today).days
        if days_remaining < 0 or days_remaining > threshold:
            continue
        if subscription.get("last_notified_date") == today_text:
            continue
        if not smtp_configured():
            file_store.record_domain_subscription_notification_error(
                domain["id"],
                subscription["id"],
                "SMTP is not configured on the dashboard server",
            )
            continue
        try:
            recipient = validate_email_list(domain.get("recipient_email", ""))
        except DomainMonitorError as exc:
            file_store.record_domain_subscription_notification_error(
                domain["id"],
                subscription["id"],
                str(exc),
            )
            continue

        timing = (
            f"expired {abs(days_remaining)} days ago"
            if days_remaining < 0
            else "expires today"
            if days_remaining == 0
            else f"expires in {days_remaining} days"
        )
        subject = f"Subscription renewal reminder: {subscription['name']} {timing}"
        body = (
            f"Renewal reminder for {subscription['name']} associated with "
            f"{domain['domain']}.\n\n"
            f"Registrar: {domain['registrar']}\n"
            f"Expiry date: {expiry_text}\n"
            f"Status: {timing}\n"
            f"Reminder threshold: {threshold} days before expiry\n"
            f"This reminder is sent daily at {domain.get('reminder_time') or SUBSCRIPTION_REMINDER_TIME} "
            "Asia/Kolkata while the subscription "
            "is within its configured reminder window.\n"
        )
        try:
            await asyncio.to_thread(
                send_email,
                recipient[0] if len(recipient) == 1 else recipient,
                subject,
                body,
            )
        except (DomainMonitorError, OSError, smtplib.SMTPException, ssl.SSLError) as exc:
            error = str(exc)[:200] or exc.__class__.__name__
            logger.warning(
                "Subscription reminder email failed for %s (%s): %s",
                domain["domain"],
                subscription["name"],
                exc,
            )
            file_store.record_domain_subscription_notification_error(
                domain["id"],
                subscription["id"],
                error,
            )
            continue
        file_store.mark_domain_subscription_notified(
            domain["id"],
            subscription["id"],
            expiry_text,
            today_text,
        )


async def _check_domains(domains: list[dict], *, send_reminders: bool):
    semaphore = asyncio.Semaphore(5)

    async def check(domain):
        async with semaphore:
            await check_domain_renewal(
                domain,
                send_reminders=send_reminders,
            )

    await asyncio.gather(*(check(domain) for domain in domains))


async def _check_all_domains(*, send_reminders: bool):
    await _check_domains(
        file_store.domains(),
        send_reminders=send_reminders,
    )


async def domain_renewal_loop():
    await _check_all_domains(send_reminders=False)
    while True:
        _domain_schedule_changed.clear()
        domains = file_store.domains()
        if not domains:
            try:
                await asyncio.wait_for(_domain_schedule_changed.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass
            continue

        now = datetime.now(timezone.utc)
        next_runs = {
            domain["id"]: next_subscription_reminder_at(
                now,
                domain.get("reminder_time") or SUBSCRIPTION_REMINDER_TIME,
            )
            for domain in domains
        }
        next_run = min(next_runs.values())
        delay = max(0, (next_run - datetime.now(timezone.utc)).total_seconds())
        try:
            await asyncio.wait_for(_domain_schedule_changed.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass
        if _domain_schedule_changed.is_set():
            continue

        run_at = datetime.now(timezone.utc)
        due_domains = [
            domain
            for domain in file_store.domains()
            if domain["id"] in next_runs and next_runs[domain["id"]] <= run_at
        ]
        await _check_domains(due_domains, send_reminders=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    file_store.prune()
    tasks = [
        asyncio.create_task(poll_loop()),
        asyncio.create_task(traffic_snapshot_loop()),
        asyncio.create_task(prune_loop()),
        asyncio.create_task(website_check_loop()),
        asyncio.create_task(fleet_source_alert_loop()),
        asyncio.create_task(gcp_vm_alert_loop()),
        asyncio.create_task(domain_renewal_loop()),
        asyncio.create_task(billing_reminder_loop()),
    ]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Expedite International live API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_origin_regex=r"https?://.*",
    allow_methods=["*"],
    allow_headers=["*"],
)


def source_online():
    updated_at = _snapshot["updated_at"]
    return bool(updated_at and (datetime.now(timezone.utc) - updated_at).total_seconds() < POLL_INTERVAL * 3)


def _agent_is_online(agent: dict) -> bool:
    last_seen = agent.get("last_seen")
    if not last_seen:
        return False
    try:
        return parse_time(last_seen) >= datetime.now(timezone.utc) - timedelta(seconds=45)
    except (TypeError, ValueError):
        return False


def _agent_sources() -> list[dict]:
    sources = []
    for agent in file_store.agents():
        host = dict(agent.get("host") or {})
        host["hostname"] = agent["name"]
        sources.append({
            "id": f"agent-{agent['id']}",
            "agent_id": agent["id"],
            "name": agent["name"],
            "kind": "agent",
            "online": _agent_is_online(agent),
            "host": host,
            "last_seen": agent.get("last_seen"),
            "read_only": False,
        })
    return sources


def _agent_containers() -> list[dict]:
    containers = []
    for agent in file_store.agents():
        source_id = f"agent-{agent['id']}"
        online = _agent_is_online(agent)
        for raw in agent.get("containers") or []:
            container = dict(raw)
            container.update({
                "key": f"{source_id}:{container['id']}",
                "source_id": source_id,
                "source_name": agent["name"],
                "source_online": online,
                "read_only": is_monitor_container(container),
                "mem_pct": round(container["mem_used"] / container["mem_limit"] * 100, 2)
                if container.get("mem_limit") else 0,
                "rx_rate": 0,
                "tx_rate": 0,
            })
            containers.append(container)
    return containers


def _all_containers() -> list[dict]:
    return [*_snapshot["containers"], *_agent_containers()]


def _find_container(key: str) -> dict | None:
    return next((row for row in _all_containers() if row["key"] == key), None)


async def _wait_for_agent_command(command_id: str, agent_id: str, timeout: float = 30) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        command = file_store.agent_command(command_id, agent_id)
        if not command:
            raise HTTPException(404, "Agent command no longer exists")
        if command["status"] == "complete":
            return command
        if command["status"] == "failed":
            raise HTTPException(502, command.get("output") or "Remote container action failed")
        await asyncio.sleep(0.25)
    raise HTTPException(504, "The production agent did not respond in time")


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "docker_online": source_online(),
        "updated_at": _snapshot["updated_at"].isoformat() if _snapshot["updated_at"] else None,
        "error": _snapshot["error"],
    }


@app.get("/api/overview")
async def overview():
    containers = _all_containers()
    monitored_containers = [
        container for container in containers
        if not is_monitor_container(container)
    ]
    sources = [{"online": source_online()}, *_agent_sources()]
    active_hosts = []
    if source_online():
        active_hosts.append(_snapshot["host"])
    active_hosts.extend(agent["host"] for agent in file_store.agents() if _agent_is_online(agent))
    cpu_values = [float(host["cpu"]) for host in active_hosts if host.get("cpu") is not None]
    memory_values = [float(host["mem_pct"]) for host in active_hosts if host.get("mem_pct") is not None]
    return {
        "sources": len(sources),
        "sources_online": sum(bool(source["online"]) for source in sources),
        "containers": len(monitored_containers),
        "running": sum(container["state"] == "running" for container in monitored_containers),
        "stopped": sum(container["state"] != "running" for container in monitored_containers),
        "cpu": round(sum(cpu_values) / len(cpu_values), 1) if cpu_values else 0,
        "mem_pct": round(sum(memory_values) / len(memory_values), 1) if memory_values else 0,
    }


@app.get("/api/containers")
async def list_containers():
    return _all_containers()


@app.get("/api/sources")
async def list_sources():
    host = _snapshot["host"]
    online = source_online()
    return [
        {
            "id": SOURCE_ID,
            "name": host.get("hostname") or "Local Docker Engine",
            "kind": "docker",
            "online": online,
            "host": host,
            "last_seen": _snapshot["updated_at"].isoformat() if _snapshot["updated_at"] else None,
            "error": _snapshot["error"],
            "read_only": True,
        },
        *_agent_sources(),
    ]


@app.get("/api/gcp/instances")
async def gcp_instances():
    project_id = os.environ.get("GCP_PROJECT_ID") or None
    try:
        inventory = await list_gcp_instances(project_id)
    except GcpInventoryError as exc:
        logger.warning("GCP instance inventory unavailable: %s", exc)
        return {
            "available": False,
            "project": project_id,
            "instances": [],
            "error": str(exc),
        }
    return {"available": True, **inventory, "error": None}


@app.get("/api/gcp/firewalls")
async def gcp_firewalls():
    project_id = os.environ.get("GCP_PROJECT_ID") or None
    try:
        inventory = await list_gcp_firewalls(project_id)
    except GcpInventoryError as exc:
        logger.warning("GCP firewall inventory unavailable: %s", exc)
        return {
            "available": False,
            "project": project_id,
            "rules": [],
            "error": str(exc),
        }
    return {"available": True, **inventory, "error": None}


@app.get("/api/agents")
async def list_agents():
    return [
        {**agent, "online": _agent_is_online(agent)}
        for agent in file_store.agents()
    ]


@app.post("/api/agents")
async def register_agent(body: AgentRegistration):
    try:
        return file_store.create_agent(body.name.strip())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/agents/{agent_id}")
async def revoke_agent(agent_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", agent_id):
        raise HTTPException(400, "Invalid agent ID")
    if not file_store.delete_agent(agent_id):
        raise HTTPException(404, "Agent not found")
    return {"ok": True}


def _require_agent(token: str | None) -> str:
    agent_id = file_store.authenticate_agent(token)
    if not agent_id:
        raise HTTPException(401, "Invalid or revoked agent token")
    return agent_id


@app.get("/api/agent/script.py", response_class=PlainTextResponse)
async def download_agent_script(request: Request, x_agent_token: str | None = Header(default=None)):
    agent_id = _require_agent(x_agent_token)
    if not file_store.agent(agent_id):
        raise HTTPException(401, "Agent has been revoked")
    script_path = Path(__file__).with_name("agent_script.py")
    try:
        script = script_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.error("Could not read agent script: %s", exc)
        raise HTTPException(500, "Agent script is unavailable") from exc
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    if scheme.lower() != "https":
        raise HTTPException(400, "Agent setup requires HTTPS")
    host = request.headers.get("host")
    if not host:
        raise HTTPException(400, "Dashboard host is unavailable")
    base_url = f"{scheme}://{host}".rstrip("/")
    return (
        script.replace("__API_URL__", base_url)
        .replace("__TOKEN__", x_agent_token)
    )


@app.post("/api/agent/report")
async def agent_report(body: AgentReport, x_agent_token: str | None = Header(default=None)):
    agent_id = _require_agent(x_agent_token)
    agent = file_store.agent(agent_id)
    if not agent:
        raise HTTPException(401, "Agent has been revoked")
    previous_containers = agent.get("containers") or []
    host_string_fields = {"os", "docker_version"}
    host_numeric_fields = {
        "cpus", "cpu", "mem_total", "mem_used", "mem_pct", "load1", "load5", "load15",
    }
    host = {}
    for key, value in body.host.items():
        if key in host_string_fields and isinstance(value, str):
            host[key] = value[:255]
        elif (
            key in host_numeric_fields
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        ):
            host[key] = value
    host["hostname"] = agent["name"]
    containers = [container.model_dump() for container in body.containers]
    containers = [
        {**container, "read_only": is_monitor_container(container)}
        for container in containers
    ]
    try:
        file_store.report_agent(agent_id, host, containers)
    except KeyError as exc:
        raise HTTPException(401, "Agent has been revoked") from exc

    now = datetime.now(timezone.utc).isoformat()
    source_id = f"agent-{agent_id}"
    await evaluate_container_status_alerts(
        source_id,
        agent["name"],
        previous_containers,
        containers,
    )
    file_store.append_record(
        "host-metrics",
        {"ts": now, "key": source_id, "cpu": host.get("cpu", 0), "mem_pct": host.get("mem_pct", 0)},
    )
    if "cpu" in host:
        await evaluate_host_metric_alert(source_id, agent["name"], "cpu", float(host["cpu"]))
    if "mem_pct" in host:
        await evaluate_host_memory_alert(source_id, agent["name"], float(host["mem_pct"]))
    return {"ok": True}


@app.get("/api/agent/commands")
async def agent_commands(x_agent_token: str | None = Header(default=None)):
    agent_id = _require_agent(x_agent_token)
    return [{
        key: command[key]
        for key in ("id", "container_id", "action", "tail", "path", "content")
        if key in command
    } for command in file_store.claim_agent_commands(agent_id)]


@app.post("/api/agent/commands/{command_id}/result")
async def agent_command_result(
    command_id: str,
    body: AgentCommandResult,
    x_agent_token: str | None = Header(default=None),
):
    agent_id = _require_agent(x_agent_token)
    if not file_store.complete_agent_command(agent_id, command_id, body.ok, body.output):
        raise HTTPException(404, "Command not found")
    return {"ok": True}


@app.get("/api/domains")
async def list_domains():
    today = datetime.now(timezone.utc).date()
    result = []
    for domain in file_store.domains():
        domain.setdefault("reminder_time", SUBSCRIPTION_REMINDER_TIME)
        expiry_text = domain.get("expiry_date")
        try:
            domain["days_remaining"] = (date.fromisoformat(expiry_text) - today).days if expiry_text else None
        except ValueError:
            domain["days_remaining"] = None
        for subscription in domain.get("subscriptions", []):
            try:
                subscription["days_remaining"] = (
                    date.fromisoformat(subscription["expiry_date"]) - today
                ).days
            except (KeyError, TypeError, ValueError):
                subscription["days_remaining"] = None
        result.append(_domain_public_record(domain))
    return result


def _domain_credentials(provider: str, body) -> dict[str, str]:
    if provider == "godaddy":
        api_key = (body.api_key or "").strip()
        api_secret = (body.api_secret or "").strip()
        if not api_key or not api_secret:
            raise DomainMonitorError("Enter both the GoDaddy API key and secret")
        if any(ord(char) < 32 or ord(char) == 127 for char in api_key + api_secret):
            raise DomainMonitorError("GoDaddy credentials contain invalid characters")
        return {"api_key": api_key, "api_secret": api_secret}
    account_id = (body.account_id or "").strip()
    zone_id = (body.zone_id or "").strip()
    api_token = (body.api_token or "").strip()
    cloudflare_id_pattern = r"^[A-Fa-f0-9]{32}$"
    if not re.fullmatch(cloudflare_id_pattern, account_id):
        raise DomainMonitorError("Enter a valid 32-character Cloudflare account ID")
    if not re.fullmatch(cloudflare_id_pattern, zone_id):
        raise DomainMonitorError("Enter a valid 32-character Cloudflare zone ID")
    if not api_token or any(ord(char) < 32 or ord(char) == 127 for char in api_token):
        raise DomainMonitorError("Enter a valid Cloudflare API token")
    return {
        "account_id": account_id,
        "zone_id": zone_id,
        "api_token": api_token,
    }


@app.post("/api/domains")
async def add_domain(body: DomainCreate):
    try:
        domain = normalize_domain(body.domain)
        recipient = "; ".join(validate_email_list(body.recipient_email))
        registrar = body.registrar.strip()
        credentials_encrypted = None
        if body.provider in {"godaddy", "cloudflare"}:
            registrar = "GoDaddy" if body.provider == "godaddy" else "Cloudflare"
            credentials = _domain_credentials(body.provider, body)
            credentials_encrypted = encrypt_credentials(credentials)
        if not registrar:
            raise DomainMonitorError("Registrar is required")
        domain_record = file_store.add_domain(
            domain,
            registrar,
            recipient,
            body.remind_days_before,
            body.reminder_time,
            provider=body.provider,
            provider_credentials_encrypted=credentials_encrypted,
        )
        _domain_schedule_changed.set()
        await check_domain_renewal(domain_record)
        saved = next(
            (item for item in file_store.domains() if item["id"] == domain_record["id"]),
            domain_record,
        )
        return _domain_public_record(saved)
    except (CredentialStoreError, DomainMonitorError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/domains/{domain_id}/credentials")
async def update_domain_credentials(domain_id: str, body: DomainCredentialsUpdate):
    if not re.fullmatch(r"[a-f0-9]{32}", domain_id):
        raise HTTPException(400, "Invalid domain ID")
    try:
        credentials = _domain_credentials(body.provider, body)
        encrypted = encrypt_credentials(credentials)
        registrar = "GoDaddy" if body.provider == "godaddy" else "Cloudflare"
        updated = file_store.update_domain_credentials(
            domain_id,
            body.provider,
            registrar,
            encrypted,
        )
    except (CredentialStoreError, DomainMonitorError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    if not updated:
        raise HTTPException(404, "Domain not found")
    _domain_schedule_changed.set()
    await check_domain_renewal(updated)
    saved = next(
        (item for item in file_store.domains() if item["id"] == domain_id),
        updated,
    )
    return _domain_public_record(saved)


@app.put("/api/domains/{domain_id}")
async def update_domain(domain_id: str, body: DomainUpdate):
    if not re.fullmatch(r"[a-f0-9]{32}", domain_id):
        raise HTTPException(400, "Invalid domain ID")
    updates = body.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(400, "Provide an email, reminder threshold, or reminder time to update")
    if "remind_days_before" in updates and updates["remind_days_before"] is None:
        raise HTTPException(400, "Reminder days cannot be null")
    if "reminder_time" in updates and updates["reminder_time"] is None:
        raise HTTPException(400, "Reminder time cannot be null")
    try:
        if "recipient_email" in updates:
            updates["recipient_email"] = "; ".join(
                validate_email_list(updates["recipient_email"] or "")
            )
        updated = file_store.update_domain(domain_id, updates)
    except (DomainMonitorError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    if not updated:
        raise HTTPException(404, "Domain not found")
    if "reminder_time" in updates:
        _domain_schedule_changed.set()
    return _domain_public_record(updated)


@app.delete("/api/domains/{domain_id}")
async def remove_domain(domain_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", domain_id):
        raise HTTPException(400, "Invalid domain ID")
    if not file_store.delete_domain(domain_id):
        raise HTTPException(404, "Domain not found")
    _domain_check_locks.pop(domain_id, None)
    _domain_schedule_changed.set()
    return {"ok": True}


@app.get("/api/sites")
async def list_sites():
    return file_store.sites()


@app.post("/api/sites")
async def add_site(body: SiteCreate):
    try:
        _, host, port = parse_public_url(body.url)
        await _public_addresses(host, port)
        return file_store.add_site(body.name.strip(), body.url.strip())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(400, f"Could not validate website address: {exc}") from exc


@app.delete("/api/sites/{site_id}")
async def remove_site(site_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", site_id):
        raise HTTPException(400, "Invalid website ID")
    if not file_store.delete_site(site_id):
        raise HTTPException(404, "Website not found")
    return {"ok": True}


@app.get("/api/billing")
async def list_website_billing():
    return file_store.billing_entries()


@app.post("/api/billing")
async def create_website_billing(body: WebsiteBillingCreate):
    site = next((row for row in file_store.sites() if row["id"] == body.site_id), None)
    if site is None:
        raise HTTPException(404, "Monitored website not found")
    try:
        schedule = None
        if body.reminder_frequency:
            schedule = {
                "frequency": body.reminder_frequency,
                "time": body.reminder_time,
                "recipients": "; ".join(validate_email_list(body.reminder_recipients)),
                "last_attempted_at": None,
                "notification_error": None,
            }
        entry = file_store.create_billing_entry(
            site,
            body.starts_at.isoformat(),
            body.ends_at.isoformat() if body.ends_at else None,
            body.hourly_rate,
            body.currency,
            email_schedule=schedule,
        )
        if schedule:
            _billing_schedule_changed.set()
        return entry
    except (DomainMonitorError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/billing/{entry_id}/schedule")
async def update_website_billing_schedule(entry_id: str, body: WebsiteBillingSchedule):
    if not re.fullmatch(r"[a-f0-9]{32}", entry_id):
        raise HTTPException(400, "Invalid billing entry ID")
    try:
        schedule = None
        if body.frequency:
            schedule = {
                "frequency": body.frequency,
                "time": body.reminder_time,
                "recipients": "; ".join(validate_email_list(body.recipients)),
                "last_attempted_at": None,
                "notification_error": None,
            }
        entry = file_store.update_billing_schedule(entry_id, schedule)
    except DomainMonitorError as exc:
        raise HTTPException(400, str(exc)) from exc
    if entry is None:
        raise HTTPException(404, "Billing entry not found")
    _billing_schedule_changed.set()
    return entry


@app.post("/api/billing/{entry_id}/backfill")
async def backfill_website_billing(entry_id: str, body: WebsiteBillingBackfill):
    if not re.fullmatch(r"[a-f0-9]{32}", entry_id):
        raise HTTPException(400, "Invalid billing entry ID")
    try:
        entry = file_store.add_billing_backfill(entry_id, body.live_hours, body.downtime_hours)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if entry is None:
        raise HTTPException(404, "Billing entry not found")
    return entry


@app.post("/api/billing/{entry_id}/previous-amount")
async def add_website_billing_previous_amount(entry_id: str, body: WebsiteBillingAmount):
    if not re.fullmatch(r"[a-f0-9]{32}", entry_id):
        raise HTTPException(400, "Invalid billing entry ID")
    try:
        entry = file_store.add_billing_previous_amount(entry_id, body.amount)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if entry is None:
        raise HTTPException(404, "Billing entry not found")
    return entry


@app.post("/api/billing/{entry_id}/email")
async def send_website_billing_email(entry_id: str, body: BillingEmailRequest):
    if not re.fullmatch(r"[a-f0-9]{32}", entry_id):
        raise HTTPException(400, "Invalid billing entry ID")
    entry = next((row for row in file_store.billing_entries() if row["id"] == entry_id), None)
    if entry is None:
        raise HTTPException(404, "Billing entry not found")
    try:
        sent_to = await _send_billing_email(entry, body.recipients)
    except DomainMonitorError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (OSError, smtplib.SMTPException, ssl.SSLError) as exc:
        raise HTTPException(502, f"Could not send billing email: {str(exc)[:200]}") from exc
    return {"ok": True, "sent_to": sent_to}


@app.post("/api/billing/{entry_id}/stop")
async def stop_website_billing(entry_id: str, body: BillingEmailRequest):
    if not re.fullmatch(r"[a-f0-9]{32}", entry_id):
        raise HTTPException(400, "Invalid billing entry ID")
    try:
        recipients = validate_email_list(body.recipients)
    except DomainMonitorError as exc:
        raise HTTPException(400, str(exc)) from exc
    entry = file_store.stop_billing_entry(entry_id)
    if entry is None:
        raise HTTPException(404, "Billing entry not found")
    _billing_schedule_changed.set()
    try:
        sent_to = await _send_billing_email(entry, recipients)
    except DomainMonitorError as exc:
        raise HTTPException(502, f"Billing stopped, but email was not sent: {exc}") from exc
    except (OSError, smtplib.SMTPException, ssl.SSLError) as exc:
        raise HTTPException(
            502,
            f"Billing stopped, but email was not sent: {str(exc)[:200]}",
        ) from exc
    return {"entry": entry, "sent_to": sent_to}


@app.delete("/api/billing/{entry_id}")
async def remove_website_billing(entry_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", entry_id):
        raise HTTPException(400, "Invalid billing entry ID")
    if not file_store.delete_billing_entry(entry_id):
        raise HTTPException(404, "Billing entry not found")
    return {"ok": True}


@app.get("/api/hosts/history")
async def host_history(
    source_id: str = Query(SOURCE_ID),
    minutes: int = Query(60, ge=5, le=1440),
):
    if source_id == SOURCE_ID:
        return file_store.records_since("host-metrics", datetime.now(timezone.utc) - timedelta(minutes=minutes))[-1000:]
    if not source_id.startswith("agent-"):
        return []
    records = file_store.records_since("host-metrics", datetime.now(timezone.utc) - timedelta(minutes=minutes))
    return [row for row in records if row.get("key") == source_id][-1000:]


@app.get("/api/containers/{key}/history")
async def container_history(key: str, minutes: int = Query(60, ge=5, le=1440)):
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return [
        row
        for row in file_store.records_since("container-metrics", cutoff)
        if row.get("key") == key
    ]


@app.get("/api/containers/{key}/logs")
async def container_logs(key: str, tail: int = Query(100, ge=1, le=1000)):
    container = _find_container(key)
    if not container:
        raise HTTPException(404, "Container not found")
    if container.get("source_id", "").startswith("agent-"):
        if container.get("read_only"):
            raise HTTPException(403, "Monitoring containers cannot be controlled")
        agent_id = container["source_id"][len("agent-"):]
        try:
            command = file_store.create_agent_command(agent_id, container["id"], "logs", tail)
        except TimeoutError as exc:
            raise HTTPException(503, str(exc)) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(404, str(exc)) from exc
        result = await _wait_for_agent_command(command["id"], agent_id, timeout=10)
        return {"logs": result.get("output", "")}
    try:
        logs = await docker_logs(DOCKER_API_URL, container["id"], tail)
    except Exception as exc:
        raise HTTPException(502, f"Could not read container logs: {exc}") from exc
    return {"logs": logs}


def _container_for_file_access(key: str) -> dict:
    container = _find_container(key)
    if not container:
        raise HTTPException(404, "Container not found")
    if container.get("read_only") or is_monitor_container(container):
        raise HTTPException(403, "Monitoring containers cannot be browsed or edited")
    if container.get("source_id", "").startswith("agent-") and not container.get("source_online"):
        raise HTTPException(503, "The production agent is offline")
    return container


async def _run_container_file_command(
    container: dict,
    action: str,
    path: str,
    content: str | None = None,
) -> dict:
    agent_id = container["source_id"][len("agent-"):]
    try:
        command = file_store.create_agent_command(
            agent_id,
            container["id"],
            action,
            path=path,
            content=content,
        )
    except TimeoutError as exc:
        raise HTTPException(503, str(exc)) from exc
    except (KeyError, ValueError) as exc:
        raise HTTPException(404, str(exc)) from exc
    result = await _wait_for_agent_command(command["id"], agent_id)
    try:
        return json.loads(result.get("output") or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(502, "The production agent returned invalid file data") from exc


@app.get("/api/containers/{key}/files")
async def list_container_files(key: str, path: str = Query("/")):
    container = _container_for_file_access(key)
    try:
        normalized_path = normalize_container_path(path)
        if container.get("source_id", "").startswith("agent-"):
            result = await _run_container_file_command(container, "files-list", normalized_path)
            return {"path": normalized_path, **result}
        listing = await docker_list_files(DOCKER_API_URL, container["id"], normalized_path)
        return {"path": normalized_path, **listing}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Could not list files in container %s: %s", container["name"], exc)
        raise HTTPException(502, f"Could not list container files: {str(exc)[:200]}") from exc


@app.get("/api/containers/{key}/file")
async def read_container_file(key: str, path: str = Query(...)):
    container = _container_for_file_access(key)
    try:
        normalized_path = normalize_container_path(path)
        if container.get("source_id", "").startswith("agent-"):
            result = await _run_container_file_command(container, "files-read", normalized_path)
            content = result.get("content")
            if not isinstance(content, str):
                raise HTTPException(502, "The production agent returned invalid file content")
            return {"path": normalized_path, "content": content}
        content = await docker_read_text_file(DOCKER_API_URL, container["id"], normalized_path)
        return {"path": normalized_path, "content": content}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        logger.warning("Could not read file in container %s: %s", container["name"], exc)
        raise HTTPException(502, f"Could not read container file: {str(exc)[:200]}") from exc


@app.put("/api/containers/{key}/file")
async def write_container_file(key: str, body: ContainerFileWrite):
    container = _container_for_file_access(key)
    try:
        normalized_path = normalize_container_path(body.path)
        if len(body.content.encode("utf-8")) > MAX_CONTAINER_FILE_BYTES or "\0" in body.content:
            raise ValueError(f"Text file writes are limited to {MAX_CONTAINER_FILE_BYTES} UTF-8 bytes")
        if container.get("source_id", "").startswith("agent-"):
            await _run_container_file_command(
                container,
                "files-write",
                normalized_path,
                body.content,
            )
        else:
            await docker_write_text_file(
                DOCKER_API_URL,
                container["id"],
                normalized_path,
                body.content,
            )
        return {"ok": True, "path": normalized_path}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Could not write file in container %s: %s", container["name"], exc)
        raise HTTPException(502, f"Could not write container file: {str(exc)[:200]}") from exc


@app.post("/api/containers/{key}/action")
async def container_action(key: str, body: ContainerActionRequest):
    container = _find_container(key)
    if not container:
        raise HTTPException(404, "Container not found")
    if container.get("read_only") or is_monitor_container(container):
        raise HTTPException(403, "The monitoring service containers cannot be controlled")
    if container.get("source_id", "").startswith("agent-"):
        agent_id = container["source_id"][len("agent-"):]
        try:
            command = file_store.create_agent_command(agent_id, container["id"], body.action)
        except TimeoutError as exc:
            raise HTTPException(503, str(exc)) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(404, str(exc)) from exc
        await _wait_for_agent_command(command["id"], agent_id)
        return {"ok": True}
    try:
        await docker_action(DOCKER_API_URL, container["id"], body.action)
    except Exception as exc:
        logger.warning("Container action %s failed for %s: %s", body.action, container["name"], exc)
        raise HTTPException(502, f"Could not {body.action} container: {exc}") from exc
    await refresh_snapshot()
    return {"ok": True}


@app.get("/api/traffic/sessions")
async def traffic_sessions(site: str | None = None):
    sessions = tracked_sessions(45)
    if site:
        sessions = [session for session in sessions if session.get("site") == site]
    return sorted(sessions, key=lambda session: session["last_seen"], reverse=True)


@app.get("/api/traffic/pages")
async def traffic_pages():
    now = datetime.now(timezone.utc)
    since_24h = now - timedelta(hours=24)
    page_data = {}
    for view in file_store.records_since("pageviews", now - timedelta(days=7)):
        if view.get("site") == MONITOR_SITE:
            continue
        key = (view.get("site", ""), view.get("page", "/"))
        row = page_data.setdefault(
            key,
            {
                "views": 0,
                "visitors": set(),
                "live_visitors": set(),
                "active_sessions": 0,
                "logged_in_users": set(),
            },
        )
        if parse_time(view["ts"]) >= since_24h:
            row["views"] += 1
            visitor_id = view.get("visitor_id") or view.get("session_id")
            if visitor_id:
                row["visitors"].add(visitor_id)
            if view.get("user"):
                row["logged_in_users"].add(view["user"])

    for session in tracked_sessions(45):
        key = (session.get("site", ""), session.get("page", "/"))
        row = page_data.setdefault(
            key,
            {
                "views": 0,
                "visitors": set(),
                "live_visitors": set(),
                "active_sessions": 0,
                "logged_in_users": set(),
            },
        )
        row["active_sessions"] += 1
        visitor_id = session.get("visitor_id") or session.get("session_id")
        if visitor_id:
            row["live_visitors"].add(visitor_id)
        if session.get("user"):
            row["logged_in_users"].add(session["user"])
        row.setdefault("container", session.get("container"))
        row.setdefault("title", session.get("title"))

    output = []
    for (site, page), row in page_data.items():
        output.append(
            {
                "site": site,
                "page": page,
                "title": row.get("title"),
                "container": row.get("container"),
                "live": len(row["live_visitors"]),
                "active_sessions": row.get("active_sessions", 0),
                "logged_in": len(row.get("logged_in_users", ())),
                "users": sorted(row["logged_in_users"]),
                "views": row["views"],
                "visitors": len(row["visitors"]),
            }
        )
    return sorted(output, key=lambda row: (-row["live"], -row["views"]))


@app.get("/api/traffic/history")
async def traffic_history(
    hours: int = Query(24, ge=1, le=168),
    site: str | None = None,
    page: str | None = None,
):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    grouped = {}
    for view in file_store.records_since("pageviews", since):
        if (
            view.get("site") == MONITOR_SITE
            or (site and view.get("site") != site)
            or (page and view.get("page") != page)
        ):
            continue
        hour = datetime.fromisoformat(view["ts"]).replace(minute=0, second=0, microsecond=0)
        row = grouped.setdefault(hour, {"views": 0, "visitors": set(), "users": set()})
        row["views"] += 1
        visitor_id = view.get("visitor_id") or view.get("session_id")
        if visitor_id:
            row["visitors"].add(visitor_id)
        if view.get("user"):
            row["users"].add(view["user"])

    start = since.replace(minute=0, second=0, microsecond=0)
    return [
        {
            "ts": (start + timedelta(hours=index)).isoformat(),
            "views": grouped.get(start + timedelta(hours=index), {}).get("views", 0),
            "visitors": len(grouped.get(start + timedelta(hours=index), {}).get("visitors", ())),
            "users": len(grouped.get(start + timedelta(hours=index), {}).get("users", ())),
        }
        for index in range(hours + 1)
    ]


@app.get("/api/traffic/live-history")
async def traffic_live_history(
    minutes: int = Query(60, ge=5, le=1440),
    site: str | None = None,
    page: str | None = None,
):
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    rows = [
        row
        for row in file_store.records_since("traffic-metrics", since)
        if row.get("site") != MONITOR_SITE
        and row.get("site")
        and row.get("page")
        and (not site or row.get("site") == site)
        and (not page or row.get("page") == page)
    ]
    step = max(len(rows) // 240, 1)
    return rows[::step]


@app.get("/api/alerts")
async def list_alerts(limit: int = Query(100, ge=1, le=500)):
    return file_store.alerts(limit)


class AlertSettings(BaseModel):
    enabled: bool = False
    recipients: list[str] = Field(default_factory=list)
    notify_stopped: bool = True
    notify_cpu: bool = True
    notify_memory: bool = True
    notify_source_offline: bool = True
    notify_vm_offline: bool = True
    notify_website_down: bool = True
    notify_tls_expiry: bool = True
    notify_recovery: bool = True
    cpu_threshold: float = Field(80, ge=1, le=1000)
    cpu_minutes: int = Field(5, ge=1, le=120)
    memory_threshold: float = Field(85, ge=1, le=100)
    memory_minutes: int = Field(5, ge=1, le=120)
    source_offline_minutes: int = Field(1, ge=1, le=1440)
    website_down_checks: int = Field(2, ge=1, le=10)
    tls_expiry_days: int = Field(30, ge=1, le=365)


class AlertTestRequest(BaseModel):
    recipients: list[str] | None = None


@app.get("/api/alerts/settings")
async def get_alert_settings():
    return _alert_settings_response()


@app.put("/api/alerts/settings")
async def update_alert_settings(settings: AlertSettings):
    global _alert_next_profile_number
    data = settings.model_dump()
    try:
        data["recipients"] = [validate_email(recipient) for recipient in data["recipients"] if recipient.strip()]
    except DomainMonitorError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not data["recipients"]:
        raise HTTPException(400, "Add at least one recipient email before setting alerts")
    data["enabled"] = True
    profile = {
        **data,
        "id": uuid.uuid4().hex,
        "number": _alert_next_profile_number,
    }
    _alert_profiles.append(profile)
    _alert_next_profile_number += 1
    _alert_settings.update(data)
    _persist_alert_profiles()
    return {**_alert_settings_response(), "created_profile": dict(profile)}


@app.delete("/api/alerts/settings/{profile_id}")
async def delete_alert_profile(profile_id: str):
    global _alert_settings
    profile = next((item for item in _alert_profiles if item["id"] == profile_id), None)
    if not profile:
        raise HTTPException(404, "Alert configuration not found")
    _alert_profiles.remove(profile)
    if _alert_profiles:
        latest_alert_profile = max(_alert_profiles, key=lambda item: item["number"])
        _alert_settings = {
            **_default_alert_settings,
            **{
                key: latest_alert_profile.get(key, value)
                for key, value in _default_alert_settings.items()
            },
            "enabled": True,
        }
    else:
        _alert_settings = {**_default_alert_settings, "recipients": [], "enabled": False}
    _persist_alert_profiles()
    return _alert_settings_response()


@app.delete("/api/alerts/settings")
async def delete_alert_settings():
    global _alert_profiles, _alert_next_profile_number, _alert_settings
    _alert_profiles = []
    _alert_next_profile_number = 1
    _alert_settings = {**_default_alert_settings, "recipients": [], "enabled": False}
    _persist_alert_profiles()
    return _alert_settings_response()


@app.post("/api/alerts/test")
async def test_alert(body: AlertTestRequest | None = None):
    if not smtp_configured():
        raise HTTPException(503, "SMTP is not configured on the dashboard server")
    raw_recipients = (
        body.recipients
        if body is not None and body.recipients is not None
        else _alert_settings.get("recipients") or []
    )
    try:
        recipients = list(dict.fromkeys(validate_email(value) for value in raw_recipients if value.strip()))
    except DomainMonitorError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not recipients:
        raise HTTPException(400, "Add at least one recipient email before sending a test")
    sent_to = []
    try:
        for recipient in recipients:
            await asyncio.to_thread(
                send_email,
                recipient,
                "Infrastructure monitor SMTP test",
                "This is a test email from the Expedite International monitoring dashboard.",
            )
            sent_to.append(recipient)
    except (DomainMonitorError, OSError, smtplib.SMTPException, ssl.SSLError) as exc:
        logger.warning("SMTP test failed: %s", exc)
        raise HTTPException(502, f"Could not send test email: {str(exc)[:200]}") from exc
    return {"ok": True, "sent_to": sent_to}


@app.get("/api/settings")
async def settings():
    api_error = None
    try:
        api_configured = expiry_api_config() is not None
        api_registrars = configured_expiry_api_registrars()
        api_capabilities = configured_registrar_apis()
    except DomainMonitorError as exc:
        api_configured = False
        api_registrars = []
        api_capabilities = {}
        api_error = str(exc)
    return {
        "self_container": "Local Docker Engine",
        "mode": "file-backed",
        "agent_enabled": True,
        "domain_expiry_api_configured": api_configured,
        "domain_expiry_api_registrars": api_registrars,
        "registrar_api_capabilities": api_capabilities,
        "domain_expiry_api_error": api_error,
        "smtp_configured": smtp_configured(),
        "subscription_reminder_time": SUBSCRIPTION_REMINDER_TIME,
        "domain_credentials_encryption_configured": credentials_key_configured(),
    }


@app.get("/api/t.js", response_class=Response)
async def tracking_script():
    script = Path(__file__).with_name("tracker.js").read_text(encoding="utf-8")
    return Response(
        content=script,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.post("/api/track")
async def track(request: Request):
    try:
        payload = json.loads(await request.body())
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(400, "Invalid tracking payload") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "Tracking payload must be an object")
    try:
        file_store.record_tracking(payload, request.headers.get("user-agent", ""))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@app.post("/api/sources/test")
@app.post("/api/sources/direct")
@app.delete("/api/sources/{source_id}")
async def unsupported_source_management():
    raise HTTPException(501, "Source management is disabled in file-backed read-only mode")


@app.get("/api/agent/script.py", response_class=PlainTextResponse)
async def unsupported_agent():
    raise HTTPException(501, "Agent integration is unavailable in file-backed mode")
