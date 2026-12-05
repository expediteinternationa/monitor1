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
   the non-production VM with the `compute.instances.list` permission and the
   `cloud-platform` OAuth scope. The inventory reader uses the VM metadata
   service account; do not create or upload a service-account key. Leave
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
and network IPs. CPU and memory telemetry for other VMs requires a monitoring
agent on those VMs.
