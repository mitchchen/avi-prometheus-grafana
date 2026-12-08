#!/usr/bin/env bash
# Builds customer-ready Avi Prometheus & Grafana deliverables into dist/:
#   1. dist/avi-monitoring-offline-<arch>-<version>.tar.gz  (full air-gapped Docker bundle)
#   2. dist/avi-monitoring-kit-<version>.tar.gz             (lightweight scripts + dashboards + PDF kit)
#
# Examples:
#   ./scripts/build_offline_bundle.sh --version v1.0.0 --platform linux/amd64
#   ./scripts/build_offline_bundle.sh --version v1.0.0 --platform linux/amd64 --ssh-host docker-build.example

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="v1.0.0"
PLATFORM="linux/amd64"
SSH_HOST=""
SKIP_IMAGES="false"

PYTHON_IMAGE="${PYTHON_IMAGE:-python:3.12.16-alpine3.25}"
PROMETHEUS_IMAGE="${PROMETHEUS_IMAGE:-prom/prometheus:v3.16.0}"
GRAFANA_IMAGE="${GRAFANA_IMAGE:-grafana/grafana:12.4.17}"

usage() {
  cat <<'EOF'
Usage: build_offline_bundle.sh [options]

Options:
  --version <ver>       Release version tag for filenames (default: v1.0.0)
  --platform <plat>     Docker target platform, e.g. linux/amd64 or linux/arm64 (default: linux/amd64)
  --ssh-host <host>     Optional remote Docker host reachable via SSH to pull/save images
  --skip-images         Build only the lightweight kit tarball (skip Docker pull/save)
  -h, --help            Show this help message

Environment overrides:
  PYTHON_IMAGE          Default: python:3.12.16-alpine3.25
  PROMETHEUS_IMAGE      Default: prom/prometheus:v3.16.0
  GRAFANA_IMAGE         Default: grafana/grafana:12.4.17
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      VERSION="$2"
      shift 2
      ;;
    --platform)
      PLATFORM="$2"
      shift 2
      ;;
    --ssh-host)
      SSH_HOST="$2"
      shift 2
      ;;
    --skip-images)
      SKIP_IMAGES="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

ARCH="${PLATFORM#linux/}"
DIST_DIR="${REPO_ROOT}/dist"
STAGE_BASE="$(mktemp -d "${TMPDIR:-/tmp}/avi-bundle.XXXXXX")"
trap 'rm -rf "${STAGE_BASE}"' EXIT

GIT_SHA="$(git -C "${REPO_ROOT}" rev-parse --short HEAD 2>/dev/null || echo unknown)"
BUILD_DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

sha256_file() {
  local target="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    (cd "$(dirname "${target}")" && sha256sum "$(basename "${target}")")
  else
    (cd "$(dirname "${target}")" && shasum -a 256 "$(basename "${target}")")
  fi
}

run_docker() {
  if [[ -n "${SSH_HOST}" ]]; then
    ssh "${SSH_HOST}" "$@"
  else
    "$@"
  fi
}

create_tarball() {
  local base_dir="$1"
  local item_name="$2"
  local out_file="$3"
  if command -v xattr >/dev/null 2>&1; then
    xattr -rc "${base_dir}/${item_name}" 2>/dev/null || true
  fi
  if tar --version 2>/dev/null | grep -qi 'bsdtar'; then
    COPYFILE_DISABLE=1 tar --no-xattrs --no-mac-metadata -C "${base_dir}" -czf "${out_file}" "${item_name}"
  else
    tar -C "${base_dir}" -czf "${out_file}" "${item_name}"
  fi
}

