import asyncio

import pytest
from fastapi import HTTPException

import live_server
import site_checks
from file_store import FileStore


def _report():
    return live_server.AgentReport(
        name="some-host",
        host={"cpu": 12.5, "mem_pct": 45.0, "mem_total": 1000, "unexpected": "ignored"},
        containers=[
            live_server.AgentContainer(
                id="0123456789ab",
                name="web",
                image="nginx:stable",
                state="running",
                cpu=4.5,
                mem_used=256,
                mem_limit=1024,
            )
        ],
    )


def test_agent_tokens_are_unique_and_not_listed_or_persisted_as_plaintext(tmp_path):
    store = FileStore(tmp_path)
    first = store.create_agent("prod-a")
    second = store.create_agent("prod-b")

    assert first["token"] != second["token"]
    assert store.authenticate_agent(first["token"]) == first["id"]
    assert store.authenticate_agent("not-a-token") is None
    assert all("token_hash" not in agent for agent in store.agents())
    assert first["token"] not in store.agents_path.read_text(encoding="utf-8")


def test_agent_reports_and_commands_are_bound_to_registered_agent(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    agent = store.create_agent("expint-prod")
    monkeypatch.setattr(live_server, "file_store", store)
    monkeypatch.setattr(
        live_server,
        "_snapshot",
        {"host": {}, "containers": [], "updated_at": None, "error": None},
    )

    async def run():
        with pytest.raises(HTTPException) as unauthorized:
            await live_server.agent_report(_report(), "invalid-token")
        assert unauthorized.value.status_code == 401

        assert await live_server.agent_report(_report(), agent["token"]) == {"ok": True}
        sources = await live_server.list_sources()
        containers = await live_server.list_containers()
        source = next(row for row in sources if row.get("agent_id") == agent["id"])
        container = next(row for row in containers if row["source_id"] == source["id"])
        assert source["online"] is True
        assert source["host"]["hostname"] == "expint-prod"
        assert "unexpected" not in source["host"]
        assert container["key"] == f"{source['id']}:0123456789ab"
        assert container["read_only"] is False

        queued = {}

        async def agent_worker():
            while not queued:
                commands = await live_server.agent_commands(agent["token"])
                if commands:
                    queued.update(commands[0])
                else:
                    await asyncio.sleep(0.01)
            await live_server.agent_command_result(
                queued["id"],
                live_server.AgentCommandResult(ok=True, output="done"),
                agent["token"],
            )

        worker = asyncio.create_task(agent_worker())
        result = await live_server.container_action(
            container["key"],
            live_server.ContainerActionRequest(action="restart"),
        )
        await worker
        assert result == {"ok": True}
        assert queued["action"] == "restart"

        with pytest.raises(HTTPException) as wrong_agent:
            await live_server.agent_command_result(
                queued["id"],
                live_server.AgentCommandResult(ok=True, output="done"),
                "invalid-token",
            )
        assert wrong_agent.value.status_code == 401

    asyncio.run(run())


def test_agent_cannot_control_dashboard_container(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    agent = store.create_agent("prod")
    monkeypatch.setattr(live_server, "file_store", store)

    async def run():
        report = live_server.AgentReport(
            name="prod",
            host={},
            containers=[
                live_server.AgentContainer(
                    id="0123456789ab",
                    name="monitor1-dashboard",
                    image="monitor1-frontend:latest",
                    state="running",
                )
            ],
        )
        await live_server.agent_report(report, agent["token"])
        source_id = f"agent-{agent['id']}"
        with pytest.raises(HTTPException) as protected:
            await live_server.container_action(
                f"{source_id}:0123456789ab",
                live_server.ContainerActionRequest(action="stop"),
            )
        assert protected.value.status_code == 403

    asyncio.run(run())


def test_public_site_url_rejects_private_addresses_and_nonstandard_ports():
    with pytest.raises(ValueError, match="Private"):
        site_checks.parse_public_url("http://127.0.0.1")
    with pytest.raises(ValueError, match="standard"):
        site_checks.parse_public_url("https://example.com:8443")
    with pytest.raises(ValueError, match="credentials"):
        site_checks.parse_public_url("https://user:pass@example.com")
    assert site_checks.parse_public_url("https://example.com/health")[1] == "example.com"


def test_site_check_marks_private_dns_resolution_down(monkeypatch):
    async def private_addresses(_host, _port):
        raise ValueError("Website hostname resolves to a private or reserved address")

    monkeypatch.setattr(site_checks, "_public_addresses", private_addresses)
    result = asyncio.run(site_checks.check_public_url("https://example.com/"))

    assert result["up"] is False
    assert "private or reserved" in result["error"]


def test_site_check_pins_public_ip_and_reports_http_status(monkeypatch):
    class Reader:
        def __init__(self):
            self.lines = iter([b"HTTP/1.1 302 Found\r\n", b"Location: /home\r\n", b"\r\n"])

        async def readline(self):
            return next(self.lines, b"")

    class Writer:
        def __init__(self):
            self.request = b""

        def write(self, data):
            self.request += data

        async def drain(self):
            return None

        def close(self):
            return None

        async def wait_closed(self):
            return None

    writer = Writer()

    async def public_addresses(_host, _port):
        return ["8.8.8.8"]

    async def open_connection(address, port, **kwargs):
        assert address == "8.8.8.8"
        assert port == 443
        assert kwargs["server_hostname"] == "example.com"
        return Reader(), writer

    monkeypatch.setattr(site_checks, "_public_addresses", public_addresses)
    monkeypatch.setattr(site_checks.asyncio, "open_connection", open_connection)

    result = asyncio.run(site_checks.check_public_url("https://example.com/health"))

    assert result["up"] is True
    assert result["status_code"] == 302
    assert b"HEAD /health HTTP/1.1" in writer.request


def test_site_config_persists_results_and_removes_deleted_sites(tmp_path, monkeypatch):
    store = FileStore(tmp_path)
    monkeypatch.setattr(live_server, "file_store", store)

    async def public_addresses(_host, _port):
        return ["8.8.8.8"]

    monkeypatch.setattr(live_server, "_public_addresses", public_addresses)

    async def run():
        site = await live_server.add_site(live_server.SiteCreate(name="Main site", url="https://example.com"))
        store.record_site_check(site["id"], {"up": True, "status_code": 200})
        assert (await live_server.list_sites())[0]["check"]["up"] is True
        assert await live_server.remove_site(site["id"]) == {"ok": True}
        assert await live_server.list_sites() == []

    asyncio.run(run())
