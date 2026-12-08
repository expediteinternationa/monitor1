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
    items_path: str | None = None
    match_path: str | None = None
    match_mode: str = "exact"
    filter_path: str | None = None
    filter_value: str | None = None
    status_path: str | None = None
    ignored_statuses: tuple[str, ...] = ()


@dataclass(frozen=True)
class ResourceApiConfig:
    url_template: str
    auth_header: str | None
    auth_value: str | None
    path: str
    items_path: str | None = None
    fields: dict | None = None
    match_path: str | None = None
    match_mode: str = "domain_or_email"
    date_path: str | None = None
    id_path: str | None = None
    name_path: str | None = None
    status_path: str | None = None
    ignored_statuses: tuple[str, ...] = ()
    zone_id_by_domain: dict[str, str] | None = None


@dataclass(frozen=True)
class RegistrarApiConfig:
    expiry: ExpiryApiConfig | None
    dns: ResourceApiConfig | None
    nameservers: ResourceApiConfig | None
    subscriptions: ResourceApiConfig | None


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


def validate_email_list(value: str | list[str]) -> list[str]:
    addresses = value if isinstance(value, list) else re.split(r"[;,]", value or "")
    recipients = []
    seen = set()
    for address in addresses:
        if not str(address).strip():
            continue
        recipient = validate_email(str(address))
        normalized = recipient.casefold()
        if normalized not in seen:
            seen.add(normalized)
            recipients.append(recipient)
    if not recipients:
        raise DomainMonitorError("Enter at least one valid client email address")
    if len(recipients) > 20:
        raise DomainMonitorError("A maximum of 20 recipient email addresses is allowed")
    return recipients


def _registrar_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _expiry_api_config(
    url_template: str,
    date_path: str,
    auth_header: str | None,
    auth_value: str | None,
    *,
    config_name: str,
    items_path: str | None = None,
    match_path: str | None = None,
    match_mode: str = "exact",
    filter_path: str | None = None,
    filter_value: str | None = None,
    status_path: str | None = None,
    ignored_statuses: tuple[str, ...] = (),
    require_domain: bool = True,
) -> ExpiryApiConfig | None:
    url_template = url_template.strip()
    if not url_template:
        return None
    if require_domain and "{domain}" not in url_template:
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
    if items_path is not None and (not items_path or any(not part for part in items_path.split("."))):
        raise DomainMonitorError(f"{config_name} items_path must be a dotted JSON field path")
    if match_path and any(not part for part in match_path.split(".")):
        raise DomainMonitorError(f"{config_name} match_path must be a dotted JSON field path")
    if filter_path and any(not part for part in filter_path.split(".")):
        raise DomainMonitorError(f"{config_name} filter_path must be a dotted JSON field path")
    if status_path and any(not part for part in status_path.split(".")):
        raise DomainMonitorError(f"{config_name} status_path must be a dotted JSON field path")
    if match_mode not in {"exact", "domain_or_email"}:
        raise DomainMonitorError(f"{config_name} match_mode must be exact or domain_or_email")
    if items_path and not match_path:
        raise DomainMonitorError(f"{config_name} match_path is required when items_path is set")
    if bool(filter_path) != (filter_value is not None):
        raise DomainMonitorError(f"Configure both {config_name} filter_path and filter_value, or leave both empty")
    if not isinstance(ignored_statuses, (list, tuple)) or any(
        not isinstance(status, str) for status in ignored_statuses
    ):
        raise DomainMonitorError(f"{config_name} ignored_statuses must be a list of strings")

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

    return ExpiryApiConfig(
        url_template,
        date_path,
        auth_header,
        auth_value,
        items_path,
        match_path,
        match_mode,
        filter_path,
        filter_value,
        status_path,
        tuple(status.upper() for status in ignored_statuses),
    )


