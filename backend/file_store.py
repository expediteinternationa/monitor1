import json
import logging
import os
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from docker_utils import parse_ua

logger = logging.getLogger(__name__)

SESSION_RETENTION = timedelta(days=7)
PAGEVIEW_RETENTION = timedelta(days=7)
METRIC_RETENTION = timedelta(days=1)
MAX_SESSIONS = 5000


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


class FileStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.sessions_path = self.root / "sessions.json"
        self.alert_settings_path = self.root / "alert-settings.json"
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
