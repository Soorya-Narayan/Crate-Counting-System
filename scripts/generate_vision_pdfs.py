#!/usr/bin/env python3
"""
Generate two executive-grade branded PDFs for Goose Industrial Solutions Pvt Ltd (Powered by MEXai):
  1. Vision_Product_Brochure_Goose_MEXai.pdf          — Client & Marketing Product Brochure
  2. Vision_Kottayam_Engineer_Handover_Guide.pdf      — Field Engineer Connections, Architecture & Handover Guide

Run: python3 scripts/generate_vision_pdfs.py
"""

from __future__ import annotations

import os
from typing import List, Optional, Tuple

from PIL import Image as PILImage
from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image as RLImage,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGO_GOOSE = os.path.join(REPO_ROOT, "static", "img", "goose_brand_logo.png")
LOGO_MEXAI = os.path.join(REPO_ROOT, "static", "img", "mexai_logo.png")
LOGO_MILMA = os.path.join(REPO_ROOT, "static", "img", "milma_client_logo.png")
LIVE_CAPTURE = os.path.join(REPO_ROOT, "docs", "assets", "vision_live_capture.jpg")

OUT_BROCHURE = os.path.join(REPO_ROOT, "Vision_Product_Brochure_Goose_MEXai.pdf")
OUT_ENGINEER = os.path.join(REPO_ROOT, "Vision_Kottayam_Engineer_Handover_Guide.pdf")

# Brand Palette (Industrial Obsidian + Goose Azure/Aqua + MEXai Slate/Cyan)
C_OBSIDIAN = colors.HexColor("#0B1220")
C_NAVY = colors.HexColor("#111C30")
C_SLATE_DARK = colors.HexColor("#1E293B")
C_TEXT = colors.HexColor("#0F172A")
C_MUTED = colors.HexColor("#475569")
C_SUBTLE = colors.HexColor("#64748B")
C_BORDER = colors.HexColor("#CBD5E1")
C_BG_CARD = colors.HexColor("#F8FAFC")
C_BG_TINT = colors.HexColor("#EFF6FF")
C_BG_WARN = colors.HexColor("#FFFBEB")
C_BG_DANGER = colors.HexColor("#FEF2F2")
C_BG_PASS = colors.HexColor("#ECFDF5")

C_AZURE = colors.HexColor("#0284C7")
C_AZURE_LIGHT = colors.HexColor("#18A8FF")
C_AQUA = colors.HexColor("#0F9D8A")
C_AQUA_BRIGHT = colors.HexColor("#2CE6C8")
C_PURPLE = colors.HexColor("#9333EA")
C_WARN = colors.HexColor("#B45309")
C_DANGER = colors.HexColor("#B91C1C")
C_PASS = colors.HexColor("#15803D")

PAGE_W, PAGE_H = A4
MARGIN = 15 * mm
USABLE_W = PAGE_W - 2 * MARGIN


def scaled_image(path: str, max_h_mm: float, max_w_mm: Optional[float] = None) -> RLImage:
    """Create a ReportLab Image preserving exact aspect ratio."""
    with PILImage.open(path) as im:
        iw, ih = im.size
    ratio = iw / float(ih)
    h = max_h_mm * mm
    w = h * ratio
    if max_w_mm is not None and w > max_w_mm * mm:
        w = max_w_mm * mm
        h = w / ratio
    return RLImage(path, width=w, height=h)


def make_styles():
    base = getSampleStyleSheet()
    return {
        "hero_kicker": ParagraphStyle(
            "hero_kicker",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=11,
            textColor=C_AQUA_BRIGHT,
            spaceAfter=3,
        ),
        "hero_title": ParagraphStyle(
            "hero_title",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=24,
            leading=28,
            textColor=colors.white,
            spaceAfter=4,
        ),
        "hero_title_sm": ParagraphStyle(
            "hero_title_sm",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=18,
            leading=22,
            textColor=colors.white,
            spaceAfter=4,
        ),
        "hero_sub": ParagraphStyle(
            "hero_sub",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=10,
            leading=14,
            textColor=colors.HexColor("#CBD5E1"),
        ),
        "sec_kicker": ParagraphStyle(
            "sec_kicker",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=7.5,
            leading=10,
            textColor=C_AZURE,
            spaceAfter=2,
        ),
        "h1": ParagraphStyle(
            "h1",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=14.5,
            leading=18,
            textColor=C_OBSIDIAN,
            spaceAfter=6,
        ),
        "h2": ParagraphStyle(
            "h2",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=13.5,
            textColor=C_OBSIDIAN,
            spaceAfter=3,
        ),
        "body": ParagraphStyle(
            "body",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.8,
            leading=12.6,
            textColor=C_TEXT,
            spaceAfter=4,
        ),
        "body_sm": ParagraphStyle(
            "body_sm",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.1,
            leading=11.4,
            textColor=C_MUTED,
        ),
        "bullet": ParagraphStyle(
            "bullet",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=12,
            leftIndent=10,
            firstLineIndent=-8,
            textColor=C_TEXT,
            spaceAfter=3,
        ),
        "code": ParagraphStyle(
            "code",
            parent=base["Normal"],
            fontName="Courier",
            fontSize=7.8,
            leading=10.8,
            textColor=colors.HexColor("#0F172A"),
            backColor=colors.HexColor("#F1F5F9"),
            borderPadding=4,
        ),
        "kpi_num": ParagraphStyle(
            "kpi_num",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=16,
            leading=19,
            textColor=C_OBSIDIAN,
            alignment=TA_CENTER,
        ),
        "kpi_lbl": ParagraphStyle(
            "kpi_lbl",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=7.2,
            leading=9.5,
            textColor=C_AZURE,
            alignment=TA_CENTER,
        ),
        "kpi_sub": ParagraphStyle(
            "kpi_sub",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=7.3,
            leading=9.8,
            textColor=C_MUTED,
            alignment=TA_CENTER,
        ),
        "tbl_hdr": ParagraphStyle(
            "tbl_hdr",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.0,
            leading=10.5,
            textColor=colors.white,
        ),
        "tbl_cell": ParagraphStyle(
            "tbl_cell",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.0,
            leading=11.0,
            textColor=C_TEXT,
        ),
        "tbl_key": ParagraphStyle(
            "tbl_key",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.0,
            leading=11.0,
            textColor=C_OBSIDIAN,
        ),
        "caption": ParagraphStyle(
            "caption",
            parent=base["Normal"],
            fontName="Helvetica-Oblique",
            fontSize=7.6,
            leading=10.2,
            textColor=C_SUBTLE,
            alignment=TA_CENTER,
        ),
    }


def make_page_chrome(footer_left: str, doc_tag: str):
    def _draw(canvas, doc):
        canvas.saveState()
        # Subtle top hairline on interior pages
        if doc.page > 1:
            canvas.setStrokeColor(C_BORDER)
            canvas.setLineWidth(0.5)
            canvas.line(MARGIN, PAGE_H - 11 * mm, PAGE_W - MARGIN, PAGE_H - 11 * mm)
            canvas.setFont("Helvetica-Bold", 7.2)
            canvas.setFillColor(C_SUBTLE)
            canvas.drawString(MARGIN, PAGE_H - 9.2 * mm, "VISION  |  GOOSE INDUSTRIAL SOLUTIONS PVT LTD  ·  POWERED BY MEXai")
            canvas.drawRightString(PAGE_W - MARGIN, PAGE_H - 9.2 * mm, doc_tag)

        # Footer rule & text
        canvas.setStrokeColor(C_BORDER)
        canvas.setLineWidth(0.5)
        canvas.line(MARGIN, 11.5 * mm, PAGE_W - MARGIN, 11.5 * mm)
        canvas.setFont("Helvetica", 7.4)
        canvas.setFillColor(C_SUBTLE)
        canvas.drawString(MARGIN, 7.6 * mm, footer_left)
        canvas.drawRightString(PAGE_W - MARGIN, 7.6 * mm, f"Page {doc.page}")
        canvas.restoreState()

    return _draw


