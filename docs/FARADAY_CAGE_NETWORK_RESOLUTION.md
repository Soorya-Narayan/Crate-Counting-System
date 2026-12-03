# Field Engineering Report: Metal Enclosure Faraday Cage Wi-Fi Attenuation & Dual-Gigabit Resolution

**Project:** Milma Kottayam Dairy — Automated Crate & Milk Pouch Vision Counting System  
**Developed by:** Goose Industrial Solutions Pvt Ltd  
**Hardware Stack:** Raspberry Pi 5 (8GB) + Official Active Cooler + Raspberry Pi AI HAT+ (Hailo-8L, 13 TOPS) + Baumer VCXG.2-32C GigE Vision Camera  
**Enclosure:** Waveshare Industrial Metal Case (D) (`PI5-CASE-D`)

---

## 1. Executive Summary

After assembling the Raspberry Pi 5 + Active Cooler + Hailo-8L AI HAT+ stack inside the steel **Waveshare Industrial Metal Case (D) (`PI5-CASE-D`)**, remote browser viewing of the live vision dashboard dropped to **< 1 FPS** with multi-second latency—initially resembling an AI inference slowdown or a loose Hailo PCIe ribbon.

Live diagnostics proved that the **Hailo-8L NPU was running at full speed (`13.6–14.5 FPS`)** and the local **HDMI kiosk display was completely smooth**. The root cause was RF shielding (**Faraday cage effect**) from the steel enclosure attenuating the Raspberry Pi 5's onboard PCB Wi-Fi antenna, followed by a Linux driver TX-stall issue when testing a 2.4 GHz Realtek USB Wi-Fi dongle.

The problem was permanently eliminated by adopting a **Dual-Gigabit Ethernet architecture** using a USB 3.0 **Zebronics `ZEB-UTE101` (`Realtek RTL8153`)** adapter for the plant LAN/modem (`eth1`), while keeping the Pi's onboard Gigabit port (`eth0`) strictly isolated for the Baumer GigE Vision camera. Frame transfer latency dropped from **1,373–17,025 ms** down to **22–45 ms** (~**100× throughput improvement**), restoring smooth **14.5 FPS** live video on both local HDMI and remote browsers.

---

## 2. Why This Happened: The Faraday Cage Problem

The Raspberry Pi 5 has a compact **PCB trace Wi-Fi antenna** etched directly onto the mainboard (with no onboard external u.FL/SMA antenna connector).

When enclosed inside the steel **`PI5-CASE-D`** (chosen for its tall internal clearance accommodating the Active Cooler + 16 mm GPIO stacking header + AI HAT+ and DIN-rail/wall mounting):
- The grounded steel housing acts as a **partial Faraday cage**, reflecting and attenuating 2.4 GHz and especially **5 GHz** RF signals.
- Because the Pi's single built-in Ethernet port (`eth0`) is dedicated exclusively to the **Baumer VCXG.2-32C** GigE Vision camera (`169.254.1.10/16`), all dashboard MJPEG video streaming relied on onboard `wlan0`.
- Uncompressed web stream frames (`1280×960` at JPEG quality `85`, ~220–238 KB/frame) require **~25 Mbps** sustained throughput for 14 FPS.
- Inside the steel case, 5 GHz Wi-Fi signal dropped to **`-79 dBm`** (Link `31/70`, 134 retries), limiting real HTTP throughput to **`171 KB/s` (~1.37 Mbps)**—meaning each frame took **~1.37 seconds** to reach a remote browser.
- Moving the metal enclosure next to the HDMI display pushed the 5 GHz signal past its disconnect cliff (`< -82 dBm`), causing the Pi to drop off Wi-Fi entirely while continuing to run locally on HDMI.

---

## 3. Intermediate Test: Why the 2.4 GHz USB Wi-Fi Dongle (`TL-WN823N`) Still Lagged

To move the Wi-Fi radio outside the steel `PI5-CASE-D`, a **TP-Link `TL-WN823N` v2/v3** (USB ID `2357:0109`, **Realtek `RTL8192EU`**, 2.4 GHz only) was tested on `wlan1`.

