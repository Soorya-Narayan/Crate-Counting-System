#!/usr/bin/env python3
"""
Generate a print-ready A4 Landscape Field Engineer Connection & Wiring Diagram PDF
for Milma Kottayam Dairy (Goose Industrial Solutions Pvt Ltd | Powered by MEXai).

Output: Vision_Kottayam_Connection_Diagram.pdf
Run:    python3 scripts/generate_connection_diagram.py
"""

from __future__ import annotations

import os
from typing import Optional

from PIL import Image as PILImage
from reportlab.graphics import renderPDF
from reportlab.graphics.shapes import Circle, Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGO_GOOSE = os.path.join(REPO_ROOT, "static", "img", "goose_brand_logo.png")
LOGO_MEXAI = os.path.join(REPO_ROOT, "static", "img", "mexai_logo.png")
LOGO_MILMA = os.path.join(REPO_ROOT, "static", "img", "milma_client_logo.png")
OUT_PDF = os.path.join(REPO_ROOT, "Vision_Kottayam_Connection_Diagram.pdf")

PAGE_W, PAGE_H = landscape(A4)  # 841.89 x 595.28 pt (297 x 210 mm)

# Palette
C_OBSIDIAN = colors.HexColor("#0B1220")
C_NAVY = colors.HexColor("#111C30")
C_SLATE = colors.HexColor("#1E293B")
C_TEXT = colors.HexColor("#0F172A")
C_MUTED = colors.HexColor("#475569")
C_SUBTLE = colors.HexColor("#64748B")
C_BORDER = colors.HexColor("#CBD5E1")
C_BG_LIGHT = colors.HexColor("#F8FAFC")
C_BG_ZONE_PWR = colors.HexColor("#FFFBEB")
C_BG_ZONE_PI = colors.HexColor("#EFF6FF")
C_BG_ZONE_CAM = colors.HexColor("#ECFEFF")
C_BG_ZONE_OUT = colors.HexColor("#F0FDF4")
C_BG_DANGER = colors.HexColor("#FEF2F2")
C_WHITE = colors.white

# Wire Colors (strict industrial convention)
W_AC = colors.HexColor("#D97706")       # Amber/Orange — 230V AC Mains
W_5V = colors.HexColor("#EA580C")       # Deep Orange — 5V DC USB-C Power
W_24V_POS = colors.HexColor("#92400E")  # Brown — +24V DC (Baumer Brown wire)
W_24V_GND = colors.HexColor("#1D4ED8")  # Blue — 0V DC GND (Baumer Blue wire)
W_GIGE = colors.HexColor("#0284C7")     # Cyan/Azure — Direct GigE Camera (eth0)
W_LAN = colors.HexColor("#15803D")      # Green — Plant LAN (eth1 via USB 3.0)
W_HDMI = colors.HexColor("#7E22CE")     # Purple — Micro-HDMI to HDMI Video
W_USB = colors.HexColor("#475569")      # Slate — USB-A to USB-C Touch/Data
C_DANGER = colors.HexColor("#B91C1C")
C_AZURE_LIGHT = colors.HexColor("#18A8FF")
C_AQUA = colors.HexColor("#14B8A6")


def draw_logo(c: canvas.Canvas, path: str, x: float, y: float, max_h: float) -> float:
    """Draw aspect-ratio preserved PNG logo at (x, y) bottom-left, returning drawn width."""
    if not os.path.exists(path):
        return 0.0
    with PILImage.open(path) as im:
        iw, ih = im.size
    w = max_h * (iw / float(ih))
    c.drawImage(path, x, y, width=w, height=max_h, mask="auto")
    return w


def draw_header(c: canvas.Canvas, page_num: int, total_pages: int, subtitle: str) -> None:
    hh = 38
    c.saveState()
    c.setFillColor(C_OBSIDIAN)
    c.rect(0, PAGE_H - hh, PAGE_W, hh, stroke=0, fill=1)
    c.setFillColor(C_AZURE_LIGHT)
    c.rect(0, PAGE_H - hh, PAGE_W, 2.2, stroke=0, fill=1)

    # Left: Logos
    lx = 16
    ly = PAGE_H - hh + 10
    w1 = draw_logo(c, LOGO_GOOSE, lx, ly, 19)
    lx += w1 + 10
    c.setStrokeColor(colors.HexColor("#334155"))
    c.setLineWidth(0.8)
    c.line(lx - 5, ly + 2, lx - 5, ly + 17)
    w2 = draw_logo(c, LOGO_MEXAI, lx, ly + 1, 17)
    lx += w2 + 10
    c.line(lx - 5, ly + 2, lx - 5, ly + 17)
    w3 = draw_logo(c, LOGO_MILMA, lx, ly, 19)
    lx += w3 + 16

    # Title
    c.setFillColor(C_WHITE)
    c.setFont("Helvetica-Bold", 11.5)
    c.drawString(lx, PAGE_H - 18, "VISION — FIELD CONNECTION & WIRING DIAGRAM")
    c.setFillColor(colors.HexColor("#94A3B8"))
    c.setFont("Helvetica", 7.8)
    c.drawString(lx, PAGE_H - 29.5, subtitle)

    # Right badge
    c.setFillColor(colors.HexColor("#1E293B"))
    c.roundRect(PAGE_W - 156, PAGE_H - 30, 140, 20, 4, stroke=0, fill=1)
    c.setFillColor(C_AZURE_LIGHT)
    c.setFont("Helvetica-Bold", 7.8)
    c.drawCentredString(PAGE_W - 86, PAGE_H - 23, f"MILMA KOTTAYAM  |  SHEET {page_num}/{total_pages}")
    c.restoreState()


