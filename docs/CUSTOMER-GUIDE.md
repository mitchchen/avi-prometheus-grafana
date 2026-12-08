# VMware Avi Load Balancer Observability Kit — Complete Customer Guide

Welcome! This package contains everything you need to monitor **VMware Avi Load Balancer (NSX ALB 30.x / 31.x / 32.x)** Controllers, Service Engines (including per-NIC PPS/bandwidth), Virtual Services, Pools, Licensing, and Alerts using **Prometheus and Grafana**.

- **Agentless:** Nothing is installed on your Avi Controllers or Service Engines.
- **Strictly Read-Only:** The exporter (`exporters/avi_exporter.py`) only allows `GET` requests to 6 metrics routes + `/healthz`. All write methods (`POST`, `PUT`, `PATCH`, `DELETE`) are hard-blocked (`405 Method Not Allowed`).
- **Two Ways to Use This Package:**
  1. **Start immediately (5 minutes)** with the included self-contained Docker Compose stack (works **100% offline** with the offline bundle, or online with the lightweight kit).
  2. **Port into your own production monitoring stack later** — every piece (Python exporter, Prometheus scrape jobs, 9 Grafana dashboards, 11 alert rules, and Kubernetes manifest) is modular, plain-text, and ready to move into your existing Prometheus, Grafana, systemd VM, or Kubernetes cluster.

---

## 0. Which Package Do I Have, and How Do I Read It?

You received one of two tarballs:

| Package Filename | Size | What It Includes | When to Use |
| :--- | :--- | :--- | :--- |
| **`avi-monitoring-offline-amd64-<ver>.tar.gz`** | ~415 MB | Everything **plus** pre-saved `linux/amd64` Docker images (`images/`) and `load-images.sh` | **Air-gapped / offline Linux servers** or fastest turnkey PoC with zero Docker Hub access |
| **`avi-monitoring-kit-<ver>.tar.gz`** | ~1.1 MB | Everything **except** pre-saved Docker images (`docker compose up -d` pulls the pinned images automatically) | **Internet-connected hosts**, email/ticket attachments, or porting directly into an existing monitoring stack |

### Complete Package Directory Map

Every file in this package is plain text (except the Architecture PDF and offline image archive) so your security and platform teams can audit everything before running it:

```text
avi-monitoring-*/
├── START-HERE.md                         # <--- YOU ARE HERE (Complete step-by-step manual)
├── README.md                             # Concise technical reference
├── LICENSE                               # Apache License 2.0
├── .env.example                          # Template for secrets/avi-exporter.env
├── docker-compose.yml                    # Turnkey 3-container stack (avi-exporter + Prometheus + Grafana)
├── load-images.sh                        # [Offline bundle only] Loads pre-saved Docker images locally
├── configure.sh                          # Optional interactive setup wizard (or edit files manually)
├── verify.sh                             # End-to-end health check script (run after startup)
│
├── images/                               # [Offline bundle only]
│   ├── avi-monitoring-images-amd64.tar   # Pre-saved python, prometheus, and grafana images (linux/amd64)
│   ├── SHA256SUMS                        # Integrity checksum for the image archive
│   └── MANIFEST.txt                      # Exact pinned image tags, digests, and build metadata
│
├── docs/
│   └── VMware-Avi-Load-Balancer-Prometheus-Grafana-Architecture-Guide.pdf
│                                         # 7-page architecture, security, and telemetry design PDF
│
├── exporters/
│   ├── avi_exporter.py                   # Read-only Python exporter (zero 3rd-party deps, ~14 MiB RAM)
│   └── test_avi_exporter.py              # Unit tests (`python3 -m unittest discover -s exporters`)
│
├── prometheus/
│   └── prometheus-avi.yml                # 6 modular scrape jobs (Controller, SE, SE NICs, Inventory, VS, Pool)
│
├── dashboards/                           # 9 modern Grafana 11–13 dashboards (dynamic ${datasource})
│   ├── Avi-Summary.json                  # Executive / NOC overview (start here in Grafana!)
│   ├── Avi-Controller.json               # Controller cluster, CPU/Mem/Disk I/O, licensing, active alerts
│   ├── Avi-Service-Engine-Specific.json  # Single SE deep dive (5-way memory, per-NIC PPS, drops, heartbeats)
│   ├── Avi-Service-Engines-Total.json    # Multi-SE fleet comparison & Top 5 talkers
│   ├── Avi-Virtual-Services-Specific.json# Single VS deep dive (L4/L7/SSL/DNS/SE placement)
│   ├── Avi-Virtual-Services-Total.json   # Top 10 VIP fleet bandwidth, CPS, conns, PPS, SSL TPS
│   ├── Avi-Pool-Specific.json            # Pool & backend server health, RTT, PPS, cumulative traffic
│   ├── Avi-Virtual-Services-WAF-Sizing.json # L7 HTTP & WAF sizing metrics
│   └── Avi-dashboards.json               # Navigation hub indexing all Avi dashboards
│
├── alerting/
│   └── avi-alert-rules.yml               # 11 Grafana Unified Alert rules (auto-provisioned)
│
├── grafana/provisioning/
│   ├── datasources/prometheus.yml        # Auto-wires Grafana to bundled Prometheus (uid: prometheus)
│   └── dashboards/avi-dashboards.yml     # Auto-loads all 9 dashboards into "Avi Load Balancer" folder
│
├── k8s/
│   └── avi-exporter.yaml                 # Ready-to-apply Kubernetes Deployment + Service + ServiceMonitor
│
└── scripts/
    └── build_avi_dashboards.py           # Reproducible Python generator if you customize dashboards
```