write_compose_file() {
  local dest="$1"
  local offline_mode="$2"
  local pull_line=""
  if [[ "${offline_mode}" == "true" ]]; then
    pull_line="    pull_policy: never"
  fi

  cat > "${dest}" <<EOF
# Turnkey Docker Compose stack for VMware Avi Load Balancer observability.
# See START-HERE.md for Offline Quick Start and Existing-Stack Porting instructions.
#
# Quick start:
#   1. (Offline bundle) ./load-images.sh
#   2. ./configure.sh   (or manually edit secrets/avi-exporter.env, certs/, and AVI_CONTROLLER below)
#   3. docker compose up -d
#   4. ./verify.sh

services:
  avi-exporter:
    image: ${PYTHON_IMAGE}
${pull_line}
    container_name: avi-exporter
    restart: unless-stopped
    command: ["python3", "/app/avi_exporter.py"]
    env_file:
      # Holds AVI_USERNAME and AVI_PASSWORD (no quotes around values; chmod 600)
      - ./secrets/avi-exporter.env
    environment:
      # Avi Controller management FQDN or IP (must match CN/SAN in the Controller's TLS certificate)
      - AVI_CONTROLLER=avi-ctrl.corp.example
      # Match your Avi Controller software version (e.g. 30.2.1, 31.2.1, 32.1.4)
      - AVI_API_VERSION=32.1.4
      # Default Avi tenant to query (individual Prometheus jobs can override via ?tenant=<name>)
      - AVI_TENANT=admin
      # Path inside the container to your PEM CA bundle; comment out if using a publicly trusted cert
      - AVI_CA_FILE=/etc/ssl/certs/corp-root-ca.pem
      # In-memory response cache TTL in seconds (reduces Controller API load)
      - AVI_CACHE_TTL=20
    volumes:
      - ./exporters/avi_exporter.py:/app/avi_exporter.py:ro
      # Mount your enterprise Root CA (or pinned self-signed Controller cert); comment out for public CA
      - ./certs/corp-root-ca.pem:/etc/ssl/certs/corp-root-ca.pem:ro
    networks:
      - monitoring
    # Intentionally NOT exposed on host ports — scraped privately by Prometheus only.

  prometheus:
    image: ${PROMETHEUS_IMAGE}
${pull_line}
    container_name: prometheus
    restart: unless-stopped
    command:
      - "--config.file=/etc/prometheus/prometheus.yml"
      - "--storage.tsdb.path=/prometheus"
      - "--storage.tsdb.retention.time=30d"
    volumes:
      - ./prometheus/prometheus-avi.yml:/etc/prometheus/prometheus.yml:ro
      - prometheus_data:/prometheus
    networks:
      - monitoring

  grafana:
    image: ${GRAFANA_IMAGE}
${pull_line}
    container_name: grafana
    restart: unless-stopped
    ports:
      # Change to "127.0.0.1:3000:3000" if placing Grafana behind an HTTPS reverse proxy
      - "3000:3000"
    environment:
      # Change these defaults before exposing Grafana beyond localhost
      - GF_SECURITY_ADMIN_USER=admin
      - GF_SECURITY_ADMIN_PASSWORD=admin
      - GF_USERS_ALLOW_SIGN_UP=false
      # Air-gapped / offline-safe defaults (zero external plugin downloads or phone-home)
      - GF_DATABASE_WAL=true
      - GF_PLUGINS_PREINSTALL_DISABLED=true
      - GF_ANALYTICS_REPORTING_ENABLED=false
      - GF_ANALYTICS_CHECK_FOR_UPDATES=false
      - GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES=false
    volumes:
      - ./grafana/provisioning/datasources:/etc/grafana/provisioning/datasources:ro
      - ./grafana/provisioning/dashboards:/etc/grafana/provisioning/dashboards:ro
      - ./dashboards:/var/lib/grafana/dashboards-avi:ro
      - ./alerting:/etc/grafana/provisioning/alerting:ro
      - grafana_data:/var/lib/grafana
    depends_on:
      - prometheus
    networks:
      - monitoring

networks:
  monitoring:
    driver: bridge

volumes:
  prometheus_data:
  grafana_data:
EOF
  # Clean blank lines left when pull_line is empty
  if [[ "${offline_mode}" != "true" ]]; then
    python3 - "${dest}" <<'PYEOF'
import sys, pathlib
p = pathlib.Path(sys.argv[1])
lines = [ln for ln in p.read_text().splitlines() if ln != ""]
# Restore intentional section breaks before top-level and service keys
out = []
for i, ln in enumerate(lines):
    if i > 0 and (ln.startswith(("services:", "networks:", "volumes:", "  prometheus:", "  grafana:"))):
        out.append("")
    out.append(ln)
p.write_text("\n".join(out) + "\n")
PYEOF
  fi
}

