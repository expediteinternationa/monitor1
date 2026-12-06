from urllib.parse import quote

import httpx

METADATA_URL = "http://metadata.google.internal/computeMetadata/v1"
COMPUTE_API_URL = "https://compute.googleapis.com/compute/v1"
METADATA_HEADERS = {"Metadata-Flavor": "Google"}


class GcpInventoryError(RuntimeError):
    pass


async def _get_text(
    client: httpx.AsyncClient,
    url: str,
    *,
    description: str,
    headers: dict | None = None,
) -> str:
    try:
        response = await client.get(url, headers=headers)
    except httpx.RequestError as exc:
        raise GcpInventoryError(f"Could not reach {description}: {exc}") from exc
    if response.status_code != 200:
        raise GcpInventoryError(
            f"{description} returned HTTP {response.status_code}: {response.text[:300]}"
        )
    return response.text.strip()


async def _get_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    description: str,
    headers: dict | None = None,
    params: dict | None = None,
) -> dict:
    try:
        response = await client.get(url, headers=headers, params=params)
    except httpx.RequestError as exc:
        raise GcpInventoryError(f"Could not reach {description}: {exc}") from exc

    if response.status_code != 200:
        try:
            error = response.json().get("error")
            detail = error.get("message", response.text) if isinstance(error, dict) else response.text
        except ValueError:
            detail = response.text
        raise GcpInventoryError(
            f"{description} returned HTTP {response.status_code}: {str(detail)[:300]}"
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise GcpInventoryError(f"{description} returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise GcpInventoryError(f"{description} returned an unexpected response")
    return payload


async def _list_gcp_instances(
    client: httpx.AsyncClient,
    project_id: str | None,
) -> dict:
    if not project_id:
        project_id = await _get_text(
            client,
            f"{METADATA_URL}/project/project-id",
            description="GCP project metadata",
            headers=METADATA_HEADERS,
        )

    if not isinstance(project_id, str) or not project_id:
        raise GcpInventoryError(
            "GCP project ID is unavailable; set GCP_PROJECT_ID in the VM environment."
        )

    credentials = await _get_json(
        client,
        f"{METADATA_URL}/instance/service-accounts/default/token",
        description="GCP service-account metadata",
        headers=METADATA_HEADERS,
    )
    access_token = credentials.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise GcpInventoryError("GCP metadata returned no service-account access token.")

    url = f"{COMPUTE_API_URL}/projects/{quote(project_id, safe='')}/aggregated/instances"
    headers = {"Authorization": f"Bearer {access_token}"}
    page_token = None
    instances = []
    while True:
        params = {"maxResults": 500}
        if page_token:
            params["pageToken"] = page_token
        result = await _get_json(
            client,
            url,
            description="GCP Compute Engine instance inventory",
            headers=headers,
            params=params,
        )

        for zone_data in (result.get("items") or {}).values():
            for instance in zone_data.get("instances") or []:
                interfaces = instance.get("networkInterfaces") or []
                internal_ip = next(
                    (interface.get("networkIP") for interface in interfaces if interface.get("networkIP")),
                    None,
                )
                external_ip = next(
                    (
                        access.get("natIP")
                        for interface in interfaces
                        for access in interface.get("accessConfigs") or []
                        if access.get("natIP")
                    ),
                    None,
                )
                instances.append(
                    {
                        "id": str(instance.get("id") or instance.get("name")),
                        "name": instance.get("name", "Unknown instance"),
                        "status": instance.get("status", "UNKNOWN"),
                        "zone": str(instance.get("zone", "")).rsplit("/", 1)[-1],
                        "machine_type": str(instance.get("machineType", "")).rsplit("/", 1)[-1],
                        "internal_ip": internal_ip,
                        "external_ip": external_ip,
                        "labels": instance.get("labels") or {},
                        "tags": (instance.get("tags") or {}).get("items") or [],
                    }
                )

        page_token = result.get("nextPageToken")
        if not page_token:
            break

    return {"project": project_id, "instances": sorted(instances, key=lambda row: row["name"].lower())}


async def list_gcp_instances(
    project_id: str | None = None,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict:
    if client is not None:
        return await _list_gcp_instances(client, project_id)

    timeout = httpx.Timeout(10, connect=3)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as metadata_client:
        return await _list_gcp_instances(metadata_client, project_id)


async def _list_gcp_firewalls(
    client: httpx.AsyncClient,
    project_id: str | None,
) -> dict:
    if not project_id:
        project_id = await _get_text(
            client,
            f"{METADATA_URL}/project/project-id",
            description="GCP project metadata",
            headers=METADATA_HEADERS,
        )
    if not isinstance(project_id, str) or not project_id:
        raise GcpInventoryError("GCP project ID is unavailable; set GCP_PROJECT_ID in the VM environment.")

    credentials = await _get_json(
        client,
        f"{METADATA_URL}/instance/service-accounts/default/token",
        description="GCP service-account metadata",
        headers=METADATA_HEADERS,
    )
    access_token = credentials.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise GcpInventoryError("GCP metadata returned no service-account access token.")

    url = f"{COMPUTE_API_URL}/projects/{quote(project_id, safe='')}/aggregated/firewalls"
    page_token = None
    rules = []
    headers = {"Authorization": f"Bearer {access_token}"}
    while True:
        params = {"maxResults": 500}
        if page_token:
            params["pageToken"] = page_token
        result = await _get_json(
            client,
            url,
            description="GCP firewall inventory",
            headers=headers,
            params=params,
        )
        for scoped in (result.get("items") or {}).values():
            for firewall in scoped.get("firewalls") or []:
                rules.append({
                    "id": str(firewall.get("id") or firewall.get("name")),
                    "name": firewall.get("name", "Unknown rule"),
                    "direction": firewall.get("direction", "INGRESS"),
                    "disabled": bool(firewall.get("disabled", False)),
                    "priority": firewall.get("priority", 1000),
                    "network": str(firewall.get("network", "")).rsplit("/", 1)[-1],
                    "source_ranges": firewall.get("sourceRanges") or [],
                    "target_tags": firewall.get("targetTags") or [],
                    "allowed": firewall.get("allowed") or [],
                    "denied": firewall.get("denied") or [],
                })
        page_token = result.get("nextPageToken")
        if not page_token:
            break
    return {"project": project_id, "rules": sorted(rules, key=lambda row: (row["priority"], row["name"].lower()))}


async def list_gcp_firewalls(
    project_id: str | None = None,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict:
    if client is not None:
        return await _list_gcp_firewalls(client, project_id)
    timeout = httpx.Timeout(10, connect=3)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as metadata_client:
        return await _list_gcp_firewalls(metadata_client, project_id)