def hero_banner(
    st,
    kicker: str,
    title: str,
    subtitle: str,
    include_milma: bool = False,
    compact_title: bool = False,
) -> Table:
    """Dark Obsidian full-width branded cover/header banner."""
    logos = [scaled_image(LOGO_GOOSE, max_h_mm=9.5), scaled_image(LOGO_MEXAI, max_h_mm=7.8)]
    logo_widths = [18 * mm, 21 * mm]
    if include_milma and os.path.exists(LOGO_MILMA):
        logos.append(scaled_image(LOGO_MILMA, max_h_mm=9.5))
        logo_widths.append(15 * mm)

    logo_tbl = Table([logos], colWidths=logo_widths)
    logo_tbl.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))

    title_style = st["hero_title_sm"] if compact_title else st["hero_title"]
    left_flow = [
        Paragraph(kicker, st["hero_kicker"]),
        Paragraph(title, title_style),
        Paragraph(subtitle, st["hero_sub"]),
    ]

    right_w = sum(logo_widths) + 4 * mm
    tbl = Table([[left_flow, logo_tbl]], colWidths=[USABLE_W - right_w, right_w])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), C_OBSIDIAN),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (0, 0), 14),
        ("RIGHTPADDING", (1, 0), (1, 0), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 13),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 13),
        ("LINEBELOW", (0, 0), (-1, -1), 2.2, C_AZURE_LIGHT),
    ]))
    return tbl


def section_heading(st, kicker: str, title: str) -> List:
    return [
        Paragraph(kicker.upper(), st["sec_kicker"]),
        Paragraph(title, st["h1"]),
    ]


def callout_box(st, title: str, body: str, bg=C_BG_TINT, border=C_AZURE) -> Table:
    content = [
        Paragraph(f"<b>{title}</b>", ParagraphStyle(
            "co_t", parent=st["body"], fontName="Helvetica-Bold", fontSize=8.6, textColor=border, spaceAfter=2
        )),
        Paragraph(body, st["body"]),
    ]
    t = Table([[content]], colWidths=[USABLE_W])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg),
        ("BOX", (0, 0), (-1, -1), 0.7, C_BORDER),
        ("LINEBEFORE", (0, 0), (0, -1), 3.0, border),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    return t


def feature_card_grid(st, cards: List[Tuple[str, str, str]], cols: int = 2) -> Table:
    """2-column grid of subtle slate cards (tag, title, description)."""
    col_w = (USABLE_W - 6 * mm) / cols
    rows = []
    for i in range(0, len(cards), cols):
        row = []
        for tag, title, desc in cards[i : i + cols]:
            cell_content = [
                Paragraph(tag.upper(), ParagraphStyle(
                    "ctag", parent=st["sec_kicker"], fontSize=6.8, textColor=C_AQUA, spaceAfter=2
                )),
                Paragraph(title, st["h2"]),
                Paragraph(desc, st["body_sm"]),
            ]
            row.append(cell_content)
        while len(row) < cols:
            row.append("")
        rows.append(row)

    # Interleave spacer column for clean card gutters
    if cols == 2:
        spaced_rows = [[r[0], "", r[1]] for r in rows]
        t = Table(spaced_rows, colWidths=[col_w, 6 * mm, col_w])
        style_cmds = [
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ("LEFTPADDING", (0, 0), (-1, -1), 9),
            ("RIGHTPADDING", (0, 0), (-1, -1), 9),
            ("LEFTPADDING", (1, 0), (1, -1), 0),
            ("RIGHTPADDING", (1, 0), (1, -1), 0),
        ]
        for r_idx in range(len(spaced_rows)):
            for c_idx in (0, 2):
                style_cmds.extend([
                    ("BACKGROUND", (c_idx, r_idx), (c_idx, r_idx), C_BG_CARD),
                    ("BOX", (c_idx, r_idx), (c_idx, r_idx), 0.6, C_BORDER),
                ])
        t.setStyle(TableStyle(style_cmds))
        return t
    raise ValueError("Only 2-column grid supported")


# ==============================================================================
# VECTOR DIAGRAMS FOR FIELD ENGINEER HANDOVER GUIDE
# ==============================================================================
def _draw_box(d: Drawing, x: float, y: float, w: float, h: float, title: str, lines: List[str],
              fill=C_BG_CARD, stroke=C_SLATE_DARK, title_fill=C_OBSIDIAN, title_color=colors.white):
    d.add(Rect(x, y, w, h, fillColor=fill, strokeColor=stroke, strokeWidth=1.0, rx=4, ry=4))
    hdr_h = 15
    d.add(Rect(x, y + h - hdr_h, w, hdr_h, fillColor=title_fill, strokeColor=stroke, strokeWidth=0.8, rx=3, ry=3))
    d.add(String(x + w / 2.0, y + h - 10.5, title, fontName="Helvetica-Bold", fontSize=7.2,
                 fillColor=title_color, textAnchor="middle"))
    cur_y = y + h - hdr_h - 10.5
    for ln in lines:
        d.add(String(x + w / 2.0, cur_y, ln, fontName="Helvetica", fontSize=6.5,
                     fillColor=C_TEXT, textAnchor="middle"))
        cur_y -= 9.0


def _draw_arrow(d: Drawing, x1: float, y1: float, x2: float, y2: float, color=C_AZURE,
                label: str = "", label_dx: float = 0, label_dy: float = 4):
    d.add(Line(x1, y1, x2, y2, strokeColor=color, strokeWidth=1.4))
    import math
    ang = math.atan2(y2 - y1, x2 - x1)
    size = 4.5
    p1 = (x2 - size * math.cos(ang - 0.45), y2 - size * math.sin(ang - 0.45))
    p2 = (x2 - size * math.cos(ang + 0.45), y2 - size * math.sin(ang + 0.45))
    d.add(Polygon([x2, y2, p1[0], p1[1], p2[0], p2[1]], fillColor=color, strokeColor=color))
    if label:
        mx, my = (x1 + x2) / 2.0 + label_dx, (y1 + y2) / 2.0 + label_dy
        d.add(String(mx, my, label, fontName="Helvetica-Bold", fontSize=6.3, fillColor=color, textAnchor="middle"))


def build_wiring_diagram() -> Drawing:
    """Vector schematic of physical wiring, power, and dual-Gigabit isolation."""
    w = USABLE_W
    h = 200
    d = Drawing(w, h)
    d.add(Rect(0, 0, w, h, fillColor=colors.white, strokeColor=C_BORDER, strokeWidth=0.8, rx=4, ry=4))

    # Left: Baumer Camera + Bar Light + DC Power
    _draw_box(
        d, 10, 108, 132, 78,
        "BAUMER + 460x60 LIGHT",
        [
            "VCXG.2-32C (6mm C-Mount)",
            "IP: 169.254.123.85 / 16",
            "8-Pin: Brown +24V / Blue 0V",
            "15.0 FPS Capped (0x82000028)",
            "460x60 Vision Bar Light (24V)",
        ],
        fill=C_BG_TINT, stroke=C_AZURE, title_fill=C_AZURE,
    )
    _draw_box(
        d, 10, 14, 132, 66,
        "POWER & 24V SMPS",
        [
            "5V / 5A USB-C PD -> Pi 5",
            "24V SMPS (60-75W) -> Cam+LED",
            "Switch Sockets (x2) + 600VA",
            "UPS Recommended (Power-Safe)",
        ],
        fill=C_BG_WARN, stroke=C_WARN, title_fill=C_WARN,
    )

    # Center: Raspberry Pi 5 + Hailo-8L (Headless)
    _draw_box(
        d, 182, 72, 152, 114,
        "PI 5 + HAILO-8L (HEADLESS)",
        [
            "Metal Enclosure (No Local Screen)",
            "AI HAT+ 13 TOPS PCIe Gen 3",
            "eth0: 169.254.1.10/16 (Direct)",
            "eth1: USB3 ZEB-UTE101 -> Switch",
            "Service: milma-vision.service",
            "Browser HMI: :5050 (PIN Locked)",
            "SQLite WAL (synchronous=FULL)",
        ],
        fill=C_BG_CARD, stroke=C_OBSIDIAN, title_fill=C_OBSIDIAN,
    )

    # Bottom Center: Headless / Network Rule
    _draw_box(
        d, 182, 14, 152, 42,
        "HEADLESS — WIRED ETH1 ONLY",
        [
            "No local screen; no Wi-Fi in box.",
            "eth0 NEVER connects to switch.",
        ],
        fill=C_BG_DANGER, stroke=C_DANGER, title_fill=C_DANGER,
    )

    # Right Top: Ethernet Switch -> Plant LAN / Browser HMI
    _draw_box(
        d, 376, 112, 124, 74,
        "SWITCH -> PLANT LAN HMI",
        [
            "Port 1: Pi eth1 | Port 2: LAN/4G",
            "Port 3: Commissioning Laptop",
            "http://goosevision.local:5050",
            "PC / Tablet / Phone Browser",
        ],
        fill=C_BG_PASS, stroke=C_AQUA, title_fill=C_AQUA,
    )

    # Right Bottom: Tailscale Pune Support
    _draw_box(
        d, 376, 14, 124, 74,
        "PUNE REMOTE SUPPORT",
        [
            "Pre-Provisioned Tailscale VPN",
            "milma-vision-kottayam:5050",
            "IP: 100.83.12.49 (tag:milma-pi)",
            "Off: sudo tailscale down",
        ],
        fill=colors.HexColor("#F5F3FF"), stroke=C_PURPLE, title_fill=C_PURPLE,
    )

    # Arrows
    _draw_arrow(d, 142, 147, 182, 147, color=C_AZURE, label="Cat6 -> eth0", label_dy=5)
    _draw_arrow(d, 76, 80, 76, 108, color=C_WARN, label="12-24V DC", label_dx=22, label_dy=-2)
    _draw_arrow(d, 142, 55, 182, 92, color=C_WARN, label="5V 5A", label_dx=-10, label_dy=8)
    _draw_arrow(d, 334, 147, 376, 147, color=C_AQUA, label="USB3 eth1", label_dy=5)
    _draw_arrow(d, 334, 96, 376, 56, color=C_PURPLE, label="Encrypted", label_dx=14, label_dy=10)
    return d