write_load_images_script() {
  local dest="$1"
  cat > "${dest}" <<EOF
#!/usr/bin/env bash
# Loads pre-packaged offline Docker images for VMware Avi Prometheus & Grafana monitoring.
set -euo pipefail

SCRIPT_DIR="\$(cd "\$(dirname "\${BASH_SOURCE[0]}")" && pwd)"
IMAGE_TAR="\${SCRIPT_DIR}/images/avi-monitoring-images-${ARCH}.tar"
SUMS_FILE="\${SCRIPT_DIR}/images/SHA256SUMS"

if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: docker CLI not found. Install Docker Engine and Docker Compose v2 first." >&2
  exit 1
fi

if [[ ! -f "\${IMAGE_TAR}" ]]; then
  echo "ERROR: Image archive not found at \${IMAGE_TAR}" >&2
  exit 1
fi

if [[ -f "\${SUMS_FILE}" ]]; then
  echo "==> Verifying image archive checksum..."
  if command -v sha256sum >/dev/null 2>&1; then
    (cd "\${SCRIPT_DIR}/images" && sha256sum -c SHA256SUMS)
  elif command -v shasum >/dev/null 2>&1; then
    (cd "\${SCRIPT_DIR}/images" && shasum -a 256 -c SHA256SUMS)
  fi
fi

echo "==> Loading offline Docker images from \$(basename "\${IMAGE_TAR}")..."
docker load -i "\${IMAGE_TAR}"

echo "==> Verifying expected images are present locally..."
for img in "${PYTHON_IMAGE}" "${PROMETHEUS_IMAGE}" "${GRAFANA_IMAGE}"; do
  if docker image inspect "\${img}" >/dev/null 2>&1; then
    echo "  [OK] \${img}"
  else
    echo "  [MISSING] \${img}" >&2
    exit 1
  fi
done

echo ""
echo "All offline images loaded successfully."
echo "Next step: run ./configure.sh (or follow START-HERE.md) and then 'docker compose up -d'."
EOF
  chmod +x "${dest}"
}

write_configure_script() {
  local dest="$1"
  cat > "${dest}" <<'EOF'
#!/usr/bin/env bash
# Interactive setup helper for the VMware Avi Load Balancer Observability Kit.
# Creates secrets/avi-exporter.env, sets up TLS CA in certs/corp-root-ca.pem,
# and updates docker-compose.yml and prometheus/prometheus-avi.yml.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

echo "======================================================================"
echo " VMware Avi Load Balancer Observability Kit — Interactive Setup"
echo "======================================================================"
echo ""

read -r -p "1. Avi Controller FQDN or IP [avi-ctrl.corp.example]: " AVI_CONTROLLER
AVI_CONTROLLER="${AVI_CONTROLLER:-avi-ctrl.corp.example}"

read -r -p "2. Avi Controller software version (e.g. 30.2.1, 31.2.1, 32.1.4) [32.1.4]: " AVI_API_VERSION
AVI_API_VERSION="${AVI_API_VERSION:-32.1.4}"

read -r -p "3. Default Avi tenant [admin]: " AVI_TENANT
AVI_TENANT="${AVI_TENANT:-admin}"

read -r -p "4. Friendly cluster label for Grafana dropdown [avi-prod-west]: " CLUSTER_LABEL
CLUSTER_LABEL="${CLUSTER_LABEL:-avi-prod-west}"

echo ""
echo "5. Read-only Avi Controller credentials (Role: System-Read-Access)"
read -r -p "   AVI_USERNAME [prometheus-ro]: " AVI_USERNAME
AVI_USERNAME="${AVI_USERNAME:-prometheus-ro}"

while true; do
  read -r -s -p "   AVI_PASSWORD (input hidden): " AVI_PASSWORD
  echo ""
  if [[ -n "${AVI_PASSWORD}" ]]; then
    break
  fi
  echo "   Password cannot be empty. Please try again."
done

echo ""
echo "6. Avi Controller TLS Certificate Verification:"
echo "   [1] Enterprise / Internal Root CA PEM file (recommended for production)"
echo "   [2] Export & pin Avi Controller's current self-signed certificate (lab / PoC)"
echo "   [3] Publicly trusted CA (DigiCert, Sectigo, Let's Encrypt — use container OS trust store)"
read -r -p "   Choose [1/2/3] (default 1): " TLS_CHOICE
TLS_CHOICE="${TLS_CHOICE:-1}"

mkdir -p secrets certs

USE_CUSTOM_CA="true"
case "${TLS_CHOICE}" in
  1)
    read -r -p "   Path to your PEM Root/Intermediate CA file: " CA_SOURCE
    if [[ ! -f "${CA_SOURCE}" ]]; then
      echo "ERROR: File not found: ${CA_SOURCE}" >&2
      exit 1
    fi
    cp "${CA_SOURCE}" certs/corp-root-ca.pem
    chmod 644 certs/corp-root-ca.pem
    echo "   Copied CA bundle to certs/corp-root-ca.pem"
    ;;
  2)
    if ! command -v openssl >/dev/null 2>&1; then
      echo "ERROR: openssl is required to export the Controller certificate automatically." >&2
      exit 1
    fi
    HOST_PORT="${AVI_CONTROLLER}"
    if [[ "${HOST_PORT}" != *:* ]]; then
      HOST_PORT="${HOST_PORT}:443"
    fi
    echo "   Fetching portal certificate from ${HOST_PORT}..."
    openssl s_client -showcerts -connect "${HOST_PORT}" </dev/null 2>/dev/null \
      | openssl x509 -outform PEM > certs/corp-root-ca.pem
    if [[ ! -s certs/corp-root-ca.pem ]]; then
      echo "ERROR: Failed to export certificate from ${HOST_PORT}. Check network reachability." >&2
      exit 1
    fi
    chmod 644 certs/corp-root-ca.pem
    echo "   Pinned Controller certificate to certs/corp-root-ca.pem"
    ;;
  3)
    USE_CUSTOM_CA="false"
    echo "   Using container OS trust store (custom CA mount will be disabled)."
    ;;
  *)
    echo "ERROR: Invalid choice '${TLS_CHOICE}'. Expected 1, 2, or 3." >&2
    exit 1
    ;;
