# Remote Access Guide — Vision AI Appliance (Milma Kottayam Dairy)

## For Milma IT: What Tailscale Is

Tailscale creates a private, end-to-end encrypted, outbound-only WireGuard connection from this single Raspberry Pi 5 Vision appliance so authorised Goose Industrial Solutions engineers can view the dashboard (`:5050`) and perform maintenance without opening any inbound ports or firewall rules on the Milma network. It does not route traffic to the plant LAN or the isolated Baumer camera port (`169.254.0.0/16`), and it can be switched off immediately at any time by running `sudo tailscale down` on the device or removing the device in the Tailscale admin console.

---

## One-Time Setup in the Tailscale Admin Console (Goose Engineering)

Perform these three steps once at [https://login.tailscale.com/admin](https://login.tailscale.com/admin) before running `scripts/setup_tailscale.sh` on the Pi:

### 1. Apply the Locked-Down ACL Policy

Open **Access Controls** and paste the policy below (replace `engineer@gooseindustrial.example` with your actual Tailscale login email):

```json
{
  "groups": {
    "group:goose-engineers": [
      "engineer@gooseindustrial.example"
    ]
  },
  "tagOwners": {
    "tag:milma-pi": [
      "group:goose-engineers"
    ]
  },
  "acls": [
    {
      "action": "accept",
      "src": [
        "group:goose-engineers"
      ],
      "dst": [
        "tag:milma-pi:22,5050"
      ]
    }
  ],
  "ssh": [
    {
      "action": "accept",
      "src": [
        "group:goose-engineers"
      ],
      "dst": [
        "tag:milma-pi"
      ],
      "users": [
        "milma_kottayam"
      ]
    }
  ]
}
```

What this enforces:
- **Inbound:** Only `group:goose-engineers` can reach `tag:milma-pi`, and strictly on TCP ports `22` (SSH) and `5050` (Vision dashboard, which is also protected by the supervisor PIN).
- **Tailscale SSH:** Only `group:goose-engineers` can SSH into `tag:milma-pi`, and only as the service user `milma_kottayam` (not `root`).
- **Outbound isolation:** There is no rule with `"src": ["tag:milma-pi"]`, so the Pi cannot initiate connections to any other device on your tailnet.
- **Camera isolation:** The Pi never advertises subnet routes (`--accept-routes=false`, no `--advertise-routes`), so the Baumer GigE link (`169.254.0.0/16`) is never reachable over Tailscale.

### 2. Generate a Single-Use Tagged Auth Key

1. Go to **Settings → Keys → Generate auth key**.
2. Configure the key as:
   - **Description:** `milma-vision-kottayam-initial`
   - **Reusable:** **OFF** (single-use)
   - **Ephemeral:** **OFF**
   - **Pre-authorized:** **ON**
   - **Tags:** Select `tag:milma-pi`
3. Copy the key (`tskey-auth-...`) securely. **Never commit it to Git or paste it as a CLI flag.**

### 3. Verify Key Expiry Is Disabled

1. After running `scripts/setup_tailscale.sh` on the Pi, open **Machines** in the Tailscale admin console.
2. Locate `milma-vision-kottayam` (`tag:milma-pi`) and confirm **Key expiry: Disabled** (Tailscale disables key expiry automatically for tagged devices).

---

## Provisioning on the Raspberry Pi 5

Run the idempotent setup script on the Pi (using the hidden prompt or `TS_AUTHKEY` env var — never as a CLI argument):

```bash
cd ~/Crate-Counting-System
sudo ./scripts/setup_tailscale.sh
```

Or with the auth key in the environment (prefix with a leading space in bash to keep it out of history):

```bash
 TS_AUTHKEY='tskey-auth-...' sudo -E ./scripts/setup_tailscale.sh
```

Optional host firewall (locks inbound `22` and `5050` to the plant LAN CIDR and `tailscale0`, keeps all GigE Vision UDP traffic open on `eth0`, adds an anti-lockout rule for your active SSH IP, and asks you to type `YES` before applying):

```bash
sudo ./scripts/setup_tailscale.sh --firewall --lan-cidr 192.168.1.0/24
```

---

## Daily Remote Operations (From Pune)

- **Open Vision HMI Dashboard:**
  `http://milma-vision-kottayam:5050` (unlock state-changing controls using the supervisor PIN)
- **SSH into the Pi:**
  ```bash
  ssh milma_kottayam@milma-vision-kottayam
  ```
- **Follow live service logs:**
  ```bash
  journalctl -u milma-vision -f
  ```
- **Restart the Vision service:**
  ```bash
  sudo systemctl restart milma-vision
  ```
- **Check service & Tailscale status:**
  ```bash
  sudo systemctl is-active milma-vision
  tailscale status
  ```

---

## No-Internet Fallback (Dedicated 4G Router)

If the plant LAN does not allow outbound internet access:

1. Plug a dedicated 4G/LTE router (e.g., industrial SIM router) directly into the Pi's second Ethernet port (`eth1`, USB 3.0 Gigabit adapter).
2. Keep the Baumer VCXG.2-32C camera isolated on `eth0` (`169.254.1.10/16` with `ipv4.never-default yes`, configured by `enable_baumer_eth0.sh`).
3. Run the exact same setup script:
   ```bash
   cd ~/Crate-Counting-System
   sudo ./scripts/setup_tailscale.sh
   ```
4. The 4G link is used solely for outbound Tailscale maintenance (`:5050` + SSH); the camera link on `eth0` remains completely local and isolated.

---

## Emergency Off Switch (For Milma Plant Staff)

To immediately disconnect remote access without affecting local crate counting or the plant dashboard:

```bash
sudo tailscale down
```

Verify remote access is off (`Stopped`):

```bash
tailscale status
```

To re-enable remote access later when support is needed:

```bash
sudo tailscale up
```
