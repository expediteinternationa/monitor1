# GCP dashboard deployment

This deployment uses Caddy to terminate HTTPS for `monitor.expediteintl.in`
with an automatically issued and renewed certificate. Caddy proxies requests
to the dashboard over the private Compose network. Nginx continues to serve the
dashboard and enforce HTTP Basic Authentication.

## Prepare the VM

1. Install Docker Engine and the Docker Compose plugin on the non-production VM.
2. Copy the repository to the VM.
3. In GoDaddy DNS, point the `monitor` A record for `expediteintl.in` to the
   VM's external static IPv4 address. Remove any stale AAAA record unless the VM
   is configured for IPv6. Wait for DNS to resolve to the VM before starting
   Caddy.
4. Copy `.env.example` to `.env` and set a unique random alphanumeric password
   of at least 24 characters to avoid `.env` quoting issues. Keep `.env` private;
   it is excluded from Git and the Docker build context.
5. Ensure nothing else on the VM is using public ports 80 or 443. Compose Caddy
   binds those ports and handles certificates; Nginx is only reachable inside
   the Compose network.
6. Enable the Compute Engine API in the GCP project. Attach a service account to
   the non-production VM with the `compute.instances.list` and
   `compute.firewalls.list` permissions and the `cloud-platform` OAuth scope.
   The inventory reader uses the VM metadata service account; do not create or
   upload a service-account key. Leave
   `GCP_PROJECT_ID` empty to discover the project from VM metadata, or set it
   explicitly in `.env`.
7. Start the dashboard:

   ```sh
   docker compose up -d --build
   docker compose ps
   ```

## Configure GCP ingress

Create or update a VPC firewall rule for the non-production VM with:

- Direction: ingress
- Protocol/ports: TCP 80 and TCP 443
- Source range: `0.0.0.0/0` so public users and Caddy's certificate authority
  validation can reach the site
- Target: only the non-production VM, using its network tag or service account

The dashboard and protected APIs still require Basic Authentication. The
tracking collection routes and token-authenticated agent routes remain public
by design. Restrict SSH separately to trusted administrator IP addresses.

## Open the dashboard

Browse to `https://monitor.expediteintl.in` and sign in with `DASHBOARD_USER`
and `DASHBOARD_PASSWORD` from the VM's `.env` file. Caddy obtains and renews the
trusted certificate automatically. Check `docker compose logs caddy` if
certificate issuance fails; verify DNS points to this VM and both ports 80 and
443 are reachable.

If the VM external IP changes, update the GoDaddy A record. Keep the Compose
`caddy-data` volume so certificates persist across container rebuilds.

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
root-readable only, retain dashboard Basic Authentication, and revoke an agent
in Setup if its token is exposed. Container logs can contain application
secrets, so only grant dashboard access to trusted operators. The agent does not
need inbound SSH, and it does not install or modify your website containers.

Configure agents to use `https://monitor.expediteintl.in`; Caddy's publicly
trusted certificate requires no custom CA file. Ensure the production VM can
reach this hostname on TCP 443.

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

The tracking script loads from `/api/t.js` and sends events to `/api/track`.
These two exact Nginx routes are public so visitors do not receive the
dashboard's username/password prompt; the dashboard and all other API routes
remain protected by Basic Auth. After deploying this Nginx change, rebuild with
`docker compose up -d --build`. Do not disable authentication for all of
`/api/` or the whole dashboard.

For visitors' browsers to load the script reliably, use the public hostname
with Caddy's trusted TLS certificate rather than a raw IP address.

## Domain renewal reminders

Add and manage domains from the **Domain renewals** dashboard tab, beside
Website billing. Choose GoDaddy or Cloudflare for each domain and enter the
credentials for the account that owns that domain. GoDaddy requires that
account's API key and secret. Cloudflare requires its account ID, the domain's
zone ID, and an API token with registrar read access plus zone/DNS read access.
The Cloudflare account must expose the Registrar API endpoint used for expiry
lookups; zone and DNS data use the supplied zone ID.

The registrar credentials are encrypted before being saved with the domain.
Enter registrar keys and secrets in the domain form; secret fields are masked,
and the domain name is sent with the form automatically. Saved credentials are
never returned by the domain API.

