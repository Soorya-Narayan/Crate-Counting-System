#!/usr/bin/env python3
"""
Generate a 1-page printable Pre-Dispatch Packing & QA Sign-Off Checklist PDF
for the Headless Vision Appliance shipping to Milma Kottayam Dairy.
Goose Industrial Solutions Pvt Ltd | Powered by MEXai

Output: Vision_Kottayam_Packing_Checklist.pdf
Run:    python3 scripts/generate_packing_checklist.py
"""

from __future__ import annotations

import os
from typing import List, Tuple

from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGO_GOOSE = os.path.join(REPO_ROOT, "static", "img", "goose_brand_logo.png")
LOGO_MEXAI = os.path.join(REPO_ROOT, "static", "img", "mexai_logo.png")
LOGO_MILMA = os.path.join(REPO_ROOT, "static", "img", "milma_client_logo.png")
OUT_PDF = os.path.join(REPO_ROOT, "Vision_Kottayam_Packing_Checklist.pdf")

PAGE_W, PAGE_H = A4  # 595.28 x 841.89 pt

C_OBSIDIAN = colors.HexColor("#0B1220")
C_NAVY = colors.HexColor("#111C30")
C_SLATE = colors.HexColor("#1E293B")
C_TEXT = colors.HexColor("#0F172A")
C_MUTED = colors.HexColor("#475569")
C_SUBTLE = colors.HexColor("#64748B")
C_BORDER = colors.HexColor("#CBD5E1")
C_BG_LIGHT = colors.HexColor("#F8FAFC")
C_BG_TINT = colors.HexColor("#EFF6FF")
C_BG_WARN = colors.HexColor("#FFFBEB")
C_AZURE = colors.HexColor("#0284C7")
C_AZURE_LIGHT = colors.HexColor("#18A8FF")
C_DANGER = colors.HexColor("#B91C1C")
C_WHITE = colors.white


def draw_logo(c: canvas.Canvas, path: str, x: float, y: float, max_h: float) -> float:
    if not os.path.exists(path):
        return 0.0
    with PILImage.open(path) as im:
        iw, ih = im.size
    w = max_h * (iw / float(ih))
    c.drawImage(path, x, y, width=w, height=max_h, mask="auto")
    return w


def draw_header(c: canvas.Canvas) -> None:
    hh = 54
    c.saveState()
    c.setFillColor(C_OBSIDIAN)
    c.rect(0, PAGE_H - hh, PAGE_W, hh, stroke=0, fill=1)
    c.setFillColor(C_AZURE_LIGHT)
    c.rect(0, PAGE_H - hh, PAGE_W, 2.5, stroke=0, fill=1)

    lx = 24
    ly = PAGE_H - 36
    w1 = draw_logo(c, LOGO_GOOSE, lx, ly, 20)
    lx += w1 + 9
    c.setStrokeColor(colors.HexColor("#334155"))
    c.setLineWidth(0.8)
    c.line(lx - 4.5, ly + 2, lx - 4.5, ly + 18)
    w2 = draw_logo(c, LOGO_MEXAI, lx, ly + 1, 18)
    lx += w2 + 9
    c.line(lx - 4.5, ly + 2, lx - 4.5, ly + 18)
    draw_logo(c, LOGO_MILMA, lx, ly, 20)

    c.setFillColor(C_WHITE)
    c.setFont("Helvetica-Bold", 12.5)
    c.drawRightString(PAGE_W - 24, PAGE_H - 24, "PRE-DISPATCH PACKING & QA CHECKLIST")
    c.setFillColor(colors.HexColor("#94A3B8"))
    c.setFont("Helvetica", 8.0)
    c.drawRightString(PAGE_W - 24, PAGE_H - 38, "Milma Kottayam Dairy  |  Headless Vision Appliance (No Local Screen)")
    c.restoreState()


