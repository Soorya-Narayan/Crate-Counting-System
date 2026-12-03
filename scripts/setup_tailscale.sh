#!/usr/bin/env bash
# ==============================================================================
# Goose Industrial Solutions - Repeatable Tailscale Remote-Access Setup
# Client: Milma Kottayam Dairy | Vision AI Appliance (Raspberry Pi 5)
#
# Idempotent and safe to re-run. Never advertises subnet routes, never enables
# exit-node / Funnel / Serve, and never exposes the isolated Baumer GigE camera
# link-local network (169.254.0.0/16) through Tailscale.
#
# Auth key MUST be supplied via the TS_AUTHKEY environment variable or entered
# interactively at the hidden prompt — NEVER passed as a CLI argument.
# ==============================================================================
set -euo pipefail

readonly TS_HOSTNAME="milma-vision-kottayam"
readonly TS_TAG="tag:milma-pi"
readonly SERVICE_NAME="milma-vision.service"
readonly CAMERA_IP="169.254.123.85"
readonly CAMERA_SUBNET="169.254.0.0/16"
readonly DASHBOARD_PORT="5050"

CAM_IFACE=""

usage() {
    cat <<EOF
Usage: sudo [TS_AUTHKEY=tskey-auth-...] $0 [OPTIONS]

Options:
  --cam-iface <iface>   Camera Ethernet interface (auto-detected from ${CAMERA_SUBNET}, default: eth0)
  -h, --help            Show this help message

Notes:
  - Do NOT pass Tailscale auth keys as command-line arguments.
  - Export TS_AUTHKEY in the environment (or run with sudo -E / inline env) or
    enter it at the hidden interactive prompt.
EOF
}

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --auth-key|--auth-key=*|--authkey|--authkey=*|-k)
                echo "ERROR: Passing a Tailscale auth key as a command-line argument is forbidden (it leaks into shell history)." >&2
                echo "Set the TS_AUTHKEY environment variable or omit it to enter the key interactively." >&2
                exit 1
                ;;
            --cam-iface)
                if [[ $# -lt 2 || -z "$2" ]]; then
                    echo "ERROR: --cam-iface requires an interface name (e.g. eth0)." >&2
                    exit 1
                fi
                CAM_IFACE="$2"
                shift 2
                ;;
            -h|--help)
                usage
                exit 0
                ;;
            *)
                echo "ERROR: Unknown argument: $1" >&2
                usage >&2
                exit 1
                ;;
        esac
    done
}

check_environment() {
    local arch
    arch="$(uname -m)"
    if [[ "$arch" != "aarch64" ]]; then
        echo "ERROR: This script must run on a 64-bit Raspberry Pi (aarch64); detected '${arch}'." >&2
        exit 1
    fi
    if [[ ! -f /etc/debian_version ]]; then
        echo "ERROR: Expected a Debian-based OS (Raspberry Pi OS 64-bit); /etc/debian_version not found." >&2
        exit 1
    fi
    if [[ "${EUID}" -ne 0 ]]; then
        echo "ERROR: Please run this script with sudo (e.g. sudo TS_AUTHKEY=... $0)." >&2
        exit 1
    fi
}

detect_camera_interface() {
    if [[ -n "$CAM_IFACE" ]]; then
        return
    fi
    local detected=""
    detected="$(ip -o -4 route show "${CAMERA_SUBNET}" 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}' || true)"
    if [[ -n "$detected" ]]; then
        CAM_IFACE="$detected"
    else
        CAM_IFACE="eth0"
    fi
}

get_camera_route() {
    ip -4 route show "${CAMERA_SUBNET}" 2>/dev/null | sort || true
}

install_tailscale_if_needed() {
    if command -v tailscale >/dev/null 2>&1; then
        echo "[1/4] Tailscale already installed ($(tailscale version | head -n 1))."
    else
        echo "[1/4] Installing Tailscale from official repository (https://tailscale.com/install.sh)..."
        curl -fsSL https://tailscale.com/install.sh | sh
    fi

    echo "[2/4] Enabling and starting tailscaled..."
    systemctl enable --now tailscaled
}

get_backend_state() {
    tailscale status --json 2>/dev/null | python3 -c '
import json, sys
try:
    print(json.load(sys.stdin).get("BackendState", ""))
except Exception:
    print("")
' 2>/dev/null || true
}

