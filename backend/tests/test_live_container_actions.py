import asyncio

import pytest
from fastapi import HTTPException

import live_server


def _container(name="example", image="example:latest", key="docker-host:abc123"):
    return {
        "id": "abc123",
        "key": key,
        "name": name,
        "image": image,
        "state": "running",
        "read_only": name.startswith("monitor1-"),
    }


def _set_snapshot(monkeypatch, containers):
    monkeypatch.setattr(
        live_server,
        "_snapshot",
        {"host": {}, "containers": containers, "updated_at": None, "error": None},
    )


def test_container_action_calls_docker_for_managed_container(monkeypatch):
    container = _container()
    calls = []

    async def fake_action(url, container_id, action):
        calls.append((url, container_id, action))

    async def fake_refresh():
        return None

    _set_snapshot(monkeypatch, [container])
    monkeypatch.setattr(live_server, "docker_action", fake_action)
    monkeypatch.setattr(live_server, "refresh_snapshot", fake_refresh)

    result = asyncio.run(
        live_server.container_action(
            container["key"], live_server.ContainerActionRequest(action="restart")
        )
    )

    assert result == {"ok": True}
    assert calls == [(live_server.DOCKER_API_URL, "abc123", "restart")]


def test_container_action_rejects_monitor_and_unknown_containers(monkeypatch):
    monitor = _container(name="monitor1-frontend-1", image="monitor1-frontend")
    _set_snapshot(monkeypatch, [monitor])

    with pytest.raises(HTTPException) as protected:
        asyncio.run(
            live_server.container_action(
                monitor["key"], live_server.ContainerActionRequest(action="stop")
            )
        )
    assert protected.value.status_code == 403

    with pytest.raises(HTTPException) as missing:
        asyncio.run(
            live_server.container_action(
                "docker-host:missing", live_server.ContainerActionRequest(action="start")
            )
        )
    assert missing.value.status_code == 404


def test_container_action_surfaces_docker_failures(monkeypatch):
    container = _container()

    async def fail_action(url, container_id, action):
        raise RuntimeError("Docker returned 500")

    _set_snapshot(monkeypatch, [container])
    monkeypatch.setattr(live_server, "docker_action", fail_action)

    with pytest.raises(HTTPException) as failure:
        asyncio.run(
            live_server.container_action(
                container["key"], live_server.ContainerActionRequest(action="stop")
            )
        )
    assert failure.value.status_code == 502
    assert "Docker returned 500" in failure.value.detail
