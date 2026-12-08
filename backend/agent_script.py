#!/usr/bin/env python3
# Docker Monitor agent: reports container + host stats every INTERVAL seconds. Stdlib only.
import http.client, io, json, os, posixpath, re, socket, socket as _s, ssl, stat, tarfile, threading, time, urllib.error, urllib.parse, urllib.request


def normalize_api_url(value):
    value = value.strip().rstrip("/")
    if value.lower().endswith("/api"):
        value = value[:-4].rstrip("/")
    return value


API_URL = normalize_api_url(os.environ.get("DM_API_URL", "__API_URL__"))
TOKEN = os.environ.get("DM_TOKEN", "__TOKEN__")
NAME = os.environ.get("DM_NAME", socket.gethostname())
INTERVAL = int(os.environ.get("DM_INTERVAL", "15"))
SOCK = os.environ.get("DOCKER_SOCK", "/var/run/docker.sock")
PROC = os.environ.get("PROC_ROOT", "/proc")
TLS_CONTEXT = ssl.create_default_context(cafile=os.environ.get("DM_CA_CERT") or None)
MAX_CONTAINER_ARCHIVE_BYTES = 5 * 1024 * 1024
API_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=TLS_CONTEXT),
)


class UnixConn(http.client.HTTPConnection):
    def __init__(self):
        super().__init__("localhost", timeout=15)

    def connect(self):
        self.sock = _s.socket(_s.AF_UNIX, _s.SOCK_STREAM)
        self.sock.settimeout(15)
        self.sock.connect(SOCK)


def draw(method, path, timeout=15, body=None, content_type=None, max_bytes=None):
    c = UnixConn()
    c.timeout = timeout
    headers = {"Content-Type": content_type} if content_type else {}
    c.request(method, path, body=body, headers=headers)
    r = c.getresponse()
    data = r.read(max_bytes + 1 if max_bytes else None)
    c.close()
    if max_bytes and len(data) > max_bytes:
        raise ValueError("Container archive is too large; browse a narrower directory")
    return r.status, data


def dget(path):
    return json.loads(draw("GET", path)[1])


def demux(raw):
    if len(raw) < 8 or raw[0] not in (0, 1, 2) or raw[1:4] != b"\0\0\0":
        return raw.decode("utf-8", "replace")
    out, i = [], 0
    while i + 8 <= len(raw):
        size = int.from_bytes(raw[i + 4:i + 8], "big")
        out.append(raw[i + 8:i + 8 + size])
        i += 8 + size
    return b"".join(out).decode("utf-8", "replace")


def normalized_container_path(value):
    if not isinstance(value, str) or not value.startswith("/") or "\0" in value or \
            len(value) > 1024 or ".." in value.split("/"):
        raise ValueError("Invalid absolute container path")
    return posixpath.normpath(value)


def archive_members(cid, path):
    encoded_path = urllib.parse.urlencode({"path": path})
    status, data = draw(
        "GET",
        f"/containers/{cid}/archive?{encoded_path}",
        max_bytes=MAX_CONTAINER_ARCHIVE_BYTES,
    )
    if status != 200:
        raise RuntimeError(f"Docker returned HTTP {status} while reading container files")
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
            return archive.getmembers()
    except tarfile.TarError as error:
        raise RuntimeError("Docker returned an invalid file archive") from error


def relative_archive_name(name, requested_path):
    candidate = name.removeprefix("./").lstrip("/")
    prefix = requested_path.strip("/")
    if prefix and candidate.startswith(prefix + "/"):
        return candidate[len(prefix) + 1:]
    if prefix and candidate == prefix:
        return ""
    return candidate


def list_container_files(cid, path):
    members = archive_members(cid, path)
    if any(member.isfile() and
           member.name.removeprefix("./").lstrip("/") == path.strip("/")
           for member in members):
        raise ValueError("The requested container path is not a directory")
    entries = {}
    for member in members:
        relative = relative_archive_name(member.name, path)
        if not relative:
            continue
        name, separator, _ = relative.partition("/")
        if not name or name in {".", ".."}:
            continue
        if separator:
            entries[name] = {"name": name, "type": "directory", "size": 0}
        else:
            kind = "directory" if member.isdir() else "symlink" if member.issym() or member.islnk() \
                else "file" if member.isfile() else "other"
            entries[name] = {"name": name, "type": kind, "size": member.size}
    ordered = sorted(
        entries.values(),
        key=lambda item: (item["type"] != "directory", item["name"].lower()),
    )
    result = {"entries": ordered[:100], "truncated": len(ordered) > 100}
    while result["entries"] and len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > 28_000:
        result["entries"].pop()
        result["truncated"] = True
    return result


