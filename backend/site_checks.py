import asyncio
import ipaddress
import socket
import ssl
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit


def parse_public_url(value: str):
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        raise ValueError("Enter a valid public HTTP or HTTPS URL")
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Enter a valid public HTTP or HTTPS URL") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URL must use HTTP or HTTPS and include a hostname")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("URL must not contain credentials or a fragment")
    expected_port = 443 if parsed.scheme == "https" else 80
    if port not in (None, expected_port):
        raise ValueError("Only standard HTTP and HTTPS ports are supported")
    raw_host = parsed.hostname.rstrip(".").lower()
    try:
        address = ipaddress.ip_address(raw_host)
    except ValueError:
        try:
            host = raw_host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise ValueError("Website hostname is invalid") from exc
        address = None
    else:
        host = str(address)
    if host in {"localhost", "localhost.localdomain"} or (address is None and "." not in host):
        raise ValueError("Only public website hostnames are supported")
    if address is not None and not address.is_global:
        raise ValueError("Private and reserved IP addresses cannot be monitored")
    return parsed, host, expected_port


async def _public_addresses(host: str, port: int) -> list[str]:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        loop = asyncio.get_running_loop()
        try:
            results = await asyncio.wait_for(
                loop.getaddrinfo(host, port, type=socket.SOCK_STREAM),
                timeout=5,
            )
        except socket.gaierror as exc:
            raise ValueError(f"Could not resolve website hostname: {exc}") from exc
        addresses = list(dict.fromkeys(row[4][0] for row in results))
    else:
        addresses = [str(address)]
    if not addresses:
        raise ValueError("Website hostname did not resolve to an address")
    if any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValueError("Website hostname resolves to a private or reserved address")
    return addresses[:8]


async def check_public_url(value: str) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    try:
        parsed, host, port = parse_public_url(value)
        addresses = await _public_addresses(host, port)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        path = quote(path, safe="/%?:@&=+$,;~!*'()#")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        authority_host = f"[{host}]" if isinstance(ip, ipaddress.IPv6Address) else host
        authority = authority_host if port in (80, 443) else f"{authority_host}:{port}"
        tls = ssl.create_default_context() if parsed.scheme == "https" else None
        started = time.monotonic()
        errors = []
        for address in addresses:
            writer = None
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(
                        address,
                        port,
                        ssl=tls,
                        server_hostname=host if tls else None,
                    ),
                    timeout=5,
                )
                writer.write(
                    f"HEAD {path} HTTP/1.1\r\nHost: {authority}\r\n"
                    "User-Agent: Expedite-Monitor/1.0\r\nConnection: close\r\n\r\n".encode("ascii")
                )
                await writer.drain()
                status_line = await asyncio.wait_for(reader.readline(), timeout=5)
                parts = status_line.decode("ascii", "replace").split()
                if len(parts) < 2 or not parts[1].isdigit():
                    raise OSError("Website returned an invalid HTTP status line")
                status_code = int(parts[1])
                for _ in range(100):
                    header = await asyncio.wait_for(reader.readline(), timeout=5)
                    if not header or header in {b"\r\n", b"\n"}:
                        break
                tls_result = None
                if tls:
                    ssl_object = (
                        writer.get_extra_info("ssl_object")
                        if hasattr(writer, "get_extra_info")
                        else None
                    )
                    if ssl_object is not None:
                        cert = ssl_object.getpeercert()
                        if cert:
                            expires = ssl.cert_time_to_seconds(cert["notAfter"])
                            expires_at = datetime.fromtimestamp(expires, timezone.utc)
                            issuer = dict(item for rdn in cert.get("issuer", ()) for item in rdn)
                            subject = dict(item for rdn in cert.get("subject", ()) for item in rdn)
                            now_dt = datetime.now(timezone.utc)
                            tls_result = {
                                "valid": expires_at > now_dt,
                                "issuer": issuer.get("O") or issuer.get("CN") or "Unknown",
                                "subject": subject.get("CN") or host,
                                "expires_at": expires_at.isoformat(),
                                "days_remaining": max(0, (expires_at - now_dt).days),
                            }
                return {
                    "checked_at": now,
                    "up": 200 <= status_code < 400,
                    "status_code": status_code,
                    "latency_ms": round((time.monotonic() - started) * 1000, 1),
                    "error": None,
                    "tls": tls_result,
                }
            except (OSError, ssl.SSLError, asyncio.TimeoutError) as exc:
                errors.append(str(exc) or exc.__class__.__name__)
            finally:
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except OSError:
                        pass
        raise OSError(errors[-1] if errors else "Could not connect to website")
    except (ValueError, OSError, ssl.SSLError, asyncio.TimeoutError) as exc:
        return {
            "checked_at": now,
            "up": False,
            "status_code": None,
            "latency_ms": None,
            "error": str(exc)[:300],
        }
