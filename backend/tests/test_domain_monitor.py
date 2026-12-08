import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

import httpx
import pytest
from pydantic import ValidationError

import domain_monitor
import live_server
from credential_store import decrypt_credentials, encrypt_credentials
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


def test_cloudflare_registrar_profile_reads_expiry_dns_and_nameservers(monkeypatch):
    profile = {
        "auth_header": "Authorization",
        "auth_value": "Bearer cf-token",
        "zone_id_by_domain": {"example.com": "zone-123"},
        "expiry": {
            "url_template": "https://api.cloudflare.com/client/v4/accounts/account-123/registrar/registrations/{domain}",
            "date_path": "result.expires_at",
        },
        "dns": {
            "url_template": "https://api.cloudflare.com/client/v4/zones/{zone_id}/dns_records",
            "items_path": "result",
            "fields": {
                "type": "type",
                "name": "name",
                "value": "content",
                "ttl": "ttl",
            },
        },
        "nameservers": {
            "url_template": "https://api.cloudflare.com/client/v4/zones/{zone_id}",
            "path": "result.name_servers",
        },
    }
    monkeypatch.setenv("DOMAIN_EXPIRY_PROVIDERS_JSON", json.dumps({"Cloudflare": profile}))
    requests = []

    def handle(request):
        requests.append(request)
        if "/registrar/registrations/" in request.url.path:
            return httpx.Response(200, json={"result": {"expires_at": "2027-05-04T00:00:00Z"}})
        if request.url.path.endswith("/dns_records"):
            return httpx.Response(200, json={"result": [{
                "type": "A",
                "name": "example.com",
                "content": "203.0.113.1",
                "ttl": 1,
            }]})
        return httpx.Response(200, json={"result": {"name_servers": ["ns1.example.net", "ns2.example.net"]}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            expiry = await domain_monitor.lookup_expiry_date(
                "example.com",
                registrar="Cloudflare",
                client=client,
            )
            resources = await domain_monitor.lookup_domain_resources(
                "example.com",
                registrar="Cloudflare",
                client=client,
            )
            return expiry, resources

    expiry, resources = asyncio.run(run())
    assert expiry == date(2027, 5, 4)
    assert resources["dns_records"] == [{
        "type": "A",
        "name": "example.com",
        "value": "203.0.113.1",
        "ttl": 1,
    }]
    assert resources["nameservers"] == ["ns1.example.net", "ns2.example.net"]
    assert all(request.headers["Authorization"] == "Bearer cf-token" for request in requests)
    assert any(request.url.path.endswith("/zones/zone-123/dns_records") for request in requests)
    assert any(request.url.path.endswith("/zones/zone-123") for request in requests)


def test_subscription_list_api_selects_domain_registration_expiry(monkeypatch):
    monkeypatch.setenv(
        "DOMAIN_EXPIRY_PROVIDERS_JSON",
        json.dumps({
            "GoDaddy": {
                "auth_header": "Authorization",
                "auth_value": "sso-key test-key:test-secret",
                "expiry": {
                    "url_template": "https://api.godaddy.com/v1/subscriptions",
                    "items_path": "subscriptions",
                    "match_path": "label",
                    "match_mode": "exact",
                    "filter_path": "product.namespace",
                    "filter_value": "domain",
                    "date_path": "expiresAt",
                    "status_path": "status",
                    "ignored_statuses": ["FREEMIUM"],
                },
            },
        }),
    )
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={
            "subscriptions": [
                {
                    "label": "DFORM.CO.IN",
                    "status": "FREEMIUM",
                    "expiresAt": "9999-12-31T07:00:00.000Z",
                    "product": {"namespace": "wsb"},
                },
                {
                    "label": "DFORM.CO.IN",
                    "status": "ACTIVE",
                    "expiresAt": "2035-11-11T19:45:53.000Z",
                    "product": {"namespace": "domain"},
                },
            ],
        })

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await domain_monitor.lookup_expiry_date(
                "dform.co.in",
                registrar="GoDaddy",
                client=client,
            )

    assert asyncio.run(run()) == date(2035, 11, 11)
    assert requests[0].url.path == "/v1/subscriptions"
    assert requests[0].headers["Authorization"] == "sso-key test-key:test-secret"


def test_generic_registrar_resources_map_dns_nameservers_and_linked_subscriptions(monkeypatch):
    monkeypatch.setenv(
        "DOMAIN_EXPIRY_PROVIDERS_JSON",
        json.dumps({
            "ExampleRegistrar": {
                "auth_header": "Authorization",
                "auth_value": "Bearer test-token",
                "dns": {
                    "url_template": "https://api.registrar.example/domains/{domain}/records",
                    "fields": {
                        "type": "type",
                        "name": "name",
                        "value": "data",
                        "ttl": "ttl",
                    },
                },
                "nameservers": {
                    "url_template": "https://api.registrar.example/domains/{domain}",
                    "path": "nameServers",
                },
                "subscriptions": {
                    "url_template": "https://api.registrar.example/subscriptions",
                    "items_path": "subscriptions",
                    "match_path": "label",
                    "match_mode": "domain_or_email",
                    "date_path": "expiresAt",
                    "id_path": "subscriptionId",
                    "name_path": "product.label",
                    "status_path": "status",
                    "ignored_statuses": ["FREEMIUM"],
                },
            },
        }),
    )
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path.endswith("/records"):
            return httpx.Response(200, json=[
                {"type": "A", "name": "@", "data": "203.0.113.10", "ttl": 3600},
            ])
        if request.url.path.endswith("/subscriptions"):
            return httpx.Response(200, json={
                "subscriptions": [
                    {
                        "subscriptionId": "domain-1",
                        "label": "dform.co.in",
                        "status": "ACTIVE",
                        "expiresAt": "2035-11-11T19:45:53.000Z",
                        "product": {"label": "Domain registration"},
                    },
                    {
                        "subscriptionId": "mail-1",
                        "label": "info@dform.co.in",
                        "status": "ACTIVE",
                        "expiresAt": "2027-01-31T07:00:00.000Z",
                        "product": {"label": "Email plan"},
                    },
                    {
                        "subscriptionId": "free-1",
                        "label": "dform.co.in",
                        "status": "FREEMIUM",
                        "expiresAt": "9999-12-31T07:00:00.000Z",
                        "product": {"label": "Free website"},
                    },
                ],
            })
        return httpx.Response(200, json={"nameServers": ["ns1.example.net", "ns2.example.net"]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await domain_monitor.lookup_domain_resources(
                "dform.co.in",
                registrar="ExampleRegistrar",
                client=client,
            )

    result = asyncio.run(run())

    assert result["dns_records"] == [
        {"type": "A", "name": "@", "value": "203.0.113.10", "ttl": 3600},
    ]
    assert result["nameservers"] == ["ns1.example.net", "ns2.example.net"]
    assert result["subscriptions"] == [
        {
            "id": "domain-1",
            "name": "Domain registration",
            "status": "ACTIVE",
            "expiry_date": "2035-11-11",
        },
        {
            "id": "mail-1",
            "name": "Email plan",
            "status": "ACTIVE",
            "expiry_date": "2027-01-31",
        },
    ]
    assert result["resource_errors"] == {}
    assert len(requests) == 3
    assert all(request.headers["Authorization"] == "Bearer test-token" for request in requests)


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
    domain = store.add_domain("example.com", "Registrar", "client@example.com", 15, "09:30")
    assert store.domains()[0]["remind_days_before"] == 15
    assert store.domains()[0]["reminder_time"] == "09:30"
    store.update_domain(domain["id"], {"remind_days_before": 30, "reminder_time": "17:45"})
    store.record_domain_check(domain["id"], expiry_date="2027-05-04")
    assert store.domains()[0]["expiry_date"] == "2027-05-04"
    assert store.domains()[0]["remind_days_before"] == 30
    assert store.domains()[0]["reminder_time"] == "17:45"
    assert store.delete_domain(domain["id"])
    assert store.domains() == []


def test_email_lists_accept_multiple_recipients_and_reject_invalid_addresses():
    assert domain_monitor.validate_email_list(
        "first@example.com, second@example.com; FIRST@example.com"
    ) == ["first@example.com", "second@example.com"]
    with pytest.raises(domain_monitor.DomainMonitorError, match="valid client email"):
        domain_monitor.validate_email_list("first@example.com, not-an-email")


def test_domain_provider_credentials_are_encrypted_and_never_returned(monkeypatch, tmp_path):
    from credential_store import new_fernet_key

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DOMAIN_CREDENTIALS_ENCRYPTION_KEY", new_fernet_key())
    monkeypatch.setenv("DOMAIN_EXPIRY_PROVIDERS_JSON", json.dumps({
        "GoDaddy": {
            "expiry": {
                "url_template": "https://api.godaddy.example/v1/domains/{domain}",
                "date_path": "expires",
            },
            "dns": {
                "url_template": "https://api.godaddy.example/v1/domains/{domain}/records",
                "fields": {
                    "type": "type",
                    "name": "name",
                    "value": "data",
                    "ttl": "ttl",
                },
            },
        },
    }))
    credentials = {"api_key": "customer-key", "api_secret": "customer-secret"}
    encrypted = encrypt_credentials(credentials)
    domain = {
        "id": "a" * 32,
        "domain": "example.com",
        "registrar": "GoDaddy",
        "provider": "godaddy",
        "provider_credentials_encrypted": encrypted,
    }

    expiry, registrar = live_server._domain_provider_configs(domain)
    public = live_server._domain_public_record(domain)

    assert decrypt_credentials(encrypted) == credentials
    assert expiry.url_template == "https://api.godaddy.example/v1/domains/{domain}"
    assert expiry.auth_value == "sso-key customer-key:customer-secret"
    assert registrar.dns.url_template == "https://api.godaddy.example/v1/domains/{domain}/records"
    assert registrar.dns.auth_value == expiry.auth_value
    assert "customer-secret" not in encrypted
    assert "provider_credentials_encrypted" not in public
    assert public["credentials_configured"] is True


def test_cloudflare_domain_profile_uses_domain_account_and_zone(monkeypatch, tmp_path):
    from credential_store import new_fernet_key

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DOMAIN_CREDENTIALS_ENCRYPTION_KEY", new_fernet_key())
    monkeypatch.setenv("DOMAIN_EXPIRY_PROVIDERS_JSON", json.dumps({
        "Cloudflare": {
            "expiry": {
                "url_template": "https://api.cloudflare.example/accounts/{account_id}/registrar/{domain}",
                "date_path": "result.expires_at",
            },
            "dns": {
                "url_template": "https://api.cloudflare.example/zones/{zone_id}/dns_records",
                "items_path": "result",
                "fields": {
                    "type": "type",
                    "name": "name",
                    "value": "content",
                    "ttl": "ttl",
                },
            },
        },
    }))
    account_id = "a" * 32
    zone_id = "b" * 32
    encrypted = encrypt_credentials({
        "account_id": account_id,
        "zone_id": zone_id,
        "api_token": "private-token",
    })
    domain = {
        "domain": "example.com",
        "registrar": "Cloudflare",
        "provider": "cloudflare",
        "provider_credentials_encrypted": encrypted,
    }

    expiry, registrar = live_server._domain_provider_configs(domain)

    assert expiry.url_template == f"https://api.cloudflare.example/accounts/{account_id}/registrar/{{domain}}"
    assert expiry.auth_value == "Bearer private-token"
    assert registrar.dns.zone_id_by_domain == {"example.com": zone_id}
    assert registrar.dns.auth_value == expiry.auth_value


def test_credential_encryption_key_is_created_and_reused_in_data_dir(monkeypatch, tmp_path):
    from credential_store import credentials_key_configured

    monkeypatch.delenv("DOMAIN_CREDENTIALS_ENCRYPTION_KEY", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    credentials = {"api_key": "customer-key", "api_secret": "customer-secret"}

    assert credentials_key_configured()
    key_path = tmp_path / "domain-credentials.key"
    assert key_path.exists()
    encrypted = encrypt_credentials(credentials)
    assert decrypt_credentials(encrypted) == credentials

    monkeypatch.delenv("DOMAIN_CREDENTIALS_ENCRYPTION_KEY", raising=False)
    assert decrypt_credentials(encrypted) == credentials


def test_legacy_environment_key_is_migrated_to_persistent_storage(monkeypatch, tmp_path):
    from credential_store import new_fernet_key

    legacy_key = new_fernet_key()
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DOMAIN_CREDENTIALS_ENCRYPTION_KEY", legacy_key)
    credentials = {"api_key": "customer-key", "api_secret": "customer-secret"}
    encrypted = encrypt_credentials(credentials)

    assert (tmp_path / "domain-credentials.key").read_text(encoding="ascii") == legacy_key
    monkeypatch.delenv("DOMAIN_CREDENTIALS_ENCRYPTION_KEY")
    assert decrypt_credentials(encrypted) == credentials


def test_environment_key_must_match_existing_persistent_key(monkeypatch, tmp_path):
    from credential_store import CredentialStoreError, new_fernet_key

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DOMAIN_CREDENTIALS_ENCRYPTION_KEY", raising=False)
    encrypted = encrypt_credentials({"api_key": "customer-key"})
    monkeypatch.setenv("DOMAIN_CREDENTIALS_ENCRYPTION_KEY", new_fernet_key())

    with pytest.raises(CredentialStoreError, match="does not match the key"):
        decrypt_credentials(encrypted)


def test_domain_store_preserves_subscription_notification_state_until_expiry_changes(tmp_path):
    store = FileStore(tmp_path)
    domain = store.add_domain("example.com", "Registrar", "client@example.com", 15)
    first = {
        "id": "mail-plan",
        "name": "Email plan",
        "status": "ACTIVE",
        "expiry_date": "2027-01-31",
    }

    store.record_domain_resources(domain["id"], {"subscriptions": [first]})
    assert store.mark_domain_subscription_notified(domain["id"], "mail-plan", "2027-01-31")
    store.record_domain_resources(domain["id"], {"subscriptions": [first]})
    assert store.domains()[0]["subscriptions"][0]["last_notified_expiry"] == "2027-01-31"
    notified_date = store.domains()[0]["subscriptions"][0]["last_notified_date"]
    assert notified_date is not None

    changed = {**first, "expiry_date": "2028-01-31"}
    store.record_domain_resources(domain["id"], {"subscriptions": [changed]})
    assert store.domains()[0]["subscriptions"][0]["last_notified_expiry"] is None
    assert store.domains()[0]["subscriptions"][0]["last_notified_date"] is None


def test_subscription_renewal_alert_uses_client_email_daily_without_global_toggle(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    domain = store.add_domain("example.com", "Registrar", "client@example.com", 15)
    clock = {"now": datetime(2026, 12, 7, 5, 30, tzinfo=timezone.utc)}

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            current = clock["now"]
            return current.astimezone(tz) if tz else current.replace(tzinfo=None)

    monkeypatch.setattr(live_server, "datetime", FixedDateTime)
    monkeypatch.setattr(live_server, "file_store", store)
    monkeypatch.setattr(live_server, "_alert_settings", {
        "enabled": False,
        "recipients": [],
    })
    monkeypatch.setattr(live_server, "smtp_configured", lambda: True)
    sent = []
    monkeypatch.setattr(live_server, "send_email", lambda *args: sent.append(args))
    today = clock["now"].astimezone(live_server.SUBSCRIPTION_REMINDER_TIMEZONE).date()
    expiry = (today + timedelta(days=10)).isoformat()
    subscription = {
        "id": "mail-plan",
        "name": "Email plan",
        "status": "ACTIVE",
        "expiry_date": (today + timedelta(days=16)).isoformat(),
    }
    store.record_domain_resources(domain["id"], {
        "subscriptions": [subscription],
    })
    current = store.domains()[0]

    asyncio.run(live_server._check_domain_subscription_reminders(current))
    assert sent == []

    subscription["expiry_date"] = expiry
    store.record_domain_resources(domain["id"], {"subscriptions": [subscription]})
    asyncio.run(live_server._check_domain_subscription_reminders(store.domains()[0]))

    assert [message[0] for message in sent] == ["client@example.com"]
    assert store.domains()[0]["subscriptions"][0]["last_notified_expiry"] == expiry
    assert store.domains()[0]["subscriptions"][0]["last_notified_date"] == "2026-12-07"

    clock["now"] += timedelta(days=1)
    asyncio.run(live_server._check_domain_subscription_reminders(store.domains()[0]))
    assert [message[0] for message in sent] == ["client@example.com", "client@example.com"]
    assert store.domains()[0]["subscriptions"][0]["last_notified_date"] == "2026-12-08"


def test_subscription_reminder_time_can_be_configured():
    assert live_server._parse_subscription_reminder_time("17:45") == (17, 45)
    with pytest.raises(ValueError, match="24-hour HH:MM"):
        live_server._parse_subscription_reminder_time("25:00")
    domain = live_server.DomainCreate(
        domain="example.com",
        registrar="Registrar",
        recipient_email="client@example.com",
        reminder_time="17:45",
    )
    assert domain.reminder_time == "17:45"
    with pytest.raises(ValidationError):
        live_server.DomainCreate(
            domain="example.com",
            registrar="Registrar",
            recipient_email="client@example.com",
            reminder_time="25:00",
        )

    ist = live_server.SUBSCRIPTION_REMINDER_TIMEZONE
    before = datetime(2026, 12, 7, 17, 30, tzinfo=ist)
    after = datetime(2026, 12, 7, 17, 45, 1, tzinfo=ist)

    assert live_server.next_subscription_reminder_at(before, "17:45") == datetime(2026, 12, 7, 17, 45, tzinfo=ist)
    assert live_server.next_subscription_reminder_at(after, "17:45") == datetime(2026, 12, 8, 17, 45, tzinfo=ist)


def test_due_domain_reminder_is_sent_once_per_expiry_date(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    domain = store.add_domain("example.com", "Registrar", "client@example.com", 15)
    monkeypatch.setattr(live_server, "file_store", store)
    monkeypatch.setattr(live_server, "smtp_configured", lambda: True)
    sent = []

    async def expiry_lookup(_domain, registrar=None):
        return datetime.now(timezone.utc).date() + timedelta(days=15)

    def send_email(*args):
        sent.append(args)

    monkeypatch.setattr(live_server, "lookup_expiry_date", expiry_lookup)
    monkeypatch.setattr(live_server, "send_email", send_email)

    asyncio.run(live_server.check_domain_renewal(domain))
    assert sent == []
    asyncio.run(live_server.check_domain_renewal(domain, send_reminders=True))
    asyncio.run(live_server.check_domain_renewal(domain, send_reminders=True))

    assert len(sent) == 1
    assert sent[0][0] == "client@example.com"
    assert store.domains()[0]["last_notified_expiry"] is not None
