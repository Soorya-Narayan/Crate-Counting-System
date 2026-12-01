#!/usr/bin/env bash
# ==============================================================================
# Configure Raspberry Pi 5 eth0 for Direct Baumer VCXG.2-32C GigE Camera Link
# Run this script once the router Ethernet cable is unplugged and the Baumer
# camera is plugged directly into the Raspberry Pi 5's Ethernet port (eth0).
# Wi-Fi (wlan0) stays active as the default network/dashboard route.
# ==============================================================================
set -euo pipefail

ETH_IP="169.254.1.10/16"
CONN_NAME="baumer-gige"

echo "=== Tuning Linux UDP buffers for GigE Vision (32 MB) ==="
sudo tee /etc/sysctl.d/99-gige-vision.conf >/dev/null <<'EOF'
net.core.rmem_max=33554432
net.core.rmem_default=16777216
net.core.wmem_max=16777216
net.core.netdev_max_backlog=10000
EOF
sudo sysctl --system >/dev/null || true

echo "=== Configuring eth0 static IP (${ETH_IP}) via NetworkManager ==="
if nmcli -t -f NAME connection show | grep -qx "$CONN_NAME"; then
    sudo nmcli connection modify "$CONN_NAME" \
        ipv4.method manual \
        ipv4.addresses "$ETH_IP" \
        ipv4.never-default yes \
        connection.autoconnect yes \
        connection.autoconnect-priority 10
else
    sudo nmcli connection add type ethernet ifname eth0 con-name "$CONN_NAME" \
        ipv4.method manual \
        ipv4.addresses "$ETH_IP" \
        ipv4.never-default yes \
        connection.autoconnect yes \
        connection.autoconnect-priority 10
fi

sudo nmcli connection up "$CONN_NAME" || echo "ℹ eth0 link will activate automatically when the Baumer camera is plugged in."
echo "✓ Done! Baumer GigE Ethernet ready on eth0 (${ETH_IP})."
echo "  Wi-Fi (wlan0) remains connected for dashboard & SSH access."