def draw_footer(c: canvas.Canvas) -> None:
    c.saveState()
    c.setStrokeColor(C_BORDER)
    c.setLineWidth(0.6)
    c.line(16, 20, PAGE_W - 16, 20)
    c.setFillColor(C_SUBTLE)
    c.setFont("Helvetica", 7)
    c.drawString(
        16,
        9.5,
        "Developed by Goose Industrial Solutions Pvt Ltd  |  Powered by MEXai  |  Client: Milma Kottayam Dairy  |  Print & laminate inside IP65 panel door",
    )
    c.drawRightString(
        PAGE_W - 16,
        9.5,
        "Vision Appliance v2.1  |  Local HMI: http://127.0.0.1:5050  |  LAN: http://goosevision.local:5050",
    )
    c.restoreState()


def draw_zone(
    c: canvas.Canvas,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    fill_color,
    border_color,
    badge_color,
) -> None:
    c.saveState()
    c.setFillColor(fill_color)
    c.setStrokeColor(border_color)
    c.setLineWidth(1.1)
    c.setDash(4, 2)
    c.roundRect(x, y, w, h, 7, stroke=1, fill=1)
    c.setDash()
    # Zone header pill
    tw = c.stringWidth(title, "Helvetica-Bold", 7.8) + 16
    c.setFillColor(badge_color)
    c.roundRect(x + 8, y + h - 14, tw, 16, 3, stroke=0, fill=1)
    c.setFillColor(C_WHITE)
    c.setFont("Helvetica-Bold", 7.6)
    c.drawString(x + 16, y + h - 8.5, title)
    c.restoreState()


def draw_box(
    c: canvas.Canvas,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    lines: list[str],
    header_color=C_SLATE,
    fill_color=C_WHITE,
    border_color=C_BORDER,
    title_size: float = 8.2,
    body_size: float = 6.9,
    bom_tag: Optional[str] = None,
) -> None:
    c.saveState()
    # Card body
    c.setFillColor(fill_color)
    c.setStrokeColor(border_color)
    c.setLineWidth(1.0)
    c.roundRect(x, y, w, h, 5, stroke=1, fill=1)

    # Header band
    hh = 17
    c.setFillColor(header_color)
    c.roundRect(x, y + h - hh, w, hh, 5, stroke=0, fill=1)
    c.rect(x, y + h - hh, w, 6, stroke=0, fill=1)

    c.setFillColor(C_WHITE)
    c.setFont("Helvetica-Bold", title_size)
    c.drawString(x + 7, y + h - 11.8, title)

    if bom_tag:
        bw = c.stringWidth(bom_tag, "Helvetica-Bold", 6.4) + 8
        c.setFillColor(colors.HexColor("#0F172A"))
        c.roundRect(x + w - bw - 5, y + h - 14, bw, 11, 2.5, stroke=0, fill=1)
        c.setFillColor(C_AZURE_LIGHT)
        c.setFont("Helvetica-Bold", 6.3)
        c.drawCentredString(x + w - bw / 2 - 5, y + h - 10.7, bom_tag)

    # Body text lines
    ty = y + h - hh - 10.5
    c.setFillColor(C_TEXT)
    for ln in lines:
        if ln.startswith("!"):
            c.setFont("Helvetica-Bold", body_size)
            c.setFillColor(C_DANGER)
            c.drawString(x + 7, ty, ln[1:])
            c.setFillColor(C_TEXT)
        elif ln.startswith("*"):
            c.setFont("Helvetica-Bold", body_size)
            c.setFillColor(C_SLATE)
            c.drawString(x + 7, ty, ln[1:])
            c.setFillColor(C_TEXT)
        else:
            c.setFont("Helvetica", body_size)
            c.setFillColor(C_MUTED)
            c.drawString(x + 7, ty, ln)
        ty -= 9.5
    c.restoreState()


def draw_port_pin(c: canvas.Canvas, x: float, y: float, label: str, side: str, color) -> None:
    """Draw a colored connector dot + small pill label on a box edge."""
    c.saveState()
    c.setFillColor(color)
    c.setStrokeColor(C_WHITE)
    c.setLineWidth(1.0)
    c.circle(x, y, 3.6, stroke=1, fill=1)

    c.setFont("Helvetica-Bold", 6.4)
    lw = c.stringWidth(label, "Helvetica-Bold", 6.4) + 7
    if side == "left":
        px = x + 6
    else:
        px = x - lw - 6
    c.setFillColor(colors.HexColor("#F1F5F9"))
    c.setStrokeColor(color)
    c.setLineWidth(0.6)
    c.roundRect(px, y - 5.2, lw, 10.4, 2, stroke=1, fill=1)
    c.setFillColor(C_TEXT)
    c.drawCentredString(px + lw / 2, y - 2.3, label)
    c.restoreState()