def read_container_file(cid, path):
    target = posixpath.basename(path)
    status, data = draw(
        "GET",
        f"/containers/{cid}/archive?{urllib.parse.urlencode({'path': path})}",
        max_bytes=MAX_CONTAINER_ARCHIVE_BYTES,
    )
    if status != 200:
        raise RuntimeError(f"Docker returned HTTP {status} while reading the file")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
        member = next((item for item in archive.getmembers() if item.isfile() and
                       (item.name.removeprefix("./").lstrip("/") == path.strip("/") or
                        posixpath.basename(item.name) == target)), None)
        if member is None or member.size > 16 * 1024:
            raise ValueError("Only existing files up to 16 KB can be previewed")
        content = (archive.extractfile(member) or io.BytesIO()).read(16 * 1024 + 1)
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("Only UTF-8 text files can be previewed") from error
    if len(content) > 16 * 1024 or "\0" in text:
        raise ValueError("Binary files or files larger than 16 KB cannot be previewed")
    return {"content": text}


def write_container_file(cid, path, content):
    encoded = content.encode("utf-8")
    if len(encoded) > 16 * 1024 or "\0" in content:
        raise ValueError("Text file writes are limited to 16 KB")
    query = urllib.parse.urlencode({"path": path})
    status, data = draw(
        "GET",
        f"/containers/{cid}/archive?{query}",
        max_bytes=MAX_CONTAINER_ARCHIVE_BYTES,
    )
    if status != 200:
        raise RuntimeError(f"Docker returned HTTP {status} while checking the file")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
        member = next((item for item in archive.getmembers() if item.isfile() and
                       (item.name.removeprefix("./").lstrip("/") == path.strip("/") or
                        posixpath.basename(item.name) == posixpath.basename(path))), None)
        if member is None or member.size > 16 * 1024:
            raise ValueError("Only existing files up to 16 KB can be edited")
        original = (archive.extractfile(member) or io.BytesIO()).read()
        try:
            original_text = original.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("Only UTF-8 text files can be edited") from error
        if "\0" in original_text:
            raise ValueError("Binary files cannot be edited")
        mode, mtime = member.mode, member.mtime
        uid, gid, uname, gname = member.uid, member.gid, member.uname, member.gname
    payload = io.BytesIO()
    replacement = tarfile.TarInfo(posixpath.basename(path))
    replacement.size = len(encoded)
    replacement.mode = mode
    replacement.mtime = mtime
    replacement.uid = uid
    replacement.gid = gid
    replacement.uname = uname
    replacement.gname = gname
    with tarfile.open(fileobj=payload, mode="w") as archive:
        archive.addfile(replacement, io.BytesIO(encoded))
    parent = posixpath.dirname(path) or "/"
    status, data = draw(
        "PUT",
        f"/containers/{cid}/archive?{urllib.parse.urlencode({'path': parent})}",
        body=payload.getvalue(),
        content_type="application/x-tar",
        max_bytes=MAX_CONTAINER_ARCHIVE_BYTES,
    )
    if status not in (200, 201):
        raise RuntimeError(f"Docker returned HTTP {status} while writing the file")
    return {"ok": True}


def api(method, path, body=None):
    req = urllib.request.Request(f"{API_URL}/api{path}", data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers={"Content-Type": "application/json", "X-Agent-Token": TOKEN,
                                          "User-Agent": "Mozilla/5.0 (compatible; expedite-international-agent/1.0)"})
    try:
        response = API_OPENER.open(req, timeout=20)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace").strip()
        challenge = error.headers.get("WWW-Authenticate") if error.headers else None
        diagnostic = f"Dashboard API {path} returned HTTP {error.code}"
        if challenge:
            diagnostic += f" ({challenge})"
        if detail:
            diagnostic += f": {detail[:300]}"
        raise RuntimeError(diagnostic) from error
    return json.loads(response.read() or b"null")


