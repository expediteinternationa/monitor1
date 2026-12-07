import json
import os
import re
import smtplib
import ssl
from dataclasses import dataclass
from datetime import date, datetime
from email.message import EmailMessage
from urllib.parse import quote, urlsplit

import httpx


class DomainMonitorError(ValueError):
    pass


@dataclass(frozen=True)
class ExpiryApiConfig:
    url_template: str
    date_path: str
    auth_header: str | None
    auth_value: str | None


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    sender: str
    username: str | None
    password: str | None
    use_ssl: bool
    starttls: bool


def normalize_domain(value: str) -> str:
    if not isinstance(value, str):
        raise DomainMonitorError("Enter a valid registered domain name")
    value = value.strip()
    if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise DomainMonitorError("Enter a valid registered domain name")
    try:
        domain = value.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise DomainMonitorError("Domain name is invalid") from exc
    labels = domain.split(".")
    label_pattern = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
    if (
        len(domain) > 253
        or len(labels) < 2
        or any(len(label) > 63 or not label_pattern.fullmatch(label) for label in labels)
    ):
        raise DomainMonitorError("Enter a valid registered domain name")
    return domain


def validate_email(value: str) -> str:
    address = value.strip() if isinstance(value, str) else ""
    if len(address) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+", address):
        raise DomainMonitorError("Enter a valid client email address")
    return address


def _registrar_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _expiry_api_config(
    url_template: str,
    date_path: str,
    auth_header: str | None,
    auth_value: str | None,
    *,
    config_name: str,
) -> ExpiryApiConfig | None:
    url_template = url_template.strip()
    if not url_template:
        return None
    if "{domain}" not in url_template:
        raise DomainMonitorError(f"{config_name} URL template must contain {{domain}}")
    sample_url = url_template.replace("{domain}", "example.com")
    try:
        parsed = urlsplit(sample_url)
        hostname = parsed.hostname
    except ValueError as exc:
        raise DomainMonitorError(f"{config_name} URL is invalid") from exc
    if parsed.scheme != "https" or not hostname or parsed.username or parsed.password or parsed.fragment:
        raise DomainMonitorError(f"{config_name} URL must be HTTPS without credentials or a fragment")

    date_path = date_path.strip()
    if not date_path or any(not part for part in date_path.split(".")):
        raise DomainMonitorError(f"{config_name} date_path must be a dotted JSON field path")

    if bool(auth_header) != bool(auth_value):
        raise DomainMonitorError(f"Configure both {config_name} auth_header and auth_value, or leave both empty")
    if auth_header:
        if (
            auth_value is None
            or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", auth_header)
            or "\r" in auth_value
            or "\n" in auth_value
        ):
            raise DomainMonitorError(f"{config_name} authentication header configuration is invalid")

    return ExpiryApiConfig(url_template, date_path, auth_header, auth_value)


def _legacy_expiry_api_config(values: dict) -> ExpiryApiConfig | None:
    return _expiry_api_config(
        str(values.get("DOMAIN_EXPIRY_API_URL_TEMPLATE", "")).strip(),
        str(values.get("DOMAIN_EXPIRY_API_DATE_PATH", "expires")).strip(),
        str(values.get("DOMAIN_EXPIRY_API_AUTH_HEADER", "")).strip() or None,
        str(values.get("DOMAIN_EXPIRY_API_AUTH_VALUE", "")).strip() or None,
        config_name="DOMAIN_EXPIRY_API",
    )


def _provider_expiry_api_configs(values: dict) -> dict[str, ExpiryApiConfig]:
    raw_configs = str(values.get("DOMAIN_EXPIRY_PROVIDERS_JSON", "")).strip()
    if not raw_configs:
        return {}
    try:
        provider_configs = json.loads(raw_configs)
    except json.JSONDecodeError as exc:
        raise DomainMonitorError("DOMAIN_EXPIRY_PROVIDERS_JSON must contain valid JSON") from exc
    if not isinstance(provider_configs, dict) or not provider_configs:
        raise DomainMonitorError("DOMAIN_EXPIRY_PROVIDERS_JSON must be a non-empty object")

    configs = {}
    for registrar, provider_config in provider_configs.items():
        if not isinstance(registrar, str) or not _registrar_key(registrar):
            raise DomainMonitorError("Registrar API configuration keys must be non-empty names")
        if not isinstance(provider_config, dict):
            raise DomainMonitorError(f"Configuration for {registrar} must be an object")
        key = _registrar_key(registrar)
        if key in configs:
            raise DomainMonitorError(f"Duplicate registrar API configuration for {registrar}")
        config = _expiry_api_config(
            str(provider_config.get("url_template", "")).strip(),
            str(provider_config.get("date_path", "expires")).strip(),
            str(provider_config.get("auth_header", "")).strip() or None,
            str(provider_config.get("auth_value", "")).strip() or None,
            config_name=f"Registrar {registrar}",
        )
        if config is None:
            raise DomainMonitorError(f"Configuration for {registrar} requires a url_template")
        configs[key] = config
    return configs