def draw_wire(
    c: canvas.Canvas,
    points: list[tuple[float, float]],
    color,
    width: float = 2.0,
    dashed: bool = False,
    arrow_end: bool = True,
    arrow_start: bool = False,
    label: Optional[str] = None,
    label_pos: Optional[tuple[float, float]] = None,
) -> None:
    c.saveState()
    c.setStrokeColor(color)
    c.setFillColor(color)
    c.setLineWidth(width)
    c.setLineJoin(1)
    c.setLineCap(1)
    if dashed:
        c.setDash(4, 2.5)
    p = c.beginPath()
    p.moveTo(points[0][0], points[0][1])
    for x, y in points[1:]:
        p.lineTo(x, y)
    c.drawPath(p, stroke=1, fill=0)
    c.setDash()

    def _draw_arrow(x1, y1, x2, y2):
        import math
        ang = math.atan2(y2 - y1, x2 - x1)
        sz = 5.5
        p1 = (x2, y2)
        p2 = (x2 - sz * math.cos(ang - 0.45), y2 - sz * math.sin(ang - 0.45))
        p3 = (x2 - sz * math.cos(ang + 0.45), y2 - sz * math.sin(ang + 0.45))
        ap = c.beginPath()
        ap.moveTo(*p1)
        ap.lineTo(*p2)
        ap.lineTo(*p3)
        ap.close()
        c.drawPath(ap, stroke=0, fill=1)

    if arrow_end and len(points) >= 2:
        _draw_arrow(points[-2][0], points[-2][1], points[-1][0], points[-1][1])
    if arrow_start and len(points) >= 2:
        _draw_arrow(points[1][0], points[1][1], points[0][0], points[0][1])

    if label and label_pos:
        lx, ly = label_pos
        c.setFont("Helvetica-Bold", 6.5)
        lw = c.stringWidth(label, "Helvetica-Bold", 6.5) + 8
        c.setFillColor(C_WHITE)
        c.setStrokeColor(color)
        c.setLineWidth(0.7)
        c.roundRect(lx - lw / 2, ly - 5.2, lw, 10.5, 2.5, stroke=1, fill=1)
        c.setFillColor(color)
        c.drawCentredString(lx, ly - 2.3, label)
    c.restoreState()


