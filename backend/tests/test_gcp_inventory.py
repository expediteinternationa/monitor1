import asyncio

import httpx
import pytest

from gcp_inventory import GcpInventoryError, list_gcp_firewalls, list_gcp_instances


def test_lists_instances_from_all_aggregated_pages():
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path.endswith("/service-accounts/default/token"):
            return httpx.Response(200, json={"access_token": "test-token"})
        if request.url.path.endswith("/aggregated/instances"):
            if request.url.params.get("pageToken") == "next":
                return httpx.Response(
                    200,
                    json={
                        "items": {
                            "zones/us-central1-b": {
                                "instances": [
                                    {
                                        "id": "22",
                                        "name": "prod-vm",
                                        "status": "RUNNING",
                                        "zone": "https://compute.googleapis.com/compute/v1/projects/test/zones/us-central1-b",
                                        "machineType": "https://compute.googleapis.com/compute/v1/projects/test/machineTypes/e2-small",
                                        "networkInterfaces": [
                                            {
                                                "networkIP": "10.128.0.3",
                                                "accessConfigs": [{"natIP": "203.0.113.8"}],
                                            }
                                        ],
                                    }
                                ]
                            }
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "items": {
                        "zones/us-central1-a": {
                            "instances": [
                                {
                                    "id": "11",
                                    "name": "nonprod-vm",
                                    "status": "RUNNING",
                                    "zone": "https://compute.googleapis.com/compute/v1/projects/test/zones/us-central1-a",
                                    "machineType": "https://compute.googleapis.com/compute/v1/projects/test/machineTypes/e2-micro",
                                    "networkInterfaces": [{"networkIP": "10.128.0.2"}],
                                    "labels": {"environment": "nonprod"},
                                    "tags": {"items": ["monitoring"]},
                                }
                            ]
                        }
                    },
                    "nextPageToken": "next",
                },
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await list_gcp_instances("test-project", client=client)

    result = asyncio.run(run())

    assert result["project"] == "test-project"
    assert [instance["name"] for instance in result["instances"]] == ["nonprod-vm", "prod-vm"]
    assert result["instances"][0]["internal_ip"] == "10.128.0.2"
    assert result["instances"][0]["external_ip"] is None
    assert result["instances"][0]["labels"] == {"environment": "nonprod"}
    assert result["instances"][1]["external_ip"] == "203.0.113.8"
    compute_requests = [request for request in requests if request.url.host == "compute.googleapis.com"]
    assert len(compute_requests) == 2
    assert all(request.headers["Authorization"] == "Bearer test-token" for request in compute_requests)


def test_discovers_project_id_from_metadata():
    def handle(request):
        if request.url.path.endswith("/project/project-id"):
            assert request.headers["Metadata-Flavor"] == "Google"
            return httpx.Response(200, text="metadata-project")
        if request.url.path.endswith("/service-accounts/default/token"):
            return httpx.Response(200, json={"access_token": "test-token"})
        if request.url.path.endswith("/aggregated/instances"):
            return httpx.Response(200, json={"items": {}})
        raise AssertionError(f"Unexpected request: {request.url}")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await list_gcp_instances(client=client)

    assert asyncio.run(run()) == {"project": "metadata-project", "instances": []}


def test_surfaces_compute_api_permission_errors():
    def handle(request):
        if request.url.path.endswith("/service-accounts/default/token"):
            return httpx.Response(200, json={"access_token": "test-token"})
        return httpx.Response(
            403,
            json={"error": {"message": "Required permission compute.instances.list"}},
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await list_gcp_instances("test-project", client=client)

    with pytest.raises(GcpInventoryError, match="compute.instances.list"):
        asyncio.run(run())


def test_lists_gcp_firewall_rules():
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path.endswith("/service-accounts/default/token"):
            return httpx.Response(200, json={"access_token": "test-token"})
        if request.url.path.endswith("/global/firewalls"):
            if request.url.params.get("pageToken") == "next":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": "456",
                                "name": "deny-test",
                                "direction": "INGRESS",
                                "priority": 200,
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "123",
                            "name": "allow-monitor",
                            "direction": "INGRESS",
                            "priority": 100,
                            "network": "https://compute.googleapis.com/compute/v1/projects/test/global/networks/default",
                            "sourceRanges": ["203.0.113.10/32"],
                            "allowed": [{"IPProtocol": "tcp", "ports": ["443"]}],
                        }
                    ],
                    "nextPageToken": "next",
                },
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await list_gcp_firewalls("test-project", client=client)

    result = asyncio.run(run())

    assert result["project"] == "test-project"
    assert [rule["name"] for rule in result["rules"]] == ["allow-monitor", "deny-test"]
    assert result["rules"][0]["source_ranges"] == ["203.0.113.10/32"]
    firewall_requests = [request for request in requests if request.url.path.endswith("/global/firewalls")]
    assert len(firewall_requests) == 2
    assert all(request.headers["Authorization"] == "Bearer test-token" for request in firewall_requests)