The app automatically generates its master encryption key on the server and
saves it as `domain-credentials.key` in `DATA_DIR` (the Compose deployment
mounts this as `/data`). You do not need to enter that master key in the
dashboard or configure it in `.env`. Keep the data directory persistent and
include it in backups: losing the key file means saved registrar credentials
cannot be decrypted and must be re-entered. The key is stored with the
application data, so protect access to that directory. Use HTTPS and keep
dashboard Basic Auth enabled to protect the credential-entry API.

For deployments that already use `DOMAIN_CREDENTIALS_ENCRYPTION_KEY`, the app
copies that existing key into the persistent data directory on first use, so
previously saved credentials remain readable. Leave the environment value
unchanged until the key file has been created; after that, remove the optional
environment override or keep it exactly equal to the saved key. A mismatched
override is reported as an error rather than silently making existing
credentials unreadable.

Set each domain's client email recipients (comma- or semicolon-separated),
reminder lead time, and mail time in the Domain renewals tab. Expiry lookups run
daily; each expiry date generates at most one domain reminder. Linked
subscription reminders are sent daily within the configured alert window when
the registrar API provides subscription data. `SUBSCRIPTION_REMINDER_TIME` in
the server `.env` supplies the default time (`11:00`, Asia/Kolkata). SMTP must
be configured and reachable.

Existing deployments may continue using `DOMAIN_EXPIRY_PROVIDERS_JSON` or the
legacy `DOMAIN_EXPIRY_API_*` variables for custom/server-shared registrar
profiles. Those shared profiles are optional and are not needed for per-domain
GoDaddy or Cloudflare credentials. Run `docker compose up -d --build` after
deploying code changes.

## Website billing

Add monitored websites in Setup, then create a billing record in Website
billing by selecting the monitored site, setting the billing start time and
optional end time, and entering the hourly rate and currency (INR, USD, EUR,
GBP, AUD, CAD, or SGD). An empty end time means billing is ongoing. The estimate
is monitored live hours multiplied by the hourly rate; downtime is tracked but
not charged. A website is marked down after the configured failed-check
threshold, with downtime measured from its first failed check.

If the dashboard host was unavailable, the gap is left unclassified rather than
assumed live or down. After monitoring resumes, use Add previous time on the
billing record to add prior live and downtime hours. These values are additive.
Website-down and recovery emails include the current live time, downtime, and
estimated payable amount for matching billing records. Monitoring checks run
about once per minute, so reported totals are estimates rather than invoice
records.

Configure outbound email with `SMTP_HOST`, `SMTP_PORT`, and
`SMTP_PASSWORD`; use `SMTP_USER` for the login and `SMTP_FROM` for the sender
(the login address is used as the sender if `SMTP_FROM` is empty). The
`SMTP_USERNAME` and `SMTP_FROM_ADDRESS` aliases are also accepted. Use
`SMTP_STARTTLS=true` for STARTTLS, or `SMTP_USE_SSL=true` and
`SMTP_STARTTLS=false` for implicit TLS on port 465. Keep all API and SMTP
credentials only in the VM's private `.env`; do not commit them.
For Gmail on port 587, use `smtp.gmail.com`, `SMTP_USE_SSL=false`, and
`SMTP_STARTTLS=true`. Set `SMTP_PASSWORD` to a Google App Password (requires
2-Step Verification), not the normal Google account password. If the account
or organization blocks SMTP access, Gmail may reject the connection or login.
Without API settings, domains cannot be checked; without SMTP settings, expiry
dates can be displayed but reminder emails cannot be delivered.
In the Alerts page, saving recipient and threshold settings enables fleet email
alerts. Delete settings stops fleet alerts and resets their configuration while
keeping recent activity history. Recent alert activity shows whether each event
email was sent or failed.
The Send test action uses the recipient address currently typed in the Alerts
form, even before alert settings are saved; test messages are not listed as
monitoring events.

Before enabling production container controls, rotate the dashboard password:
a previous version of `.env` was committed to Git. Keep the replacement only
in the VM's private `.env` file.
