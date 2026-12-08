import json
import hashlib
import logging
import math
import os
import secrets
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from docker_utils import parse_ua

logger = logging.getLogger(__name__)

SESSION_RETENTION = timedelta(days=7)
PAGEVIEW_RETENTION = timedelta(days=7)
METRIC_RETENTION = timedelta(days=1)
MAX_SESSIONS = 5000
MAX_DOMAINS = 100


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


class FileStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.sessions_path = self.root / "sessions.json"
        self.alert_settings_path = self.root / "alert-settings.json"
        self.alerts_path = self.root / "alerts.json"
        self.alert_states_path = self.root / "alert-states.json"
        self.agents_path = self.root / "agents.json"
        self.agent_commands_path = self.root / "agent-commands.json"
        self.sites_path = self.root / "sites.json"
        self.site_checks_path = self.root / "site-checks.json"
        self.billing_path = self.root / "website-billing.json"
        self.domains_path = self.root / "domains.json"
        self._lock = threading.RLock()
        for directory in ("pageviews", "metrics"):
            (self.root / directory).mkdir(parents=True, exist_ok=True)

    def _read_json(self, path: Path, default):
        if not path.exists():
            return default
        try:
            with path.open(encoding="utf-8") as file:
                return json.load(file)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid JSON in {path}") from exc

    def _write_json(self, path: Path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as file:
            json.dump(value, file, ensure_ascii=False, separators=(",", ":"))
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)

    @staticmethod
    def _text(value, limit: int) -> str:
        return str(value or "")[:limit]

    def record_tracking(self, payload: dict, user_agent: str) -> dict:
        session_id = self._text(payload.get("session_id"), 64)
        event_type = self._text(payload.get("type"), 10)
        if not session_id:
            raise ValueError("session_id is required")
        if event_type not in {"view", "ping", "leave"}:
            raise ValueError("type must be view, ping, or leave")

        now = datetime.now(timezone.utc)
        timestamp = now.isoformat()
        browser_data = parse_ua(user_agent)
        site = self._text(payload.get("site"), 120) or "unknown"
        page = self._text(payload.get("page"), 500) or "/"
        user = self._text(payload.get("user"), 120)

        with self._lock:
            sessions = self._read_json(self.sessions_path, {})
            if not isinstance(sessions, dict):
                raise RuntimeError(f"Invalid session data in {self.sessions_path}")
            previous = {
                key: value
                for key, value in sessions.get(session_id, {}).items()
                if key not in {"city", "country", "lat", "lon"}
            }
            page_changed = previous.get("page") != page
            session = {
                **previous,
                "session_id": session_id,
                "site": site,
                "container": self._text(payload.get("container"), 120),
                "visitor_id": self._text(payload.get("visitor_id"), 64),
                "page": page,
                "title": self._text(payload.get("title"), 300),
                "referrer": self._text(payload.get("referrer"), 500),
                "screen": self._text(payload.get("screen"), 20),
                "lang": self._text(payload.get("lang"), 20),
                "tz": self._text(payload.get("tz"), 60),
                **browser_data,
                "first_seen": previous.get("first_seen", timestamp),
                "last_seen": timestamp,
                "page_since": timestamp if page_changed else previous.get("page_since", timestamp),
                "pageviews": previous.get("pageviews", 0) + int(event_type == "view"),
                "left": event_type == "leave",
            }
            if user:
                session["user"] = user
            sessions[session_id] = session

            cutoff = now - SESSION_RETENTION
            sessions = {
                key: value
                for key, value in sessions.items()
                if self._is_recent(value.get("last_seen"), cutoff)
            }
            if len(sessions) > MAX_SESSIONS:
                sessions = dict(
                    sorted(sessions.items(), key=lambda item: item[1].get("last_seen", ""))[-MAX_SESSIONS:]
                )
            self._write_json(self.sessions_path, sessions)

            if event_type == "view":
                self._append_jsonl(
                    self._daily_path("pageviews", now),
                    {
                        "ts": timestamp,
                        "site": site,
                        "page": page,
                        "session_id": session_id,
                        "visitor_id": session["visitor_id"],
                        "user": user or session.get("user", ""),
                    },
                )
            return session

    @staticmethod
    def _is_recent(timestamp, cutoff: datetime) -> bool:
        try:
            return parse_time(timestamp) >= cutoff
        except (TypeError, ValueError):
            return False

    def sessions(self) -> list[dict]:
        with self._lock:
            values = self._read_json(self.sessions_path, {})
            if not isinstance(values, dict):
                raise RuntimeError(f"Invalid session data in {self.sessions_path}")
            return list(values.values())

    def active_sessions(self, seconds: int) -> list[dict]:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        return [
            session
            for session in self.sessions()
            if not session.get("left") and self._is_recent(session.get("last_seen"), cutoff)
        ]

    def _daily_path(self, category: str, moment: datetime) -> Path:
        return self.root / category / f"{category}-{moment.astimezone(timezone.utc).date().isoformat()}.jsonl"

    def _append_jsonl(self, path: Path, record: dict):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")

    def append_record(self, category: str, record: dict):
        if category not in {"host-metrics", "container-metrics", "traffic-metrics"}:
            raise ValueError("Unsupported file-store category")
        with self._lock:
            self._append_jsonl(self._daily_path(category, datetime.now(timezone.utc)), record)

    def records_since(self, category: str, since: datetime) -> list[dict]:
        if category not in {"pageviews", "host-metrics", "container-metrics", "traffic-metrics"}:
            raise ValueError("Unsupported file-store category")
        since = since.astimezone(timezone.utc)
        today = datetime.now(timezone.utc).date()
        day = since.date()
        records = []
        with self._lock:
            while day <= today:
                path = self.root / category / f"{category}-{day.isoformat()}.jsonl"
                if path.exists():
                    with path.open(encoding="utf-8") as file:
                        for line_number, line in enumerate(file, 1):
                            try:
                                record = json.loads(line)
                                if parse_time(record["ts"]) >= since:
                                    records.append(record)
                            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                                logger.warning("Ignoring malformed record in %s at line %d", path.name, line_number)
                day += timedelta(days=1)
        return records

    def load_alert_settings(self, defaults: dict) -> dict:
        with self._lock:
            settings = self._read_json(self.alert_settings_path, defaults)
        if not isinstance(settings, dict):
            raise RuntimeError(f"Invalid alert settings in {self.alert_settings_path}")
        return {**defaults, **settings, "smtp_configured": False}

    def save_alert_settings(self, settings: dict):
        with self._lock:
            self._write_json(self.alert_settings_path, {**settings, "smtp_configured": False})

    def set_alert_state(self, key: str, active: bool | str) -> bool:
        with self._lock:
            states = self._read_json(self.alert_states_path, {})
            if not isinstance(states, dict):
                raise RuntimeError(f"Invalid alert state in {self.alert_states_path}")
            if states.get(key, False) == active:
                return False
            states[key] = active
            self._write_json(self.alert_states_path, states)
            return True

    def append_alert(self, alert: dict):
        with self._lock:
            alerts = self._read_json(self.alerts_path, [])
            if not isinstance(alerts, list):
                raise RuntimeError(f"Invalid alert history in {self.alerts_path}")
            alerts.append(alert)
            self._write_json(self.alerts_path, alerts[-500:])

    def alerts(self, limit: int = 100) -> list[dict]:
        with self._lock:
            alerts = self._read_json(self.alerts_path, [])
            if not isinstance(alerts, list):
                raise RuntimeError(f"Invalid alert history in {self.alerts_path}")
            return list(reversed(alerts[-limit:]))

    @staticmethod
    def _agent_token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create_agent(self, name: str) -> dict:
        display_name = self._text(name, 100).strip()
        if not display_name:
            raise ValueError("Agent name is required")
        token = secrets.token_urlsafe(32)
        agent_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            agents = self._read_json(self.agents_path, {})
            if not isinstance(agents, dict):
                raise RuntimeError(f"Invalid agent data in {self.agents_path}")
            if len(agents) >= 100:
                raise ValueError("A maximum of 100 VM agents can be registered")
            agents[agent_id] = {
                "id": agent_id,
                "name": display_name,
                "token_hash": self._agent_token_hash(token),
                "created_at": now,
                "last_seen": None,
                "host": {},
                "containers": [],
            }
            self._write_json(self.agents_path, agents)
        return {"id": agent_id, "name": display_name, "token": token, "created_at": now}

    def authenticate_agent(self, token: str | None) -> str | None:
        if not token:
            return None
        token_hash = self._agent_token_hash(token)
        with self._lock:
            agents = self._read_json(self.agents_path, {})
            if not isinstance(agents, dict):
                raise RuntimeError(f"Invalid agent data in {self.agents_path}")
            for agent_id, agent in agents.items():
                if secrets.compare_digest(agent.get("token_hash", ""), token_hash):
                    return agent_id
        return None

    def agents(self) -> list[dict]:
        with self._lock:
            agents = self._read_json(self.agents_path, {})
            if not isinstance(agents, dict):
                raise RuntimeError(f"Invalid agent data in {self.agents_path}")
            return [
                {key: value for key, value in agent.items() if key != "token_hash"}
                for agent in agents.values()
            ]

    def agent(self, agent_id: str) -> dict | None:
        with self._lock:
            agents = self._read_json(self.agents_path, {})
            if not isinstance(agents, dict):
                raise RuntimeError(f"Invalid agent data in {self.agents_path}")
            agent = agents.get(agent_id)
            return dict(agent) if agent else None

    def report_agent(self, agent_id: str, host: dict, containers: list[dict]) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            agents = self._read_json(self.agents_path, {})
            if not isinstance(agents, dict) or agent_id not in agents:
                raise KeyError(agent_id)
            agent = agents[agent_id]
            agent.update({"host": host, "containers": containers, "last_seen": now})
            self._write_json(self.agents_path, agents)
        return dict(agent)

    def delete_agent(self, agent_id: str) -> bool:
        with self._lock:
            agents = self._read_json(self.agents_path, {})
            commands = self._read_json(self.agent_commands_path, {})
            if not isinstance(agents, dict) or not isinstance(commands, dict):
                raise RuntimeError("Invalid agent registry data")
            if agent_id not in agents:
                return False
            del agents[agent_id]
            commands = {
                command_id: command
                for command_id, command in commands.items()
                if command.get("agent_id") != agent_id
            }
            self._write_json(self.agents_path, agents)
            self._write_json(self.agent_commands_path, commands)
        return True

    def create_agent_command(
        self,
        agent_id: str,
        container_id: str,
        action: str,
        tail: int = 100,
        path: str | None = None,
        content: str | None = None,
    ) -> dict:
        if action not in {"start", "stop", "restart", "logs", "files-list", "files-read", "files-write"}:
            raise ValueError("Unsupported agent command")
        if action.startswith("files-") and not path:
            raise ValueError("A container path is required")
        if action == "files-write" and content is None:
            raise ValueError("File content is required")
        with self._lock:
            agents = self._read_json(self.agents_path, {})
            commands = self._read_json(self.agent_commands_path, {})
            if not isinstance(agents, dict) or not isinstance(commands, dict):
                raise RuntimeError("Invalid agent registry data")
            agent = agents.get(agent_id)
            if not agent:
                raise KeyError(agent_id)
            if not any(row.get("id") == container_id for row in agent.get("containers", [])):
                raise ValueError("Container is not registered to this agent")
            now = datetime.now(timezone.utc)
            last_seen = agent.get("last_seen")
            if not last_seen or not self._is_recent(last_seen, now - timedelta(seconds=45)):
                raise TimeoutError("Agent is offline")
            command_id = uuid.uuid4().hex
            command = {
                "id": command_id,
                "agent_id": agent_id,
                "container_id": container_id,
                "action": action,
                "tail": max(1, min(int(tail), 1000)),
                "status": "pending",
                "created_at": now.isoformat(),
            }
            if path is not None:
                command["path"] = path
            if content is not None:
                command["content"] = content
            commands[command_id] = command
            if len(commands) > 500:
                commands = dict(list(commands.items())[-500:])
            self._write_json(self.agent_commands_path, commands)
        return command

    def claim_agent_commands(self, agent_id: str) -> list[dict]:
        now = datetime.now(timezone.utc)
        lease_cutoff = now - timedelta(seconds=45)
        with self._lock:
            commands = self._read_json(self.agent_commands_path, {})
            if not isinstance(commands, dict):
                raise RuntimeError(f"Invalid command data in {self.agent_commands_path}")
            ready = []
            for command in commands.values():
                if command.get("agent_id") != agent_id or command.get("status") in {"complete", "failed"}:
                    continue
                dispatched_at = command.get("dispatched_at")
                if command.get("status") == "dispatched" and self._is_recent(dispatched_at, lease_cutoff):
                    continue
                command.update({"status": "dispatched", "dispatched_at": now.isoformat()})
                ready.append(dict(command))
            if ready:
                self._write_json(self.agent_commands_path, commands)
        return ready

    def complete_agent_command(
        self,
        agent_id: str,
        command_id: str,
        ok: bool,
        output: str,
    ) -> bool:
        with self._lock:
            commands = self._read_json(self.agent_commands_path, {})
            if not isinstance(commands, dict):
                raise RuntimeError(f"Invalid command data in {self.agent_commands_path}")
            command = commands.get(command_id)
            if not command or command.get("agent_id") != agent_id:
                return False
            command.update({
                "status": "complete" if ok else "failed",
                "output": self._text(output, 32_000),
                "completed_at": datetime.now(timezone.utc).isoformat(),
            })
            self._write_json(self.agent_commands_path, commands)
        return True

    def agent_command(self, command_id: str, agent_id: str | None = None) -> dict | None:
        with self._lock:
            commands = self._read_json(self.agent_commands_path, {})
            if not isinstance(commands, dict):
                raise RuntimeError(f"Invalid command data in {self.agent_commands_path}")
            command = commands.get(command_id)
            if command and (agent_id is None or command.get("agent_id") == agent_id):
                return dict(command)
        return None

    def add_site(self, name: str, url: str) -> dict:
        display_name = self._text(name, 100).strip()
        address = self._text(url, 2048).strip()
        if not display_name or not address:
            raise ValueError("Site name and URL are required")
        with self._lock:
            sites = self._read_json(self.sites_path, {})
            if not isinstance(sites, dict):
                raise RuntimeError(f"Invalid site data in {self.sites_path}")
            if len(sites) >= 100:
                raise ValueError("A maximum of 100 website URLs can be monitored")
            if any(row.get("url") == address for row in sites.values()):
                raise ValueError("This URL is already monitored")
            site = {"id": uuid.uuid4().hex, "name": display_name, "url": address, "created_at": datetime.now(timezone.utc).isoformat()}
            sites[site["id"]] = site
            self._write_json(self.sites_path, sites)
        return site

    def sites(self) -> list[dict]:
        with self._lock:
            sites = self._read_json(self.sites_path, {})
            checks = self._read_json(self.site_checks_path, {})
            if not isinstance(sites, dict) or not isinstance(checks, dict):
                raise RuntimeError("Invalid website monitoring data")
            return [{**site, "check": checks.get(site["id"])} for site in sites.values()]

    def delete_site(self, site_id: str) -> bool:
        with self._lock:
            sites = self._read_json(self.sites_path, {})
            checks = self._read_json(self.site_checks_path, {})
            entries = self._read_json(self.billing_path, {})
            if not isinstance(sites, dict) or not isinstance(checks, dict) or not isinstance(entries, dict):
                raise RuntimeError("Invalid website monitoring data")
            if site_id not in sites:
                return False
            now = datetime.now(timezone.utc)
            for entry in entries.values():
                if entry.get("site_id") != site_id or entry.get("ends_at"):
                    continue
                tracking = entry.get("tracking") or {}
                stop_at = now
                if tracking.get("last_check_at"):
                    stop_at = min(stop_at, parse_time(tracking["last_check_at"]) + timedelta(seconds=60))
                self._close_billing_interval(entry, stop_at)
                entry["ends_at"] = now.isoformat()
            del sites[site_id]
            checks.pop(site_id, None)
            self._write_json(self.sites_path, sites)
            self._write_json(self.site_checks_path, checks)
            self._write_json(self.billing_path, entries)
        return True

    def record_site_check(self, site_id: str, result: dict):
        with self._lock:
            checks = self._read_json(self.site_checks_path, {})
            if not isinstance(checks, dict):
                raise RuntimeError(f"Invalid website check data in {self.site_checks_path}")
            checks[site_id] = result
            self._write_json(self.site_checks_path, checks)

    @staticmethod
    def _billing_totals(entry: dict, now: datetime) -> dict:
        start = parse_time(entry["starts_at"])
        ends_at = parse_time(entry["ends_at"]) if entry.get("ends_at") else None
        as_of = min(now, ends_at) if ends_at else now
        live_seconds = float(entry.get("live_seconds", 0))
        downtime_seconds = float(entry.get("downtime_seconds", 0))
        tracking = entry.get("tracking") or {}
        state = tracking.get("state")
        started_at = tracking.get("started_at")
        last_check_at = tracking.get("last_check_at")
        if state in {"up", "down"} and started_at:
            interval_start = max(start, parse_time(started_at))
            interval_end = as_of
            if last_check_at:
                interval_end = min(interval_end, parse_time(last_check_at) + timedelta(seconds=90))
            if interval_end > interval_start:
                seconds = (interval_end - interval_start).total_seconds()
                if state == "up":
                    live_seconds += seconds
                else:
                    downtime_seconds += seconds
        live_seconds += float(entry.get("manual_live_seconds", 0))
        downtime_seconds += float(entry.get("manual_downtime_seconds", 0))
        live_hours = live_seconds / 3600
        downtime_hours = downtime_seconds / 3600
        return {
            "live_hours": live_hours,
            "downtime_hours": downtime_hours,
            "previous_amount": float(entry.get("previous_amount", 0)),
            "amount": round(
                float(entry.get("previous_amount", 0))
                + live_hours * float(entry["hourly_rate"]),
                2,
            ),
            "active": ends_at is None or ends_at > now,
        }

    def billing_entries(self) -> list[dict]:
        now = datetime.now(timezone.utc)
        with self._lock:
            entries = self._read_json(self.billing_path, {})
            if not isinstance(entries, dict):
                raise RuntimeError(f"Invalid website billing data in {self.billing_path}")
            return [
                {**entry, **self._billing_totals(entry, now)}
                for entry in sorted(entries.values(), key=lambda row: row["created_at"], reverse=True)
            ]

    def create_billing_entry(
        self,
        site: dict,
        starts_at: str,
        ends_at: str | None,
        hourly_rate: float,
        currency: str,
        email_schedule: dict | None = None,
    ) -> dict:
        start = parse_time(starts_at)
        end = parse_time(ends_at) if ends_at else None
        if end and end <= start:
            raise ValueError("Billing end date must be after its start date")
        if not math.isfinite(float(hourly_rate)) or hourly_rate <= 0:
            raise ValueError("Hourly rate must be greater than zero")
        now = datetime.now(timezone.utc)
        entry = {
            "id": uuid.uuid4().hex,
            "site_id": site["id"],
            "website_name": site["name"],
            "website_url": site["url"],
            "starts_at": start.isoformat(),
            "ends_at": end.isoformat() if end else None,
            "hourly_rate": float(hourly_rate),
            "currency": currency,
            "live_seconds": 0.0,
            "downtime_seconds": 0.0,
            "manual_live_seconds": 0.0,
            "manual_downtime_seconds": 0.0,
            "previous_amount": 0.0,
            "email_schedule": email_schedule,
            "tracking": {"state": "unknown", "started_at": None, "last_check_at": None},
            "created_at": now.isoformat(),
        }
        with self._lock:
            entries = self._read_json(self.billing_path, {})
            if not isinstance(entries, dict):
                raise RuntimeError(f"Invalid website billing data in {self.billing_path}")
            entries[entry["id"]] = entry
            self._write_json(self.billing_path, entries)
        return {**entry, **self._billing_totals(entry, now)}

    def record_billing_check(
        self,
        site_id: str,
        result: dict,
        down_threshold: int,
    ):
        checked_at = parse_time(result["checked_at"])
        failures = int(result.get("consecutive_failures") or 0)
        confirmed_down = not result.get("up") and failures >= down_threshold
        first_failure_at = result.get("first_failure_at")
        with self._lock:
            entries = self._read_json(self.billing_path, {})
            if not isinstance(entries, dict):
                raise RuntimeError(f"Invalid website billing data in {self.billing_path}")
            changed = False
            for entry in entries.values():
                if entry.get("site_id") != site_id or (entry.get("ends_at") and parse_time(entry["ends_at"]) <= checked_at):
                    continue
                start = parse_time(entry["starts_at"])
                end = parse_time(entry["ends_at"]) if entry.get("ends_at") else None
                if checked_at < start:
                    continue
                tracking = entry.setdefault("tracking", {"state": "unknown"})
                last_check_at = tracking.get("last_check_at")
                if last_check_at:
                    previous_check = parse_time(last_check_at)
                    if checked_at - previous_check > timedelta(minutes=3):
                        close_at = min(checked_at, previous_check + timedelta(seconds=60))
                        self._close_billing_interval(entry, close_at)
                        tracking["state"] = "unknown"
                        tracking["started_at"] = None

                desired_state = "down" if confirmed_down else "up" if result.get("up") else None
                if tracking.get("state") == "down" and not result.get("up"):
                    desired_state = "down"
                if desired_state:
                    transition_at = (
                        parse_time(first_failure_at)
                        if desired_state == "down" and first_failure_at
                        else checked_at
                    )
                    transition_at = max(start, transition_at)
                    if end:
                        transition_at = min(end, transition_at)
                    if tracking.get("state") != desired_state:
                        self._close_billing_interval(entry, transition_at)
                        if not end or transition_at < end:
                            tracking["state"] = desired_state
                            tracking["started_at"] = transition_at.isoformat()
                        else:
                            tracking["state"] = "unknown"
                            tracking["started_at"] = None
                tracking["last_check_at"] = checked_at.isoformat()
                changed = True
            if changed:
                self._write_json(self.billing_path, entries)

    @staticmethod
    def _close_billing_interval(entry: dict, ended_at: datetime):
        tracking = entry.setdefault("tracking", {})
        state = tracking.get("state")
        started_at = tracking.get("started_at")
        if state not in {"up", "down"} or not started_at:
            return
        interval_start = max(parse_time(entry["starts_at"]), parse_time(started_at))
        interval_end = min(ended_at, parse_time(entry["ends_at"])) if entry.get("ends_at") else ended_at
        if interval_end > interval_start:
            duration = (interval_end - interval_start).total_seconds()
            key = "live_seconds" if state == "up" else "downtime_seconds"
            entry[key] = float(entry.get(key, 0)) + duration
        tracking["state"] = "unknown"
        tracking["started_at"] = None

    def add_billing_backfill(self, entry_id: str, live_hours: float, downtime_hours: float) -> dict | None:
        if not all(math.isfinite(value) and value >= 0 for value in (live_hours, downtime_hours)):
            raise ValueError("Previous live and downtime hours must be non-negative numbers")
        if live_hours == 0 and downtime_hours == 0:
            raise ValueError("Enter previous live hours, downtime hours, or both")
        now = datetime.now(timezone.utc)
        with self._lock:
            entries = self._read_json(self.billing_path, {})
            if not isinstance(entries, dict):
                raise RuntimeError(f"Invalid website billing data in {self.billing_path}")
            entry = entries.get(entry_id)
            if not entry:
                return None
            entry["manual_live_seconds"] = float(entry.get("manual_live_seconds", 0)) + live_hours * 3600
            entry["manual_downtime_seconds"] = (
                float(entry.get("manual_downtime_seconds", 0)) + downtime_hours * 3600
            )
            self._write_json(self.billing_path, entries)
            return {**entry, **self._billing_totals(entry, now)}

    def add_billing_previous_amount(self, entry_id: str, amount: float) -> dict | None:
        if not math.isfinite(amount) or amount <= 0:
            raise ValueError("Previous amount must be greater than zero")
        now = datetime.now(timezone.utc)
        with self._lock:
            entries = self._read_json(self.billing_path, {})
            if not isinstance(entries, dict):
                raise RuntimeError(f"Invalid website billing data in {self.billing_path}")
            entry = entries.get(entry_id)
            if not entry:
                return None
            entry["previous_amount"] = float(entry.get("previous_amount", 0)) + amount
            self._write_json(self.billing_path, entries)
            return {**entry, **self._billing_totals(entry, now)}

    def update_billing_schedule(self, entry_id: str, schedule: dict | None) -> dict | None:
        with self._lock:
            entries = self._read_json(self.billing_path, {})
            if not isinstance(entries, dict):
                raise RuntimeError(f"Invalid website billing data in {self.billing_path}")
            entry = entries.get(entry_id)
            if not entry:
                return None
            entry["email_schedule"] = schedule
            self._write_json(self.billing_path, entries)
            return {**entry, **self._billing_totals(entry, datetime.now(timezone.utc))}

    def record_billing_email_attempt(
        self,
        entry_id: str,
        attempted_at: str,
        error: str | None = None,
    ) -> None:
        with self._lock:
            entries = self._read_json(self.billing_path, {})
            if not isinstance(entries, dict):
                raise RuntimeError(f"Invalid website billing data in {self.billing_path}")
            entry = entries.get(entry_id)
            if not entry or not isinstance(entry.get("email_schedule"), dict):
                return
            entry["email_schedule"]["last_attempted_at"] = attempted_at
            entry["email_schedule"]["notification_error"] = (
                self._text(error, 300) if error else None
            )
            self._write_json(self.billing_path, entries)

    def stop_billing_entry(self, entry_id: str) -> dict | None:
        now = datetime.now(timezone.utc)
        with self._lock:
            entries = self._read_json(self.billing_path, {})
            if not isinstance(entries, dict):
                raise RuntimeError(f"Invalid website billing data in {self.billing_path}")
            entry = entries.get(entry_id)
            if not entry:
                return None
            ends_at = parse_time(entry["ends_at"]) if entry.get("ends_at") else None
            if ends_at is None or ends_at > now:
                tracking = entry.get("tracking") or {}
                stop_at = now
                if tracking.get("last_check_at"):
                    stop_at = min(stop_at, parse_time(tracking["last_check_at"]) + timedelta(seconds=60))
                self._close_billing_interval(entry, stop_at)
                entry["ends_at"] = now.isoformat()
                self._write_json(self.billing_path, entries)
            return {**entry, **self._billing_totals(entry, now)}

    def delete_billing_entry(self, entry_id: str) -> bool:
        with self._lock:
            entries = self._read_json(self.billing_path, {})
            if not isinstance(entries, dict):
                raise RuntimeError(f"Invalid website billing data in {self.billing_path}")
            if entry_id not in entries:
                return False
            del entries[entry_id]
            self._write_json(self.billing_path, entries)
        return True

    def billing_summary_for_site(self, site_id: str) -> list[dict]:
        now = datetime.now(timezone.utc)
        with self._lock:
            entries = self._read_json(self.billing_path, {})
            if not isinstance(entries, dict):
                raise RuntimeError(f"Invalid website billing data in {self.billing_path}")
            return [
                {**entry, **self._billing_totals(entry, now)}
                for entry in entries.values()
                if entry.get("site_id") == site_id
            ]

    def add_domain(
        self,
        domain: str,
        registrar: str,
        recipient_email: str,
        remind_days_before: int = 15,
        reminder_time: str = "11:00",
        provider: str | None = None,
        provider_credentials_encrypted: str | None = None,
    ) -> dict:
        normalized_domain = self._text(domain, 253).strip().lower()
        registrar_name = self._text(registrar, 100).strip()
        email = self._text(recipient_email, 2000).strip()
        if not normalized_domain or not registrar_name or not email:
            raise ValueError("Domain, registrar, and client email are required")
        if not 0 <= remind_days_before <= 365:
            raise ValueError("Reminder days must be between 0 and 365")
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            if len(domains) >= MAX_DOMAINS:
                raise ValueError(f"A maximum of {MAX_DOMAINS} domains can be monitored")
            if any(str(row.get("domain") or "").lower() == normalized_domain for row in domains.values()):
                raise ValueError("This domain is already monitored")
            item = {
                "id": uuid.uuid4().hex,
                "domain": normalized_domain,
                "registrar": registrar_name,
                "provider": provider,
                "provider_credentials_encrypted": provider_credentials_encrypted,
                "recipient_email": email,
                "remind_days_before": remind_days_before,
                "reminder_time": reminder_time,
                "expiry_date": None,
                "last_checked_at": None,
                "lookup_error": None,
                "dns_records": [],
                "nameservers": [],
                "subscriptions": [],
                "resource_errors": {},
                "notification_error": None,
                "last_notified_expiry": None,
                "created_at": now,
                "updated_at": now,
            }
            domains[item["id"]] = item
            self._write_json(self.domains_path, domains)
        return dict(item)

    def domains(self) -> list[dict]:
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            return [dict(item) for item in domains.values()]

    def update_domain(self, domain_id: str, updates: dict) -> dict | None:
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            item = domains.get(domain_id)
            if not item:
                return None
            if "recipient_email" in updates:
                recipient = self._text(updates["recipient_email"], 2000).strip()
                if recipient != item.get("recipient_email"):
                    item["last_notified_expiry"] = None
                item["recipient_email"] = recipient
            if "remind_days_before" in updates:
                item["remind_days_before"] = int(updates["remind_days_before"])
            if "reminder_time" in updates:
                item["reminder_time"] = self._text(updates["reminder_time"], 5).strip()
            item["updated_at"] = datetime.now(timezone.utc).isoformat()
            domains[domain_id] = item
            self._write_json(self.domains_path, domains)
            return dict(item)

    def update_domain_credentials(
        self,
        domain_id: str,
        provider: str,
        registrar: str,
        credentials_encrypted: str,
    ) -> dict | None:
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            item = domains.get(domain_id)
            if not item:
                return None
            item["provider"] = provider
            item["registrar"] = registrar
            item["provider_credentials_encrypted"] = credentials_encrypted
            item["lookup_error"] = None
            item["updated_at"] = datetime.now(timezone.utc).isoformat()
            domains[domain_id] = item
            self._write_json(self.domains_path, domains)
            return dict(item)

    def record_domain_resources(self, domain_id: str, resources: dict) -> dict | None:
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            item = domains.get(domain_id)
            if not item:
                return None
            for field in ("dns_records", "nameservers", "resource_errors"):
                if field in resources:
                    item[field] = resources[field]

            if "subscriptions" in resources:
                previous = {
                    row.get("id"): row
                    for row in item.get("subscriptions", [])
                    if isinstance(row, dict) and row.get("id")
                }
                subscriptions = []
                for row in resources["subscriptions"]:
                    old = previous.get(row.get("id"), {})
                    current = dict(row)
                    if old.get("expiry_date") == current.get("expiry_date"):
                        current["last_notified_expiry"] = old.get("last_notified_expiry")
                        current["last_notified_date"] = old.get("last_notified_date")
                        current["notification_error"] = old.get("notification_error")
                    else:
                        current["last_notified_expiry"] = None
                        current["last_notified_date"] = None
                        current["notification_error"] = None
                    subscriptions.append(current)
                item["subscriptions"] = subscriptions

            item["updated_at"] = datetime.now(timezone.utc).isoformat()
            domains[domain_id] = item
            self._write_json(self.domains_path, domains)
            return dict(item)

    def record_domain_subscription_notification_error(
        self,
        domain_id: str,
        subscription_id: str,
        error: str,
    ):
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            item = domains.get(domain_id)
            if not item:
                return
            for subscription in item.get("subscriptions", []):
                if subscription.get("id") == subscription_id:
                    subscription["notification_error"] = self._text(error, 300)
                    break
            domains[domain_id] = item
            self._write_json(self.domains_path, domains)

    def mark_domain_subscription_notified(
        self,
        domain_id: str,
        subscription_id: str,
        expiry_date: str,
        notified_date: str | None = None,
    ) -> bool:
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            item = domains.get(domain_id)
            if not item:
                return False
            for subscription in item.get("subscriptions", []):
                if subscription.get("id") == subscription_id and subscription.get("expiry_date") == expiry_date:
                    subscription["last_notified_expiry"] = expiry_date
                    subscription["last_notified_date"] = (
                        notified_date or datetime.now(timezone.utc).date().isoformat()
                    )
                    subscription["notification_error"] = None
                    domains[domain_id] = item
                    self._write_json(self.domains_path, domains)
                    return True
        return False

    def delete_domain(self, domain_id: str) -> bool:
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            if domain_id not in domains:
                return False
            del domains[domain_id]
            self._write_json(self.domains_path, domains)
        return True

    def record_domain_check(
        self,
        domain_id: str,
        *,
        expiry_date: str | None = None,
        error: str | None = None,
    ) -> dict | None:
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            item = domains.get(domain_id)
            if not item:
                return None
            if error:
                item["lookup_error"] = self._text(error, 300)
            else:
                if item.get("expiry_date") != expiry_date:
                    item["last_notified_expiry"] = None
                    item["notification_error"] = None
                item["expiry_date"] = expiry_date
                item["lookup_error"] = None
            item["last_checked_at"] = datetime.now(timezone.utc).isoformat()
            domains[domain_id] = item
            self._write_json(self.domains_path, domains)
            return dict(item)

    def record_domain_notification_error(self, domain_id: str, error: str):
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            item = domains.get(domain_id)
            if not item:
                return
            item["notification_error"] = self._text(error, 300)
            domains[domain_id] = item
            self._write_json(self.domains_path, domains)

    def mark_domain_notified(self, domain_id: str, expiry_date: str) -> bool:
        with self._lock:
            domains = self._read_json(self.domains_path, {})
            if not isinstance(domains, dict):
                raise RuntimeError(f"Invalid domain data in {self.domains_path}")
            item = domains.get(domain_id)
            if not item or item.get("expiry_date") != expiry_date:
                return False
            item["last_notified_expiry"] = expiry_date
            item["notification_error"] = None
            domains[domain_id] = item
            self._write_json(self.domains_path, domains)
        return True

    def prune(self):
        now = datetime.now(timezone.utc)
        with self._lock:
            sessions = self._read_json(self.sessions_path, {})
            if not isinstance(sessions, dict):
                raise RuntimeError(f"Invalid session data in {self.sessions_path}")
            retained = {}
            for key, value in sessions.items():
                if self._is_recent(value.get("last_seen"), now - SESSION_RETENTION):
                    retained[key] = {
                        field: item
                        for field, item in value.items()
                        if field not in {"city", "country", "lat", "lon"}
                    }
            if retained != sessions:
                self._write_json(self.sessions_path, retained)

            self._prune_category("pageviews", PAGEVIEW_RETENTION, now)
            for category in ("host-metrics", "container-metrics", "traffic-metrics"):
                self._prune_category(category, METRIC_RETENTION, now)

    def _prune_category(self, category: str, retention: timedelta, now: datetime):
        directory = self.root / category
        cutoff = now.date() - retention
        for path in directory.glob(f"{category}-*.jsonl"):
            try:
                file_date = date.fromisoformat(path.stem[len(category) + 1 :])
            except ValueError:
                continue
            if file_date < cutoff:
                path.unlink()


file_store = FileStore(os.environ.get("DATA_DIR", "/data"))