def build_page_1(c: canvas.Canvas) -> None:
    draw_header(
        c,
        1,
        2,
        "Complete Electrical, GigE Camera, Vision Lighting, Display & Plant LAN Wiring Schematic",
    )
    draw_footer(c)

    # =========================================================================
    # 4 PHYSICAL ZONES
    # =========================================================================
    # Zone A: AC & 24V DC Power Distribution (Left)
    draw_zone(
        c, 16, 106, 206, 440,
        "ZONE A — POWER & DISTRIBUTION (IP65 PANEL)",
        C_BG_ZONE_PWR, colors.HexColor("#F59E0B"), colors.HexColor("#B45309"),
    )

    # Zone B: Compute Core (Center)
    draw_zone(
        c, 240, 106, 260, 440,
        "ZONE B — EDGE AI COMPUTE CORE (METAL CASE)",
        C_BG_ZONE_PI, colors.HexColor("#38BDF8"), W_GIGE,
    )

    # Zone C: Overhead Conveyor Vision Assembly (Top Right)
    draw_zone(
        c, 538, 314, 282, 232,
        "ZONE C — OVERHEAD CONVEYOR MOUNT (WET ZONE)",
        C_BG_ZONE_CAM, C_AQUA, colors.HexColor("#0F766E"),
    )

    # Zone D: Operator HMI & Plant LAN (Bottom Right)
    draw_zone(
        c, 538, 106, 282, 196,
        "ZONE D — OPERATOR SCREEN & PLANT NETWORK",
        C_BG_ZONE_OUT, colors.HexColor("#4ADE80"), W_LAN,
    )

    # =========================================================================
    # ZONE A BOXES — POWER
    # =========================================================================
    # 1. AC Mains / UPS -> Switch Socket x2
    draw_box(
        c, 28, 440, 182, 84,
        "230V AC Mains + Switch Sockets (x2)",
        [
            "*Input: 230V AC 50Hz (Recommended: 600VA UPS)",
            "Socket #1: Official Pi 5 27W USB-C PSU",
            "Socket #2: 24V DC Industrial SMPS (AC Input)",
            "Optional tap: 5V adapter for 7\" HDMI Screen",
            "Protect with 6A MCB + Earth (PE) bonded",
        ],
        header_color=W_AC, border_color=W_AC, bom_tag="#17",
    )

    # 2. Official Pi 5 27W USB-C PSU
    draw_box(
        c, 28, 344, 182, 74,
        "Official Pi 5 Power Supply (27W)",
        [
            "*Output: 5.1V / 5.0A Regulated USB-C",
            "Plugs into Pi 5 USB-C Power-IN port",
            "Supports full Pi 5 + Active Cooler + Hailo-8L",
            "!Do NOT use standard phone chargers",
        ],
        header_color=W_5V, border_color=W_5V, bom_tag="#5",
    )

    # 3. 24V DC Industrial SMPS
    draw_box(
        c, 28, 224, 182, 92,
        "24V DC Industrial SMPS (60W-75W)",
        [
            "*AC In: L / N / Earth from Switch Socket #2",
            "*DC Out: +24V (V+) & 0V (V-), min 2.5A-3A",
            "Powers BOTH Baumer Camera (~3W) and",
            "Vision Bar Light 460x60 (~12-24W)",
            "Mount on DIN rail inside IP65 panel box",
        ],
        header_color=W_24V_POS, border_color=W_24V_POS, bom_tag="#11, #8",
    )

    # 4. 24V DC Terminal Block / Wago Splitter
    draw_box(
        c, 28, 120, 182, 80,
        "24V DC Terminal Block / Wago Bus",
        [
            "*+24V Bus (Brown / Red):",
            "  -> Baumer M8 Brown wire + Bar Light (+)",
            "*0V GND Bus (Blue / Black):",
            "  -> Baumer M8 Blue wire + Bar Light (-)",
            "!Insulate unused Baumer I/O wires separately",
        ],
        header_color=C_SLATE, border_color=C_BORDER, bom_tag="FIELD",
    )

    # =========================================================================
    # ZONE B BOXES — COMPUTE CORE (PI 5 + HAILO + METAL CASE + USB ADAPTER)
    # =========================================================================
    draw_box(
        c, 250, 232, 240, 292,
        "Raspberry Pi 5 (8GB) + Hailo-8L Stack",
        [
            "*Enclosed in Metal Case (PI5-CASE-D) — keep vents clear",
            "• SD Card (#2): High-Endurance OS + SQLite WAL DB",
            "• Active Cooler (#4): PWM Fan mounted on Pi 5 CPU",
            "• Hailo-8L AI HAT+ (#3): 13 TOPS PCIe Gen 3 (16mm header)",
            "• Auto-starts: milma-vision.service (:5050) + HDMI Kiosk",
            "• Static eth0: 169.254.1.10/16 (baumer-gige, never-default)",
            "• Optional: Pi 5 2-pin RTC Battery (offline timestamps)",
        ],
        header_color=C_NAVY, border_color=W_GIGE, bom_tag="#1-4, #15",
    )

    # Port pins on Raspberry Pi 5 box (y between 232 and 425)
    # Left edge (x=250): USB-C 5V Power IN
    draw_port_pin(c, 250, 380, "USB-C 5V IN", "left", W_5V)
    # Right edge (x=490): ETH0, HDMI0, USB 2.0, USB 3.0
    draw_port_pin(c, 490, 412, "ETH0 (Onboard GigE)", "right", W_GIGE)
    draw_port_pin(c, 490, 356, "HDMI0 (Next to USB-C)", "right", W_HDMI)
    draw_port_pin(c, 490, 314, "USB 2.0 (Touch/KB)", "right", W_USB)
    draw_port_pin(c, 490, 266, "USB 3.0 (Blue Port)", "right", W_LAN)

    # USB 3.0 Gigabit Adapter box inside Zone B (bottom)
    draw_box(
        c, 250, 120, 240, 88,
        "USB 3.0 Gigabit Adapter (eth1)  [ADD-ON]",
        [
            "*Model: Zebronics ZEB-UTE101 / TP-Link UE300 (RTL8153)",
            "Plugs into Pi 5 Blue USB 3.0 port (plug-and-play)",
            "Provides 1000 Mbps Plant LAN uplink (DHCP) outside",
            "metal case — eliminates Faraday cage Wi-Fi lag!",
            "!Keep Plant LAN on eth1; NEVER mix with camera eth0",
        ],
        header_color=W_LAN, border_color=W_LAN, bom_tag="CRITICAL",
    )

    # =========================================================================
    # ZONE C BOXES — OVERHEAD CONVEYOR (CAMERA + BAR LIGHT)
    # =========================================================================
    draw_box(
        c, 550, 418, 258, 106,
        "Baumer VCXG.2-32C + 6mm 1/1.8\" Lens",
        [
            "*IP: 169.254.123.85 (Link-Local GigE Vision 2.0, 15 FPS)",
            "• Lens (#7): 6mm 1/1.8\" C-Mount (lock focus & iris screws)",
            "• RJ45 GigE (#9): Cat6 DIRECT to Pi 5 Onboard ETH0",
            "• 8-Pin M8 Power: BROWN = +24V DC  |  BLUE = 0V GND",
            "• Verify green LED on rear of camera after 24V power-on",
            "!Tape unused White/Black/Grey/Pink/Red/Yellow wires",
        ],
        header_color=W_GIGE, border_color=W_GIGE, bom_tag="#6, #7, #9",
    )

    draw_box(
        c, 550, 326, 258, 76,
        "Vision Bar Light (460 x 60 mm)",
        [
            "*Power: 24V DC from SMPS Terminal Block (+24V / 0V)",
            "• Mount beside/slightly angled over conveyor to avoid",
            "  direct glare reflections on glossy milk pouches",
            "• Keep bar light ON continuously during WB calibration",
        ],
        header_color=colors.HexColor("#0F766E"), border_color=C_AQUA, bom_tag="#10",
    )

    # =========================================================================
    # ZONE D BOXES — OPERATOR DISPLAY & PLANT LAN SWITCH
    # =========================================================================
    draw_box(
        c, 550, 210, 258, 74,
        "7\" HDMI Operator Screen (Local Kiosk)",
        [
            "*Video: Micro-HDMI (#14) -> Pi 5 HDMI0 (plug BEFORE boot)",
            "*Touch/Power: USB-A to USB-C (#13) -> Pi USB 2.0",
            "  (Use dedicated 5V PSU if screen draws >1A backlight)",
            "• Auto-boots http://127.0.0.1:5050 (100% offline 15 FPS)",
        ],
        header_color=W_HDMI, border_color=W_HDMI, bom_tag="#12-14",
    )

    draw_box(
        c, 550, 118, 258, 78,
        "Ethernet Switch -> Plant LAN / Laptop",
        [
            "*Port 1: Cat6 from Pi USB 3.0 Gigabit Adapter (eth1)",
            "*Port 2: Uplink to Milma Plant LAN Router / Switch",
            "*Port 3: Commissioning Laptop / Supervisor PC",
            "• Access: http://goosevision.local:5050 (or DHCP IP)",
            "!NEVER connect Baumer Camera to this switch!",
        ],
        header_color=W_LAN, border_color=W_LAN, bom_tag="#16",
    )

    # =========================================================================
    # WIRES & ROUTING (CLEAN ORTHOGONAL LINES — ZERO OVERLAP)
    # =========================================================================
    # 1. Socket #1 -> Pi 5 27W PSU (230V AC)
    draw_wire(
        c, [(80, 440), (80, 418)], W_AC, width=2.2,
        label="230V AC", label_pos=(80, 429),
    )

    # 2. Socket #2 -> 24V SMPS (230V AC, routed along left margin x=21)
    draw_wire(
        c, [(28, 456), (21, 456), (21, 290), (28, 290)], W_AC, width=2.2,
    )

    # 3. 24V SMPS -> Terminal Block (+24V Brown & 0V Blue)
    draw_wire(c, [(95, 224), (95, 200)], W_24V_POS, width=2.2, label="+24V", label_pos=(73, 212))
    draw_wire(c, [(145, 224), (145, 200)], W_24V_GND, width=2.2, label="0V GND", label_pos=(169, 212))

    # 4. Pi 5 27W PSU -> Pi 5 USB-C 5V IN
    draw_wire(
        c, [(210, 380), (250, 380)], W_5V, width=2.4,
        label="5V / 5A", label_pos=(230, 392),
    )

    # 5. Terminal Block (+24V / 0V) -> bottom wiring highway -> right margin outside Zones C/D
    draw_wire(
        c,
        [(210, 166), (229, 166), (229, 98), (827, 98), (827, 468), (808, 468)],
        W_24V_POS, width=1.9, arrow_end=True,
        label="+24V DC (Brown) -> Camera & Bar Light", label_pos=(455, 98),
    )
    draw_wire(c, [(827, 368), (808, 368)], W_24V_POS, width=1.9, arrow_end=True)

    draw_wire(
        c,
        [(210, 152), (223, 152), (223, 88), (835, 88), (835, 456), (808, 456)],
        W_24V_GND, width=1.9, arrow_end=True,
        label="0V DC GND (Blue)", label_pos=(665, 88),
    )
    draw_wire(c, [(835, 356), (808, 356)], W_24V_GND, width=1.9, arrow_end=True)

    # 6. Pi 5 Onboard ETH0 -> DIRECT Cat6 GigE -> Baumer VCXG.2-32C
    draw_wire(
        c,
        [(490, 412), (519, 412), (519, 480), (550, 480)],
        W_GIGE, width=2.6, arrow_start=True, arrow_end=True,
        label="Direct GigE", label_pos=(519, 446),
    )

    # 7. Pi 5 HDMI0 -> Micro-HDMI to HDMI -> 7" HDMI Screen
    draw_wire(
        c,
        [(490, 356), (526, 356), (526, 260), (550, 260)],
        W_HDMI, width=2.2, arrow_end=True,
        label="HDMI0", label_pos=(526, 308),
    )

    # 8. Pi 5 USB 2.0 -> USB-A to USB-C -> 7" Screen Touch
    draw_wire(
        c,
        [(490, 314), (512, 314), (512, 240), (550, 240)],
        W_USB, width=1.8, dashed=True, arrow_start=True, arrow_end=True,
        label="USB", label_pos=(512, 276),
    )

    # 9. Pi 5 USB 3.0 (Blue) -> USB 3.0 Gigabit Adapter (eth1)
    draw_wire(
        c,
        [(490, 266), (497, 266), (497, 218), (370, 218), (370, 208)],
        W_LAN, width=2.2, arrow_start=True, arrow_end=True,
        label="USB 3.0", label_pos=(445, 218),
    )

    # 10. USB 3.0 Gigabit Adapter (eth1) -> Ethernet Switch (Cat6 Plant LAN)
    draw_wire(
        c,
        [(490, 160), (550, 160)],
        W_LAN, width=2.5, arrow_start=True, arrow_end=True,
        label="Cat6 eth1", label_pos=(519, 173),
    )

    # =========================================================================
    # BOTTOM BAR: COLOR LEGEND + CRITICAL FIELD WARNINGS (y=26..78)
    # =========================================================================
    # Left: Wire Color Legend
    c.saveState()
    c.setFillColor(C_BG_LIGHT)
    c.setStrokeColor(C_BORDER)
    c.setLineWidth(0.8)
    c.roundRect(16, 26, 496, 52, 5, stroke=1, fill=1)
    c.setFillColor(C_SLATE)
    c.setFont("Helvetica-Bold", 7.6)
    c.drawString(24, 66, "WIRE & CABLE COLOR LEGEND")

    legend_items = [
        (W_AC, "230V AC Mains", False),
        (W_5V, "5V / 5A Pi USB-C", False),
        (W_24V_POS, "+24V DC (Brown)", False),
        (W_24V_GND, "0V DC GND (Blue)", False),
        (W_GIGE, "Direct GigE eth0 (Camera)", False),
        (W_LAN, "Plant LAN eth1 (USB 3.0)", False),
        (W_HDMI, "Micro-HDMI Video", False),
        (W_USB, "USB-A to C Touch/Data", True),
    ]
    for idx, (col, text, dsh) in enumerate(legend_items):
        row = idx // 4
        col_i = idx % 4
        lx = 24 + col_i * 122
        ly = 51 - row * 16
        c.setStrokeColor(col)
        c.setLineWidth(2.4)
        if dsh:
            c.setDash(3, 2)
        c.line(lx, ly + 2.5, lx + 16, ly + 2.5)
        c.setDash()
        c.setFillColor(C_TEXT)
        c.setFont("Helvetica", 6.8)
        c.drawString(lx + 20, ly, text)

    # Right: Critical DO-NOT Callout
    c.setFillColor(C_BG_DANGER)
    c.setStrokeColor(C_DANGER)
    c.setLineWidth(1.2)
    c.roundRect(524, 26, 302, 52, 5, stroke=1, fill=1)
    c.setFillColor(C_DANGER)
    c.setFont("Helvetica-Bold", 7.8)
    c.drawString(533, 66, "CRITICAL FIELD RULES — DO NOT VIOLATE")
    c.setFillColor(C_TEXT)
    c.setFont("Helvetica", 6.9)
    c.drawString(533, 54, "1. NEVER connect Baumer Camera to the Ethernet Switch (direct to Pi eth0 ONLY).")
    c.drawString(533, 43.5, "2. NEVER rely on Pi internal Wi-Fi inside the Metal Case (use USB 3.0 eth1).")
    c.drawString(533, 33, "3. Plug 7\" HDMI0 cable BEFORE powering on Pi 5 so fullscreen kiosk auto-scales.")
    c.restoreState()


