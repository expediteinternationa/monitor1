import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

import httpx
import pytest

import domain_monitor
import live_server
from file_store import FileStore


def _api_config():
    return domain_monitor.expiry_api_config({
        "DOMAIN_EXPIRY_API_URL_TEMPLATE": "https://registrar.example/api/domains/{domain}",
        "DOMAIN_EXPIRY_API_DATE_PATH": "registration.expires",
        "DOMAIN_EXPIRY_API_AUTH_HEADER": "Authorization",
        "DOMAIN_EXPIRY_API_AUTH_VALUE": "Bearer test-secret",
    })


def test_domain_expiry_api_uses_configured_url_auth_and_json_path():
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"registration": {"expires": "2027-05-04T00:00:00Z"}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await domain_monitor.lookup_expiry_date(
                "Example.COM",
                config=_api_config(),
                client=client,
            )

    assert asyncio.run(run()) == date(2027, 5, 4)
    assert requests[0].method == "GET"
    assert str(requests[0].url) == "https://registrar.example/api/domains/example.com"
    assert requests[0].headers["Authorization"] == "Bearer test-secret"


def test_domain_expiry_api_selects_provider_by_registrar(monkeypatch):
    providers = {
        "GoDaddy": {
            "url_template": "https://api.godaddy.com/v1/domains/{domain}",
            "date_path": "expires",
            "auth_header": "Authorization",
            "auth_value": "sso-key gd-key:gd-secret",
        },
        "Cloudflare": {
            "url_template": "https://api.cloudflare.com/client/v4/accounts/cf-account/registrar/registrations/{domain}",
            "date_path": "result.expires_at",
            "auth_header": "Authorization",
            "auth_value": "Bearer cf-token",
        },
    }
    monkeypatch.setenv("DOMAIN_EXPIRY_PROVIDERS_JSON", json.dumps(providers))
    for name in (
        "DOMAIN_EXPIRY_API_URL_TEMPLATE",
        "DOMAIN_EXPIRY_API_DATE_PATH",
        "DOMAIN_EXPIRY_API_AUTH_HEADER",
        "DOMAIN_EXPIRY_API_AUTH_VALUE",
    ):
        monkeypatch.delenv(name, raising=False)
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"result": {"expires_at": "2027-05-04T00:00:00Z"}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await domain_monitor.lookup_expiry_date(
                "example.com",
                registrar="cloud-flare",
                client=client,
            )

    assert asyncio.run(run()) == date(2027, 5, 4)
    assert str(requests[0].url) == (
        "https://api.cloudflare.com/client/v4/accounts/cf-account/"
        "registrar/registrations/example.com"
    )
    assert requests[0].headers["Authorization"] == "Bearer cf-token"
    assert domain_monitor.configured_expiry_api_registrars() == ["GoDaddy", "Cloudflare"]


def test_domain_expiry_api_does_not_fallback_to_another_provider(monkeypatch):
    monkeypatch.setenv(
        "DOMAIN_EXPIRY_PROVIDERS_JSON",
        json.dumps({
            "GoDaddy": {
                "url_template": "https://api.godaddy.com/v1/domains/{domain}",
                "date_path": "expires",
            },
        }),
    )
    with pytest.raises(domain_monitor.DomainMonitorError, match="No expiry API is configured for registrar"):
        asyncio.run(domain_monitor.lookup_expiry_date("example.com", registrar="Cloudflare"))


def test_domain_expiry_api_requires_https_domain_template_and_iso_date():
    with pytest.raises(domain_monitor.DomainMonitorError, match=r"\{domain\}"):
        domain_monitor.expiry_api_config({
            "DOMAIN_EXPIRY_API_URL_TEMPLATE": "https://registrar.example/api/domains",
        })
    with pytest.raises(domain_monitor.DomainMonitorError, match="HTTPS"):
        domain_monitor.expiry_api_config({
            "DOMAIN_EXPIRY_API_URL_TEMPLATE": "http://registrar.example/api/domains/{domain}",
        })
    with pytest.raises(domain_monitor.DomainMonitorError, match="invalid expiry date"):
        domain_monitor.parse_expiry_date("not-a-date")


def test_normalize_domain_and_validate_client_email():
    assert domain_monitor.normalize_domain(" Example.COM. ") == "example.com"
    with pytest.raises(domain_monitor.DomainMonitorError, match="domain"):
        domain_monitor.normalize_domain("https://example.com")
    assert domain_monitor.validate_email("client@example.com") == "client@example.com"
    with pytest.raises(domain_monitor.DomainMonitorError, match="email"):
        domain_monitor.validate_email("not-an-email")


def test_smtp_email_is_sent_through_configured_server(monkeypatch):
    sent = {}

    class FakeSmtp:
        def __init__(self, host, port, timeout):
            sent["connection"] = (host, port, timeout)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def starttls(self, context):
            sent["starttls"] = context

        def login(self, username, password):
            sent["login"] = (username, password)

        def send_message(self, message):
            sent["message"] = message
            return {}

    monkeypatch.setattr(domain_monitor.smtplib, "SMTP", FakeSmtp)
    config = domain_monitor.smtp_config({
        "SMTP_HOST": "smtp.example.com",
        "SMTP_PORT": "587",
        "SMTP_USERNAME": "monitor@example.com",
        "SMTP_PASSWORD": "test-password",
        "SMTP_FROM_ADDRESS": "monitor@example.com",
        "SMTP_STARTTLS": "true",
        "SMTP_USE_SSL": "false",
    })
    assert config is not None

    domain_monitor.send_email(
        "client@example.com",
        "Renewal reminder",
        "Example domain expires soon",
        config=config,
    )

    assert sent["connection"] == ("smtp.example.com", 587, 20)
    assert sent["login"] == ("monitor@example.com", "test-password")
    assert isinstance(sent["message"], EmailMessage)
    assert sent["message"]["To"] == "client@example.com"


def test_domain_store_persists_reminder_settings_and_check_results(tmp_path):
    store = FileStore(tmp_path)
    domain = store.add_domain("example.com", "Registrar", "client@example.com", 15)
    assert store.domains()[0]["remind_days_before"] == 15
    store.update_domain(domain["id"], {"remind_days_before": 30})
    store.record_domain_check(domain["id"], expiry_date="2027-05-04")
    assert store.domains()[0]["expiry_date"] == "2027-05-04"
    assert store.domains()[0]["remind_days_before"] == 30
    assert store.delete_domain(domain["id"])
    assert store.domains() == []


def test_due_domain_reminder_is_sent_once_per_expiry_date(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    domain = store.add_domain("example.com", "Registrar", "client@example.com", 15)
    monkeypatch.setattr(live_server, "file_store", store)
    monkeypatch.setattr(live_server, "smtp_configured", lambda: True)
    sent = []

    async def expiry_lookup(_domain):
        return datetime.now(timezone.utc).date() + timedelta(days=15)

    def send_email(*args):
        sent.append(args)

    monkeypatch.setattr(live_server, "lookup_expiry_date", expiry_lookup)
    monkeypatch.setattr(live_server, "send_email", send_email)

    asyncio.run(live_server.check_domain_renewal(domain))
    asyncio.run(live_server.check_domain_renewal(domain))

    assert len(sent) == 1
    assert sent[0][0] == "client@example.com"
    assert store.domains()[0]["last_notified_expiry"] is not None