def configured_expiry_api_registrars(environ: dict | None = None) -> list[str]:
    values = os.environ if environ is None else environ
    raw_configs = str(values.get("DOMAIN_EXPIRY_PROVIDERS_JSON", "")).strip()
    if raw_configs:
        try:
            provider_configs = json.loads(raw_configs)
        except json.JSONDecodeError as exc:
            raise DomainMonitorError("DOMAIN_EXPIRY_PROVIDERS_JSON must contain valid JSON") from exc
        if not isinstance(provider_configs, dict) or not provider_configs:
            raise DomainMonitorError("DOMAIN_EXPIRY_PROVIDERS_JSON must be a non-empty object")
        return list(provider_configs)
    return ["Any registrar (legacy shared API)"] if _legacy_expiry_api_config(values) else []


def expiry_api_config(
    environ: dict | None = None,
    registrar: str | None = None,
) -> ExpiryApiConfig | None:
    values = os.environ if environ is None else environ
    provider_configs = _provider_expiry_api_configs(values)
    if registrar is not None and provider_configs:
        return provider_configs.get(_registrar_key(registrar))
    legacy_config = _legacy_expiry_api_config(values)
    if registrar is not None:
        return legacy_config
    if legacy_config:
        return legacy_config
    return next(iter(provider_configs.values()), None)


def parse_expiry_date(value) -> date:
    if not isinstance(value, str) or not value.strip():
        raise DomainMonitorError("Registrar API returned no expiry date")
    value = value.strip()
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        raise DomainMonitorError("Registrar API returned an invalid expiry date") from None


def _json_value(payload, path: str):
    value = payload
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit():
            index = int(part)
            value = value[index] if index < len(value) else None
        else:
            return None
    return value


async def lookup_expiry_date(
    domain: str,
    *,
    registrar: str | None = None,
    config: ExpiryApiConfig | None = None,
    client: httpx.AsyncClient | None = None,
) -> date:
    domain = normalize_domain(domain)
    config = config or expiry_api_config(registrar=registrar)
    if config is None:
        if registrar:
            raise DomainMonitorError(f"No expiry API is configured for registrar {registrar}")
        raise DomainMonitorError("Configure the domain expiry API in the server environment")
    url = config.url_template.replace("{domain}", quote(domain, safe=".-"))
    headers = {"Accept": "application/json"}
    if config.auth_header and config.auth_value:
        headers[config.auth_header] = config.auth_value

    async def get_response(api_client: httpx.AsyncClient):
        try:
            return await api_client.get(url, headers=headers)
        except httpx.RequestError as exc:
            raise DomainMonitorError(f"Registrar API request failed: {exc.__class__.__name__}") from exc

    if client is None:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as api_client:
            response = await get_response(api_client)
    else:
        response = await get_response(client)

    if response.status_code != 200:
        raise DomainMonitorError(f"Registrar API returned HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise DomainMonitorError("Registrar API returned invalid JSON") from exc
    expiry = _json_value(payload, config.date_path)
    return parse_expiry_date(expiry)


def _bool_setting(value: str | None, default: bool) -> bool | None:
    if value is None or value.strip() == "":
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return None


def smtp_config(environ: dict | None = None) -> SmtpConfig | None:
    values = os.environ if environ is None else environ
    host = str(values.get("SMTP_HOST", "")).strip()
    username = str(values.get("SMTP_USERNAME") or values.get("SMTP_USER") or "").strip() or None
    sender = str(
        values.get("SMTP_FROM_ADDRESS") or values.get("SMTP_FROM") or username or ""
    ).strip()
    try:
        sender = validate_email(sender)
    except DomainMonitorError:
        return None
    password = str(values.get("SMTP_PASSWORD", "")) or None
    if not host or not sender:
        return None
    if bool(username) != bool(password):
        return None
    try:
        port = int(values.get("SMTP_PORT", "587"))
    except (TypeError, ValueError):
        return None
    if not 1 <= port <= 65535:
        return None
    ssl_value = values.get("SMTP_USE_SSL")
    use_ssl = _bool_setting(ssl_value, port == 465)
    if use_ssl is None:
        return None
    starttls = _bool_setting(values.get("SMTP_STARTTLS"), not use_ssl)
    if starttls is None or (use_ssl and starttls):
        return None
    return SmtpConfig(host, port, sender, username, password, use_ssl, starttls)


def smtp_configured(environ: dict | None = None) -> bool:
    return smtp_config(environ) is not None


def send_email(recipient: str, subject: str, body: str, *, config: SmtpConfig | None = None):
    config = config or smtp_config()
    if config is None:
        raise DomainMonitorError("SMTP is not configured on the dashboard server")
    message = EmailMessage()
    message["From"] = config.sender
    message["To"] = validate_email(recipient)
    message["Subject"] = subject
    message.set_content(body)

    if config.use_ssl:
        connection = smtplib.SMTP_SSL(
            config.host,
            config.port,
            timeout=20,
            context=ssl.create_default_context(),
        )
    else:
        connection = smtplib.SMTP(config.host, config.port, timeout=20)
    with connection as server:
        if config.starttls:
            server.starttls(context=ssl.create_default_context())
        if config.username and config.password:
            server.login(config.username, config.password)
        refused = server.send_message(message)
    if refused:
        raise DomainMonitorError("SMTP refused one or more recipients")