### Architecture at a Glance

```text
+-----------------------------------+       HTTPS GET (TLS Verified, Session Cookie)       +--------------------------------------------+
| VMware Avi Load Balancer          | <--------------------------------------------------- | Monitoring Host (Docker / Existing Stack)  |
|  - Service Engines (Multi-NIC)    |                                                      |  - avi-exporter (:9103, private, GET-only) |
|  - Avi Controller Cluster (:443)  |                                                      |  - Prometheus   (:9090, 6 scrape jobs/1m)  |
|    (Zero agents installed on SEs) |                                                      |  - Grafana      (:3000, 9 dashboards)      |
+-----------------------------------+                                                      +--------------------------------------------+
```

---

# Part 1 — Turnkey Docker Quick Start (5 Minutes)

Follow Steps 1 through 6 in order. If you use the **lightweight kit** (online host), simply skip Step 2 (`./load-images.sh`).

> **Note on `sudo`:** If your Linux user is not in the `docker` group, prefix `docker`, `./load-images.sh`, and `./verify.sh` commands with `sudo`.

---

## Step 1 — Pre-Flight Checklist (2 Minutes)

Run these quick checks on your monitoring host before starting so there are zero surprises:

1. **Check CPU architecture (offline bundle requires `x86_64` / `amd64`):**
   ```bash
   uname -m
   # Expected for offline amd64 bundle: x86_64
   ```
   *(If you are testing on an ARM64 server or Apple Silicon Mac, use the lightweight kit tarball so Docker pulls native `arm64` images, or ask for an `arm64` offline bundle.)*

2. **Check Docker Engine & Docker Compose v2:**
   ```bash
   docker version
   docker compose version
   # Expected: Docker Compose version v2.x.x (note the space: "docker compose", not legacy "docker-compose")
   ```

3. **Check free disk space (recommend at least 2–5 GB free for loaded images + 30 days of metrics):**
   ```bash
   df -h .
   ```

4. **Check that port `3000` is available for Grafana:**
   ```bash
   ss -tlnp 2>/dev/null | grep ':3000 ' || echo "Port 3000 is free"
   ```
   *(If port `3000` is already in use on your host, edit `docker-compose.yml` under `services.grafana.ports` and change `"3000:3000"` to e.g. `"8080:3000"`.)*

5. **Check HTTPS (TCP 443) reachability to your Avi Controller AND discover your exact Avi software version:**
   Replace `avi-ctrl.corp.example` with your Avi Controller management VIP/FQDN:
   ```bash
   curl -sk https://avi-ctrl.corp.example/api/initial-data | grep -o '"Version": "[^"]*"'
   ```
   Example output:
   ```text
   "Version": "31.2.1"
   ```
   Write down that version string (e.g. `31.2.1` or `32.1.4`) — you will enter it as `AVI_API_VERSION` in Step 4.

6. **Check the DNS names / IPs in your Avi Controller's TLS certificate (CN/SAN):**
   ```bash
   openssl s_client -connect avi-ctrl.corp.example:443 </dev/null 2>/dev/null \
     | openssl x509 -noout -subject -ext subjectAltName
   ```
   Python TLS verification checks that `AVI_CONTROLLER` matches a **DNS name or IP address listed in `Subject Alternative Name`**. Use a matching FQDN (or IP if present in SAN) in Step 4.

---

## Step 2 — Extract the Bundle & Load Offline Docker Images

```bash
tar -xzf avi-monitoring-offline-amd64-*.tar.gz
cd avi-monitoring-offline-amd64-*
```

**If you have the Offline Bundle (`images/` folder is present):** load the 3 pre-packaged images into your local Docker daemon (takes ~20–40 seconds, zero internet required):
```bash
./load-images.sh
```
Expected success output:
```text
==> Verifying image archive checksum...
avi-monitoring-images-amd64.tar: OK
==> Loading offline Docker images from avi-monitoring-images-amd64.tar...
Loaded image: python:3.12.16-alpine3.25
Loaded image: prom/prometheus:v3.16.0
Loaded image: grafana/grafana:12.4.17
==> Verifying expected images are present locally...
  [OK] python:3.12.16-alpine3.25
  [OK] prom/prometheus:v3.16.0
  [OK] grafana/grafana:12.4.17
```