esac

echo ""
read -r -s -p "7. Grafana admin password (leave blank to keep 'admin'): " GRAFANA_PASS
echo ""
GRAFANA_PASS="${GRAFANA_PASS:-admin}"

# Write secrets file safely (no quotes around values!)
umask 077
cat > secrets/avi-exporter.env <<ENVEOF
AVI_USERNAME=${AVI_USERNAME}
AVI_PASSWORD=${AVI_PASSWORD}
ENVEOF
chmod 600 secrets/avi-exporter.env

# Update docker-compose.yml and prometheus/prometheus-avi.yml cleanly with python3 (or sed fallback)
if command -v python3 >/dev/null 2>&1; then
  AVI_CONTROLLER="${AVI_CONTROLLER}" \
  AVI_API_VERSION="${AVI_API_VERSION}" \
  AVI_TENANT="${AVI_TENANT}" \
  CLUSTER_LABEL="${CLUSTER_LABEL}" \
  GRAFANA_PASS="${GRAFANA_PASS}" \
  USE_CUSTOM_CA="${USE_CUSTOM_CA}" \
  python3 - <<'PYEOF'
import os, re, pathlib

ctrl = os.environ["AVI_CONTROLLER"]
ver = os.environ["AVI_API_VERSION"]
tenant = os.environ["AVI_TENANT"]
cluster = os.environ["CLUSTER_LABEL"]
gpass = os.environ["GRAFANA_PASS"]
use_ca = os.environ["USE_CUSTOM_CA"] == "true"

dc = pathlib.Path("docker-compose.yml")
text = dc.read_text()
text = re.sub(r"^(\s*-\s*AVI_CONTROLLER=).*$", lambda m: m.group(1) + ctrl, text, flags=re.M)
text = re.sub(r"^(\s*-\s*AVI_API_VERSION=).*$", lambda m: m.group(1) + ver, text, flags=re.M)
text = re.sub(r"^(\s*-\s*AVI_TENANT=).*$", lambda m: m.group(1) + tenant, text, flags=re.M)
text = re.sub(r"^(\s*-\s*GF_SECURITY_ADMIN_PASSWORD=).*$", lambda m: m.group(1) + gpass, text, flags=re.M)