- **RF Signal Verification (Confirmed Faraday Cage):** Moving the radio outside the steel box immediately improved signal strength by **+15 dB** (from `-79 dBm` to **`-64 dBm`**, Link `46/70`, `0` retries — ~30× stronger RF power).
- **Throughput Collapse:** Despite strong RF signal, live frame transfers actually degraded to **`14–34 KB/s`** (**7,056–17,025 ms per frame**) accompanied by periodic Wi-Fi dropouts.
- **Root Causes:**
  1. **Linux `rtl8xxxu` Driver TX Stalls:** The in-kernel `rtl8xxxu` driver for `RTL8192EU` is prone to severe sustained-TX rate collapse and USB power-management drops under continuous video streaming.
  2. **2.4 GHz Airspace Contention:** The 2.4 GHz network was shared with 40+ active devices, and streaming Pi-upload + MacBook-download over the same Wi-Fi band halved available airtime.
  3. **Form Factor:** As a nano USB stick with no external high-gain antenna, the steel case still sat directly behind one hemisphere of the dongle.

> **Engineering Note on 5 GHz USB Wi-Fi Dongles:** Most consumer 5 GHz TP-Link USB adapters (e.g., Archer T2U/T3U/T4U) also rely on Realtek chipsets (`RTL8811AU` / `RTL8812BU` / `RTL8821AU`) that either lack native mainline Linux support on Kernel `6.18` (requiring fragile out-of-tree DKMS builds) or exhibit similar TX instability. If wireless is ever mandatory on a future line, select a native mainline **MediaTek `MT7612U` (AC1200)** or **`MT7921AU` (AX1800)** adapter with an external 5 dBi SMA antenna (`mt76` in-kernel driver).

---

## 4. Permanent Industrial Solution: Dual-Gigabit Ethernet Architecture

For a 24/7 dairy production floor surrounded by stainless-steel machinery, conveyor VFDs, and metal control enclosures, wired Ethernet is strictly superior to Wi-Fi.

We added a **Zebronics `ZEB-UTE101`** USB 3.0 to Gigabit Ethernet adapter (genuine **Realtek `RTL8153`**, USB ID `0bda:8153`) to one of the Pi 5's blue USB 3.0 ports (`eth1`), connected via Cat6 straight to the LAN Wi-Fi modem/router.

```mermaid
flowchart LR
    CAM["Baumer VCXG.2-32C\nGigE Vision 2.0\n169.254.123.85"] -- "Cat6 Direct (1000 Mbps)\nIsolated Link-Local" --> ETH0["Pi 5 Onboard eth0\n169.254.1.10/16\n(baumer-gige, never-default)"]
    subgraph CASE["Waveshare PI5-CASE-D (Steel Enclosure)"]
        ETH0 --> PI["Raspberry Pi 5 (8GB)\n+ Active Cooler\n+ Hailo-8L 13 TOPS NPU\n(14.5 FPS Live Inference)"]
        PI --> ETH1["USB 3.0 -> Zebronics ZEB-UTE101\nRealtek RTL8153 (eth1)\n1000 Mbps Full-Duplex"]
        PI --> HDMI["HDMI0 Output"]
    end
    HDMI -- "Local Loopback\n127.0.0.1:5050" --> KIOSK["Line-Side Operator\nHDMI Kiosk Monitor\n(Full 14.5 FPS)"]
    ETH1 -- "Cat6 Wired (1000 Mbps)\nZero RF Attenuation" --> MODEM["Plant Wi-Fi Modem / Router\n(DHCP LAN)"]
    MODEM -- "5 GHz Wi-Fi / LAN" --> CLIENT["Remote Browser / QA Laptop\n(22–45 ms/frame, Full 14.5 FPS)"]
```

### Network Isolation & Routing Configuration (NetworkManager)
No manual driver installation is required—Raspberry Pi OS Kernel `6.18` includes the native **`r8152`** driver for `RTL8153`. Both Gigabit interfaces coexist with zero routing conflict:

- **`eth0` (`baumer-gige` profile):**
  - Strictly bound to onboard interface: `connection.interface-name: eth0`
  - Static link-local IP: `169.254.1.10/16` (`ipv4.method: manual`)
  - Excluded from default gateway: `ipv4.never-default: yes`
  - 32 MB UDP kernel socket buffers (`/etc/sysctl.d/99-gige-vision.conf`) for zero-drop GigE Vision streaming.