def draw_footer(c: canvas.Canvas) -> None:
    c.saveState()
    c.setStrokeColor(C_BORDER)
    c.setLineWidth(0.6)
    c.line(24, 24, PAGE_W - 24, 24)
    c.setFillColor(C_SUBTLE)
    c.setFont("Helvetica", 6.8)
    c.drawString(24, 13, "Goose Industrial Solutions Pvt Ltd  |  Powered by MEXai  |  Include signed copy inside shipping carton")
    c.drawRightString(PAGE_W - 24, 13, "Vision v2.1  |  Tailscale: milma-vision-kottayam (100.83.12.49)")
    c.restoreState()


def draw_section_table(
    c: canvas.Canvas,
    x: float,
    top_y: float,
    w: float,
    title: str,
    rows: List[Tuple[str, str, str, str]],
    row_h: float = 15.2,
) -> float:
    """rows = [(bom_no, item_name, qty, note), ...]"""
    c.saveState()
    # Section header bar
    sh = 16.5
    y = top_y - sh
    c.setFillColor(C_NAVY)
    c.rect(x, y, w, sh, stroke=0, fill=1)
    c.setFillColor(C_WHITE)
    c.setFont("Helvetica-Bold", 7.6)
    c.drawString(x + 6, y + 5, title)

    # Column header labels on right side of bar
    col_chk_x = x + 6
    col_no_x = x + 22
    col_item_x = x + 46
    col_qty_x = x + 242
    col_note_x = x + 272
    c.setFillColor(C_AZURE_LIGHT)
    c.setFont("Helvetica-Bold", 6.8)
    c.drawString(col_qty_x, y + 5.2, "QTY")
    c.drawString(col_note_x, y + 5.2, "SPECIFICATION / PACKING CHECK")

    for idx, (no, item, qty, note) in enumerate(rows):
        y -= row_h
        c.setFillColor(C_WHITE if idx % 2 == 0 else C_BG_LIGHT)
        c.rect(x, y, w, row_h, stroke=0, fill=1)
        c.setStrokeColor(C_BORDER)
        c.setLineWidth(0.45)
        c.line(x, y, x + w, y)

        # Checkbox square
        c.setStrokeColor(C_SLATE)
        c.setLineWidth(0.85)
        c.rect(col_chk_x, y + 3.4, 8.2, 8.2, stroke=1, fill=0)

        if no.startswith("!"):
            c.setFillColor(C_DANGER)
            c.setFont("Helvetica-Bold", 6.8)
            c.drawString(col_no_x, y + 4.8, no[1:])
        else:
            c.setFillColor(C_SUBTLE)
            c.setFont("Helvetica-Bold", 6.8)
            c.drawString(col_no_x, y + 4.8, no)

        if item.startswith("!"):
            c.setFillColor(C_DANGER)
            c.setFont("Helvetica-Bold", 7.1)
            c.drawString(col_item_x, y + 4.8, item[1:])
        else:
            c.setFillColor(C_TEXT)
            c.setFont("Helvetica-Bold", 7.1)
            c.drawString(col_item_x, y + 4.8, item)

        c.setFillColor(C_TEXT)
        c.setFont("Helvetica-Bold", 7.0)
        c.drawString(col_qty_x + 4, y + 4.8, qty)

        c.setFillColor(C_MUTED)
        c.setFont("Helvetica", 6.8)
        c.drawString(col_note_x, y + 4.8, note)

    c.setStrokeColor(C_BORDER)
    c.setLineWidth(0.8)
    c.rect(x, y, w, top_y - y, stroke=1, fill=0)
    c.restoreState()
    return y