def build_software_architecture_diagram() -> Drawing:
    """Vector diagram of the multi-threaded vision, counting, persistence, and HMI pipeline."""
    w = USABLE_W
    h = 195
    d = Drawing(w, h)
    d.add(Rect(0, 0, w, h, fillColor=colors.white, strokeColor=C_BORDER, strokeWidth=0.8, rx=4, ry=4))

    # Row 1: Frame Acquisition -> WB ISP -> Hailo YOLO -> Counting Engine
    bw, bh, gap = 112, 68, 12
    x0 = 12
    y_top = 114

    _draw_box(d, x0, y_top, bw, bh, "1. GVSP CAPTURE",
              ["baumer_camera.py", "15.0 FPS HW cap", "max_queue=2 (fresh)", "Drop incomplete pkts"],
              fill=C_BG_TINT, stroke=C_AZURE, title_fill=C_AZURE)
    _draw_box(d, x0 + (bw + gap), y_top, bw, bh, "2. LINEAR WB ISP",
              ["white_balance.py", "Linear-light LUT", "LOCKED / MANUAL / AUTO", "Drift warn + HSV check"],
              fill=C_BG_CARD, stroke=C_SLATE_DARK, title_fill=C_SLATE_DARK)
    _draw_box(d, x0 + 2 * (bw + gap), y_top, bw, bh, "3. HAILO-8L AI",
              ["hailo_detector.py", "YOLOv8s HEF 13 TOPS", "ByteTrack + IoS 0.50", "5 Dairy SKU Classes"],
              fill=C_BG_CARD, stroke=C_OBSIDIAN, title_fill=C_OBSIDIAN)
    _draw_box(d, x0 + 3 * (bw + gap), y_top, bw, bh, "4. COUNT ENGINE",
              ["counting.py (pure)", "2% exclusive assign", "Mode(15) + ID dedup", "60s last-seen prune"],
              fill=C_BG_PASS, stroke=C_AQUA, title_fill=C_AQUA)

    _draw_arrow(d, x0 + bw, y_top + bh / 2, x0 + bw + gap, y_top + bh / 2, color=C_AZURE)
    _draw_arrow(d, x0 + 2 * bw + gap, y_top + bh / 2, x0 + 2 * (bw + gap), y_top + bh / 2, color=C_SLATE_DARK)
    _draw_arrow(d, x0 + 3 * bw + 2 * gap, y_top + bh / 2, x0 + 3 * (bw + gap), y_top + bh / 2, color=C_OBSIDIAN)

    # Row 2: Async DB Writer -> SQLite WAL + Retry Queue | Flask HMI + Auth + Remote Access
    y_bot = 16
    _draw_box(d, 12, y_bot, 152, 70, "5. ASYNC DB WRITER",
              ["CrateAuditAsyncWriter", "Non-blocking queue.Queue", "Shutdown/Shift drain(5s)", "Zero video thread stalls"],
              fill=C_BG_WARN, stroke=C_WARN, title_fill=C_WARN)
    _draw_box(d, 180, y_bot, 152, 70, "6. DURABLE STORAGE",
              ["shift_logger.py (SQLite WAL)", "PRAGMA synchronous=FULL", "fsync retry JSON (5s loop)", "Auto backups/ pre-migrate"],
              fill=C_BG_CARD, stroke=C_OBSIDIAN, title_fill=C_OBSIDIAN)
    _draw_box(d, 348, y_bot, 150, 70, "7. HMI, AUTH & EXPORT",
              ["app.py + auth.py (:5050)", "6-8 digit PBKDF2 PIN lock", "Escalating IP lockout", "PDF/CSV + Tailscale status"],
              fill=colors.HexColor("#F5F3FF"), stroke=C_PURPLE, title_fill=C_PURPLE)

    # Connector from Count Engine down to Async DB Writer & HMI
    _draw_arrow(d, x0 + 3 * (bw + gap) + 28, y_top, 95, y_bot + 70, color=C_WARN, label="Crossed crate", label_dx=-6, label_dy=7)
    _draw_arrow(d, 164, y_bot + 35, 180, y_bot + 35, color=C_OBSIDIAN)
    _draw_arrow(d, 332, y_bot + 35, 348, y_bot + 35, color=C_PURPLE)
    _draw_arrow(d, x0 + 3 * (bw + gap) + 74, y_top, 426, y_bot + 70, color=C_AZURE, label="HUD + MJPEG", label_dx=-34, label_dy=1)
    return d