def run_command(cmd):
    cid, action = cmd["container_id"], cmd["action"]
    try:
        if action not in {"logs", "start", "stop", "restart", "files-list", "files-read", "files-write"} or \
                not re.fullmatch(r"[a-fA-F0-9]{12,64}", cid):
            raise ValueError("Unsupported container command")
        if action == "logs":
            tail = max(1, min(int(cmd.get("tail") or 100), 1000))
            status, data = draw("GET", f"/containers/{cid}/logs?stdout=1&stderr=1&timestamps=1&tail={tail}")
            ok, out = status == 200, demux(data)
        elif action.startswith("files-"):
            path = normalized_container_path(cmd.get("path"))
            if action == "files-list":
                result = list_container_files(cid, path)
            elif action == "files-read":
                result = read_container_file(cid, path)
            else:
                result = write_container_file(cid, path, cmd.get("content") or "")
            ok, out = True, json.dumps(result, ensure_ascii=False)
        else:
            q = "" if action == "start" else "?t=10"
            status, data = draw("POST", f"/containers/{cid}/{action}{q}", timeout=60)
            ok, out = status in (204, 304), data.decode("utf-8", "replace")
            if ok:
                threading.Thread(target=safe_report).start()
    except Exception as e:
        ok, out = False, str(e)
    api("POST", f"/agent/commands/{cmd['id']}/result", {"ok": ok, "output": out})
    print(time.strftime("%H:%M:%S"), f"command {action} {cid}: {'ok' if ok else 'failed'}", flush=True)


def command_loop():
    while True:
        try:
            for cmd in api("GET", "/agent/commands") or []:
                threading.Thread(target=run_command, args=(cmd,)).start()
        except Exception as e:
            print("command poll failed:", e, flush=True)
        time.sleep(2)


