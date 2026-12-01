from docker_utils import port_health


def _tcp_row(slot, local_ip, local_port, remote_ip, remote_port, state):
    return (
        f"{slot}: {local_ip}:{local_port:04X} {remote_ip}:{remote_port:04X} {state} "
        "00000000:00000000 00:00000000 00000000 1000 0 0"
    )


def test_port_health_reports_listener_and_client_connections(tmp_path):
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

    checks = port_health(
        42,
        [
            {"private": 8080, "public": 80, "type": "tcp", "ip": "0.0.0.0"},
            {"private": 8443, "public": 443, "type": "tcp", "ip": "127.0.0.1"},
            {"private": 5353, "public": 5353, "type": "udp", "ip": "0.0.0.0"},
        ],
        proc_root=str(tmp_path),
    )

    assert checks[0]["status"] == "up"
    assert checks[0]["local_addresses"] == ["0.0.0.0"]
    assert checks[0]["connections"] == 2
    assert checks[0]["top_ips"] == [
        {"ip": "127.0.0.1", "count": 1},
        {"ip": "127.0.0.2", "count": 1},
    ]
    assert checks[1]["status"] == "down"
    assert checks[1]["connections"] == 0
    assert len(checks) == 2


def test_port_health_marks_unreadable_running_container_unknown(tmp_path):
    checks = port_health(
        4242,
        [{"private": 80, "public": 8080, "type": "tcp"}],
        proc_root=str(tmp_path),
    )

    assert checks[0]["status"] == "unknown"
    assert checks[0]["error"]


def test_stopped_container_ports_are_down():
    checks = port_health(None, [{"private": 80, "public": 8080, "type": "tcp"}])

    assert checks[0]["status"] == "down"
    assert checks[0]["connections"] == 0