def _resource_api_config(
    raw: dict | None,
    defaults: dict,
    *,
    config_name: str,
    require_domain: bool,
) -> ResourceApiConfig | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise DomainMonitorError(f"{config_name} configuration must be an object")
    url_template = str(raw.get("url_template", "")).strip()
    if not url_template:
        return None
    raw_zone_ids = raw.get("zone_id_by_domain", defaults.get("zone_id_by_domain")) or {}
    if not isinstance(raw_zone_ids, dict):
        raise DomainMonitorError(f"{config_name} zone_id_by_domain must map domains to zone IDs")
    zone_id_by_domain = {}
    for domain, zone_id in raw_zone_ids.items():
        if not isinstance(domain, str) or not isinstance(zone_id, str) or not zone_id.strip():
            raise DomainMonitorError(f"{config_name} zone_id_by_domain must map domains to non-empty zone IDs")
        try:
            normalized_domain = normalize_domain(domain)
        except DomainMonitorError as exc:
            raise DomainMonitorError(f"{config_name} zone_id_by_domain contains an invalid domain") from exc
        if normalized_domain in zone_id_by_domain:
            raise DomainMonitorError(f"{config_name} zone_id_by_domain contains duplicate domains")
        zone_id_by_domain[normalized_domain] = zone_id.strip()
    sample_url = url_template.replace("{domain}", "example.com").replace("{zone_id}", "example-zone")
    try:
        parsed = urlsplit(sample_url)
        hostname = parsed.hostname
    except ValueError as exc:
        raise DomainMonitorError(f"{config_name} URL is invalid") from exc
    if (
        (
            require_domain
            and "{domain}" not in url_template
            and not ("{zone_id}" in url_template and zone_id_by_domain)
        )
        or parsed.scheme != "https"
        or not hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        if (
            require_domain
            and "{domain}" not in url_template
            and not ("{zone_id}" in url_template and zone_id_by_domain)
        ):
            raise DomainMonitorError(
                f"{config_name} URL template must contain {{domain}} or map {{zone_id}} by domain"
            )
        raise DomainMonitorError(f"{config_name} URL must be HTTPS without credentials or a fragment")

    auth_header = str(raw.get("auth_header") or defaults.get("auth_header") or "").strip() or None
    auth_value = str(raw.get("auth_value") or defaults.get("auth_value") or "").strip() or None
    if bool(auth_header) != bool(auth_value):
        raise DomainMonitorError(f"Configure both {config_name} auth_header and auth_value, or leave both empty")
    if auth_header and (
        not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", auth_header)
        or "\r" in auth_value
        or "\n" in auth_value
    ):
        raise DomainMonitorError(f"{config_name} authentication header configuration is invalid")

    path = str(raw.get("path", "")).strip()
    items_path = str(raw.get("items_path", "")).strip() or None
    if path and any(not part for part in path.split(".")):
        raise DomainMonitorError(f"{config_name} path must be a dotted JSON field path")
    if items_path and any(not part for part in items_path.split(".")):
        raise DomainMonitorError(f"{config_name} items_path must be a dotted JSON field path")

    fields = raw.get("fields")
    if fields is not None and (
        not isinstance(fields, dict)
        or any(
            not isinstance(key, str)
            or not isinstance(value, str)
            or not value.strip()
            or any(not part for part in value.split("."))
            for key, value in fields.items()
        )
    ):
        raise DomainMonitorError(f"{config_name} fields must map names to JSON field paths")
    if config_name.endswith(" DNS") and not fields:
        raise DomainMonitorError(f"{config_name} requires fields to map DNS record values")
    if config_name.endswith(" nameservers") and not raw.get("path"):
        raise DomainMonitorError(f"{config_name} requires a JSON path")

    match_path = str(raw.get("match_path", "")).strip() or None
    date_path = str(raw.get("date_path", "")).strip() or None
    id_path = str(raw.get("id_path", "")).strip() or None
    name_path = str(raw.get("name_path", "")).strip() or None
    status_path = str(raw.get("status_path", "")).strip() or None
    for field_name, field_value in (
        ("match_path", match_path),
        ("date_path", date_path),
        ("id_path", id_path),
        ("name_path", name_path),
        ("status_path", status_path),
    ):
        if field_value and any(not part for part in field_value.split(".")):
            raise DomainMonitorError(f"{config_name} {field_name} must be a dotted JSON field path")
    match_mode = str(raw.get("match_mode", "domain_or_email"))
    if match_mode not in {"exact", "domain_or_email"}:
        raise DomainMonitorError(f"{config_name} match_mode must be exact or domain_or_email")
    ignored_statuses = raw.get("ignored_statuses", [])
    if not isinstance(ignored_statuses, list) or any(not isinstance(status, str) for status in ignored_statuses):
        raise DomainMonitorError(f"{config_name} ignored_statuses must be a list of strings")
    if config_name.endswith("subscriptions") and (not items_path or not match_path or not date_path):
        raise DomainMonitorError(f"{config_name} requires items_path, match_path, and date_path")

    return ResourceApiConfig(
        url_template=url_template,
        auth_header=auth_header,
        auth_value=auth_value,
        path=path,
        items_path=items_path,
        fields=fields,
        match_path=match_path,
        match_mode=match_mode,
        date_path=date_path,
        id_path=id_path,
        name_path=name_path,
        status_path=status_path,
        ignored_statuses=tuple(status.upper() for status in ignored_statuses),
        zone_id_by_domain=zone_id_by_domain,
    )


def _legacy_expiry_api_config(values: dict) -> ExpiryApiConfig | None:
    return _expiry_api_config(
        str(values.get("DOMAIN_EXPIRY_API_URL_TEMPLATE", "")).strip(),
        str(values.get("DOMAIN_EXPIRY_API_DATE_PATH", "expires")).strip(),
        str(values.get("DOMAIN_EXPIRY_API_AUTH_HEADER", "")).strip() or None,
        str(values.get("DOMAIN_EXPIRY_API_AUTH_VALUE", "")).strip() or None,
        config_name="DOMAIN_EXPIRY_API",
    )


def _provider_api_configs(values: dict) -> dict[str, RegistrarApiConfig]:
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
        defaults = {
            "auth_header": provider_config.get("auth_header"),
            "auth_value": provider_config.get("auth_value"),
            "zone_id_by_domain": provider_config.get("zone_id_by_domain"),
        }
        expiry_raw = provider_config.get("expiry")
        if expiry_raw is None and provider_config.get("url_template"):
            expiry_raw = provider_config
        if expiry_raw is None:
            expiry = None
        elif not isinstance(expiry_raw, dict):
            raise DomainMonitorError(f"Expiry configuration for {registrar} must be an object")
        else:
            ignored_statuses = expiry_raw.get("ignored_statuses", [])
            if not isinstance(ignored_statuses, list) or any(
                not isinstance(status, str) for status in ignored_statuses
            ):
                raise DomainMonitorError(f"Registrar {registrar} expiry ignored_statuses must be a list of strings")
            raw_expiry_auth_header = expiry_raw.get("auth_header") or defaults["auth_header"] or ""
            raw_expiry_auth_value = expiry_raw.get("auth_value") or defaults["auth_value"] or ""
            expiry = _expiry_api_config(
                str(expiry_raw.get("url_template", "")).strip(),
                str(expiry_raw.get("date_path", "expires")).strip(),
                str(raw_expiry_auth_header).strip() or None,
                str(raw_expiry_auth_value).strip() or None,
                config_name=f"Registrar {registrar} expiry",
                items_path=str(expiry_raw.get("items_path", "")).strip() or None,
                match_path=str(expiry_raw.get("match_path", "")).strip() or None,
                match_mode=str(expiry_raw.get("match_mode", "exact")),
                filter_path=str(expiry_raw.get("filter_path", "")).strip() or None,
                filter_value=expiry_raw.get("filter_value"),
                status_path=str(expiry_raw.get("status_path", "")).strip() or None,
                ignored_statuses=ignored_statuses,
                require_domain=not bool(expiry_raw.get("items_path")),
            )
        if expiry is None and not any(provider_config.get(key) for key in ("dns", "nameservers", "subscriptions")):
            raise DomainMonitorError(f"Configuration for {registrar} requires an expiry, DNS, nameserver, or subscriptions API")
        configs[key] = RegistrarApiConfig(
            expiry=expiry,
            dns=_resource_api_config(
                provider_config.get("dns"),
                defaults,
                config_name=f"Registrar {registrar} DNS",
                require_domain=True,
            ),
            nameservers=_resource_api_config(
                provider_config.get("nameservers"),
                defaults,
                config_name=f"Registrar {registrar} nameservers",
                require_domain=True,
            ),
            subscriptions=_resource_api_config(
                provider_config.get("subscriptions"),
                defaults,
                config_name=f"Registrar {registrar} subscriptions",
                require_domain=False,
            ),
        )
    return configs


def _provider_expiry_api_configs(values: dict) -> dict[str, ExpiryApiConfig]:
    return {
        key: config.expiry
        for key, config in _provider_api_configs(values).items()
        if config.expiry is not None
    }


def registrar_api_config(
    environ: dict | None = None,
    registrar: str | None = None,
) -> RegistrarApiConfig | None:
    values = os.environ if environ is None else environ
    configs = _provider_api_configs(values)
    if registrar is not None:
        return configs.get(_registrar_key(registrar))
    return next(iter(configs.values()), None)


def configured_expiry_api_registrars(environ: dict | None = None) -> list[str]:
    values = os.environ if environ is None else environ
    configs = _provider_api_configs(values)
    if configs:
        raw_configs = json.loads(values["DOMAIN_EXPIRY_PROVIDERS_JSON"])
        return [
            name for name, config in zip(raw_configs, configs.values())
            if config.expiry is not None
        ]
    return ["Any registrar (legacy shared API)"] if _legacy_expiry_api_config(values) else []


def configured_registrar_apis(environ: dict | None = None) -> dict[str, list[str]]:
    values = os.environ if environ is None else environ
    configs = _provider_api_configs(values)
    if not configs:
        return {}
    raw_configs = json.loads(values["DOMAIN_EXPIRY_PROVIDERS_JSON"])
    return {
        name: [
            capability
            for capability, configured in (
                ("domain_expiry", config.expiry is not None),
                ("dns_records", config.dns is not None),
                ("nameservers", config.nameservers is not None),
                ("subscriptions", config.subscriptions is not None),
            )
            if configured
        ]
        for name, config in zip(raw_configs, configs.values())
    }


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

    payload = await _get_json_payload(url, headers, client, "Registrar expiry API")
    if config.items_path:
        rows = _json_value(payload, config.items_path)
        if not isinstance(rows, list):
            raise DomainMonitorError("Registrar expiry API returned an unexpected subscription list")
        matches = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if not _matches_domain(_json_value(row, config.match_path), domain, config.match_mode):
                continue
            if config.filter_path and str(_json_value(row, config.filter_path) or "").casefold() != str(config.filter_value).casefold():
                continue
            status = str(_json_value(row, config.status_path) or "").upper() if config.status_path else ""
            if status in config.ignored_statuses:
                continue
            matches.append(row)
        if len(matches) != 1:
            raise DomainMonitorError(
                "Registrar expiry API must return exactly one matching domain registration"
            )
        payload = matches[0]
    expiry = _json_value(payload, config.date_path)
    return parse_expiry_date(expiry)


async def _get_json_payload(
    url: str,
    headers: dict,
    client: httpx.AsyncClient | None,
    description: str,
):
    async def request(api_client: httpx.AsyncClient):
        try:
            response = await api_client.get(url, headers=headers)
        except httpx.RequestError as exc:
            raise DomainMonitorError(f"{description} request failed: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            raise DomainMonitorError(f"{description} returned HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError as exc:
            raise DomainMonitorError(f"{description} returned invalid JSON") from exc

    if client is None:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as api_client:
            return await request(api_client)
    return await request(client)


def _matches_domain(value, domain: str, mode: str) -> bool:
    if not isinstance(value, str):
        return False
    normalized = value.strip().rstrip(".").casefold()
    expected = domain.casefold()
    if normalized == expected:
        return True
    return mode == "domain_or_email" and normalized.endswith(f"@{expected}")


async def lookup_domain_resources(
    domain: str,
    *,
    registrar: str,
    config: RegistrarApiConfig | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict:
    domain = normalize_domain(domain)
    result = {
        "resource_errors": {},
    }
    try:
        provider = config or registrar_api_config(registrar=registrar)
    except DomainMonitorError as exc:
        result["resource_errors"]["configuration"] = str(exc)
        return result
    if provider is None:
        return result
    if provider.dns is None:
        result["dns_records"] = []
    if provider.nameservers is None:
        result["nameservers"] = []
    if provider.subscriptions is None:
        result["subscriptions"] = []

    async def payload_for(config: ResourceApiConfig, description: str):
        url = config.url_template.replace("{domain}", quote(domain, safe=".-"))
        if "{zone_id}" in url:
            zone_id = (config.zone_id_by_domain or {}).get(domain)
            if not zone_id:
                raise DomainMonitorError(f"No zone ID is configured for {domain}")
            url = url.replace("{zone_id}", quote(zone_id, safe=""))
        headers = {"Accept": "application/json"}
        if config.auth_header and config.auth_value:
            headers[config.auth_header] = config.auth_value
        return await _get_json_payload(url, headers, client, description)

    if provider.dns:
        try:
            payload = await payload_for(provider.dns, "Registrar DNS API")
            records = _json_value(payload, provider.dns.items_path) if provider.dns.items_path else payload
            if not isinstance(records, list):
                raise DomainMonitorError("Registrar DNS API returned an unexpected record list")
            fields = provider.dns.fields or {}
            result["dns_records"] = [
                {
                    key: _json_value(record, path)
                    for key, path in fields.items()
                }
                for record in records
                if isinstance(record, dict)
            ]
        except DomainMonitorError as exc:
            result["resource_errors"]["dns"] = str(exc)

    if provider.nameservers:
        try:
            payload = await payload_for(provider.nameservers, "Registrar nameserver API")
            nameservers = _json_value(payload, provider.nameservers.path)
            if isinstance(nameservers, str):
                nameservers = [nameservers]
            if not isinstance(nameservers, list) or any(not isinstance(server, str) for server in nameservers):
                raise DomainMonitorError("Registrar nameserver API returned an unexpected nameserver list")
            result["nameservers"] = nameservers
        except DomainMonitorError as exc:
            result["resource_errors"]["nameservers"] = str(exc)

    if provider.subscriptions:
        try:
            config = provider.subscriptions
            payload = await payload_for(config, "Registrar subscriptions API")
            rows = _json_value(payload, config.items_path)
            if not isinstance(rows, list):
                raise DomainMonitorError("Registrar subscriptions API returned an unexpected subscription list")
            subscriptions = []
            for index, row in enumerate(rows):
                if not isinstance(row, dict) or not _matches_domain(
                    _json_value(row, config.match_path),
                    domain,
                    config.match_mode,
                ):
                    continue
                status = str(_json_value(row, config.status_path) or "").upper() if config.status_path else ""
                if status in config.ignored_statuses:
                    continue
                raw_expiry = _json_value(row, config.date_path)
                if not raw_expiry:
                    continue
                expiry = parse_expiry_date(raw_expiry)
                if expiry.year >= 9999:
                    continue
                identifier = _json_value(row, config.id_path) if config.id_path else None
                name = _json_value(row, config.name_path) if config.name_path else None
                subscriptions.append({
                    "id": str(identifier or f"{domain}:{index}"),
                    "name": str(name or _json_value(row, config.match_path) or "Subscription"),
                    "status": status,
                    "expiry_date": expiry.isoformat(),
                })
            result["subscriptions"] = subscriptions
        except DomainMonitorError as exc:
            result["resource_errors"]["subscriptions"] = str(exc)

    return result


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


def send_email(recipient: str | list[str], subject: str, body: str, *, config: SmtpConfig | None = None):
    config = config or smtp_config()
    if config is None:
        raise DomainMonitorError("SMTP is not configured on the dashboard server")
    recipients = validate_email_list(recipient)
    message = EmailMessage()
    message["From"] = config.sender
    message["To"] = ", ".join(recipients)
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
