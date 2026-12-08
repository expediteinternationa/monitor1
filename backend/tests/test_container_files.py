import asyncio
import base64
import io
import json
import stat
import tarfile

import httpx
import pytest

import docker_utils


def _archive(entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, kind, content in entries:
            item = tarfile.TarInfo(name)
            if kind == "directory":
                item.type = tarfile.DIRTYPE
                item.mode = stat.S_IFDIR | 0o755
                item.size = 0
                archive.addfile(item)
            elif kind == "symlink":
                item.type = tarfile.SYMTYPE
                item.mode = stat.S_IFLNK | 0o777
                item.linkname = "config.yml"
                item.size = 0
                archive.addfile(item)
            else:
                data = content.encode()
                item.type = tarfile.REGTYPE
                item.mode = stat.S_IFREG | 0o644
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))
    return buffer.getvalue()


def test_container_path_rejects_traversal_and_relative_paths():
    with pytest.raises(ValueError, match="absolute"):
        docker_utils.normalize_container_path("etc")
    with pytest.raises(ValueError, match="invalid"):
        docker_utils.normalize_container_path("/app/../etc")


def test_docker_file_browser_lists_and_reads_utf8_text(monkeypatch):
    directory_archive = _archive([
        ("app", "directory", ""),
        ("app/config.yml", "file", "version: 1\n"),
        ("app/logs", "directory", ""),
        ("app/current", "symlink", ""),
    ])
    file_archive = _archive([("app/config.yml", "file", "version: 1\n")])

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def stream(self, _method, _url, params):
            path = params["path"]
            archive = directory_archive if path == "/app" else file_archive
            metadata = {
                "mode": (stat.S_IFDIR | 0o755) if path == "/app" else (stat.S_IFREG | 0o644),
                "size": 0 if path == "/app" else len("version: 1\n"),
            }
            encoded = base64.b64encode(json.dumps(metadata).encode()).decode()

            class FakeResponse:
                def __init__(self, content, path_stat):
                    self.content = content
                    self.headers = {"x-docker-container-path-stat": path_stat}

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *_args):
                    return None

                def raise_for_status(self):
                    return None

                async def aiter_bytes(self):
                    yield self.content

            return FakeResponse(archive, encoded)

    monkeypatch.setattr(docker_utils.httpx, "AsyncClient", lambda **_kwargs: FakeClient())

    entries = asyncio.run(docker_utils.docker_list_files("http://docker", "a" * 12, "/app"))
    content = asyncio.run(docker_utils.docker_read_text_file("http://docker", "a" * 12, "/app/config.yml"))

    assert entries == {
        "entries": [
        {"name": "logs", "type": "directory", "size": 0},
        {"name": "config.yml", "type": "file", "size": 11},
        {"name": "current", "type": "symlink", "size": 0},
        ],
        "truncated": False,
    }
    assert content == "version: 1\n"


def test_docker_file_write_replaces_only_an_existing_text_file(monkeypatch):
    file_archive = _archive([("app/config.yml", "file", "version: 1\n")])
    writes = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def stream(self, _method, _url, params):
            metadata = {
                "mode": stat.S_IFREG | 0o644,
                "size": len("version: 1\n"),
            }
            encoded = base64.b64encode(json.dumps(metadata).encode()).decode()

            class FakeResponse:
                def __init__(self, content, path_stat):
                    self.content = content
                    self.headers = {"x-docker-container-path-stat": path_stat}

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *_args):
                    return None

                def raise_for_status(self):
                    return None

                async def aiter_bytes(self):
                    yield self.content

            return FakeResponse(file_archive, encoded)

        async def put(self, _url, **kwargs):
            writes.append(kwargs)
            return httpx.Response(
                200,
                request=httpx.Request("PUT", "http://docker/containers/id/archive"),
            )

    monkeypatch.setattr(docker_utils.httpx, "AsyncClient", lambda **_kwargs: FakeClient())

    asyncio.run(
        docker_utils.docker_write_text_file(
            "http://docker", "a" * 12, "/app/config.yml", "version: 2\n"
        )
    )

    assert len(writes) == 1
    with tarfile.open(fileobj=io.BytesIO(writes[0]["content"]), mode="r:*") as archive:
        member = archive.getmembers()[0]
        assert member.name == "config.yml"
        assert archive.extractfile(member).read() == b"version: 2\n"