if use_ca:
    text = re.sub(r"^(\s*)#\s*(-\s*AVI_CA_FILE=/etc/ssl/certs/corp-root-ca\.pem)$", r"\1\2", text, flags=re.M)
    text = re.sub(r"^(\s*)#\s*(-\s*\./certs/corp-root-ca\.pem:/etc/ssl/certs/corp-root-ca\.pem:ro)$", r"\1\2", text, flags=re.M)
else:
    text = re.sub(r"^(\s*)(-\s*AVI_CA_FILE=/etc/ssl/certs/corp-root-ca\.pem)$", r"\1# \2", text, flags=re.M)
    text = re.sub(r"^(\s*)(-\s*\./certs/corp-root-ca\.pem:/etc/ssl/certs/corp-root-ca\.pem:ro)$", r"\1# \2", text, flags=re.M)
dc.write_text(text)

prom = pathlib.Path("prometheus/prometheus-avi.yml")
ptext = prom.read_text()
ptext = re.sub(r"^(\s*replacement:\s*)'[^']*'$", lambda m: f"{m.group(1)}'{cluster}'", ptext, flags=re.M)
ptext = re.sub(r"^(\s*tenant:\s*)\['[^']*'\]$", lambda m: f"{m.group(1)}['{tenant}']", ptext, flags=re.M)
prom.write_text(ptext)
PYEOF
else
  echo "WARNING: python3 not found on host; please manually verify docker-compose.yml and prometheus/prometheus-avi.yml." >&2
fi

if [[ "${USE_CUSTOM_CA}" == "true" ]] && command -v openssl >/dev/null 2>&1; then
  HOST_PORT="${AVI_CONTROLLER}"
  [[ "${HOST_PORT}" == *:* ]] || HOST_PORT="${HOST_PORT}:443"
  echo ""
  echo "==> Testing TLS trust against ${HOST_PORT}..."
  if openssl s_client -connect "${HOST_PORT}" -CAfile certs/corp-root-ca.pem -verify_return_error </dev/null >/dev/null 2>&1; then
    echo "    [OK] TLS certificate chain verified cleanly."
  else
    echo "    [WARN] openssl verification failed against ${HOST_PORT}. Confirm reachability and SAN match before starting."
  fi
fi

echo ""
echo "Configuration complete!"
echo "  - Credentials saved to: secrets/avi-exporter.env (chmod 600)"
echo "  - Updated:              docker-compose.yml & prometheus/prometheus-avi.yml"
echo ""
echo "Next steps:"
echo "  1. docker compose up -d"
echo "  2. Wait ~60 seconds, then run: ./verify.sh"
echo "  3. Open Grafana at http://<this-host>:3000"
EOF
  chmod +x "${dest}"
}