def draw_table(
    c: canvas.Canvas,
    x: float,
    top_y: float,
    col_widths: list[float],
    headers: list[str],
    rows: list[list[str]],
    row_h: float = 17.5,
    header_h: float = 19,
    font_size: float = 7.0,
) -> float:
    """Draw a clean vector engineering table and return bottom y coordinate."""
    c.saveState()
    total_w = sum(col_widths)
    # Header
    y = top_y - header_h
    c.setFillColor(C_NAVY)
    c.rect(x, y, total_w, header_h, stroke=0, fill=1)
    c.setFillColor(C_WHITE)
    c.setFont("Helvetica-Bold", font_size + 0.3)
    cx = x
    for w, htext in zip(col_widths, headers):
        c.drawString(cx + 5, y + 6, htext)
        cx += w

    # Rows
    for r_idx, row in enumerate(rows):
        y -= row_h
        bg = C_WHITE if r_idx % 2 == 0 else C_BG_LIGHT
        c.setFillColor(bg)
        c.rect(x, y, total_w, row_h, stroke=0, fill=1)
        c.setStrokeColor(C_BORDER)
        c.setLineWidth(0.5)
        c.line(x, y, x + total_w, y)
        cx = x
        for c_idx, (w, cell) in enumerate(zip(col_widths, row)):
            if cell.startswith("!"):
                c.setFont("Helvetica-Bold", font_size)
                c.setFillColor(C_DANGER)
                txt = cell[1:]
            elif c_idx == 0 or cell.startswith("*"):
                c.setFont("Helvetica-Bold", font_size)
                c.setFillColor(C_TEXT)
                txt = cell[1:] if cell.startswith("*") else cell
            else:
                c.setFont("Helvetica", font_size)
                c.setFillColor(C_MUTED)
                txt = cell
            c.drawString(cx + 5, y + 5.5, txt)
            cx += w

    # Outer border
    c.setStrokeColor(C_BORDER)
    c.setLineWidth(0.8)
    c.rect(x, y, total_w, top_y - y, stroke=1, fill=0)
    c.restoreState()
    return y


