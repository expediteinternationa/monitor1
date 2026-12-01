import asyncio
import os
import re
import socket
import httpx


HOST_PROC_ROOT = os.environ.get("HOST_PROC_ROOT", "/host/proc")


def is_monitor_container(container: dict) -> bool:
    name = str(container.get("name") or "").lower()
    image = str(container.get("image") or "").lower()
    return (
        name.startswith("monitor1-")
        or "docker-socket-proxy" in image
        or image.startswith("monitor1-frontend")
    )


def to_http(url: str) -> str:
    url = url.strip().rstrip("/")
    if url.startswith("tcp://"):
        url = "http://" + url[6:]
    if not re.match(r"^https?://", url):
        url = "http://" + url
    return url


def calc_cpu(s: dict) -> float:
    c, p = s.get("cpu_stats") or {}, s.get("precpu_stats") or {}
    cd = (c.get("cpu_usage") or {}).get("total_usage", 0) - (p.get("cpu_usage") or {}).get("total_usage", 0)
    sd = c.get("system_cpu_usage", 0) - p.get("system_cpu_usage", 0)
    n = c.get("online_cpus") or len((c.get("cpu_usage") or {}).get("percpu_usage") or [1])
    return round(cd / sd * n * 100, 2) if sd > 0 and cd >= 0 else 0.0


def calc_mem(s: dict) -> tuple[int, int]:
    m = s.get("memory_stats") or {}
    st = m.get("stats") or {}
    used = max(m.get("usage", 0) - st.get("inactive_file", st.get("cache", 0)), 0)
    return used, m.get("limit", 0)


def calc_net(s: dict) -> tuple[int, int]:
    nets = (s.get("networks") or {}).values()
    return sum(n.get("rx_bytes", 0) for n in nets), sum(n.get("tx_bytes", 0) for n in nets)


def _proc_ip(address: str, filename: str) -> str:
    raw = bytes.fromhex(address)
    if filename.endswith("6"):
        raw = b"".join(raw[index:index + 4][::-1] for index in range(0, 16, 4))
        return socket.inet_ntop(socket.AF_INET6, raw)
    return socket.inet_ntop(socket.AF_INET, raw[::-1])


def port_health(pid: int | None, ports: list[dict], proc_root: str = HOST_PROC_ROOT,
                unavailable_error: str | None = None) -> list[dict]:
    published = []
    for port in ports:
        if port.get("public") is None or port.get("private") is None:
            continue
        if str(port.get("type") or "tcp").lower() != "tcp":
            continue
        try:
            private, public = int(port["private"]), int(port["public"])
        except (TypeError, ValueError):
            continue
        published.append((port, private, public))

    if not published:
        return []

    if pid is None:
        status = "unknown" if unavailable_error else "down"
        return [
            {
                "private": private, "public": public, "type": "tcp", "bind_ip": port.get("ip"),
                "status": status, "local_addresses": [], "connections": 0, "remote_ips": 0,
                "top_ips": [], **({"error": unavailable_error} if unavailable_error else {}),
            }
            for port, private, public in published
        ]

    sockets = []
    read_error = unavailable_error
    for filename in ("tcp", "tcp6"):
        try:
            with open(os.path.join(proc_root, str(pid), "net", filename), encoding="ascii") as net_file:
                for line in net_file.readlines()[1:]:
                    fields = line.split()
                    if len(fields) < 4:
                        continue
                    local, remote = fields[1], fields[2]
                    local_address, local_port = local.split(":")
                    remote_address, _ = remote.split(":")
                    sockets.append((int(local_port, 16), local_address, remote_address, fields[3], filename))
        except OSError as exc:
            if filename == "tcp6" and isinstance(exc, FileNotFoundError):
                continue
            read_error = read_error or str(exc)
            break

    checks = []
    for port, private, public in published:
        matching = [row for row in sockets if row[0] == private]
        listeners = [row for row in matching if row[3] == "0A"]
        established = [row for row in matching if row[3] == "01"]
        ip_counts = {}
        for _, _, remote, _, filename in established:
            ip = _proc_ip(remote, filename)
            ip_counts[ip] = ip_counts.get(ip, 0) + 1
        check = {
            "private": private, "public": public, "type": "tcp", "bind_ip": port.get("ip"),
            "status": "unknown" if read_error else ("up" if listeners else "down"),
            "local_addresses": sorted({_proc_ip(row[1], row[4]) for row in listeners}) if not read_error else [],
            "connections": len(established) if not read_error else 0,
            "remote_ips": len(ip_counts) if not read_error else 0,
            "top_ips": [
                {"ip": ip, "count": count}
                for ip, count in sorted(ip_counts.items(), key=lambda item: -item[1])[:15]
            ] if not read_error else [],
        }
        if read_error:
            check["error"] = read_error
        checks.append(check)
    return checks