write_verify_script() {
  local dest="$1"
  cat > "${dest}" <<'EOF'
#!/usr/bin/env bash
# Verifies end-to-end health of the Avi Prometheus & Grafana Docker Compose stack.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

echo "==> 1. Container status"
docker compose ps

echo ""
echo "==> 2. avi-exporter liveness (/healthz)"
HEALTH="$(docker compose exec -T avi-exporter wget -qO- http://127.0.0.1:9103/healthz || true)"
if [[ "${HEALTH}" == "ok" ]]; then
  echo "  [OK] avi-exporter /healthz returned: ${HEALTH}"
else
  echo "  [FAIL] avi-exporter /healthz returned: ${HEALTH:-<empty>}" >&2
  exit 1
fi

echo ""
echo "==> 3. Live Avi Controller scrape test (/metrics/inventory)"
TENANT="$(grep -E 'AVI_TENANT=' docker-compose.yml | head -n1 | sed 's/.*AVI_TENANT=//')"
TENANT="${TENANT:-admin}"
if INV_OUT="$(docker compose exec -T avi-exporter wget -qO- "http://127.0.0.1:9103/metrics/inventory?tenant=${TENANT}" 2>&1)"; then
  echo "  [OK] Live Avi scrape succeeded (showing first 8 metric lines):"
  printf '%s\n' "${INV_OUT}" | grep -v '^#' | head -n 8 | sed 's/^/       /'
else
  echo "  [FAIL] Live Avi scrape failed. Check 'docker compose logs avi-exporter':" >&2
  echo "${INV_OUT}" >&2
fi

echo ""
echo "==> 4. Prometheus scrape targets (6 Avi jobs)"
docker compose exec -T avi-exporter python3 - <<'PYEOF' || echo "  [FAIL] Could not query Prometheus /api/v1/targets" >&2
import json, urllib.request
data = json.loads(urllib.request.urlopen("http://prometheus:9090/api/v1/targets", timeout=10).read())
targets = [t for t in data["data"]["activeTargets"] if t.get("labels", {}).get("job", "").startswith("avi_")]
if not targets:
    raise SystemExit("  [FAIL] No avi_* scrape targets found in Prometheus")
for t in sorted(targets, key=lambda x: x["labels"]["job"]):
    job = t["labels"]["job"]
    health = t.get("health", "unknown")
    err = t.get("lastError") or ""
    suffix = f"  error={err}" if err else ""
    print(f"  {job:<32} health={health}{suffix}")
PYEOF

echo ""
echo "==> 5. Grafana health"
GHEALTH="$(docker compose exec -T grafana sh -c 'if command -v wget >/dev/null 2>&1; then wget -qO- http://127.0.0.1:3000/api/health; else curl -sf http://127.0.0.1:3000/api/health; fi' || true)"
if [[ -n "${GHEALTH}" ]]; then
  echo "  [OK] ${GHEALTH}"
else
  echo "  [FAIL] Could not reach Grafana /api/health" >&2
  exit 1
fi
EOF
  chmod +x "${dest}"
}

populate_common_files() {
  local target_dir="$1"
  mkdir -p \
    "${target_dir}/exporters" \
    "${target_dir}/prometheus" \
    "${target_dir}/dashboards" \
    "${target_dir}/alerting" \
    "${target_dir}/grafana/provisioning/dashboards" \
    "${target_dir}/grafana/provisioning/datasources" \
    "${target_dir}/k8s" \
    "${target_dir}/scripts" \
    "${target_dir}/docs"

  cp "${REPO_ROOT}/docs/CUSTOMER-GUIDE.md" "${target_dir}/START-HERE.md"
  cp "${REPO_ROOT}/README.md" "${target_dir}/README.md"
  cp "${REPO_ROOT}/LICENSE" "${target_dir}/LICENSE"
  cp "${REPO_ROOT}/.env.example" "${target_dir}/.env.example"
  cp "${REPO_ROOT}/exporters/avi_exporter.py" "${target_dir}/exporters/"
  cp "${REPO_ROOT}/exporters/test_avi_exporter.py" "${target_dir}/exporters/"
  cp "${REPO_ROOT}/prometheus/prometheus-avi.yml" "${target_dir}/prometheus/"
  cp "${REPO_ROOT}/dashboards/"*.json "${target_dir}/dashboards/"
  cp "${REPO_ROOT}/alerting/avi-alert-rules.yml" "${target_dir}/alerting/"
  cp "${REPO_ROOT}/grafana/provisioning/dashboards/"*.yml "${target_dir}/grafana/provisioning/dashboards/"
  cp "${REPO_ROOT}/grafana/provisioning/datasources/"*.yml "${target_dir}/grafana/provisioning/datasources/"
  cp "${REPO_ROOT}/k8s/avi-exporter.yaml" "${target_dir}/k8s/"
  cp "${REPO_ROOT}/scripts/build_avi_dashboards.py" "${target_dir}/scripts/"
  cp "${REPO_ROOT}/docs/VMware-Avi-Load-Balancer-Prometheus-Grafana-Architecture-Guide.pdf" "${target_dir}/docs/"

  write_configure_script "${target_dir}/configure.sh"
  write_verify_script "${target_dir}/verify.sh"
}

mkdir -p "${DIST_DIR}"

# -----------------------------------------------------------------------------
# 1. Lightweight Source + PDF Kit Tarball
# -----------------------------------------------------------------------------
KIT_NAME="avi-monitoring-kit-${VERSION}"
KIT_STAGE="${STAGE_BASE}/${KIT_NAME}"
KIT_TARBALL="${DIST_DIR}/${KIT_NAME}.tar.gz"