def main() -> None:
    c = canvas.Canvas(OUT_PDF, pagesize=A4)
    c.setTitle("Vision Pre-Dispatch Packing & QA Checklist - Milma Kottayam")
    c.setAuthor("Goose Industrial Solutions Pvt Ltd")

    draw_header(c)
    draw_footer(c)

    margin = 24
    usable_w = PAGE_W - 2 * margin
    y = PAGE_H - 64

    # Headless dispatch note strip
    c.saveState()
    c.setFillColor(C_BG_TINT)
    c.setStrokeColor(C_AZURE)
    c.setLineWidth(0.9)
    c.roundRect(margin, y - 24, usable_w, 24, 4, stroke=1, fill=1)
    c.setFillColor(C_NAVY)
    c.setFont("Helvetica-Bold", 7.4)
    c.drawString(
        margin + 8,
        y - 10,
        "CONFIGURATION: HEADLESS INDUSTRIAL APPLIANCE (NO LOCAL SCREEN — 7\" HDMI screen & display cables intentionally omitted)",
    )
    c.setFillColor(C_MUTED)
    c.setFont("Helvetica", 6.9)
    c.drawString(
        margin + 8,
        y - 19.5,
        "Site HMI: Plant PC / Tablet / Engineer Laptop via Ethernet Switch (http://goosevision.local:5050)  |  Pune Support: http://milma-vision-kottayam:5050",
    )
    c.restoreState()
    y -= 31

    # Section A: Compute Core
    y = draw_section_table(
        c, margin, y, usable_w,
        "A. CORE CONTROLLER (PRE-ASSEMBLED)",
        [
            ("#1", "Raspberry Pi 5 (8 GB RAM)", "1", "Mounted inside metal case; PCIe Gen 3 enabled"),
            ("#2", "MicroSD Card (High-Endurance)", "1", "Pre-flashed with Vision OS, milma_best.hef & Tailscale"),
            ("#3", "Hailo-8L AI HAT+ (13 TOPS)", "1", "Seated with PCIe FFC ribbon + 16 mm GPIO stacking header"),
            ("#4", "Official Raspberry Pi Active Cooler", "1", "Thermal pads fitted; PWM fan connected & verified"),
            ("#5", "Official Pi 5 27W Power Supply", "1", "5.1V / 5.0A USB-C PD (label: C1 -> PI 5 USB-C POWER)"),
            ("#12", "Industrial Metal Case for Pi 5", "1", "PI5-CASE-D with standoffs & screws; keep vents unobstructed"),
        ],
    )
    y -= 7

    # Section B: Camera, Optics & Lighting
    y = draw_section_table(
        c, margin, y, usable_w,
        "B. INDUSTRIAL CAMERA, OPTICS & LIGHTING",
        [
            ("#6", "Baumer VCXG.2-32C GigE Camera", "1", "3.2 MP color (169.254.123.85); protective lens cap fitted"),
            ("#7", "6 mm 1/1.8\" C-Mount Lens", "1", "Verify focus & iris locking thumbscrews present"),
            ("#8", "Baumer 8-Pin M8 Power Cable + AC Cord", "1 set", "M8 flying lead (Brown +24V, Blue 0V) + SMPS AC mains cord"),
            ("#9", "Shielded Cat6 GigE Cable (Camera)", "1", "Label: C5 -> CAMERA DIRECT TO PI ETH0 ONLY"),
            ("#10", "Vision Bar Light (460 x 60 mm)", "1", "24V DC industrial LED bar + power pigtail"),
            ("CAL", "Matte White / 18% Grey Calib. Card", "1", "Clean, flat card for on-site Kottayam WB calibration"),
        ],
    )
    y -= 7

    # Section C: Power & Dual-Gigabit Networking (Critical for Headless)
    y = draw_section_table(
        c, margin, y, usable_w,
        "C. POWER & HEADLESS NETWORKING",
        [
            ("#11", "24V DC Industrial SMPS (60W-75W)", "1", "Min 2.5A-3A output; powers BOTH Baumer camera & Bar Light"),
            ("#14", "Switch Sockets (230V AC)", "2", "Socket #1 (Pi 5 PSU) + Socket #2 (24V SMPS)"),
            ("TERM", "24V Terminal Block / Wago + Tape", "1 set", "Splits +24V/0V to cam & light + heat-shrink for 6 unused wires"),
            ("!ADD", "!USB 3.0 Gigabit Adapter (eth1)", "1", "REQUIRED: Zebronics ZEB-UTE101 / TP-Link UE300 (RTL8153)"),
            ("#13", "Ethernet Switch + Power Adapter", "1", "Connects Pi eth1 (Port 1), Plant LAN/4G (Port 2), Laptop (Port 3)"),
            ("LAN", "Extra Cat6 Patch Cables (1.5-3 m)", "2", "1x Pi eth1 -> Switch; 1x Switch -> Plant LAN / Laptop"),
        ],
    )
    y -= 7

    # Section D: Mounting, Docs & Recommended Field Spares
    y = draw_section_table(
        c, margin, y, usable_w,
        "D. MOUNTING, DOCS & OPTIONAL SPARES",
        [
            ("MNT", "Camera + Bar Light Mounting Brackets", "1 set", "Overhead rigid L-bracket, M3/M4 screws, bar light clamps"),
            ("BOX", "IP65 Panel Enclosure + Cable Glands", "1", "Protects Pi, SMPS, sockets & switch from dairy washdown"),
            ("DOC", "Laminated Wiring Diagram + Handover", "1 set", "Printed Connection Diagram (2p) + Engineer Handover Guide"),
            ("OPT", "600VA UPS (Local or Shipped)", "1", "Strongly recommended on dairy floor for power-cut safety"),
            ("OPT", "Pi 5 RTC Battery / Spare Cloned SD", "1 ea", "Offline clock accuracy + 2-min field SD swap insurance"),
            ("OPT", "4G LTE Router + Active Data SIM", "1", "Only if Milma plant LAN has no outbound internet for Pune"),
        ],
    )
    y -= 7

    # Section E: Pre-Shipment Software & Bench QA Sign-Off
    y = draw_section_table(
        c, margin, y, usable_w,
        "E. PRE-SHIPMENT BENCH QA CHECKS",
        [
            ("QA1", "Latest Code + 60/60 Pi Unit Tests", "OK", "Git main synced + 'sync' run; milma-vision.service active"),
            ("QA2", "Live Baumer 15 FPS Bench Test", "OK", "Verify 15.0 FPS, 0.0 incomplete/min, green/orange/purple detect"),
            ("QA3", "Tailscale Pune Remote Check", "OK", "milma-vision-kottayam (100.83.12.49) tested over cellular"),
            ("QA4", "Supervisor PIN & Clean Shift DB", "OK", "PIN configured; RESET ALL DATA run so Shift #1 starts at 0"),
            ("QA5", "Physical Cable Labels Attached", "OK", "Tags C1-C8 affixed on cables; unused M8 leads insulated"),
        ],
        row_h=14.5,
    )
    y -= 10

    # Sign-off block
    c.saveState()
    sh = 56
    c.setFillColor(C_BG_WARN)
    c.setStrokeColor(C_BORDER)
    c.setLineWidth(0.9)
    c.roundRect(margin, y - sh, usable_w, sh, 5, stroke=1, fill=1)

    c.setFillColor(C_NAVY)
    c.setFont("Helvetica-Bold", 7.8)
    c.drawString(margin + 10, y - 13, "DISPATCH & RECEIPT SIGN-OFF")

    fields = [
        ("Packed By (Name & Sign):", margin + 10, y - 30, 170),
        ("QA Verified By (Pune):", margin + 195, y - 30, 165),
        ("Dispatch Date / Waybill:", margin + 375, y - 30, 160),
        ("Received at Milma Kottayam By:", margin + 10, y - 48, 250),
        ("Condition on Arrival (OK / Remarks):", margin + 275, y - 48, 260),
    ]
    c.setFont("Helvetica-Bold", 6.8)
    c.setStrokeColor(C_SUBTLE)
    c.setLineWidth(0.6)
    for label, fx, fy, fw in fields:
        c.setFillColor(C_MUTED)
        c.drawString(fx, fy, label)
        lw = c.stringWidth(label, "Helvetica-Bold", 6.8)
        c.line(fx + lw + 4, fy - 1.5, fx + fw, fy - 1.5)
    c.restoreState()

    c.showPage()
    c.save()
    print(f"✓ Generated {OUT_PDF}")


if __name__ == "__main__":
    main()