def build_page_2(c: canvas.Canvas) -> None:
    draw_header(
        c,
        2,
        2,
        "Port-by-Port Cable Map, Baumer M8 Pinout, System Signal Flow & Power-On Sequence",
    )
    draw_footer(c)

    # =========================================================================
    # SECTION 1: END-TO-END SYSTEM SIGNAL & DATA FLOW (TOP STRIP)
    # =========================================================================
    c.saveState()
    c.setFillColor(C_SLATE)
    c.setFont("Helvetica-Bold", 8.8)
    c.drawString(16, PAGE_H - 54, "1. SYSTEM ARCHITECTURE & LIVE DATA FLOW")
    c.restoreState()

    flow_y = PAGE_H - 118
    flow_h = 54
    draw_box(
        c, 16, flow_y, 148, flow_h,
        "1. Optical Capture",
        ["460x60 Bar Light + Baumer", "VCXG.2-32C (6mm C-Mount)", "Hardware capped @ 15.0 FPS"],
        header_color=W_GIGE, border_color=W_GIGE, title_size=7.6, body_size=6.6,
    )
    draw_box(
        c, 186, flow_y, 152, flow_h,
        "2. Edge AI (Hailo-8L)",
        ["Pi 5 Direct ETH0 (32MB UDP)", "Linear WB LUT -> YOLOv8s", "13 TOPS NPU + ByteTrack"],
        header_color=C_NAVY, border_color=W_GIGE, title_size=7.6, body_size=6.6,
    )
    draw_box(
        c, 360, flow_y, 152, flow_h,
        "3. Counting & Audit DB",
        ["Per-Crate Mode Voting (15f)", "Tripwire ID-Switch Dedup", "Async SQLite WAL (FULL)"],
        header_color=colors.HexColor("#0F766E"), border_color=C_AQUA, title_size=7.6, body_size=6.6,
    )
    draw_box(
        c, 534, flow_y, 138, flow_h,
        "4A. Line-Side Kiosk",
        ["7\" Screen on Pi HDMI0", "127.0.0.1:5050 Fullscreen", "100% Offline @ 15 FPS"],
        header_color=W_HDMI, border_color=W_HDMI, title_size=7.6, body_size=6.6,
    )
    draw_box(
        c, 692, flow_y, 134, flow_h,
        "4B. Plant LAN & Reports",
        ["USB 3.0 eth1 -> Switch", "goosevision.local:5050", "PIN-Protected CSV / PDF"],
        header_color=W_LAN, border_color=W_LAN, title_size=7.6, body_size=6.6,
    )

    mid_y = flow_y + flow_h / 2
    draw_wire(c, [(164, mid_y), (186, mid_y)], W_GIGE, width=2.2)
    draw_wire(c, [(338, mid_y), (360, mid_y)], C_NAVY, width=2.2)
    # Parallel outputs from Stage 3 (Counting & Audit DB) to BOTH 4A (Local HDMI Kiosk) and 4B (Plant LAN)
    draw_wire(c, [(512, mid_y), (534, mid_y)], W_HDMI, width=2.2)
    draw_wire(
        c,
        [(512, flow_y + 10), (523, flow_y + 10), (523, flow_y - 7), (759, flow_y - 7), (759, flow_y)],
        W_LAN, width=2.0,
    )

    # =========================================================================
    # SECTION 2: PORT-BY-PORT CONNECTION TABLE (LEFT/MAIN)
    # =========================================================================
    c.saveState()
    c.setFillColor(C_SLATE)
    c.setFont("Helvetica-Bold", 8.8)
    c.drawString(16, PAGE_H - 138, "2. PORT-BY-PORT WIRING & CONNECTION SCHEDULE")
    c.restoreState()

    conn_rows = [
        ["C1", "Switch Socket #1 (230V AC)", "Official Pi 5 27W PSU (#5)", "Pi 5 USB-C Power-IN", "Use UPS; verify green LED after boot"],
        ["C2", "Switch Socket #2 (230V AC)", "AC Mains Cord (#8)", "24V SMPS L / N / Earth (#11)", "Confirm 60W-75W (24V >= 2.5A)"],
        ["C3", "24V SMPS (+24V / 0V)", "24V DC Terminal / Wago", "Baumer M8: Brown(+24V) Blue(0V)", "!Insulate other 6 wires individually"],
        ["C4", "24V SMPS (+24V / 0V)", "24V DC Terminal / Wago", "Vision Bar Light 460x60 (#10)", "Verify polarity; angle to avoid glare"],
        ["C5", "Pi 5 Onboard ETH0 (Built-in)", "Cat6 GigE Cable (#9)", "Baumer VCXG.2-32C RJ45 (#6)", "!DIRECT ONLY — never via switch"],
        ["C6", "Pi 5 HDMI0 (Next to USB-C)", "Micro-HDMI to HDMI (#14)", "7\" HDMI Screen Video IN (#12)", "Plug BEFORE power-on for kiosk"],
        ["C7", "Pi 5 USB 2.0 Port", "USB-A to USB-C Cable (#13)", "7\" Screen Touch / Power (#12)", "Use dedicated 5V PSU if screen >1A"],
        ["C8", "Pi 5 Blue USB 3.0 Port", "USB 3.0 GigE Adapter (eth1)", "Ethernet Switch Port 1 (#16)", "RTL8153 (ZEB-UTE101 / UE300)"],
        ["C9", "Ethernet Switch Port 2 (#16)", "Cat6 Patch Cable (Extra)", "Milma Plant LAN / Router", "Serves http://goosevision.local:5050"],
        ["C10", "Pi 5 Internal Stack (#1-4)", "PCIe FFC + 16mm Header", "Hailo-8L HAT + Active Cooler", "Check ribbon seated inside Metal Case"],
    ]
    tbl_bottom = draw_table(
        c,
        16,
        PAGE_H - 144,
        col_widths=[30, 148, 148, 182, 302],
        headers=["ID", "Source (From)", "Cable / Interface", "Destination (To)", "Engineer Check & Safety Note"],
        rows=conn_rows,
        row_h=17.5,
        header_h=19,
        font_size=6.9,
    )

    # =========================================================================
    # SECTION 3 (BOTTOM LEFT): BAUMER 8-PIN M8 WIRE COLOR REFERENCE
    # =========================================================================
    sec3_top = tbl_bottom - 16
    c.saveState()
    c.setFillColor(C_SLATE)
    c.setFont("Helvetica-Bold", 8.8)
    c.drawString(16, sec3_top + 4, "3. BAUMER VCXG.2-32C 8-PIN POWER / I/O CABLE")
    c.restoreState()

    m8_rows = [
        ["*Brown", "+24V DC Supply (+Vs)", "CONNECT -> SMPS +24V Bus (12-24V DC)"],
        ["*Blue", "0V DC Ground (GND)", "CONNECT -> SMPS 0V Bus"],
        ["White / Yellow", "Opto-Isolated Input (Trigger)", "!DO NOT CONNECT — Tape/Heat-shrink"],
        ["Black / Grey", "Opto-Isolated Output (Flash)", "!DO NOT CONNECT — Tape/Heat-shrink"],
        ["Pink / Red", "Bidirectional GPIO Lines", "!DO NOT CONNECT — Tape/Heat-shrink"],
    ]
    draw_table(
        c,
        16,
        sec3_top - 2,
        col_widths=[78, 132, 180],
        headers=["Wire Color", "Baumer Signal", "Kottayam Field Action"],
        rows=m8_rows,
        row_h=16.5,
        header_h=18,
        font_size=6.7,
    )

    # =========================================================================
    # SECTION 4 (BOTTOM RIGHT): 6-STEP SAFE POWER-ON & HANDOVER SEQUENCE
    # =========================================================================
    c.saveState()
    c.setFillColor(C_SLATE)
    c.setFont("Helvetica-Bold", 8.8)
    c.drawString(422, sec3_top + 4, "4. FIELD POWER-ON & COMMISSIONING SEQUENCE (IN ORDER)")

    box_h = 101
    box_y = sec3_top - 2 - box_h
    c.setFillColor(C_BG_LIGHT)
    c.setStrokeColor(C_BORDER)
    c.setLineWidth(0.9)
    c.roundRect(422, box_y, 404, box_h, 5, stroke=1, fill=1)

    steps = [
        ("1.", "Verify all mechanical mounts & cables (HDMI0 + Baumer eth0 + 24V polarity) BEFORE power."),
        ("2.", "Switch ON Socket #2 (24V SMPS): confirm 460x60 Bar Light glows & Baumer rear LED is GREEN."),
        ("3.", "Switch ON Socket #1 (Pi 5 27W PSU): wait ~45 s for fullscreen Vision kiosk on 7\" screen."),
        ("4.", "Unlock HMI (PIN: 098765) -> Rotate orientation -> Adjust Exposure -> Calibrate WB on grey card."),
        ("5.", "Save WB profile (\"Milma Kottayam - Line 1\") & confirm green badge reads WB: LOCKED."),
        ("6.", "Click RESET (type RESET) -> run 10 test crates -> verify 15 FPS, 0 drops & export sample PDF."),
    ]
    sy = sec3_top - 17
    for num, txt in steps:
        c.setFillColor(W_GIGE)
        c.setFont("Helvetica-Bold", 7.2)
        c.drawString(431, sy, num)
        c.setFillColor(C_TEXT)
        c.setFont("Helvetica", 7.0)
        c.drawString(444, sy, txt)
        sy -= 14.8
    c.restoreState()


def main() -> None:
    c = canvas.Canvas(OUT_PDF, pagesize=landscape(A4))
    c.setTitle("Vision Field Connection & Wiring Diagram - Milma Kottayam")
    c.setAuthor("Goose Industrial Solutions Pvt Ltd")
    c.setSubject("Hardware Connection & Wiring Diagram for Milma Kottayam Dairy")

    build_page_1(c)
    c.showPage()
    build_page_2(c)
    c.showPage()
    c.save()
    print(f"✓ Generated {OUT_PDF}")


if __name__ == "__main__":
    main()