bring_up_tailscale() {
    echo "[3/4] Configuring Tailscale (${TS_HOSTNAME}, ${TS_TAG}, SSH enabled, routes/DNS disabled)..."
    local current_state auth_key=""
    current_state="$(get_backend_state)"

    local -a ts_args=(
        up
        --ssh
        "--hostname=${TS_HOSTNAME}"
        "--advertise-tags=${TS_TAG}"
        --accept-routes=false
        --accept-dns=false
    )

    if [[ -n "${TS_AUTHKEY:-}" ]]; then
        auth_key="${TS_AUTHKEY}"
    elif [[ "$current_state" != "Running" ]]; then
        if [[ ! -t 0 ]]; then
            echo "ERROR: Tailscale needs authentication and stdin is not interactive." >&2
            echo "Provide TS_AUTHKEY via environment variable and re-run." >&2
            exit 1
        fi
        printf "Enter Tailscale auth key (input hidden, leave blank only if already authenticated): "
        read -r -s auth_key
        echo ""
        if [[ -z "$auth_key" ]]; then
            echo "ERROR: Auth key is required when Tailscale is not yet Running (state='${current_state:-unknown}')." >&2
            exit 1
        fi
    fi

    if [[ -n "$auth_key" ]]; then
        tailscale "${ts_args[@]}" "--auth-key=${auth_key}"
        unset auth_key
    else
        echo "Tailscale is already Running; re-applying hardened flags without a new auth key..."
        tailscale "${ts_args[@]}"
    fi
}

print_tailscale_summary() {
    local ts_ip dns_name
    ts_ip="$(tailscale ip -4 2>/dev/null | head -n 1 || echo "unavailable")"
    dns_name="$(tailscale status --json 2>/dev/null | python3 -c '
import json, sys
try:
    name = json.load(sys.stdin).get("Self", {}).get("DNSName", "")
    print(name.rstrip("."))
except Exception:
    print("")
' 2>/dev/null || true)"
    if [[ -z "$dns_name" ]]; then
        dns_name="${TS_HOSTNAME}"
    fi

    echo ""
    echo "================================================================"
    echo "  Tailscale Remote Access Active"
    echo "  Tailscale IPv4 : ${ts_ip}"
    echo "  MagicDNS Name  : ${dns_name}"
    echo "  Dashboard URL  : http://${TS_HOSTNAME}:${DASHBOARD_PORT}"
    echo "================================================================"
    echo ""
    echo "--- tailscale status ---"
    tailscale status || true
    echo ""
}

verify_camera_and_service() {
    local before_route="$1"
    local after_route
    after_route="$(get_camera_route)"

    echo "[4/4] Verifying Baumer GigE camera link & ${SERVICE_NAME}..."
    if [[ "$before_route" != "$after_route" ]]; then
        echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!" >&2
        echo "WARNING: Link-local camera route (${CAMERA_SUBNET}) CHANGED!" >&2
        echo "  BEFORE: ${before_route:-<none>}" >&2
        echo "  AFTER : ${after_route:-<none>}" >&2
        echo "Inspect 'ip route' and run enable_baumer_eth0.sh if needed." >&2
        echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!" >&2
    else
        echo "OK: Link-local camera route (${CAMERA_SUBNET} on ${CAM_IFACE}) is unchanged."
    fi

    if ping -c 3 -W 1 -I "${CAM_IFACE}" "${CAMERA_IP}" >/dev/null 2>&1; then
        echo "OK: Baumer camera (${CAMERA_IP}) responded to ping on ${CAM_IFACE}."
    else
        echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!" >&2
        echo "WARNING: Could not ping Baumer camera (${CAMERA_IP}) via ${CAM_IFACE}!" >&2
        echo "Verify camera power, Ethernet cable, and 'ip route show ${CAMERA_SUBNET}'." >&2
        echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!" >&2
    fi

    local svc_state
    svc_state="$(systemctl is-active "${SERVICE_NAME}" 2>/dev/null || true)"
    echo "Vision service (${SERVICE_NAME}): ${svc_state:-unknown} (left untouched)"
}

main() {
    parse_args "$@"
    check_environment
    detect_camera_interface

    local before_route
    before_route="$(get_camera_route)"

    install_tailscale_if_needed
    bring_up_tailscale
    print_tailscale_summary
    verify_camera_and_service "$before_route"
}

main "$@"