# ==============================================================================
# PDF 1: CLIENT & MARKETING PRODUCT BROCHURE
# ==============================================================================
def build_client_brochure_pdf(output_path: str) -> None:
    st = make_styles()
    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=14 * mm,
        bottomMargin=15 * mm,
        title="Vision — Industrial Edge-AI Crate & Pouch Inspection System | Goose Industrial Solutions",
        author="Goose Industrial Solutions Pvt Ltd",
    )

    story: List = []

    # ---- PAGE 1: COVER & OVERVIEW ----
    story.append(hero_banner(
        st,
        kicker="VISION v2.1  ·  EDGE-AI CONVEYOR INSPECTION APPLIANCE",
        title="VISION",
        subtitle="Real-Time Industrial Crate Auditing, Multi-SKU Pouch Counting & Quality Assurance — "
                 "Developed by Goose Industrial Solutions Pvt Ltd, Powered by MEXai.",
        include_milma=False,
    ))
    story.append(Spacer(1, 5 * mm))

    # 4 Hero KPI Cards
    kpi_data = [
        ("13 TOPS", "EDGE AI NPU", "Hailo-8L on-premises\nZero cloud fees"),
        ("15 FPS", "INDUSTRIAL GIGE", "Hardware-capped stream\nZero dropped frames"),
        ("20 / 20", "CRATE AUDIT", "Multi-colour pouch\nfill verification"),
        ("24 / 7", "POWER-CUT SAFE", "SQLite WAL full-sync\nPDF & CSV reports"),
    ]
    kpi_cells = []
    for num, lbl, sub in kpi_data:
        kpi_cells.append([
            Paragraph(lbl, st["kpi_lbl"]),
            Paragraph(num, st["kpi_num"]),
            Paragraph(sub.replace("\n", "<br/>"), st["kpi_sub"]),
        ])
    kw = (USABLE_W - 9 * mm) / 4.0
    kpi_tbl = Table(
        [[kpi_cells[0], "", kpi_cells[1], "", kpi_cells[2], "", kpi_cells[3]]],
        colWidths=[kw, 3 * mm, kw, 3 * mm, kw, 3 * mm, kw],
    )
    kpi_style = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    for col in (0, 2, 4, 6):
        kpi_style.extend([
            ("BACKGROUND", (col, 0), (col, 0), C_BG_CARD),
            ("BOX", (col, 0), (col, 0), 0.7, C_BORDER),
            ("LINEABOVE", (col, 0), (col, 0), 2.0, C_AZURE if col in (0, 4) else C_AQUA),
        ])
    kpi_tbl.setStyle(TableStyle(kpi_style))
    story.append(kpi_tbl)
    story.append(Spacer(1, 5 * mm))

    # Live Inspection Capture Image (crop bottom 17% desktop bezel/taskbar for clean marketing visual)
    if os.path.exists(LIVE_CAPTURE):
        brochure_crop_path = os.path.join(REPO_ROOT, "docs", "assets", "vision_live_capture_clean.jpg")
        with PILImage.open(LIVE_CAPTURE) as im:
            iw, ih = im.size
            cropped = im.crop((0, 0, iw, int(ih * 0.80)))
            cropped.save(brochure_crop_path, quality=92)
        cap_img = scaled_image(brochure_crop_path, max_h_mm=84, max_w_mm=USABLE_W / mm - 6)
        cap_wrap = Table(
            [[cap_img], [Paragraph(
                "Live Vision HUD: real-time overhead Baumer GigE Vision inspection identifying crates, "
                "individual milk pouches, approaching-crate tally, and precision tripwire crossing counts.",
                st["caption"],
            )]],
            colWidths=[USABLE_W],
        )
        cap_wrap.setStyle(TableStyle([
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("BACKGROUND", (0, 0), (-1, -1), C_BG_CARD),
            ("BOX", (0, 0), (-1, -1), 0.7, C_BORDER),
            ("TOPPADDING", (0, 0), (0, 0), 6),
            ("BOTTOMPADDING", (0, 0), (0, 0), 3),
            ("BOTTOMPADDING", (0, 1), (0, 1), 6),
        ]))
        story.append(cap_wrap)
        story.append(Spacer(1, 5 * mm))

    # Value Proposition
    story.extend(section_heading(st, "BUSINESS IMPACT", "Built for High-Speed Dairy & Packaging Dispatch Lines"))
    story.append(Paragraph(
        "<b>Vision</b> is a self-contained industrial machine-vision appliance engineered to eliminate manual tally "
        "errors, catch underfilled or mis-packed crates in real time, and deliver tamper-resistant shift audit reports "
        "on every dispatch line. Running 100% locally on an industrial Raspberry Pi 5 + Hailo-8L AI accelerator paired "
        "with a German Baumer GigE Vision camera, Vision operates reliably without internet dependency or recurring "
        "cloud processing bills.",
        st["body"],
    ))
    story.append(Spacer(1, 2 * mm))
    story.append(callout_box(
        st,
        "PROVEN IN PRODUCTION — MILMA KOTTAYAM DAIRY",
        "Classifies green, orange, and purple milk pouches alongside full crates and empty trays at 15 FPS under "
        "overhead dairy LED lighting — flagging underfilled (e.g. 18/20), empty, or overfilled crates immediately "
        "and generating signed A4 PDF & CSV shift records automatically.",
        bg=C_BG_TINT,
        border=C_AZURE,
    ))

    # ---- PAGE 2: CORE CAPABILITIES ----
    story.append(PageBreak())
    story.extend(section_heading(st, "INTELLIGENT VISION PIPELINE", "Six Industrial-Grade Engineering Pillars"))
    story.append(Paragraph(
        "Every subsystem in Vision is designed specifically for real factory floors — handling touching crates, "
        "conveyor stops, overhead LED colour shifts, sudden power cuts, and plant-LAN security out of the box.",
        st["body"],
    ))
    story.append(Spacer(1, 3 * mm))

    story.append(feature_card_grid(st, [
        (
            "ACCURATE ACCOUNTING",
            "Crate-Gated Tripwire Counting",
            "Pouches are added to shift production totals strictly when their parent crate crosses the laser "
            "tripwire. Loose pouches on the belt are tracked separately in real time and never corrupt crate tallies.",
        ),
        (
            "ANTI-FLICKER & ANTI-DOUBLE-COUNT",
            "Multi-Frame Mode Voting & ID-Switch Immunity",
            "A 15-frame sliding history votes by statistical mode (eliminating 1-frame spikes). Tracks persist "
            "during long conveyor stops (60 s last-seen pruning), and IoU-based deduplication blocks ByteTrack "
            "ID-switch double counts.",
        ),
        (
            "MULTI-SKU PRECISION",
            "Exclusive Seam Assignment & Colour Mix",
            "2% containment margin with largest-overlap assignment ensures a pouch between two touching crates "
            "is counted in exactly one crate. Tracks Green, Orange, and Purple pouch mix plus Empty Trays per crate.",
        ),
        (
            "TRUE INDUSTRIAL OPTICS",
            "Calibrate-and-Lock Linear-Light White Balance",
            "One-click grey-card calibration and Auto & Lock correct overhead dairy LED casts in linear light "
            "without shifting brightness or drifting when coloured crates pass. Includes warn-only drift monitoring.",
        ),
        (
            "ZERO DATA LOSS",
            "Power-Cut-Protected SQLite WAL Ledger",
            "Every crate crossing commits atomically in a single transaction with PRAGMA synchronous=FULL on a "
            "dedicated background writer thread, backed by a persistent fsync retry queue and live DB health alerts.",
        ),
        (
            "PLANT SECURITY & SUPPORT",
            "Supervisor PIN Lock & Encrypted Remote Support",
            "6–8 digit PBKDF2 supervisor PIN locks all settings and resets with escalating brute-force lockout "
            "and typed RESET confirmation. Optional outbound-only Tailscale tunnel enables remote support with no "
            "inbound firewall ports.",
        ),
    ]))
    story.append(Spacer(1, 5 * mm))

    story.extend(section_heading(st, "DETERMINISTIC QUALITY AUDIT", "Instant Per-Crate Fill Classification"))
    verdict_tbl = Table(
        [
            [
                Paragraph("Pouch Count", st["tbl_hdr"]),
                Paragraph("Audit Verdict", st["tbl_hdr"]),
                Paragraph("Dashboard Badge", st["tbl_hdr"]),
                Paragraph("Operational Meaning", st["tbl_hdr"]),
            ],
            [
                Paragraph("<b>20 / 20</b>", st["tbl_cell"]),
                Paragraph("<b>FILLED</b>", st["tbl_cell"]),
                Paragraph("CRATE-0012 · PASSED 20/20", st["tbl_cell"]),
                Paragraph("Nominal crate — approved for dispatch", st["tbl_cell"]),
            ],
            [
                Paragraph("<b>1 – 19 / 20</b>", st["tbl_cell"]),
                Paragraph("<b>UNDERFILLED</b>", st["tbl_cell"]),
                Paragraph("CRATE-0013 · UNDERFILLED 18/20", st["tbl_cell"]),
                Paragraph("Short-filled crate flagged immediately for supervisor QA check", st["tbl_cell"]),
            ],
            [
                Paragraph("<b>0 / 20</b>", st["tbl_cell"]),
                Paragraph("<b>EMPTY</b>", st["tbl_cell"]),
                Paragraph("CRATE-0014 · EMPTY 0/20", st["tbl_cell"]),
                Paragraph("Empty crate / tray logged separately from filled dispatch", st["tbl_cell"]),
            ],
            [
                Paragraph("<b>> 20 / 20</b>", st["tbl_cell"]),
                Paragraph("<b>OVERFILLED</b>", st["tbl_cell"]),
                Paragraph("CRATE-0015 · OVERFILLED 21/20", st["tbl_cell"]),
                Paragraph("Excess pouch detected — flagged for operator inspection", st["tbl_cell"]),
            ],
            [
                Paragraph("<b>&lt; 3 frames</b>", st["tbl_cell"]),
                Paragraph("<b>LOW CONF FLAG</b>", st["tbl_cell"]),
                Paragraph("[LOW CONF] tag in UI / PDF / CSV", st["tbl_cell"]),
                Paragraph("Fast-moving crate still logged (never dropped) and flagged for audit review", st["tbl_cell"]),
            ],
        ],
        colWidths=[26 * mm, 30 * mm, 52 * mm, USABLE_W - 108 * mm],
    )
    verdict_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), C_OBSIDIAN),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, C_BG_CARD]),
        ("GRID", (0, 0), (-1, -1), 0.5, C_BORDER),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(verdict_tbl)

    # ---- PAGE 3: OPERATOR HMI, REPORTING & CROSS-INDUSTRY APPLICATIONS ----
    story.append(PageBreak())
    story.extend(section_heading(st, "OPERATOR EXPERIENCE & COMPLIANCE", "Zero-Scroll Industrial HMI & Instant Audit Reports"))

    story.append(feature_card_grid(st, [
        (
            "LIVE MONITOR HMI",
            "Designed for Plant-Floor Kiosks & Tablets",
            "Zero-scroll full-viewport live inspection screen accessible from any browser on the plant LAN "
            "(no software installation required). Displays real-time Crates Crossed, Pouches Crossed, "
            "Approaching Crate fill count, Loose Pouches, Low-Confidence count, Active Colour Mix, and WB status.",
        ),
        (
            "AUDIT-READY EXPORTS",
            "1-Click Branded PDF & ERP-Ready CSV",
            "Generate branded A4 PDF shift reports featuring Goose, MEXai, and client logos, full per-crate "
            "audit tables (CRATE-0001..N), pouch colour breakdown, fill verdicts, and QA Supervisor / Shift "
            "In-Charge signature lines — or export Current Shift / All Shifts to CSV for Excel & ERP upload.",
        ),
        (
            "CALIBRATION WORKBENCH",
            "Interactive Options & Colour Check Tab",
            "Dedicated Options view with live exposure, tone, persistent 0/90/180/270-degree rotation, "
            "interactive click-and-drag grey-card WB calibration, saved SQLite lighting profiles, real-time "
            "stream health readout, and per-colour HSV verification.",
        ),
        (
            "RESILIENCE BY DESIGN",
            "Self-Healing Camera & Zero Black Flicker",
            "Hardware-capped 15 FPS GigE Vision streaming automatically discards corrupt UDP frames, holds "
            "the last clean frame across micro-gaps without advancing counts, auto-reconnects after camera "
            "power-cycles, and displays clear diagnostics if a cable is unplugged.",
        ),
    ]))
    story.append(Spacer(1, 6 * mm))

    story.extend(section_heading(st, "SCALABLE PLATFORM", "Adaptable Beyond Dairy — Custom Trained for Any Conveyor SKU"))
    story.append(Paragraph(
        "The Vision hardware and software platform is modular. By retraining the MEXai edge neural network on your "
        "specific product packaging, the exact same appliance deploys rapidly across multiple industries:",
        st["body"],
    ))
    story.append(Spacer(1, 2 * mm))
    industries = [
        ("<b>Dairy & Cold Chain:</b> Milk pouches, curd cups, butter cartons, paneer packs in plastic crates and trays."),
        ("<b>Beverages & Bottling:</b> PET bottles, glass crates, tetra-pack trays, and shrink-wrapped multipacks."),
        ("<b>Food, Bakery & Confectionery:</b> Bread crates, biscuit cartons, snack pouches, and packaged trays."),
        ("<b>Pharma & Personal Care:</b> Blister shippers, medicine boxes, cosmetic bottles, and master dispatch cartons."),
        ("<b>Warehouse & Logistics:</b> Outbound pallet/crate verification, conveyor dispatch counting, and SKU sorting."),
    ]
    for item in industries:
        story.append(Paragraph(f"&#8226;  {item}", st["bullet"]))
    story.append(Spacer(1, 4 * mm))

    story.append(callout_box(
        st,
        "DEPLOYMENT & SECURITY ASSURANCE FOR PLANT IT TEAMS",
        "Vision runs 100% locally inside your plant LAN with zero cloud video uploads. Optional remote engineering "
        "support uses an encrypted outbound-only Tailscale tunnel locked strictly to ports 22 & 5050 on this single "
        "device (zero inbound firewall ports opened, zero access to the plant LAN or camera network), and plant staff "
        "can disconnect it anytime with a single command: <b>sudo tailscale down</b>.",
        bg=C_BG_PASS,
        border=C_AQUA,
    ))

    # ---- PAGE 4: TECHNICAL SPECIFICATIONS & CONTACT ----
    story.append(PageBreak())
    story.extend(section_heading(st, "TECHNICAL DATASHEET", "Hardware, AI & System Specifications"))

    specs = [
        ("Edge Compute & AI NPU", "Raspberry Pi 5 (64-bit ARM) + Hailo-8L 13 TOPS PCIe Gen 2 AI HAT+ (auto-failover to ARM64 NCNN)"),
        ("Industrial Camera", "Baumer VCXG.2-32C 3.2 MP (2048x1536) GigE Vision CMOS, C-Mount lens, hardware-capped 15.0 FPS"),
        ("AI Vision Model", "Custom MEXai YOLOv8s compiled to Hailo HEF — 5 classes (crate, empty_tray, green/orange/purple pouch)"),
        ("Counting & Tracking", "ByteTrack + IoS 0.50 dedup, 2% exclusive seam assignment, 15-frame mode voting, 60 s stop immunity, 2 s IoU ID-switch dedup"),
        ("Colour & Optics ISP", "Linear-light LUT white balance (LOCKED / MANUAL / AUTO), grey-card calibration, Auto & Lock, drift monitor, 0/90/180/270 deg rotation"),
        ("Database & Durability", "SQLite WAL with PRAGMA synchronous=FULL, async off-thread writer, bounded fsync retry queue, automatic pre-migration backups"),
        ("Network Architecture", "Dual Gigabit Ethernet: isolated eth0 (169.254.1.10/16) for Baumer camera; USB 3.0 Gigabit eth1 for plant LAN / 4G router"),
        ("Operator HMI", "Zero-scroll browser dashboard on port 5050 (works on desktop, tablet, industrial kiosk), MJPEG + snapshot fallback"),
        ("Reporting & Exports", "1-click branded A4 PDF Crate Audit Report (with QA sign-off) and Current/All-Shifts CSV exports"),
        ("Access Control", "6–8 digit salted PBKDF2-HMAC-SHA256 supervisor PIN, 15-min sliding session, CSRF protection, escalating IP lockout (60s / 5m / 30m)"),
        ("Remote Support", "Optional outbound-only Tailscale (tag-scoped ACLs, no subnet routing, no inbound ports), dedicated 4G fallback, 1-command off-switch"),
        ("Power & Enclosure", "5V/5A USB-C PD (Pi 5) + 12–24V DC (Baumer camera); metal industrial enclosure; UPS HAT / DC UPS recommended"),
    ]
    spec_rows = [[Paragraph("Specification", st["tbl_hdr"]), Paragraph("Details", st["tbl_hdr"])]]
    for k, v in specs:
        spec_rows.append([Paragraph(k, st["tbl_key"]), Paragraph(v, st["tbl_cell"])])

    spec_tbl = Table(spec_rows, colWidths=[46 * mm, USABLE_W - 46 * mm])
    spec_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), C_OBSIDIAN),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, C_BG_CARD]),
        ("GRID", (0, 0), (-1, -1), 0.5, C_BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
    ]))
    story.append(spec_tbl)
    story.append(Spacer(1, 8 * mm))

    # Branded Contact / Commercial Footer Card
    contact_box = Table(
        [[
            [
                Paragraph("SCHEDULE A LIVE LINE DEMO OR PILOT DEPLOYMENT", st["hero_kicker"]),
                Paragraph("Goose Industrial Solutions Pvt Ltd", ParagraphStyle(
                    "ct_co", parent=st["h1"], textColor=colors.white, fontSize=13, spaceAfter=3
                )),
                Paragraph(
                    "Turnkey Edge-AI Machine Vision, Industrial Automation & Quality Inspection Systems  |  "
                    "Powered by <b>MEXai</b><br/>"
                    "Custom SKU training, mechanical mounting, on-site optical calibration, operator training, "
                    "and ongoing remote engineering support.",
                    st["hero_sub"],
                ),
            ],
            Table(
                [[scaled_image(LOGO_GOOSE, max_h_mm=10), scaled_image(LOGO_MEXAI, max_h_mm=8.5)]],
                colWidths=[19 * mm, 22 * mm],
            ),
        ]],
        colWidths=[USABLE_W - 44 * mm, 44 * mm],
    )
    contact_box.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), C_OBSIDIAN),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (0, 0), 12),
        ("RIGHTPADDING", (1, 0), (1, 0), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 11),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 11),
        ("LINEABOVE", (0, 0), (-1, -1), 2.0, C_AQUA_BRIGHT),
    ]))
    story.append(contact_box)

    chrome = make_page_chrome(
        "Goose Industrial Solutions Pvt Ltd  |  Powered by MEXai  |  Vision v2.1 Product Brochure",
        "PRODUCT BROCHURE",
    )
    doc.build(story, onFirstPage=chrome, onLaterPages=chrome)