def cpu_times():
    with open(f"{PROC}/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    return sum(v), v[3] + (v[4] if len(v) > 4 else 0)


_prev = [cpu_times()]


def host_stats():
    tot, idle = cpu_times()
    pt, pi = _prev[0]
    _prev[0] = (tot, idle)
    cpu = round((1 - (idle - pi) / (tot - pt)) * 100, 2) if tot > pt else 0
    mem = {}
    with open(f"{PROC}/meminfo") as f:
        for line in f:
            k, v = line.split(":")
            mem[k] = int(v.split()[0]) * 1024
    total, avail = mem.get("MemTotal", 0), mem.get("MemAvailable", 0)
    with open(f"{PROC}/loadavg") as f:
        l1, l5, l15 = [float(x) for x in f.read().split()[:3]]
    return {"hostname": NAME, "cpus": os.cpu_count(), "cpu": cpu, "mem_total": total, "mem_used": total - avail,
            "mem_pct": round((total - avail) / total * 100, 2) if total else 0, "load1": l1, "load5": l5, "load15": l15}


def ip4(h):
    return ".".join(str(int(h[i:i + 2], 16)) for i in (6, 4, 2, 0))


def proc_ip(h, fname):
    if fname.endswith("6"):
        raw = bytes.fromhex(h)
        raw = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
        ip = _s.inet_ntop(_s.AF_INET6, raw)
        return ip.split("::ffff:", 1)[-1] if ip.startswith("::ffff:") else ip
    return ip4(h)


def socket_rows(pid, fname):
    rows = []
    try:
        with open(f"{PROC}/{pid}/net/{fname}") as f:
            for line in f.readlines()[1:]:
                fields = line.split()
                local, remote = fields[1], fields[2]
                rows.append((local.split(":"), remote.split(":"), fields[3]))
    except OSError:
        pass
    return rows


def connections(pid):
    rows = [(local, remote, state, fname) for fname in ("tcp", "tcp6")
            for local, remote, state in socket_rows(pid, fname)]
    listen = {local[1] for local, _, state, _ in rows if state == "0A"}
    est = [(remote, fname) for local, remote, state, fname in rows
           if state == "01" and local[1] in listen]
    ips = {}
    for remote, fname in est:
        ip = proc_ip(remote[0], fname)
        ips[ip] = ips.get(ip, 0) + 1
    top = sorted(ips.items(), key=lambda x: -x[1])[:15]
    return {"connections": len(est), "remote_ips": len(ips), "top_ips": [{"ip": k, "count": v} for k, v in top]}


def port_health(pid, ports, unavailable_status="down"):
    rows = {}
    if pid:
        for fname in ("tcp", "tcp6"):
            protocol = "tcp"
            rows.setdefault(protocol, []).extend([
                (local, remote, state, fname)
                for local, remote, state in socket_rows(pid, fname)
            ])

    checks = []
    for port in ports:
        if port.get("public") is None or port.get("private") is None:
            continue
        protocol = str(port.get("type") or "tcp").lower()
        try:
            private = int(port["private"])
            public = int(port["public"])
        except (TypeError, ValueError):
            continue
        if protocol != "tcp":
            continue
        sockets = rows.get(protocol, [])
        local_rows = [row for row in sockets if int(row[0][1], 16) == private]
        listeners = [row for row in local_rows if row[2] == "0A"]
        established = [row for row in local_rows if row[2] == "01"]
        local_addresses = sorted({proc_ip(row[0][0], row[3]) for row in listeners})
        ips = {}
        for _, remote, _, fname in established:
            ip = proc_ip(remote[0], fname)
            ips[ip] = ips.get(ip, 0) + 1
        checks.append({
            "private": private,
            "public": public,
            "type": protocol,
            "bind_ip": port.get("ip"),
            "status": ("up" if listeners else "down") if pid else unavailable_status,
            "local_addresses": local_addresses,
            "connections": len(established),
            "remote_ips": len(ips),
            "top_ips": [{"ip": ip, "count": count}
                        for ip, count in sorted(ips.items(), key=lambda item: -item[1])[:15]],
        })
    return checks


def cpu_pct(s):
    c, p = s.get("cpu_stats") or {}, s.get("precpu_stats") or {}
    cd = (c.get("cpu_usage") or {}).get("total_usage", 0) - (p.get("cpu_usage") or {}).get("total_usage", 0)
    sd = c.get("system_cpu_usage", 0) - p.get("system_cpu_usage", 0)
    n = c.get("online_cpus") or 1
    return round(cd / sd * n * 100, 2) if sd > 0 and cd >= 0 else 0.0


def container_info(c, out):
    item = {"id": c["Id"][:12], "name": c["Names"][0].lstrip("/"), "image": c.get("Image"), "state": c.get("State"),
            "status": c.get("Status"), "created": c.get("Created"),
            "ports": [{"private": p.get("PrivatePort"), "public": p.get("PublicPort"), "type": p.get("Type"),
                       "ip": p.get("IP")} for p in c.get("Ports") or []],
            "cpu": 0.0, "mem_used": 0, "mem_limit": 0, "net_rx": 0, "net_tx": 0}
    running = c.get("State") == "running"
    item["port_health"] = port_health(None, item["ports"], "unknown" if running else "down")
    if running:
        try:
            s = dget(f"/containers/{c['Id']}/stats?stream=false")
            m = s.get("memory_stats") or {}
            st = m.get("stats") or {}
            nets = (s.get("networks") or {}).values()
            item.update(cpu=cpu_pct(s), mem_used=max(m.get("usage", 0) - st.get("inactive_file", st.get("cache", 0)), 0),
                        mem_limit=m.get("limit", 0), net_rx=sum(n.get("rx_bytes", 0) for n in nets),
                        net_tx=sum(n.get("tx_bytes", 0) for n in nets))
            pid = dget(f"/containers/{c['Id']}/json").get("State", {}).get("Pid")
            item["port_health"] = port_health(pid, item["ports"], "unknown")
            for check in item["port_health"]:
                check.pop("remote_ips", None)
                check.pop("top_ips", None)
        except Exception as e:
            item["error"] = str(e)
    out.append(item)


def report():
    listing = dget("/containers/json?all=1")
    out = []
    threads = [threading.Thread(target=container_info, args=(c, out)) for c in listing]
    [t.start() for t in threads]
    [t.join() for t in threads]
    host = host_stats()
    try:
        info = dget("/info")
        host.update(os=info.get("OperatingSystem"), docker_version=info.get("ServerVersion"))
    except Exception:
        pass
    api("POST", "/agent/report", {"name": NAME, "host": host, "containers": out})
    print(time.strftime("%H:%M:%S"), f"reported {len(out)} containers", flush=True)


def safe_report():
    try:
        report()
    except Exception as e:
        print("report failed:", e, flush=True)


if __name__ == "__main__":
    print(f"Docker Monitor agent -> {API_URL} as '{NAME}' every {INTERVAL}s", flush=True)
    threading.Thread(target=command_loop, daemon=True).start()
    while True:
        safe_report()
        time.sleep(INTERVAL)