*(Manual equivalent if your policy forbids running shell scripts:)*
```bash
(cd images && sha256sum -c SHA256SUMS)
docker load -i images/avi-monitoring-images-amd64.tar
docker images
```

*(If you have the Lightweight Kit without `images/`, skip this step — `docker compose up -d` will automatically pull the exact pinned images from Docker Hub.)*

---

## Step 3 — Create a Dedicated Read-Only User on Your Avi Controller

Never use the full `admin` account in production. Create a least-privilege local read-only account:

1. Log into the **Avi Controller Web UI**.
2. Go to **Administration -> Accounts -> Users -> Create**.
3. Fill in:
   - **Username:** `prometheus-ro` *(or your preferred service account name)*
   - **Password:** Set a strong password (avoid leading/trailing whitespace)
   - **Role:** **`System-Read-Access`**
     - *Why this exact role?* Several telemetry endpoints (`/api/cluster/runtime`, `/api/cluster/version`, `/api/licensing/ledger/details`, Service Engine inventory, and alerts) are system-level read-only APIs. `System-Read-Access` grants read-only access to all 6 scrape jobs with **zero write/modify permissions**.
   - **Tenant:** `admin` *(or select **All Tenants** if you want to monitor multiple Avi tenants)*
4. Click **Save**.

---

## Step 4 — Configure Credentials, TLS Certificate, and Controller Settings

You can configure the stack using **Option A (Interactive Helper Script — Fastest)** OR **Option B (100% Manual — 3 Short Edits)**. Both produce the exact same configuration files.

### Option A — Interactive Setup Wizard (Recommended)

```bash
./configure.sh
```