echo "==> Staging lightweight kit: ${KIT_NAME}"
populate_common_files "${KIT_STAGE}"
write_compose_file "${KIT_STAGE}/docker-compose.yml" "false"

create_tarball "${STAGE_BASE}" "${KIT_NAME}" "${KIT_TARBALL}"
echo "    Built: ${KIT_TARBALL} ($(du -h "${KIT_TARBALL}" | awk '{print $1}'))"

# -----------------------------------------------------------------------------
# 2. Full Offline Self-Contained Docker Bundle Tarball
# -----------------------------------------------------------------------------
if [[ "${SKIP_IMAGES}" != "true" ]]; then
  OFFLINE_NAME="avi-monitoring-offline-${ARCH}-${VERSION}"
  OFFLINE_STAGE="${STAGE_BASE}/${OFFLINE_NAME}"
  OFFLINE_TARBALL="${DIST_DIR}/${OFFLINE_NAME}.tar.gz"
  IMAGE_TAR="${OFFLINE_STAGE}/images/avi-monitoring-images-${ARCH}.tar"

  echo "==> Staging offline bundle: ${OFFLINE_NAME} (platform: ${PLATFORM})"
  populate_common_files "${OFFLINE_STAGE}"
  write_compose_file "${OFFLINE_STAGE}/docker-compose.yml" "true"
  write_load_images_script "${OFFLINE_STAGE}/load-images.sh"
  mkdir -p "${OFFLINE_STAGE}/images"

  echo "==> Pulling pinned ${PLATFORM} images${SSH_HOST:+ on ${SSH_HOST}}..."
  for img in "${PYTHON_IMAGE}" "${PROMETHEUS_IMAGE}" "${GRAFANA_IMAGE}"; do
    echo "    docker pull --platform ${PLATFORM} ${img}"
    run_docker docker pull --platform "${PLATFORM}" "${img}"
  done

  echo "==> Saving images to $(basename "${IMAGE_TAR}")..."
  if [[ -n "${SSH_HOST}" ]]; then
    ssh "${SSH_HOST}" "docker save '${PYTHON_IMAGE}' '${PROMETHEUS_IMAGE}' '${GRAFANA_IMAGE}'" > "${IMAGE_TAR}"
  else
    docker save -o "${IMAGE_TAR}" "${PYTHON_IMAGE}" "${PROMETHEUS_IMAGE}" "${GRAFANA_IMAGE}"
  fi

  sha256_file "${IMAGE_TAR}" > "${OFFLINE_STAGE}/images/SHA256SUMS"

  {
    echo "Bundle:      ${OFFLINE_NAME}"
    echo "Built (UTC): ${BUILD_DATE}"
    echo "Repo Commit: ${GIT_SHA}"
    echo "Platform:    ${PLATFORM}"
    echo "Images:"
    for img in "${PYTHON_IMAGE}" "${PROMETHEUS_IMAGE}" "${GRAFANA_IMAGE}"; do
      digest="$(run_docker docker image inspect --format '{{index .RepoDigests 0}}' "${img}" 2>/dev/null || echo 'local')"
      echo "  - ${img} (${digest})"
    done
  } > "${OFFLINE_STAGE}/images/MANIFEST.txt"

  echo "==> Compressing full offline bundle..."
  create_tarball "${STAGE_BASE}" "${OFFLINE_NAME}" "${OFFLINE_TARBALL}"
  echo "    Built: ${OFFLINE_TARBALL} ($(du -h "${OFFLINE_TARBALL}" | awk '{print $1}'))"
fi

# -----------------------------------------------------------------------------
# 3. Checksums for dist/
# -----------------------------------------------------------------------------
SUMS_OUT="${DIST_DIR}/SHA256SUMS.txt"
: > "${SUMS_OUT}"
for f in "${DIST_DIR}"/*.tar.gz; do
  [[ -f "${f}" ]] && sha256_file "${f}" >> "${SUMS_OUT}"
done

echo ""
echo "==> Deliverables in ${DIST_DIR}:"
ls -lh "${DIST_DIR}"
echo ""
cat "${SUMS_OUT}"
