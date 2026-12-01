import os
import tempfile
from pathlib import Path

_test_proc = tempfile.TemporaryDirectory()
Path(_test_proc.name, "stat").write_text("cpu 0 0 0 0\n")
_original_proc_root = os.environ.get("PROC_ROOT")
os.environ["PROC_ROOT"] = _test_proc.name
import agent_script
if _original_proc_root is None:
    os.environ.pop("PROC_ROOT", None)
else:
    os.environ["PROC_ROOT"] = _original_proc_root


def _tcp_row(slot, local_ip, local_port, remote_ip, remote_port, state):
    return (
        f"{slot}: {local_ip}:{local_port:04X} {remote_ip}:{remote_port:04X} {state} "
        "00000000:00000000 00:00000000 00000000 1000 0 0"
    )


def test_port_health_reports_listener_and_established_clients(tmp_path, monkeypatch):
    net = tmp_path / "42" / "net"
    net.mkdir(parents=True)
    (net / "tcp").write_text(
        " sl local_address rem_address   st\n"
        + _tcp_row(0, "00000000", 8080, "00000000", 0, "0A")
        + "\n"
        + _tcp_row(1, "0200000A", 8080, "0100007F", 50100, "01")
        + "\n"
        + _tcp_row(2, "0200000A", 8080, "0200007F", 50101, "01")
        + "\n"
    )
    monkeypatch.setattr(agent_script, "PROC", str(tmp_path))

    checks = agent_script.port_health(42, [
        {"private": 8080, "public": 80, "type": "tcp", "ip": "0.0.0.0"},
        {"private": 8443, "public": 443, "type": "tcp", "ip": "127.0.0.1"},
    ])

    assert checks[0] == {
        "private": 8080,
        "public": 80,
        "type": "tcp",
        "bind_ip": "0.0.0.0",
        "status": "up",
        "local_addresses": ["0.0.0.0"],
        "connections": 2,
        "remote_ips": 2,
        "top_ips": [
            {"ip": "127.0.0.1", "count": 1},
            {"ip": "127.0.0.2", "count": 1},
        ],
    }
    assert checks[1]["status"] == "down"
    assert checks[1]["connections"] == 0
    assert agent_script.port_health(None, [{"private": 8080, "public": 80}], "unknown")[0]["status"] == "unknown"