The wizard prompts for:
1. **Avi Controller FQDN or IP** (must match the cert SAN from Step 1.6)
2. **Avi software version** (from Step 1.5, e.g. `31.2.1` or `32.1.4`)
3. **Default Avi tenant** (usually `admin`)
4. **Friendly cluster label** (e.g. `avi-us-east-prod` — this appears in Grafana's **Controller** dropdown)
5. **Read-only Avi username & password** (password input is hidden; written to `secrets/avi-exporter.env` with `chmod 600` and no surrounding quotes)
6. **TLS verification mode** (Enterprise Root CA file, automatic self-signed cert pinning, or Public CA)
7. **Grafana admin password** (optional — defaults to `admin` if left blank)

Once `./configure.sh` finishes, proceed directly to **Step 5**.

---

### Option B — Manual Configuration (No Scripts Needed)

#### B.1 — Create `secrets/avi-exporter.env`
```bash
mkdir -p secrets certs
cp .env.example secrets/avi-exporter.env
chmod 600 secrets/avi-exporter.env
```
Edit `secrets/avi-exporter.env` so it contains only your Step 3 credentials:
```env
AVI_USERNAME=prometheus-ro
AVI_PASSWORD=YourStrongReadOnlyPasswordHere
```
> **CRITICAL:** Do **NOT** wrap the username or password in quotes (`"..."` or `'...'`). Docker Compose `env_file:` passes quotes literally as part of the password, which causes Avi `POST /login` to fail with HTTP `401`.

#### B.2 — Configure TLS CA Trust (`certs/corp-root-ca.pem`)
`avi-exporter` always enforces full TLS certificate verification. Pick the **one** option matching your Avi Controller's portal certificate:

- **Case 1 — Enterprise / Internal CA (ADCS, HashiCorp Vault PKI, internal Root CA) *(Most Common in Production)*:**
  Copy your PEM-encoded Root CA (and Intermediate CA if needed, concatenated into one file starting with `-----BEGIN CERTIFICATE-----`) to `certs/corp-root-ca.pem`:
  ```bash
  cp /path/to/your-enterprise-root-ca.pem certs/corp-root-ca.pem
  chmod 644 certs/corp-root-ca.pem
  ```
  Verify the trust chain from the host:
  ```bash
  openssl s_client -connect avi-ctrl.corp.example:443 \
    -CAfile certs/corp-root-ca.pem -verify_return_error </dev/null >/dev/null && echo "TLS OK"
  ```

- **Case 2 — Avi Default Self-Signed Certificate *(Lab / PoC)*:**
  Export and pin the Controller's current portal certificate directly into `certs/corp-root-ca.pem`:
  ```bash
  openssl s_client -showcerts -connect avi-ctrl.corp.example:443 </dev/null 2>/dev/null \
    | openssl x509 -outform PEM > certs/corp-root-ca.pem
  chmod 644 certs/corp-root-ca.pem
  ```
  Verify it validates cleanly:
  ```bash
  openssl s_client -connect avi-ctrl.corp.example:443 \
    -CAfile certs/corp-root-ca.pem -verify_return_error </dev/null >/dev/null && echo "TLS OK"
  ```

- **Case 3 — Publicly Trusted CA *(DigiCert, Sectigo, Let's Encrypt, GlobalSign)*:**
  You do **not** need `certs/corp-root-ca.pem`. Simply comment out (put `#` in front of) these two lines in `docker-compose.yml`:
  ```yaml
      # - AVI_CA_FILE=/etc/ssl/certs/corp-root-ca.pem
  ...
      # - ./certs/corp-root-ca.pem:/etc/ssl/certs/corp-root-ca.pem:ro
  ```
  When `AVI_CA_FILE` is unset, `avi_exporter.py` automatically uses the container's standard OS CA trust store.

#### B.3 — Set Controller FQDN, Version, and Cluster Label
1. Edit **`docker-compose.yml`**:
   - Under `services.avi-exporter.environment`:
     - Set `AVI_CONTROLLER=<your-controller-fqdn-or-ip>`
     - Set `AVI_API_VERSION=<your-avi-version>` (e.g. `31.2.1` or `32.1.4`)
     - Set `AVI_TENANT=admin` (or your default tenant)
   - Under `services.grafana.environment`:
     - Change `GF_SECURITY_ADMIN_PASSWORD=admin` to a strong password before exposing Grafana on a shared network.
2. Edit **`prometheus/prometheus-avi.yml`**:
   Replace all occurrences of `avi-prod-west` with a friendly label for your Avi cluster (e.g. `avi-us-east-prod`):
   ```bash
   sed -i.bak 's/avi-prod-west/avi-us-east-prod/g' prometheus/prometheus-avi.yml && rm -f prometheus/prometheus-avi.yml.bak
   ```

---

## Step 5 — Launch the Stack & Verify End-to-End

Start all three containers in the background:
```bash
docker compose up -d
```

Wait **60–90 seconds** for Grafana's first-boot database initialization and Prometheus's first 1-minute scrape cycle, then run the built-in verifier:
```bash
./verify.sh
```

### What Healthy Output Looks Like
1. **Container status:** `avi-exporter`, `prometheus`, and `grafana` all show `Up`.
2. **`avi-exporter` liveness (`/healthz`):** Prints `[OK] avi-exporter /healthz returned: ok`.
3. **Live Avi scrape (`/metrics/inventory`):** Prints `avi_controller_version_info`, `avi_vs_up_count`, `avi_se_up_count`, etc.
4. **Prometheus targets:** All **6** jobs show `"health":"up"`:
   ```text
   "job":"avi_controller"                "health":"up"
   "job":"avi_inventory"                 "health":"up"
   "job":"avi_pool"                      "health":"up"
   "job":"avi_serviceengine"             "health":"up"
   "job":"avi_serviceengine_interfaces"  "health":"up"
   "job":"avi_virtualservice"            "health":"up"
   ```
5. **Grafana health:** Prints `"database": "ok"`.

*(Manual verification commands if you prefer not to run `./verify.sh`:)*
```bash
# 1. Exporter liveness -> prints "ok"
docker compose exec avi-exporter wget -qO- http://127.0.0.1:9103/healthz

# 2. Live Avi scrape -> prints avi_controller_version_info & inventory metrics
docker compose exec avi-exporter wget -qO- 'http://127.0.0.1:9103/metrics/inventory?tenant=admin' | head -n 25

# 3. Prometheus targets -> all 6 avi_* jobs should show health=up
docker compose exec -T avi-exporter python3 -c '
import json, urllib.request
data = json.loads(urllib.request.urlopen("http://prometheus:9090/api/v1/targets", timeout=10).read())
for t in sorted(data["data"]["activeTargets"], key=lambda x: x["labels"].get("job", "")):
    job = t["labels"].get("job", "")
    if job.startswith("avi_"):
        print(job, "health=" + str(t.get("health")))
'
```

---

## Step 6 — Open & Navigate the 9 Grafana Dashboards

1. Open your browser to **`http://<docker-host-ip>:3000`**.
2. Sign in (`admin` / password configured in Step 4).
3. In the left sidebar, go to **Dashboards -> Avi Load Balancer**.
4. Open **`Avi — Summary (Overview)`** first.

### Quick Tour of What Each Dashboard Shows

Every dashboard has top dropdown selectors (**Prometheus**, **Controller**, **Tenant**, plus entity selectors like **Service Engine**, **Virtual Service**, or **Pool**). Clicking healthscores or names drills down into the detailed view.

| Dashboard | Use This When You Want To See... |
| :--- | :--- |
| **`Avi — Summary (Overview)`** | Executive/NOC single-pane view: VS UP %, SEs UP, Cluster Nodes, Total SE PPS across all NICs, Bandwidth, CPS, Licensed Cores % gauge, Active Alerts, and click-to-drill-down tables. |
| **`Avi — Controller`** | Control plane health: Cluster Leader, Active Nodes, Fleet counts, Licensed Service Cores %, Controller CPU %, Avg/Max Memory %, Disk Usage %, Disk Read/Write I/O, and Active Controller Alerts. |
| **`Avi — Service Engine (Specific)`** | Deep dive on **one SE**: Oper Status, Healthscore, CPU/Mem/ConnMem gauges, **5-way SE Memory Breakdown**, **Per-Interface RX/TX/Combined PPS (`eth0`, `eth1`, ...)**, **Entire SE Combined PPS**, Missed Heartbeats, Packet Drops, and Mbuf Failures. |
| **`Avi — Service Engines (Total)`** | Compare **all SEs side-by-side**: Healthscore/Mem/ConnMem bar gauges, Combined Total PPS per SE, Per-Interface PPS across all SEs & NICs, Top 5 Bandwidth & CPU, and VS Capacity %. |
| **`Avi — Virtual Services (Specific)`** | Deep dive on **one VIP**: Oper Status, Healthscore, % SEs UP, Bandwidth, CPS, Open Connections, Client/Server RTT, Lossy Connections, **VS-to-SE Placement**, **DNS Queries & Errors**, and collapsible L7 HTTP / SSL / 4xx-5xx / ApDex rows. |
| **`Avi — Virtual Services (Total)`** | Fleet-wide top talkers: Healthscore bar gauges, Oper Status pills, Top 10 Bandwidth / CPS / Concurrent Conns / RX-TX PPS, and collapsible Top 10 SSL TPS. |
| **`Avi — Pool (Specific)`** | Backend server visibility: Pool Oper Status, Servers UP/Enabled/Total, per-server Bandwidth / CPS / RTT / PPS, cumulative range TX/RX packet & byte tables, and collapsible L7 App Latency. |
| **`Avi — Virtual Services WAF Sizing`** | L7 HTTP & WAF capacity sizing: End-to-End Timing, WAF Evaluated / Matched / Rejected / Disabled, GET/POST/Bypass %, POST Bytes, URI Length, and Header/Parameter Counts. |
| **`Avi — Dashboards`** | Tag-driven navigation hub listing all Avi dashboards. |

---

# Part 2 — Porting into Your Existing Production Monitoring Stack

Once you have validated the dashboards in the standalone Docker stack, you do **not** need to keep the bundled Prometheus or Grafana containers. Here is the exact playbook for moving each component into your existing infrastructure.

---

## Step A — Choose How to Run `avi-exporter` in Production

You only need to run the single lightweight `avi-exporter` component (~14 MiB RAM, zero third-party Python dependencies). Pick **one** of these 3 deployment options:

### Option A1 — Standalone Docker Container (or Existing Compose Stack)
Copy only the `avi-exporter` service block from `docker-compose.yml` into your monitoring Compose file, or run it directly:
```bash
docker run -d \
  --name avi-exporter \
  --restart unless-stopped \
  -p 127.0.0.1:9103:9103 \
  --env-file /opt/avi-exporter/secrets/avi-exporter.env \
  -e AVI_CONTROLLER=avi-ctrl.corp.example \
  -e AVI_API_VERSION=31.2.1 \
  -e AVI_TENANT=admin \
  -e AVI_CA_FILE=/etc/ssl/certs/corp-root-ca.pem \
  -v /opt/avi-exporter/avi_exporter.py:/app/avi_exporter.py:ro \
  -v /opt/avi-exporter/corp-root-ca.pem:/etc/ssl/certs/corp-root-ca.pem:ro \
  python:3.12.16-alpine3.25 \
  python3 /app/avi_exporter.py
```
*(If Prometheus runs on another host, replace `-p 127.0.0.1:9103:9103` with `-p <mgmt-ip>:9103:9103` and restrict TCP 9103 via host firewall to your Prometheus server IP only.)*

### Option A2 — Native Linux VM (`systemd`) with Zero Docker
Because `exporters/avi_exporter.py` uses **only the Python 3 standard library** (Python 3.10+ required), you can run it directly on your existing Prometheus Linux VM without Docker:

1. Copy the script and CA file:
   ```bash
   sudo mkdir -p /opt/avi-exporter /etc/avi-exporter
   sudo cp exporters/avi_exporter.py /opt/avi-exporter/avi_exporter.py
   sudo cp certs/corp-root-ca.pem /etc/avi-exporter/corp-root-ca.pem
   sudo useradd --system --no-create-home --shell /usr/sbin/nologin avi-exporter || true
   ```
2. Create `/etc/avi-exporter/avi-exporter.env` (`chmod 600`, owned by `avi-exporter`):
   ```env
   AVI_CONTROLLER=avi-ctrl.corp.example
   AVI_API_VERSION=31.2.1
   AVI_TENANT=admin
   AVI_CA_FILE=/etc/avi-exporter/corp-root-ca.pem
   AVI_EXPORTER_PORT=9103
   AVI_CACHE_TTL=20
   AVI_USERNAME=prometheus-ro
   AVI_PASSWORD=YourStrongReadOnlyPasswordHere
   ```
   ```bash
   sudo chown root:avi-exporter /etc/avi-exporter/avi-exporter.env
   sudo chmod 640 /etc/avi-exporter/avi-exporter.env
   ```
3. Create `/etc/systemd/system/avi-exporter.service`:
   ```ini
   [Unit]
   Description=VMware Avi Read-Only Prometheus Exporter
   After=network-online.target
   Wants=network-online.target

   [Service]
   Type=simple
   User=avi-exporter
   Group=avi-exporter
   EnvironmentFile=/etc/avi-exporter/avi-exporter.env
   ExecStart=/usr/bin/python3 /opt/avi-exporter/avi_exporter.py
   Restart=on-failure
   RestartSec=5s
   NoNewPrivileges=true
   ProtectSystem=strict
   ProtectHome=true

   [Install]
   WantedBy=multi-user.target
   ```
4. Enable, start, and verify:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now avi-exporter
   curl -s http://127.0.0.1:9103/healthz
   ```

### Option A3 — Kubernetes (`kube-prometheus-stack` / Prometheus Operator)
Use the included `k8s/avi-exporter.yaml`:
1. *(Air-gapped K8s only)* Tag & push `python:3.12.16-alpine3.25` from `images/avi-monitoring-images-amd64.tar` to your internal registry (e.g., Harbor/ECR/ACR/Artifactory) and update `image:` in `k8s/avi-exporter.yaml`.
2. Create the Secret and ConfigMaps in your monitoring namespace:
   ```bash
   kubectl -n monitoring create secret generic avi-exporter-creds \
     --from-literal=AVI_USERNAME=prometheus-ro \
     --from-literal=AVI_PASSWORD='<your-read-only-password>'

   kubectl -n monitoring create configmap avi-exporter-code \
     --from-file=avi_exporter.py=exporters/avi_exporter.py

   kubectl -n monitoring create configmap corp-root-ca \
     --from-file=corp-root-ca.pem=/path/to/your-enterprise-root-ca.pem
   ```
3. Edit `k8s/avi-exporter.yaml` to set `AVI_CONTROLLER`, `AVI_API_VERSION`, and the `replacement:` cluster name on all 6 `ServiceMonitor` endpoints.
4. Apply and verify:
   ```bash
   kubectl apply -f k8s/avi-exporter.yaml
   kubectl -n monitoring rollout status deploy/avi-exporter
   ```

---

## Step B — Add the 6 Scrape Jobs to Your Existing Prometheus

Open `prometheus/prometheus-avi.yml` and copy all 6 entries under `scrape_configs:` into your existing Prometheus configuration (`prometheus.yml`):
1. `avi_controller` -> `/metrics/controller`
2. `avi_serviceengine` -> `/metrics/serviceengine?tenant=admin`
3. `avi_serviceengine_interfaces` -> `/metrics/serviceengine_interfaces?tenant=admin`
4. `avi_inventory` -> `/metrics/inventory?tenant=admin`
5. `avi_virtualservice` -> `/metrics/virtualservice?tenant=admin`
6. `avi_pool` -> `/metrics/pool?tenant=admin`

Before reloading Prometheus, update these two fields in all 6 jobs:
- `targets: ['avi-exporter:9103']` -> change to your exporter's real `host:port` (e.g. `['127.0.0.1:9103']` or `['avi-exporter.monitoring.svc:9103']`).
- `replacement: 'avi-prod-west'` -> change to your cluster name (this sets the `instance` label that populates Grafana's **Controller** dropdown).

Validate and reload Prometheus:
```bash
promtool check config /etc/prometheus/prometheus.yml
# Reload via systemd or lifecycle API:
sudo systemctl reload prometheus
# OR: curl -X POST http://localhost:9090/-/reload
```
Confirm all 6 `avi_*` jobs are `UP` in Prometheus **Status -> Targets**.

---

## Step C — Import the 9 Dashboards into Your Existing Grafana (11–13)

All 9 JSON files in `dashboards/` use a dynamic **`${datasource}`** template variable — there are **zero hardcoded datasource UIDs**.

- **Option C1 — Grafana UI (1-Click Import, Best for Quick Adoption):**
  1. In Grafana, create a folder named `Avi Load Balancer` (optional, keeps dashboards organized).
  2. Go to **Dashboards -> New -> Import -> Upload dashboard JSON file**.
  3. Upload each `.json` file from `dashboards/` (start with `Avi-Summary.json`).
  4. In the top **Prometheus** dropdown, select your existing Prometheus datasource.

- **Option C2 — GitOps / File Provisioning (Best for Production Automation):**
  1. Copy `dashboards/*.json` to `/var/lib/grafana/dashboards-avi/` on your Grafana server (or mount via ConfigMap/volume).
  2. Copy `grafana/provisioning/dashboards/avi-dashboards.yml` into `/etc/grafana/provisioning/dashboards/`.
  3. Reload/restart Grafana — all 9 dashboards appear automatically in the **Avi Load Balancer** folder.

---

## Step D — Port the 11 Proactive Alert Rules (Optional)

1. Find the **UID** of your existing Prometheus datasource in Grafana:
   - In the Grafana UI, open **Connections -> Data sources -> `<Your Prometheus>`** and look at the URL: `.../datasources/edit/<YOUR_UID>`.
2. In `alerting/avi-alert-rules.yml`, replace `datasourceUid: prometheus` with `datasourceUid: <YOUR_UID>`:
   ```bash
   sed -i.bak 's/datasourceUid: prometheus/datasourceUid: <YOUR_UID>/g' alerting/avi-alert-rules.yml
   ```
3. Copy `alerting/avi-alert-rules.yml` into your Grafana alerting provisioning directory (`/etc/grafana/provisioning/alerting/`) and restart Grafana.
4. Connect your existing Grafana **Notification Policies / Contact Points** (Slack, Microsoft Teams, PagerDuty, Email, ServiceNow) — all 11 rules carry labels `domain: avi` and `severity: critical|warning` so you can route them cleanly.
5. Tune `avi-se-pps-spike` (default `50000` pps) to match your Service Engine traffic baseline.

---

## Step E — Scaling to Multiple Avi Controllers & Multiple Tenants

### Multiple Tenants on One Avi Controller
1. Ensure your `prometheus-ro` user has **All Tenants** (or all target tenants) assigned in Avi.
2. In `prometheus/prometheus-avi.yml`, duplicate the 5 tenant-scoped jobs (`avi_serviceengine`, `avi_serviceengine_interfaces`, `avi_inventory`, `avi_virtualservice`, `avi_pool`) with a unique `job_name` and new `params.tenant`:
   ```yaml
   - job_name: 'avi_virtualservice_app_team_a'
     honor_timestamps: true
     scrape_interval: 1m
     scrape_timeout: 45s
     metrics_path: /metrics/virtualservice
     params:
       tenant: ['app-team-a']
     metric_relabel_configs:
       - source_labels: [instance]
         regex: '(.*)'
         target_label: instance
         replacement: 'avi-us-east-prod'
         action: replace
     static_configs:
       - targets: ['avi-exporter:9103']
   ```
   All tenants automatically appear in Grafana's **Tenant** dropdown.

### Multiple Avi Controllers (e.g., West + East / Prod + DR)
1. Run one lightweight `avi-exporter` container per Avi Controller (e.g., `avi-exporter-west` and `avi-exporter-east`, each with its own `AVI_CONTROLLER` and `secrets/*.env`).
2. Add a matching 6-job block in Prometheus for the second controller with:
   - `targets: ['avi-exporter-east:9103']`
   - `replacement: 'avi-us-east-prod'` (unique cluster name!)
3. All Controllers automatically appear in Grafana's **Controller** dropdown across every dashboard and alert rule.

---

# Part 3 — Security FAQ, Reference & Troubleshooting

## Security Verification (For InfoSec / Change Control Review)

You can prove the exporter is strictly read-only directly against your running container:
```bash
# 1. Any write HTTP method is hard-rejected with HTTP 405 Method Not Allowed:
docker compose exec avi-exporter python3 -c \
  "import urllib.request; urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:9103/metrics/inventory', method='POST'))"
# Expected: HTTPError: HTTP Error 405: Method Not Allowed

# 2. Any arbitrary/unlisted Avi API path is hard-rejected with HTTP 404 Not Found:
docker compose exec avi-exporter python3 -c \
  "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9103/api/virtualservice')"
# Expected: HTTPError: HTTP Error 404: Not Found

# 3. Run the bundled unit test suite (verifies read-only allowlist, pagination guards, and metric parsing):
python3 -m unittest discover -s exporters -p 'test_*.py' -v
```

- **Zero external phone-home:** Neither `avi-exporter`, Prometheus, nor the offline bundle sends any external traffic outside your network.
- **Minimal Controller load:** 6 lightweight `GET` scrapes once per minute (`1m`), protected by an in-memory `20s` response cache (`AVI_CACHE_TTL=20`).
- **Controller reboot/failover resilience:** If the Avi Controller reboots or fails over, `avi-exporter` stays alive, returns clean HTTP `502` while unreachable, and automatically re-authenticates on the next scrape once the Controller returns.

---

## `avi-exporter` Environment Variables Reference

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `AVI_CONTROLLER` | **Yes** | *(none)* | Avi Controller FQDN or IP (optionally `host:port` if non-443). Must match TLS cert SAN. |
| `AVI_USERNAME` | **Yes** | *(none)* | Dedicated read-only Avi Controller username (stored in `secrets/avi-exporter.env`). |
| `AVI_PASSWORD` | **Yes** | *(none)* | Read-only Avi Controller password (stored in `secrets/avi-exporter.env`). |
| `AVI_API_VERSION` | No | `32.1.4` | Sent as `X-Avi-Version` header. Set to match your Avi Controller version (`>= 30.2.1` on Avi 32.1.4+). |
| `AVI_TENANT` | No | `admin` | Default `X-Avi-Tenant` when `?tenant=` query param is omitted. |
| `AVI_CA_FILE` | No | *(system CA)* | Path inside container/host to PEM CA bundle. Leave unset for publicly trusted CAs. |
| `AVI_EXPORTER_PORT` | No | `9103` | HTTP listen port (kept private on Docker `monitoring` network). |
| `AVI_CACHE_TTL` | No | `20` | In-memory cache TTL (seconds) per `(entity, tenant)`. |
| `AVI_TIMEOUT` | No | `40` | Upstream HTTPS request timeout (seconds) to the Avi Controller. |

---

## Troubleshooting Matrix

| Symptom / Error Message | Cause | Exact Fix |
| :--- | :--- | :--- |
| **`Avi login failed with HTTP 401`** | Wrong credentials OR quotes around values in `secrets/avi-exporter.env` | Check `secrets/avi-exporter.env` — remove any `"..."` or `'...'` quotes around `AVI_USERNAME` / `AVI_PASSWORD`, then run `docker compose up -d --force-recreate avi-exporter`. |
| **`Avi GET ... failed with HTTP 403`** | Avi user lacks read permissions on cluster/licensing/SE endpoints | In Avi UI (**Administration -> Accounts -> Users**), assign the built-in **`System-Read-Access`** role to your monitoring user. |
| **`Avi GET ... failed with HTTP 400`** | `AVI_API_VERSION` mismatch with Controller software version | Run `curl -sk https://<controller>/api/initial-data \| grep Version`, update `AVI_API_VERSION` in `docker-compose.yml`, and run `docker compose up -d avi-exporter`. |
| **`SSLCertVerificationError` / `CERTIFICATE_VERIFY_FAILED`** | Wrong CA file in `certs/corp-root-ca.pem` OR `AVI_CONTROLLER` doesn't match cert CN/SAN | Test with `openssl s_client -connect <controller>:443 -CAfile certs/corp-root-ca.pem -verify_return_error </dev/null`. Verify `AVI_CONTROLLER` matches a SAN printed by `openssl x509 -noout -ext subjectAltName`. |
| **`pull_policy: never` / `No such image` on `docker compose up -d`** | Offline Docker images were not loaded yet | Run `./load-images.sh` (or `docker load -i images/avi-monitoring-images-amd64.tar`) first. |
| **`Bind for 0.0.0.0:3000 failed: port is already allocated`** | Another service on this host uses TCP port `3000` | Edit `docker-compose.yml` under `services.grafana.ports` to e.g. `"8080:3000"`, then run `docker compose up -d`. |
| **Grafana shows `No data` right after startup** | First 1-minute Prometheus scrape hasn't completed yet, or scrape targets are down | Wait 60–90 seconds, run `./verify.sh`, confirm all 6 targets show `"health":"up"`, and check that the top **Prometheus**, **Controller**, and **Tenant** dropdowns are populated. |
| **Multi-NIC per-interface PPS panels are empty** | `avi_serviceengine_interfaces` job is down or SE has no active data traffic | Run `docker compose exec avi-exporter wget -qO- 'http://127.0.0.1:9103/metrics/serviceengine_interfaces?tenant=admin' \| head -n 30` and check `docker compose logs avi-exporter`. |
| **`docker compose` command not found** | Older Docker installation with legacy `docker-compose` v1 | Install the Docker Compose v2 plugin (`docker-compose-plugin` package), or check `docker compose version`. |

### Day-2 Operational Commands
```bash
# View live logs for any component
docker compose logs -f --tail=50 avi-exporter
docker compose logs -f --tail=50 prometheus
docker compose logs -f --tail=50 grafana

# Apply a config edit (after changing docker-compose.yml or secrets/avi-exporter.env)
docker compose up -d --force-recreate avi-exporter

# Apply a Prometheus scrape config edit (after changing prometheus/prometheus-avi.yml)
docker compose restart prometheus

# Stop the stack cleanly (keeps stored Prometheus metrics and Grafana settings)
docker compose down

# Complete reset / uninstall (stops containers AND deletes stored metrics/Grafana DB)
docker compose down -v
```
