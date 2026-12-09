#!/usr/bin/env bash
# ==============================================================================
# Goose Industrial Solutions - Raspberry Pi 5 + AI HAT+ (Hailo-8L) Installer
# Client: Milma Kottayam Dairy | Crate & Pouch Counting System
# ==============================================================================
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_USER="$(whoami)"
SERVICE_NAME="milma-vision"
ETH_IP="169.254.1.10/16"

echo "================================================================"
echo "  Milma Kottayam Vision AI - Raspberry Pi 5 + Hailo-8L Setup"
echo "  User: ${APP_USER} | Directory: ${APP_DIR}"
echo "================================================================"

# 1. Update OS & Install System Dependencies
echo ""
echo "[1/6] Updating system packages & installing dependencies..."
sudo apt-get update
sudo apt-get install -y \
    git \
    python3-venv \
    python3-pip \
    python3-dev \
    libgl1 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender1 \
    network-manager \
    ethtool

# 2. Enable PCIe Gen 2 (official stable spec) in /boot/firmware/config.txt for Hailo-8L AI HAT+
echo ""
echo "[2/6] Configuring PCIe Gen 2 (24/7 industrial stability) for Raspberry Pi AI HAT+..."
BOOT_CFG="/boot/firmware/config.txt"
if [ -f "$BOOT_CFG" ]; then
    sudo sed -i 's/^dtparam=pciex1_gen=3$/dtparam=pciex1_gen=2/' "$BOOT_CFG"
    if ! grep -q "^dtparam=pciex1$" "$BOOT_CFG"; then
        echo "dtparam=pciex1" | sudo tee -a "$BOOT_CFG" >/dev/null
    fi
    if ! grep -q "^dtparam=pciex1_gen=2$" "$BOOT_CFG"; then
        echo "dtparam=pciex1_gen=2" | sudo tee -a "$BOOT_CFG" >/dev/null
    fi
    echo "✓ PCIe Gen 2 enabled in $BOOT_CFG (takes effect after reboot)."
else
    echo "⚠ $BOOT_CFG not found; skipping PCIe config."
fi

# 3. Install Hailo-8L Drivers & Runtime (hailo-all)
echo ""
echo "[3/6] Installing Raspberry Pi Hailo AI HAT+ drivers (hailo-all)..."
sudo apt-get install -y hailo-all || echo "⚠ hailo-all install warning; verify after reboot."

# 4. Tune Linux Kernel UDP Buffers & Configure eth0 Static IP for Baumer GigE
echo ""
echo "[4/6] Tuning GigE Vision UDP buffers and eth0 static IP (${ETH_IP})..."
sudo tee /etc/sysctl.d/99-gige-vision.conf >/dev/null <<'EOF'
# Increase UDP receive buffers for Baumer VCXG.2-32C GigE Vision streaming
net.core.rmem_max=33554432
net.core.rmem_default=16777216
net.core.wmem_max=16777216
net.core.netdev_max_backlog=10000
EOF
sudo sysctl --system >/dev/null || true

if command -v nmcli >/dev/null 2>&1; then
    CONN_NAME="baumer-gige"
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
    sudo nmcli connection up "$CONN_NAME" || echo "ℹ eth0 link will activate automatically when Baumer camera is plugged in."
    echo "✓ Configured eth0 static IP: ${ETH_IP} (Wi-Fi remains default internet route)."
else
    echo "⚠ nmcli not available; configure eth0 manually to ${ETH_IP}."
fi

# 5. Create Python Virtual Environment (with system-site-packages for HailoRT)
echo ""
echo "[5/6] Setting up Python virtual environment & packages..."
cd "$APP_DIR"
if [ ! -d "venv" ]; then
    python3 -m venv --system-site-packages venv
fi
# shellcheck disable=SC1091
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt onnxruntime

# 6. Create & Enable systemd Production Auto-Start Service
echo ""
echo "[6/6] Installing systemd auto-start service (${SERVICE_NAME}.service)..."
sudo tee "/etc/systemd/system/${SERVICE_NAME}.service" >/dev/null <<EOF
[Unit]
Description=Goose Vision AI - Milma Kottayam Crate & Pouch Counter
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${APP_USER}
WorkingDirectory=${APP_DIR}
Environment="PYTHONUNBUFFERED=1"
Environment="PORT=5050"
Environment="CAMERA_SOURCE=baumer"
ExecStart=${APP_DIR}/venv/bin/python ${APP_DIR}/app.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "${SERVICE_NAME}.service"

echo ""
echo "================================================================"
echo "  ✓ Setup complete!"
echo "  Next steps:"
echo "    1. Reboot the Raspberry Pi 5 to activate PCIe Gen 3 & Hailo:"
echo "         sudo reboot"
echo "    2. After reboot, verify the Hailo-8L 13 TOPS chip:"
echo "         hailortcli fw-control identify"
echo "    3. Check the running vision service:"
echo "         sudo systemctl status ${SERVICE_NAME}"
echo "    4. Open the dashboard in any browser on the network:"
echo "         http://$(hostname).local:5050"
echo "================================================================"