def normalize(c: dict, stats: dict | None) -> dict:
    ports = [
        {"private": p.get("PrivatePort"), "public": p.get("PublicPort"), "type": p.get("Type"), "ip": p.get("IP")}
        for p in c.get("Ports") or []
    ]
    item = {
        "id": c["Id"][:12],
        "name": (c.get("Names") or ["/" + c["Id"][:12]])[0].lstrip("/"),
        "image": c.get("Image"),
        "state": c.get("State"),
        "status": c.get("Status"),
        "ports": ports,
        "created": c.get("Created"),
        "cpu": 0.0, "mem_used": 0, "mem_limit": 0, "net_rx": 0, "net_tx": 0,
    }
    if stats:
        item["cpu"] = calc_cpu(stats)
        item["mem_used"], item["mem_limit"] = calc_mem(stats)
        item["net_rx"], item["net_tx"] = calc_net(stats)
    return item


async def poll_docker(url: str) -> dict:
    base = to_http(url)
    async with httpx.AsyncClient(base_url=base, timeout=10) as http:
        info = (await http.get("/info")).raise_for_status().json()
        listing = (await http.get("/containers/json", params={"all": 1})).raise_for_status().json()

        async def stats(c):
            if c.get("State") != "running":
                return None
            try:
                return (await http.get(f"/containers/{c['Id']}/stats", params={"stream": "false"})).json()
            except Exception:
                return None

        async def inspect(c):
            if c.get("State") != "running" or not any(
                p.get("PublicPort") is not None and p.get("Type") == "tcp" for p in c.get("Ports") or []
            ):
                return None
            try:
                response = await http.get(f"/containers/{c['Id']}/json")
                response.raise_for_status()
                return response.json().get("State", {}).get("Pid")
            except httpx.HTTPError as exc:
                return {"error": str(exc)}

        all_stats, all_pids = await asyncio.gather(
            asyncio.gather(*(stats(c) for c in listing)),
            asyncio.gather(*(inspect(c) for c in listing)),
        )
    containers = [normalize(c, s) for c, s in zip(listing, all_stats)]
    for container, docker_container, pid in zip(containers, listing, all_pids):
        if not any(port.get("public") is not None for port in container["ports"]):
            continue
        state = docker_container.get("State")
        unavailable_error = pid.get("error") if isinstance(pid, dict) else None
        if state == "running" and pid is None and not unavailable_error:
            unavailable_error = "Docker did not return a container PID"
        container["port_health"] = port_health(
            pid if isinstance(pid, int) else None,
            container["ports"],
            unavailable_error=unavailable_error,
        )
    ncpu = info.get("NCPU") or 1
    mem_total = info.get("MemTotal") or 0
    mem_used = sum(c["mem_used"] for c in containers)
    host = {
        "hostname": info.get("Name"),
        "os": info.get("OperatingSystem"),
        "docker_version": info.get("ServerVersion"),
        "cpus": ncpu,
        "cpu": round(sum(c["cpu"] for c in containers) / ncpu, 2),
        "mem_total": mem_total,
        "mem_used": mem_used,
        "mem_pct": round(mem_used / mem_total * 100, 2) if mem_total else 0,
        "load1": None, "load5": None, "load15": None,
    }
    return {"host": host, "containers": containers}


UA_BROWSERS = [("Edg/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung"), ("Chrome/", "Chrome"),
               ("CriOS", "Chrome"), ("Firefox/", "Firefox"), ("FxiOS", "Firefox"), ("Safari/", "Safari")]
UA_OS = [("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iOS"), ("iPad", "iOS"),
         ("Mac OS X", "macOS"), ("CrOS", "ChromeOS"), ("Linux", "Linux")]


def parse_ua(ua: str) -> dict:
    ua = ua or ""
    browser = next((n for k, n in UA_BROWSERS if k in ua), "Other")
    os_name = next((n for k, n in UA_OS if k in ua), "Other")
    if re.search(r"bot|crawl|spider|slurp|headless", ua, re.I):
        device = "bot"
    elif re.search(r"iPad|Tablet", ua):
        device = "tablet"
    elif "Mobi" in ua or "Android" in ua:
        device = "mobile"
    else:
        device = "desktop"
    return {"browser": browser, "os": os_name, "device": device}


def demux_logs(raw: bytes) -> str:
    if len(raw) < 8 or raw[0] not in (0, 1, 2) or raw[1:4] != b"\0\0\0":
        return raw.decode("utf-8", "replace")
    out, i = [], 0
    while i + 8 <= len(raw):
        size = int.from_bytes(raw[i + 4:i + 8], "big")
        out.append(raw[i + 8:i + 8 + size])
        i += 8 + size
    return b"".join(out).decode("utf-8", "replace")


async def docker_action(url: str, cid: str, action: str) -> None:
    async with httpx.AsyncClient(base_url=to_http(url), timeout=40) as http:
        r = await http.post(f"/containers/{cid}/{action}", params={"t": 10} if action != "start" else None)
        if r.status_code not in (204, 304):
            raise RuntimeError(r.text[:300] or f"Docker returned {r.status_code}")


async def docker_logs(url: str, cid: str, tail: int) -> str:
    async with httpx.AsyncClient(base_url=to_http(url), timeout=20) as http:
        r = await http.get(f"/containers/{cid}/logs",
                           params={"stdout": 1, "stderr": 1, "tail": tail, "timestamps": 1})
        r.raise_for_status()
        return demux_logs(r.content)