- **`eth1` (Zebronics `ZEB-UTE101` — `Wired connection 1`):**
  - Negotiates **`1000 Mbps` full-duplex** over USB 3.0 (`Bus 004`, SuperSpeed).
  - Receives DHCP IP + default gateway from the plant modem/router (`autoconnect: yes`).
  - Serves `http://goosevision.local:5050` across the entire plant LAN & Wi-Fi.

---

## 5. Measured Before vs. After Benchmarks

All measurements were captured live against the production Raspberry Pi 5 + Hailo-8L NPU + Baumer VCXG.2-32C pipeline:

| Network Path | Interface / Chipset | Signal / Link | Measured Throughput | Latency per Frame | Live Pipeline FPS | Reliability |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Onboard Wi-Fi inside `PI5-CASE-D`** | Pi 5 PCB antenna (`wlan0`, 5 GHz) | `-79 dBm` (31/70, 134 retries) | `171 KB/s` (~1.37 Mbps) | `1,373 ms` (235 KB) | `13.6 FPS` on Pi / `< 1 FPS` in browser | Dropped completely near monitor |
| **USB 2.4 GHz Wi-Fi outside case** | TP-Link `TL-WN823N` (`RTL8192EU`, `wlan1`) | `-64 dBm` (46/70, 0 retries) | `14–34 KB/s` (~0.2 Mbps) | `7,056–17,025 ms` (238 KB) | `13.9 FPS` on Pi / `< 0.2 FPS` in browser | Frequent stalls & disconnects |
| **Local HDMI Kiosk** | `HDMI0` (`127.0.0.1:5050`) | Direct Local Loopback | Local memory | `< 5 ms` | **`13.9–14.5 FPS`** | 100% network-independent |
| **USB 3.0 Gigabit Ethernet (Final)** | **Zebronics `ZEB-UTE101` (`RTL8153`, `eth1`)** | **`1000 Mbps` Full-Duplex** | **`1,314–2,974 KB/s`** | **`22–45 ms`** | **`14.5 FPS`** (Pi & remote browser) | **Rock-solid 24/7 wired link** |

### Thermal Verification Inside `PI5-CASE-D`
- **Standby (camera disconnected):** `39.5 °C`
- **Active Hailo-8L + Baumer (initial):** `51.0 °C` (Active Cooler at `3,241 RPM`)
- **Active Hailo-8L + Baumer (steady-state continuous load):** `69.7 °C` (Active Cooler at `8,280 RPM`)
- **Power / Thermal Throttling (`vcgencmd get_throttled`):** `0x0` (zero under-voltage or thermal throttling; 10 °C+ margin below the 80 °C throttle threshold).

---

## 6. Deployment Guidelines for Future Industrial Installations

1. **Never rely on onboard Pi 5 Wi-Fi inside a metal case or PLC cabinet.** Budget a USB 3.0 Gigabit Ethernet adapter (`Realtek RTL8153` such as **Zebronics `ZEB-UTE101`** or **TP-Link `UE300`**) on every deployment so `eth0` stays dedicated to the GigE Vision camera while `eth1` connects to the plant LAN/modem.
2. **Keep a local HDMI operator monitor wired to `HDMI0`** wherever operators stand at the conveyor—it guarantees full 14–15 FPS live inspection even if plant networking is interrupted.
3. **If wireless uplink is strictly unavoidable:** Use a Linux mainline **MediaTek `MT7612U` / `MT7921AU`** USB adapter with an external SMA antenna mounted outside the metal enclosure (or bridge `eth1` to a dedicated external industrial Wi-Fi AP).
4. **Always isolate `eth0` with `ipv4.never-default yes`** in NetworkManager so the link-local Baumer camera subnet (`169.254.0.0/16`) never hijacks plant LAN routing.
5. **Maintain airflow around `PI5-CASE-D` vents:** Keep top and side ventilation slots unobstructed for sustained 24/7 Hailo-8L operation in warm ambient factory conditions.
