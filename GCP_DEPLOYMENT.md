# GCP dashboard deployment

This deployment exposes the dashboard on the VM's HTTP/HTTPS ports, protects the
site and API with HTTP Basic Authentication, and redirects HTTP to HTTPS. The
default certificate is self-signed because no dashboard domain was provided.
The certificate is stored in the Compose `dashboard-tls` volume and survives
container rebuilds.

## Prepare the VM

1. Install Docker Engine and the Docker Compose plugin on the non-production VM.
2. Copy the repository to the VM.
3. Copy `.env.example` to `.env` and set a unique random alphanumeric password
   of at least 24 characters to avoid `.env` quoting issues. Keep `.env` private;
   it is excluded from Git and the Docker build context.
4. Keep `DASHBOARD_TLS_NAME` set to the VM's external IP (`146.148.93.33`) and
   `DASHBOARD_TLS_ALT_NAME` set to its internal IP (`10.128.0.2`) unless either
   IP changes or a DNS name is configured.
5. Enable the Compute Engine API in the GCP project. Attach a service account to
   the non-production VM with the `compute.instances.list` and
   `compute.firewalls.list` permissions and the `cloud-platform` OAuth scope.
   The inventory reader uses the VM metadata service account; do not create or
   upload a service-account key. Leave
   `GCP_PROJECT_ID` empty to discover the project from VM metadata, or set it
   explicitly in `.env`.
6. Start the dashboard:

   ```sh
   docker compose up -d --build
   docker compose ps
   ```

## Restrict GCP ingress

Create or update a VPC firewall rule for the non-production VM with:

- Direction: ingress
- Protocol/ports: TCP 80 and TCP 443
- Source range: `122.168.90.15/32` (the laptop public IP supplied for this setup)
- Target: only the non-production VM, using its network tag or service account

Do not use `0.0.0.0/0` as the source range. If the laptop's public IP changes,
update the firewall source range. Docker binds to all VM interfaces, so the GCP
firewall rule is the network access control.

## Open the dashboard

From the laptop, browse to `https://146.148.93.33` and sign in with
`DASHBOARD_USER` and `DASHBOARD_PASSWORD` from the VM's `.env` file. The browser
will warn that the certificate is self-signed; this is expected until a trusted
certificate is configured for a DNS name. Inside the VPC, the dashboard is also
reachable at `https://10.128.0.2`.

If the VM external IP changes, update `DASHBOARD_TLS_NAME` in `.env`, rebuild the
container, and update the browser URL and firewall rule as needed.

The GCP inventory refreshes every 60 seconds, so newly created or deleted VMs
are reflected automatically. GCP reports instance state, machine type, zone,
and network IPs. CPU and memory telemetry and Docker controls require a
registered agent on each Docker VM.

## Register production and future VM agents

The dashboard's Setup page creates a different random token for each VM. Copy
the token once, set the dashboard URL reachable from that VM, and use the
generated command on the VM. The agent reports host/container CPU, memory,
state, and ports every 15 seconds. It receives only the supported `start`,
`stop`, `restart`, and `logs` actions from the dashboard. Stop and restart
require an additional confirmation in the UI.

The agent needs access to `/var/run/docker.sock`; Docker socket access is
effectively root-equivalent on that VM. Keep the agent script and token
root-readable only, restrict dashboard ingress, and revoke an agent in Setup
if its token is exposed. Container logs can contain application secrets, so
only grant dashboard access to trusted operators. The agent does not need
inbound SSH, and it does not install or modify your website containers.

For the current self-signed dashboard certificate, copy
`/etc/nginx/ssl/dashboard.crt` from the dashboard container to each agent VM
through a trusted channel, then set the CA certificate path in Setup. Do not
disable TLS verification. A trusted certificate on a DNS hostname is the
simpler option if one is available.

Allow the production VM to reach the dashboard on HTTPS using its internal
network path. Add a firewall rule scoped to the production VM's service account
or network tag and TCP 443 on the dashboard VM; do not broaden ingress to the
whole internet. The dashboard host's certificate must include the hostname or
IP used by agents.

Register and install an agent separately on every existing VM. GCP inventory
will automatically show future VMs, but telemetry and Docker controls appear
only after each VM has its own token and agent. To automate this for newly
created VMs, integrate per-VM token enrollment into your trusted provisioning
workflow; do not copy one VM's token into a shared instance template.

The generated command runs the agent in the foreground. For continuous
monitoring, save the downloaded script as a root-owned file with mode `0600`
and run it under a systemd service with automatic restart. Keep the token
embedded in that protected file; do not place it in a shared startup script or
source repository.

If agent logs show HTTP 401, inspect the full response detail. `Invalid or
revoked agent token` means the dashboard's persisted agent registry does not
recognize the token; restore the dashboard's `/data/agents.json` from backup or
register the VM again and install its new command. A `WWW-Authenticate: Basic`
response means the request is reaching a route or proxy that still requires
dashboard login; the `/api/agent/` Nginx location must have `auth_basic off`.
The agent accepts `DM_API_URL` as either the dashboard origin or that origin
with a trailing `/api` path.

## Website monitoring

Add public website URLs in Setup to check HTTP status and response time once
per minute. Checks use HTTPS certificate verification, do not follow redirects,
and reject private/reserved IPs and nonstandard ports.

For live visitors and pages, add the tracking snippet from Setup to each
website. URL availability checks do not reveal page content or visitor activity;
the snippet reports page paths and active sessions. Pages that do not include
the snippet will not appear in visitor analytics.

Before enabling production container controls, rotate the dashboard password:
a previous version of `.env` was committed to Git. Keep the replacement only
in the VM's private `.env` file.