# ==============================================================================
# PDF 2: FIELD ENGINEER CONNECTIONS, ARCHITECTURE & KOTTAYAM HANDOVER GUIDE
# ==============================================================================
def build_engineer_handover_pdf(output_path: str) -> None:
    st = make_styles()
    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=14 * mm,
        bottomMargin=15 * mm,
        title="Vision — Field Engineer Setup, Architecture & Handover Guide (Milma Kottayam)",
        author="Goose Industrial Solutions Pvt Ltd",
    )

    story: List = []

    # ---- PAGE 1: COVER, KIT INVENTORY & WIRING DIAGRAM ----
    story.append(hero_banner(
        st,
        kicker="FIELD ENGINEERING SOP  ·  MILMA KOTTAYAM DAIRY (HEADLESS APPLIANCE)",
        title="Setup, Architecture & Handover Guide",
        subtitle="Headless Hardware Wiring (No Local Screen), Dual-Gigabit Network Topology, 460x60 Vision Bar Light, "
                 "Software Pipeline, On-Site Commissioning, Calibration, Tailscale Remote Access & Client Sign-Off.",
        include_milma=True,
        compact_title=True,
    ))
    story.append(Spacer(1, 4 * mm))

    story.extend(section_heading(st, "SECTION 1 — HARDWARE & PHYSICAL CONNECTIONS", "Dual-Gigabit Wiring & Network Topology"))
    story.append(build_wiring_diagram())
    story.append(Spacer(1, 3.5 * mm))

    story.append(callout_box(
        st,
        "CRITICAL FIELD RULE — HEADLESS APPLIANCE & DUAL-GIGABIT ISOLATION",
        "This unit is deployed <b>headless (no local HDMI screen)</b> inside a steel enclosure that shields internal Wi-Fi. "
        "<b>NEVER rely on wlan0 and NEVER connect the Baumer camera to the Ethernet switch.</b> Connect Baumer VCXG.2-32C "
        "directly to Pi 5 <b>eth0</b> (169.254.1.10/16), and connect the USB 3.0 Gigabit adapter (<b>eth1</b>) to the "
        "Ethernet switch for Plant LAN browsers, commissioning laptop, and Pune Tailscale remote access.",
        bg=C_BG_DANGER,
        border=C_DANGER,
    ))
    story.append(Spacer(1, 3.5 * mm))

    story.extend(section_heading(st, "PRE-DISPATCH KIT CHECKLIST (NO SCREEN)", "Hardware Bill of Materials"))
    bom = [
        ("Vision Controller", "Raspberry Pi 5 (8 GB) + High-Endurance SD Card + Official Active Cooler + Hailo-8L 13 TOPS AI HAT+ (PCIe Gen 3) in Metal Case"),
        ("Camera & Optics", "Baumer VCXG.2-32C 3.2 MP GigE camera + 6 mm 1/1.8\" C-mount lens + 8-pin M8 power lead (Brown +24V / Blue 0V) + Cat6 GigE cable"),
        ("Vision Lighting", "Vision Bar Light 460x60 mm (24V DC) + mounting brackets, angled ~15–25 deg to eliminate pouch glare"),
        ("LAN & Switch (eth1)", "USB 3.0 Gigabit Ethernet adapter (ZEB-UTE101 / UE300, RTL8153) + Ethernet Switch + 2x extra Cat6 patch cables"),
        ("Power & Protection", "Official 27W (5V/5A) Pi 5 USB-C PSU + 24V DC SMPS (60–75W) + AC power cord + Switch Sockets x2 + 24V terminal block (600VA UPS rec.)"),
        ("Calibration & Docs", "Matte white / 18% grey calibration card + laminated Wiring Diagram & Packing Checklist (headless — bring commissioning laptop)"),
    ]
    bom_rows = [[Paragraph("Item", st["tbl_hdr"]), Paragraph("Specification & Verification Note", st["tbl_hdr"])]]
    for k, v in bom:
        bom_rows.append([Paragraph(k, st["tbl_key"]), Paragraph(v, st["tbl_cell"])])
    bom_tbl = Table(bom_rows, colWidths=[38 * mm, USABLE_W - 38 * mm])
    bom_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), C_OBSIDIAN),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, C_BG_CARD]),
        ("GRID", (0, 0), (-1, -1), 0.5, C_BORDER),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(bom_tbl)

    # ---- PAGE 2: SOFTWARE ARCHITECTURE & SYSTEM REFERENCE ----
    story.append(PageBreak())
    story.extend(section_heading(st, "SECTION 2 — SYSTEM ARCHITECTURE", "End-to-End Real-Time Processing & Persistence Pipeline"))
    story.append(build_software_architecture_diagram())
    story.append(Spacer(1, 4 * mm))

    story.append(Paragraph(
        "<b>Key Architectural Guarantees:</b> (1) Camera acquisition is hardware-capped at 15.0 FPS (0x82000028) with "
        "95 ms resend grace and max_queue=2 so zero incomplete/half-black GVSP frames ever reach YOLO; (2) short gaps "
        "(&lt;2.0 s) re-publish the last good annotated frame without advancing ByteTrack or counts; (3) SQLite "
        "synchronous=FULL writes run on a dedicated async thread so SD card fsync never stalls frame capture; "
        "(4) failed DB writes persist to an fsync'd retry queue retried every 5 s while displaying a red DB WRITE ERROR "
        "badge and keeping screen totals reconciled with SQLite.",
        st["body"],
    ))
    story.append(Spacer(1, 3 * mm))

    story.extend(section_heading(st, "SYSTEM REFERENCE", "Service, Paths, Network & Security Parameters"))
    ref_rows = [
        [Paragraph("Parameter", st["tbl_hdr"]), Paragraph("Production Value / Location", st["tbl_hdr"])],
        [Paragraph("Systemd Service", st["tbl_key"]), Paragraph("milma-vision.service (auto-starts on boot, Restart=always, user: milma_kottayam)", st["tbl_cell"])],
        [Paragraph("Repository Path", st["tbl_key"]), Paragraph("/home/milma_kottayam/Crate-Counting-System (Python venv: ./venv/bin/python)", st["tbl_cell"])],
        [Paragraph("Dashboard URL (LAN)", st["tbl_key"]), Paragraph("http://goosevision.local:5050  (or http://&lt;PI_ETH1_IP&gt;:5050 via any Plant PC / Tablet / Laptop)", st["tbl_cell"])],
        [Paragraph("Dashboard URL (Remote)", st["tbl_key"]), Paragraph("http://milma-vision-kottayam:5050  (Tailscale IP 100.83.12.49, tag:milma-pi, Expiry Disabled)", st["tbl_cell"])],
        [Paragraph("Baumer Camera (eth0)", st["tbl_key"]), Paragraph("Camera: 169.254.123.85 | Pi eth0: 169.254.1.10/16 (nmcli profile: baumer-gige, never-default)", st["tbl_cell"])],
        [Paragraph("UDP Socket Buffers", st["tbl_key"]), Paragraph("/etc/sysctl.d/99-gige-vision.conf (rmem_max=32MB, rmem_default=16MB)", st["tbl_cell"])],
        [Paragraph("SQLite Shift & WB DB", st["tbl_key"]), Paragraph("data/milma_shifts.db (WAL + synchronous=FULL) | Auto backups: data/backups/", st["tbl_cell"])],
        [Paragraph("DB Failure Retry Queue", st["tbl_key"]), Paragraph("data/pending_crate_audits.json (bounded 500 items, atomic fsync, 5 s retry loop)", st["tbl_cell"])],
        [Paragraph("Camera Config", st["tbl_key"]), Paragraph("data/camera_config.json (rotation, exposure_ms, camera_fps=15, lens_settings; fsync)", st["tbl_cell"])],
        [Paragraph("Supervisor Auth Files", st["tbl_key"]), Paragraph("data/auth.json & data/secret.key (mode 0600, owned by milma_kottayam, gitignored)", st["tbl_cell"])],
        [Paragraph("Credentials Note", st["tbl_key"]), Paragraph("Obtain SSH password, Supervisor PIN & single-use Tailscale key from Goose Engineering (never stored in Git/PDF)", st["tbl_cell"])],
    ]
    ref_tbl = Table(ref_rows, colWidths=[42 * mm, USABLE_W - 42 * mm])
    ref_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), C_OBSIDIAN),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, C_BG_CARD]),
        ("GRID", (0, 0), (-1, -1), 0.5, C_BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(ref_tbl)

    # ---- PAGE 3: ON-SITE COMMISSIONING STEPS 1-5 ----
    story.append(PageBreak())
    story.extend(section_heading(st, "SECTION 3 — ON-SITE COMMISSIONING (KOTTAYAM)", "Step-by-Step Installation & Calibration Procedure"))

    steps_p1 = [
        (
            "STEP 1 — Mechanical Mounting, Lens Focus & Lighting",
            [
                "Mount the Baumer VCXG.2-32C rigidly overhead, perpendicular to the conveyor belt, framing the full crate width plus clean incoming approach margin above the centre tripwire.",
                "Connect 12–24V DC to the 8-pin circular power connector and shielded Cat6 to Pi 5 <b>eth0</b>. Verify solid green/amber link LEDs on both RJ45 ports.",
                "Adjust C-mount focus ring until pouch graphics are crisp, adjust aperture for even exposure without clipped white highlights, and lock both lens thumbscrews.",
                "Confirm the overhead dairy LED bar illuminates the crate uniformly with minimal harsh specular reflection.",
            ],
            None,
        ),
        (
            "STEP 2 — Headless Power-Up & Dual-Gigabit Network Verification",
            [
                "Plug the USB 3.0 Gigabit adapter (<b>eth1</b>) into Ethernet Switch Port 1, Milma Plant LAN (or 4G router) into Port 2, and your commissioning laptop into Port 3.",
                "Switch ON Socket #2 (24V SMPS: verify Bar Light ON & Baumer rear green LED), then switch ON Socket #1 (Pi 5 27W PSU via UPS). Wait ~45 s for headless boot.",
                "SSH into the Pi from your laptop (<b>ssh milma_kottayam@goosevision.local</b>) and verify BOTH interfaces and the Baumer camera ping:",
            ],
            "ip -4 addr show eth0 eth1\nip -4 route show 169.254.0.0/16\nping -c 3 -I eth0 169.254.123.85",
        ),
        (
            "STEP 3 — Verify Hailo-8L NPU, 15 FPS Cap & Service Health",
            [
                "Confirm the Hailo-8L PCIe accelerator is detected and <b>milma-vision.service</b> is active:",
            ],
            "hailortcli fw-control identify\nsudo systemctl is-active milma-vision\ncurl -s http://127.0.0.1:5050/api/status | python3 -m json.tool | grep -E 'inference_engine|camera_connected|measured_fps|incomplete_per_min|db_write_error'",
        ),
        (
            "STEP 4 — Set the Plant Supervisor PIN (Live Reload — No Restart Needed)",
            [
                "Set the 6–8 digit plant supervisor PIN directly on the Pi (takes effect immediately, writes 0600 files owned by milma_kottayam):",
            ],
            "cd ~/Crate-Counting-System\nsudo ./venv/bin/python app.py --set-pin",
        ),
        (
            "STEP 5 — Calibrate & Lock White Balance Under Plant Dairy LEDs",
            [
                "Open <b>http://&lt;PI_ETH1_IP&gt;:5050</b> in a browser, click <b>Locked</b> in the navbar, and unlock with the Supervisor PIN.",
                "Verify camera orientation using <b>Rotate</b> (0/90/180/270 deg) so crates travel vertically across the dashed cyan tripwire.",
                "Open the <b>Options</b> tab. Place a neutral grey card or clean matte white paper flat under the dairy LED on the conveyor belt.",
                "Adjust <b>Exposure</b> so the card is well-lit without clipping (&lt; 5% pixels &gt;= 250). Click/drag a rectangle on the preview over the card, name the profile <b>Line 1 - Dairy LED</b>, and click <b>Calibrate WB</b>.",
                "Confirm Live Monitor shows <b>WB: LOCKED · LINE 1 - DAIRY LED</b> and the Options <b>Colour Check</b> shows green/orange/purple pouches in-band. Click <b>Locked</b> in navbar when finished.",
            ],
            None,
        ),
    ]

    for title, bullets, cmd in steps_p1:
        block = [Paragraph(title, st["h2"])]
        for b in bullets:
            block.append(Paragraph(f"&#8226;  {b}", st["bullet"]))
        if cmd:
            block.append(Spacer(1, 1.5 * mm))
            block.append(Paragraph(cmd.replace("\n", "<br/>"), st["code"]))
        block.append(Spacer(1, 3.5 * mm))
        story.append(KeepTogether(block))

    # ---- PAGE 4: STEPS 6-7, TAILSCALE & TROUBLESHOOTING ----
    story.append(PageBreak())
    story.extend(section_heading(st, "SECTION 4 — VALIDATION, REMOTE ACCESS & TROUBLESHOOTING", "Production Acceptance & Support Setup"))

    steps_p2 = [
        (
            "STEP 6 — 10-Crate Validation Run & Pre-Handover Reset",
            [
                "Run at least 10 live crates across the tripwire: include full (20/20), intentionally underfilled (18/20), empty tray (0/20), and a 30-second conveyor stop with a crate sitting directly on the tripwire.",
                "Confirm: (a) every verdict matches actual pouch count, (b) stopped crate is counted exactly once, (c) Options stream line shows ~15.0 fps and 0.0 incomplete/min, (d) <b>Export PDF</b> and <b>Export CSV</b> download cleanly.",
                "Unlock HMI -> click <b>Reset All Data</b> -> type <b>RESET</b> -> confirm. Saved WB calibration profiles remain intact while counters reset to 0 for production handover.",
            ],
            None,
        ),
        (
            "STEP 7 — Verify Pre-Provisioned Pune Remote Support (Tailscale)",
            [
                "Tailscale is already pre-provisioned on this Pi as <b>milma-vision-kottayam</b> (<b>100.83.12.49</b>, <b>tag:milma-pi</b>, expiry disabled). Once <b>eth1</b> has outbound internet via Plant LAN or a 4G router, Pune Engineering can immediately open <b>http://milma-vision-kottayam:5050</b> and SSH in.",
                "If re-provisioning on a fresh SD card, enter a single-use pre-authorised <b>tag:milma-pi</b> key at the hidden prompt:",
            ],
            "cd ~/Crate-Counting-System\nsudo ./scripts/setup_tailscale.sh\n# Optional host firewall (review rules and type YES):\nsudo ./scripts/setup_tailscale.sh --firewall --lan-cidr 192.168.1.0/24",
        ),
    ]
    for title, bullets, cmd in steps_p2:
        block = [Paragraph(title, st["h2"])]
        for b in bullets:
            block.append(Paragraph(f"&#8226;  {b}", st["bullet"]))
        if cmd:
            block.append(Spacer(1, 1.5 * mm))
            block.append(Paragraph(cmd.replace("\n", "<br/>"), st["code"]))
        block.append(Spacer(1, 3 * mm))
        story.append(KeepTogether(block))

    story.append(callout_box(
        st,
        "MILMA IT EMERGENCY OFF SWITCH",
        "Demonstrate to Milma plant IT that remote access can be disabled immediately without affecting local counting: "
        "<b>sudo tailscale down</b> (re-enable with <b>sudo tailscale up</b>).",
        bg=C_BG_TINT,
        border=C_AZURE,
    ))
    story.append(Spacer(1, 4 * mm))

    story.extend(section_heading(st, "FIELD DIAGNOSTICS", "Quick Troubleshooting Reference"))
    tr_rows = [
        [Paragraph("Symptom", st["tbl_hdr"]), Paragraph("Likely Cause", st["tbl_hdr"]), Paragraph("Field Action", st["tbl_hdr"])],
        [
            Paragraph("OPTICAL SENSOR STANDBY screen", st["tbl_key"]),
            Paragraph("Baumer DC power off, eth0 cable unplugged, or wrong eth0 IP", st["tbl_cell"]),
            Paragraph("Check 12–24V DC + RJ45 LEDs; run <b>ping -I eth0 169.254.123.85</b>; re-run <b>sudo ./enable_baumer_eth0.sh</b>", st["tbl_cell"]),
        ],
        [
            Paragraph("High incomplete/min or stutter", st["tbl_key"]),
            Paragraph("Damaged Cat6 cable or UDP buffers reset", st["tbl_cell"]),
            Paragraph("Verify <b>cat /proc/sys/net/core/rmem_max</b> == 33554432; swap Cat6 cable; check Options Stream line", st["tbl_cell"]),
        ],
        [
            Paragraph("Red DB WRITE ERROR badge", st["tbl_key"]),
            Paragraph("SD card full, read-only filesystem, or DB lock", st["tbl_cell"]),
            Paragraph("Check <b>df -h</b> & <b>dmesg | tail</b>; failed audits are safe in data/pending_crate_audits.json and auto-retry every 5 s", st["tbl_cell"]),
        ],
        [
            Paragraph("Controls muted / 'No PIN'", st["tbl_key"]),
            Paragraph("HMI is locked or PIN not configured", st["tbl_cell"]),
            Paragraph("Click Locked -> enter 6–8 digit PIN; or run <b>sudo ./venv/bin/python app.py --set-pin</b>", st["tbl_cell"]),
        ],
        [
            Paragraph("WB: NOT CALIBRATED badge", st["tbl_key"]),
            Paragraph("No saved lighting profile selected", st["tbl_cell"]),
            Paragraph("Unlock -> Options -> draw patch on grey card -> click <b>Calibrate WB</b>", st["tbl_cell"]),
        ],
        [
            Paragraph("Low FPS (~6 FPS) / NCNN Failover", st["tbl_key"]),
            Paragraph("Hailo-8L HAT seating or PCIe Gen 3 not active", st["tbl_cell"]),
            Paragraph("Run <b>hailortcli fw-control identify</b>; check dtparam=pciex1_gen=3 in /boot/firmware/config.txt & reboot", st["tbl_cell"]),
        ],
        [
            Paragraph("Cannot reach :5050 on plant LAN", st["tbl_key"]),
            Paragraph("Wi-Fi shielded by metal box or UFW blocking LAN CIDR", st["tbl_cell"]),
            Paragraph("Confirm USB3 <b>eth1</b> cable connected & IP assigned; check <b>sudo ufw status</b>", st["tbl_cell"]),
        ],
    ]
    tr_tbl = Table(tr_rows, colWidths=[40 * mm, 48 * mm, USABLE_W - 88 * mm])
    tr_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), C_OBSIDIAN),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, C_BG_CARD]),
        ("GRID", (0, 0), (-1, -1), 0.5, C_BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 5.5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5.5),
    ]))
    story.append(tr_tbl)

    # ---- PAGE 5: OPERATOR QUICK-START & HANDOVER SIGN-OFF ----
    story.append(PageBreak())
    story.extend(section_heading(st, "SECTION 5 — PLANT HANDOVER & ACCEPTANCE", "Operator Quick-Start & Formal Kottayam Sign-Off"))

    story.append(Paragraph("<b>5-Minute Plant Operator Briefing Points:</b>", st["h2"]))
    op_points = [
        "<b>Live Monitor:</b> Watch <b>CONVEYOR QUALITY AUDIT</b> for the latest crossed crate verdict (PASSED 20/20 vs UNDERFILLED). Use <b>POUCHES IN CRATE</b> to see the approaching crate and <b>Loose</b> count.",
        "<b>Shift Handover Reports:</b> At shift end, click <b>Export PDF</b> (for QA sign-off) or <b>Export CSV</b> (for Excel), then unlock with Supervisor PIN and click <b>New Shift</b> to archive and start fresh.",
        "<b>Tamper Protection:</b> Leave the navbar in <b>Locked</b> state during normal operation (auto-locks after 15 min idle). Viewing live video and downloading PDF/CSV reports works even while locked.",
        "<b>Power Safety:</b> Keep the controller on UPS power. If powering down manually, use <b>sudo shutdown -h now</b> rather than pulling power.",
    ]
    for p in op_points:
        story.append(Paragraph(f"&#8226;  {p}", st["bullet"]))
    story.append(Spacer(1, 5 * mm))

    story.append(Paragraph("<b>On-Site Commissioning & Handover Verification Checklist:</b>", st["h2"]))
    chk_items = [
        ("1", "Baumer camera rigidly mounted, focused, locked, and orientation verified"),
        ("2", "Dual-Gigabit wiring confirmed: Baumer isolated on eth0 (169.254.1.10/16), LAN/4G on USB3 eth1"),
        ("3", "Hailo-8L NPU active (HAILO-8L NPU in /api/status) and milma-vision.service auto-starts on reboot"),
        ("4", "Camera capped at 15.0 FPS with 0.0 incomplete/min and zero black-screen flicker"),
        ("5", "White balance calibrated under Kottayam dairy LEDs and locked (WB: LOCKED)"),
        ("6", "10-crate test run passed (full, underfilled, empty, and 30 s stationary belt stop with zero double-count)"),
        ("7", "Supervisor 6–8 digit PIN configured via --set-pin, unlock/lock tested, and PIN handed to Plant Supervisor"),
        ("8", "Sample PDF & CSV shift reports exported and verified; Reset All Data run to start production at 0"),
        ("9", "Tailscale outbound remote support verified from Pune (or 4G fallback tested); emergency off switch shown"),
        ("10", "Plant operators briefed on Live Monitor, exports, New Shift, and UPS power-down procedure"),
    ]
    chk_rows = [[
        Paragraph("#", st["tbl_hdr"]),
        Paragraph("Verification Item", st["tbl_hdr"]),
        Paragraph("Pass", st["tbl_hdr"]),
        Paragraph("Remarks", st["tbl_hdr"]),
    ]]
    for num, desc in chk_items:
        chk_rows.append([
            Paragraph(num, st["tbl_key"]),
            Paragraph(desc, st["tbl_cell"]),
            Paragraph("[  ]", ParagraphStyle("chk_c", parent=st["tbl_key"], alignment=TA_CENTER)),
            Paragraph("", st["tbl_cell"]),
        ])
    chk_tbl = Table(chk_rows, colWidths=[10 * mm, 114 * mm, 14 * mm, USABLE_W - 138 * mm])
    chk_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), C_OBSIDIAN),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, C_BG_CARD]),
        ("GRID", (0, 0), (-1, -1), 0.5, C_BORDER),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(chk_tbl)
    story.append(Spacer(1, 7 * mm))

    # Formal Handover Sign-Off Block
    sign_rows = [
        [
            Paragraph("<b>Site / Line:</b> Milma Kottayam Dairy — Line ______", st["tbl_cell"]),
            Paragraph("<b>Date of Handover:</b> ____ / ____ / 202__", st["tbl_cell"]),
        ],
        [
            Paragraph("<b>Plant LAN IP (eth1):</b> ________________________", st["tbl_cell"]),
            Paragraph("<b>Tailscale Host:</b> milma-vision-kottayam", st["tbl_cell"]),
        ],
        [
            Paragraph(
                "<br/><b>Goose Field Engineer (Handed Over By)</b><br/><br/>"
                "Name: _________________________________<br/><br/>"
                "Signature: _____________________________",
                st["tbl_cell"],
            ),
            Paragraph(
                "<br/><b>Milma Kottayam Representative (Accepted By)</b><br/><br/>"
                "Name: _________________________________<br/><br/>"
                "Signature &amp; Stamp: _____________________",
                st["tbl_cell"],
            ),
        ],
    ]
    sign_tbl = Table(sign_rows, colWidths=[USABLE_W * 0.5, USABLE_W * 0.5])
    sign_tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.8, C_OBSIDIAN),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, C_BORDER),
        ("BACKGROUND", (0, 0), (-1, 1), C_BG_CARD),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(sign_tbl)

    chrome = make_page_chrome(
        "Goose Industrial Solutions Pvt Ltd  |  Milma Kottayam Dairy  |  Field Engineer Handover Guide (v2.1)",
        "FIELD ENGINEER HANDOVER GUIDE",
    )
    doc.build(story, onFirstPage=chrome, onLaterPages=chrome)


def main() -> None:
    build_client_brochure_pdf(OUT_BROCHURE)
    build_engineer_handover_pdf(OUT_ENGINEER)
    print(f"Generated: {OUT_BROCHURE} ({os.path.getsize(OUT_BROCHURE):,} bytes)")
    print(f"Generated: {OUT_ENGINEER} ({os.path.getsize(OUT_ENGINEER):,} bytes)")


if __name__ == "__main__":
    main()
