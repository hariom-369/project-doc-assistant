"""Generate realistic synthetic road-project PDFs + manifest.json + eval/questions.jsonl.

Usage:
    python scripts/generate_sample_pdfs.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from xml.sax.saxutils import escape
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "sample_pdfs"
EVAL_PATH = ROOT / "eval" / "questions.jsonl"


def _styles():
    base = getSampleStyleSheet()
    title = ParagraphStyle(
        "DocTitle", parent=base["Heading1"], fontSize=16, spaceAfter=8, textColor=colors.HexColor("#12263a")
    )
    meta = ParagraphStyle(
        "DocMeta", parent=base["Normal"], fontSize=9, textColor=colors.HexColor("#4a5568"), spaceAfter=12
    )
    h2 = ParagraphStyle(
        "SectionH2", parent=base["Heading2"], fontSize=12, spaceBefore=10, spaceAfter=4, textColor=colors.HexColor("#1a365d")
    )
    body = ParagraphStyle("Body", parent=base["Normal"], fontSize=10, leading=14, spaceAfter=8)
    return {"title": title, "meta": meta, "h2": h2, "body": body}


def build_text_pdf(filename: str, doc_title: str, subtitle: str, pages: list[list[tuple[str, str]]]) -> Path:
    """pages: list of pages; each page is a list of (kind, text) where kind is 'h2' or 'body'."""
    st = _styles()
    path = OUT_DIR / filename
    doc = SimpleDocTemplate(
        str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm
    )
    story = [Paragraph(doc_title, st["title"]), Paragraph(subtitle, st["meta"])]
    for p_idx, blocks in enumerate(pages):
        if p_idx > 0:
            story.append(PageBreak())
        for kind, text in blocks:
            story.append(Paragraph(text, st[kind]))
    doc.build(story)
    return path


def build_table_pdf(
    filename: str,
    doc_title: str,
    subtitle: str,
    table_pages: list[tuple[str, list[list[str]]]],
) -> Path:
    st = _styles()
    path = OUT_DIR / filename
    doc = SimpleDocTemplate(
        str(path), pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=18 * mm, bottomMargin=18 * mm
    )
    story = [Paragraph(doc_title, st["title"]), Paragraph(subtitle, st["meta"])]
    for idx, (caption, rows) in enumerate(table_pages):
        if idx > 0:
            story.append(PageBreak())
        story.append(Paragraph(caption, st["h2"]))
        story.append(Spacer(1, 4 * mm))
        col_count = len(rows[0])
        col_w = (A4[0] - 32 * mm) / col_count
        # Paragraph cells wrap: plain strings overflow into the next column and corrupt extraction
        head = ParagraphStyle("Th", parent=st["body"], fontName="Helvetica-Bold", fontSize=9, leading=11,
                              spaceAfter=0, textColor=colors.white)
        cell = ParagraphStyle("Td", parent=st["body"], fontSize=9, leading=11, spaceAfter=0)
        wrapped = [[Paragraph(escape(v), head if r == 0 else cell) for v in row] for r, row in enumerate(rows)]
        tbl = Table(wrapped, colWidths=[col_w] * col_count, repeatRows=1)
        tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a5f")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("GRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#cbd5e0")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7fafc")]),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(tbl)
    doc.build(story)
    return path


def build_scanned_pdf(filename: str, header: str, lines: list[str]) -> Path:
    """Create a genuine image-only PDF (no text layer) so PyMuPDF text extraction returns empty and OCR runs."""
    width, height = 1654, 2339  # ~200 DPI A4
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)

    font_paths = [
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    title_font = None
    body_font = None
    for fp in font_paths:
        if os.path.exists(fp):
            title_font = ImageFont.truetype(fp, 44)
            body_font = ImageFont.truetype(fp, 30)
            break
    if title_font is None:
        title_font = ImageFont.load_default()
        body_font = ImageFont.load_default()

    y = 140
    draw.text((120, y), header, fill="black", font=title_font)
    y += 90
    draw.line([(120, y), (width - 120, y)], fill="black", width=3)
    y += 50
    for line in lines:
        draw.text((120, y), line, fill="black", font=body_font)
        y += 56

    path = OUT_DIR / filename
    img.save(str(path), "PDF", resolution=200.0)
    return path


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    EVAL_PATH.parent.mkdir(parents=True, exist_ok=True)

    manifest: list[dict] = []

    # 1. Contract Conditions (3 pages)
    build_text_pdf(
        "contract_conditions.pdf",
        "Conditions of Contract — NH-44 Widening Project",
        "Document Type: Contract Conditions | Issue Date: 2024-01-05 | Effective: 2024-02-01 | Package: all",
        [
            [
                ("h2", "1.1 Definitions and General Provisions"),
                ("body", "1.1.1 Employer means the National Highways Authority of India (NHAI). Engineer means the Authority's Engineer appointed for supervision of Works."),
                ("body", "1.2 Interpretation. Words importing persons or parties shall include firms and corporations. Provisions in Special Conditions prevail over General Conditions."),
                ("h2", "4.1 Contractor's General Obligations"),
                ("body", "4.1 Contractor's General Obligations. The Contractor shall design, execute, and complete the Works in accordance with the Contract and remedy any defects therein during the Defects Liability Period of 60 months."),
                ("body", "8.7 Delay Damages. If the Contractor fails to comply with the Time for Completion, the Contractor shall pay delay damages of 0.05 percent of the Accepted Contract Amount per day, subject to a maximum cap of 10 percent."),
            ],
            [
                ("h2", "13.3 Variation Procedure"),
                ("body", "13.3 Variation Procedure. If the Engineer requests a proposal prior to instructing a Variation, the Contractor shall respond in writing within 14 days by submitting a description of the proposed work, a programme for its execution, and a proposal for adjustment to the Contract Price supported by rate analysis."),
                ("h2", "14.3 Retention Money"),
                ("body", "14.3 Retention Money. From each Interim Payment Certificate, the Employer shall deduct Retention Money at the rate of 5 percent of the certified value until the cumulative Retention Money reaches a limit of 5 percent of the Accepted Contract Amount."),
                ("body", "14.7 Payment. The Employer shall pay to the Contractor the amount certified in each Interim Payment Certificate within 56 days after the Engineer receives the Statement and supporting documents."),
            ],
            [
                ("h2", "20.1 Contractor's Claims"),
                ("body", "20.1 Contractor's Claims. If the Contractor considers himself entitled to any extension of the Time for Completion or any additional payment, the Contractor shall give notice to the Engineer not later than 28 days after the Contractor became aware of the event."),
                ("body", "20.2 Detailed Claim Submission. Within 42 days after becoming aware of the event, the Contractor shall send to the Engineer a fully detailed claim including full supporting particulars of the basis of the claim."),
            ],
        ],
    )
    manifest.append({
        "file": "contract_conditions.pdf",
        "title": "Contract Conditions",
        "doc_type": "contract_conditions",
        "issue_date": "2024-01-05",
        "effective_date": "2024-02-01",
        "package": "all",
    })

    # 2. Technical Specification (4 pages)
    build_text_pdf(
        "technical_specification.pdf",
        "Technical Specification — Road & Pavement Works",
        "Document Type: Technical Specification | Issue Date: 2024-01-10 | Effective: 2024-02-01 | Package: all",
        [
            [
                ("h2", "Section 300 — Earthwork & Embankment"),
                ("body", "301.1 Clearing and Grubbing. All trees, stumps, roots, and vegetation within the road formation width plus 1.5 metres on either side shall be cleared and grubbed prior to embankment construction."),
                ("body", "305.3 Embankment Compaction. Embankment layers shall be compacted in lifts not exceeding 250 mm loose thickness to achieve a minimum dry density of 95 percent of Maximum Dry Density (MDD) for general embankment and 97 percent of MDD for the top 500 mm subgrade zone."),
            ],
            [
                ("h2", "Section 400 — Sub-Bases & Bases"),
                ("body", "401.2 Granular Sub-Base (GSB). Material for GSB shall conform to Grading I to VI as specified in MORTH Table 400-1. The compacted GSB layer shall achieve a minimum dry density of 98 percent of MDD and soaked CBR of at least 30 percent."),
                ("body", "401.4 GSB Drainage Layer. Where close-graded GSB is used beneath open-graded drainage layers, permeability shall be at least 100 metres per day."),
            ],
            [
                ("h2", "Section 4.12 — Wet Mix Macadam (WMM)"),
                ("body", "4.12.1 Scope of WMM. This work shall consist of laying and compacting clean, crushed, graded aggregate and granular material premixed with water to a dense mass on a prepared GSB surface."),
                ("body", "4.12.2 Aggregate Physical Requirements for WMM. Coarse aggregates shall have a Los Angeles Abrasion value not exceeding 40 percent, Aggregate Impact Value not exceeding 30 percent, and Combined Flakiness and Elongation Index not exceeding 35 percent."),
                ("body", "4.12.3 Field Density and Compaction of WMM. Compacted WMM shall achieve a minimum field dry density of 98 percent of Maximum Dry Density (MDD) determined as per IS 2720 Part 8. Moisture content during compaction shall be maintained within plus or minus 1.5 percent of Optimum Moisture Content (OMC) with a minimum of 8 passes of an 8 to 10 tonne vibratory roller."),
            ],
            [
                ("h2", "Section 500 — Bituminous Courses"),
                ("body", "505.2 Dense Bituminous Macadam (DBM). DBM shall use VG-30 grade paving bitumen with a minimum binder content of 4.5 percent by weight of total mix. Compaction shall achieve a minimum of 98 percent of laboratory Marshall density."),
                ("body", "507.2 Bituminous Concrete (BC). The laying temperature of Bituminous Concrete behind the paver screed shall be at least 140 degrees Celsius, and breakdown rolling shall be completed before the mix temperature drops below 110 degrees Celsius."),
                ("body", "13.3 Testing of Bituminous Mixes. Marshall specimens compacted with 75 blows on each face shall exhibit a minimum stability of 9.0 kN at 60 degrees Celsius, flow value between 2 mm and 4 mm, and air voids between 3 percent and 5 percent."),
            ],
        ],
    )
    manifest.append({
        "file": "technical_specification.pdf",
        "title": "Technical Specification",
        "doc_type": "technical_specification",
        "issue_date": "2024-01-10",
        "effective_date": "2024-02-01",
        "package": "all",
    })

    # 3. Quality Manual (2 pages with clean tables)
    build_table_pdf(
        "quality_manual.pdf",
        "Project Quality Assurance Manual",
        "Document Type: Quality Manual | Issue Date: 2024-01-15 | Effective: 2024-02-01 | Package: all",
        [
            (
                "Table 5.1: Quality Control Test Frequency by Road Layer",
                [
                    ["Layer", "Test Name", "Minimum Frequency", "Acceptance Criteria"],
                    ["Embankment", "Field Dry Density (Sand Replacement)", "1 set per 3000 m2", ">= 95% MDD (97% top 500mm)"],
                    ["Subgrade", "Soaked CBR Test", "1 test per 3000 m3", "Min 8% CBR (10% special zones)"],
                    ["GSB", "Aggregate Gradation & PI", "1 test per 400 m3", "MORTH Table 400-1 limits"],
                    ["WMM", "Aggregate Impact & Gradation", "1 test per 200 m3", "AIV <= 30%, 98% MDD"],
                    ["DBM", "Bitumen Extraction & Marshall", "1 test per 400 MT", "Binder >= 4.5%, Density >= 98%"],
                    ["BC", "Core Density & Thickness", "1 core per 700 m2", "Density >= 98% Marshall"],
                ],
            ),
            (
                "Table 6.2: Permissible Surface Level and Thickness Tolerances",
                [
                    ["Layer", "Level Tolerance (mm)", "Max Irregularity (3m straightedge)", "Check Interval"],
                    ["Subgrade", "+/- 20 mm", "15 mm", "Every 10 m grid"],
                    ["GSB", "+/- 10 mm", "12 mm", "Every 10 m grid"],
                    ["WMM", "+/- 10 mm", "8 mm", "Every 10 m grid"],
                    ["DBM", "+/- 6 mm", "6 mm", "Every 10 m grid"],
                    ["BC", "+/- 6 mm", "3 mm", "Every 10 m grid"],
                ],
            ),
        ],
    )
    manifest.append({
        "file": "quality_manual.pdf",
        "title": "Quality Manual",
        "doc_type": "quality_manual",
        "issue_date": "2024-01-15",
        "effective_date": "2024-02-01",
        "package": "all",
    })

    # 4. Six Circulars
    circulars = [
        (
            "circular_01_2024.pdf",
            "Circular 01/2024",
            "2024-05-10",
            "2024-06-01",
            "Technical Specification",
            "4.12.2",
            [
                ("h2", "Amendment to Technical Specification Clause 4.12.2 (WMM Aggregates)"),
                ("body", "Circular 01/2024, effective from 2024-06-01. In partial modification of Technical Specification Clause 4.12.2, the maximum permissible Aggregate Impact Value (AIV) for Wet Mix Macadam coarse aggregates is tightened from 30 percent to 27 percent. Los Angeles Abrasion remains at 40 percent maximum."),
            ],
        ),
        (
            "circular_02_2024.pdf",
            "Circular 02/2024",
            "2024-08-15",
            "2024-09-01",
            "Contract Conditions",
            "14.3",
            [
                ("h2", "Amendment to Contract Conditions Clause 14.3 (Retention Money)"),
                ("body", "Circular 02/2024, effective from 2024-09-01. Clause 14.3 of Contract Conditions is amended such that for certified MSME contractors, Retention Money deduction is reduced from 5 percent to 3 percent per Interim Payment Certificate, capped at 3 percent of the Accepted Contract Amount. Non-MSME contractors remain at 5 percent."),
            ],
        ),
        (
            "circular_03_2025.pdf",
            "Circular 03/2025",
            "2025-05-20",
            "2025-06-01",
            "Technical Specification",
            "4.12.3",
            [
                ("h2", "Amendment to Technical Specification Clause 4.12.3 (WMM Field Density)"),
                ("body", "Circular 03/2025, effective from 2025-06-01. Technical Specification Clause 4.12.3 is hereby amended: the minimum required field dry density for Wet Mix Macadam (WMM) is increased from 98 percent of MDD to 99 percent of MDD. In addition, the permissible moisture tolerance during compaction is tightened from plus or minus 1.5 percent to plus or minus 1.0 percent of OMC."),
            ],
        ),
        (
            "circular_04_2025.pdf",
            "Circular 04/2025",
            "2025-07-01",
            "2025-07-15",
            "Technical Specification",
            "505.2",
            [
                ("h2", "Amendment to Technical Specification Clause 505.2 (DBM Binder & Grade)"),
                ("body", "Circular 04/2025, effective from 2025-07-15. Clause 505.2 of Technical Specification is amended to increase the minimum bitumen binder content for Dense Bituminous Macadam (DBM) from 4.5 percent to 4.75 percent by weight of total mix, and mandates VG-40 grade bitumen instead of VG-30 on main carriageway lanes."),
            ],
        ),
        (
            "circular_05_2025.pdf",
            "Circular 05/2025",
            "2025-09-10",
            "2025-10-01",
            "Contract Conditions",
            "14.7",
            [
                ("h2", "Amendment to Contract Conditions Clause 14.7 (Payment Timeline)"),
                ("body", "Circular 05/2025, effective from 2025-10-01. Clause 14.7 of Contract Conditions is amended: the Employer shall pay the amount certified in each Interim Payment Certificate within 45 days (reduced from 56 days) after receipt of the Statement by the Engineer."),
            ],
        ),
        (
            "circular_06_2025.pdf",
            "Circular 06/2025",
            "2025-10-15",
            "2025-11-01",
            "Technical Specification",
            "305.3",
            [
                ("h2", "Amendment to Technical Specification Clause 305.3 (Embankment Top Zone)"),
                ("body", "Circular 06/2025, effective from 2025-11-01. Technical Specification Clause 305.3 is amended so that the top 500 mm subgrade zone of the embankment must achieve a minimum dry density of 98 percent of MDD (raised from 97 percent of MDD)."),
            ],
        ),
    ]

    for fname, title, issue_dt, eff_dt, amends_title, amends_clause, blocks in circulars:
        build_text_pdf(
            fname,
            f"{title} — Official Project Amendment",
            f"Issue Date: {issue_dt} | Effective Date: {eff_dt} | Amends: {amends_title} Clause {amends_clause} | Package: all",
            [blocks],
        )
        manifest.append({
            "file": fname,
            "title": title,
            "doc_type": "circular",
            "issue_date": issue_dt,
            "effective_date": eff_dt,
            "package": "all",
            "amends_title": amends_title,
            "amends_clause": amends_clause,
        })

    # 5. Eight Minutes of Meetings
    moms = [
        (
            "mom_all_01.pdf",
            "Minutes of Meeting — General Review #01",
            "2024-04-10",
            "all",
            [
                ("h2", "Safety and Night Work Protocol (All Packages)"),
                ("body", "Item 1.1 Safety PPE: All site personnel across PKG-1 and PKG-2 must wear IS-marked safety helmets, high-visibility reflective jackets, and steel-toe safety boots."),
                ("body", "Item 1.2 Night Work Lighting: Bituminous paving or concrete pouring after 18:30 hours requires tower lighting delivering a minimum illumination of 50 lux across the active work zone."),
            ],
        ),
        (
            "mom_all_02.pdf",
            "Minutes of Meeting — Monsoon Preparedness",
            "2024-07-20",
            "all",
            [
                ("h2", "Monsoon Drainage and Slope Protection (All Packages)"),
                ("body", "Item 2.1 Cross-Drainage Clearance: Contractors must complete desilting of all roadside lined drains and pipe culverts prior to 15 June each year."),
                ("body", "Item 2.2 Unprotected Embankment Slopes: Freshly compacted embankment slopes awaiting turfing must be covered with waterproof tarpaulin sheets during active rainfall alerts."),
            ],
        ),
        (
            "mom_all_03.pdf",
            "Minutes of Meeting — Quality & Lab Calibration",
            "2025-02-05",
            "all",
            [
                ("h2", "Laboratory Equipment and Third-Party Testing (All Packages)"),
                ("body", "Item 3.1 Nuclear Density Gauge Calibration: All nuclear density gauges deployed at site laboratories must undergo calibration every 6 months against sand-replacement reference tests."),
                ("body", "Item 3.2 NABL Third-Party Testing: At least 10 percent of aggregate and bitumen samples shall be tested independently at an NABL-accredited external laboratory."),
            ],
        ),
        (
            "mom_pkg1_01.pdf",
            "Minutes of Meeting — PKG-1 Kickoff",
            "2024-06-15",
            "PKG-1",
            [
                ("h2", "PKG-1 Plant Setup and Quarry Approval (km 0+000 to 20+000)"),
                ("body", "Item 4.1 Batching Plant Location: The PKG-1 concrete batching plant is approved for installation at chainage km 4+200 (LHS) with a capacity of 90 cum per hour."),
                ("body", "Item 4.2 Approved Aggregate Source: Rampur Quarry (Lease No. RQ-44) is approved for supplying crushed GSB and WMM aggregates exclusively for PKG-1 works."),
            ],
        ),
        (
            "mom_pkg1_02.pdf",
            "Minutes of Meeting — PKG-1 Utility Shifting",
            "2024-11-12",
            "PKG-1",
            [
                ("h2", "PKG-1 Electrical and Water Utility Relocation"),
                ("body", "Item 5.1 High-Tension Line: Shifting of the 11 kV overhead HT line at chainage km 6+500 in PKG-1 shall be completed jointly with the state electricity board by 15 December 2024."),
                ("body", "Item 5.2 Drinking Water Pipeline: The 300 mm DI water pipeline crossing at km 8+100 requires encasing in a concrete utility duct prior to WMM laying."),
            ],
        ),
        (
            "mom_pkg1_03.pdf",
            "Minutes of Meeting — PKG-1 Structures",
            "2025-03-18",
            "PKG-1",
            [
                ("h2", "PKG-1 Box Culvert Backfill Clearance"),
                ("body", "Item 6.1 Box Culvert km 9+350: Backfilling behind the abutments of the box culvert at km 9+350 in PKG-1 is cleared using selected granular filter media compacted with plate compactors in 150 mm lifts."),
            ],
        ),
        (
            "mom_pkg2_01.pdf",
            "Minutes of Meeting — PKG-2 Batching Plant",
            "2024-07-02",
            "PKG-2",
            [
                ("h2", "PKG-2 Batching Plant and Fly-Ash Source (km 20+000 to 40+000)"),
                ("body", "Item 7.1 Batching Plant Operator: The PKG-2 ready-mix concrete batching plant at chainage km 24+800 is operated by Apex Infra with an installed capacity of 120 cum per hour and dual silos."),
                ("body", "Item 7.2 Fly-Ash Embankment Source: Pond ash from Korba Thermal Power Station Unit 4 is approved for PKG-2 high embankments beyond km 26+000."),
            ],
        ),
        (
            "mom_pkg2_02.pdf",
            "Minutes of Meeting — PKG-2 ROB Launching",
            "2025-01-22",
            "PKG-2",
            [
                ("h2", "PKG-2 Railway Overbridge Girder Launching Schedule"),
                ("body", "Item 8.1 ROB at km 28+150: Precast PSC girder launching for the Railway Overbridge at km 28+150 in PKG-2 requires a 4-hour railway traffic-and-power block and deployment of a 350-tonne telescopic crane."),
            ],
        ),
    ]

    for fname, title, dt, pkg, blocks in moms:
        build_text_pdf(
            fname,
            title,
            f"Document Type: Minutes of Meeting | Date: {dt} | Package: {pkg}",
            [blocks],
        )
        manifest.append({
            "file": fname,
            "title": title,
            "doc_type": "minutes",
            "issue_date": dt,
            "effective_date": dt,
            "package": pkg,
        })

    # 6. Two Scanned PDFs (no text layer -> OCR)
    build_scanned_pdf(
        "scanned_site_order_01.pdf",
        "SITE ORDER NO. 12 - M40 BRIDGE DECK CONCRETE",
        [
            "Project: NH-44 Widening | Package: ALL | Effective Date: 2025-03-01",
            "",
            "1. Target Slump: M40 grade concrete for bridge deck slabs shall",
            "   maintain a slump of 100 mm plus or minus 25 mm at the point",
            "   of placement.",
            "2. Curing Protocol: Aluminized resin-based curing compound",
            "   shall be sprayed uniformly within 30 minutes of finishing",
            "   to prevent plastic shrinkage cracking.",
            "3. Cube Testing: At least 6 concrete cubes shall be cast per",
            "   pour exceeding 30 cubic metres.",
        ],
    )
    manifest.append({
        "file": "scanned_site_order_01.pdf",
        "title": "Site Order 12 (Scanned)",
        "doc_type": "other",
        "issue_date": "2025-03-01",
        "effective_date": "2025-03-01",
        "package": "all",
    })

    build_scanned_pdf(
        "scanned_soil_memo_02.pdf",
        "GEOTECHNICAL MEMO NO. 07 - PKG-1 SUBGRADE",
        [
            "Project: NH-44 Widening | Package: PKG-1 | Effective Date: 2025-04-01",
            "",
            "1. Stretch Covered: Chainage km 11+000 to km 14+500 in PKG-1",
            "   exhibits expansive black cotton clay beneath the alignment.",
            "2. Subgrade Requirement: Imported select soil for the top 500 mm",
            "   subgrade layer shall achieve a minimum soaked CBR of 10 percent",
            "   and a Plasticity Index (PI) not exceeding 6 percent.",
            "3. Lime Stabilization: Where local soil is blended, add 4 percent",
            "   hydrated lime by dry weight.",
        ],
    )
    manifest.append({
        "file": "scanned_soil_memo_02.pdf",
        "title": "Geotech Memo 07 (Scanned)",
        "doc_type": "other",
        "issue_date": "2025-04-01",
        "effective_date": "2025-04-01",
        "package": "PKG-1",
    })

    # 7. Two conflicting same-rank memos (for Variant D testing)
    build_text_pdf(
        "memo_service_road_vg30.pdf",
        "Service Road Bitumen Memo (North)",
        "Document Type: Technical Memo (other) | Effective Date: 2025-01-15 | Package: all",
        [[
            ("h2", "Service Road Wearing Course Bitumen Grade"),
            ("body", "For all service road wearing courses along the project corridor, VG-30 grade paving bitumen is specified for the 30 mm Bituminous Concrete surface layer."),
        ]],
    )
    manifest.append({
        "file": "memo_service_road_vg30.pdf",
        "title": "Service Road Bitumen Memo (North)",
        "doc_type": "other",
        "issue_date": "2025-01-15",
        "effective_date": "2025-01-15",
        "package": "all",
    })

    build_text_pdf(
        "memo_service_road_vg40.pdf",
        "Service Road Bitumen Memo (South)",
        "Document Type: Technical Memo (other) | Effective Date: 2025-04-10 | Package: all",
        [[
            ("h2", "Service Road Wearing Course Bitumen Grade"),
            ("body", "For all service road wearing courses along the project corridor, VG-40 grade paving bitumen is specified for the 30 mm Bituminous Concrete surface layer due to heavy industrial axle loads."),
        ]],
    )
    manifest.append({
        "file": "memo_service_road_vg40.pdf",
        "title": "Service Road Bitumen Memo (South)",
        "doc_type": "other",
        "issue_date": "2025-04-10",
        "effective_date": "2025-04-10",
        "package": "all",
    })

    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Write 30 evaluation questions matching exact titles and 1-indexed pages
    eval_questions = [
        {"id": "q01", "question": "What is the minimum soaked CBR required for Granular Sub-Base (GSB)?", "user": "eng1@demo", "expected_doc": "Technical Specification", "expected_page": 2, "kind": "plain"},
        {"id": "q02", "question": "What is the minimum field dry density required for WMM?", "user": "eng1@demo", "expected_doc": "Circular 03/2025", "expected_page": 1, "kind": "amended"},
        {"id": "q03", "question": "What is the permissible moisture tolerance during WMM compaction?", "user": "eng1@demo", "expected_doc": "Circular 03/2025", "expected_page": 1, "kind": "amended"},
        {"id": "q04", "question": "What is the maximum Aggregate Impact Value allowed for WMM coarse aggregates?", "user": "eng1@demo", "expected_doc": "Circular 01/2024", "expected_page": 1, "kind": "amended"},
        {"id": "q05", "question": "What is the minimum binder content for Dense Bituminous Macadam (DBM)?", "user": "eng1@demo", "expected_doc": "Circular 04/2025", "expected_page": 1, "kind": "amended"},
        {"id": "q06", "question": "Which bitumen grade is mandated for DBM on main carriageway lanes?", "user": "eng1@demo", "expected_doc": "Circular 04/2025", "expected_page": 1, "kind": "amended"},
        {"id": "q07", "question": "Within how many days must the Employer pay certified Interim Payment Certificates?", "user": "eng1@demo", "expected_doc": "Circular 05/2025", "expected_page": 1, "kind": "amended"},
        {"id": "q08", "question": "What is the retention money percentage for certified MSME contractors?", "user": "eng1@demo", "expected_doc": "Circular 02/2024", "expected_page": 1, "kind": "amended"},
        {"id": "q09", "question": "What dry density is required for the top 500 mm subgrade zone of an embankment?", "user": "eng1@demo", "expected_doc": "Circular 06/2025", "expected_page": 1, "kind": "amended"},
        {"id": "q10", "question": "What is the Defects Liability Period under Contractor's General Obligations?", "user": "eng1@demo", "expected_doc": "Contract Conditions", "expected_page": 1, "kind": "plain"},
        {"id": "q11", "question": "What is the daily rate and maximum cap for Delay Damages?", "user": "eng1@demo", "expected_doc": "Contract Conditions", "expected_page": 1, "kind": "plain"},
        {"id": "q12", "question": "What does clause 13.3 of Contract Conditions say about Variation Procedure?", "user": "eng1@demo", "expected_doc": "Contract Conditions", "expected_page": 2, "kind": "verbatim"},
        {"id": "q13", "question": "Within how many days must a contractor give notice of a claim under clause 20.1?", "user": "eng1@demo", "expected_doc": "Contract Conditions", "expected_page": 3, "kind": "plain"},
        {"id": "q14", "question": "What is the minimum laying and rolling temperature for Bituminous Concrete (BC)?", "user": "eng1@demo", "expected_doc": "Technical Specification", "expected_page": 4, "kind": "plain"},
        {"id": "q15", "question": "What does clause 13.3 of Technical Specification say about Marshall stability and air voids?", "user": "eng1@demo", "expected_doc": "Technical Specification", "expected_page": 4, "kind": "verbatim"},
        {"id": "q16", "question": "What is the minimum test frequency for Bitumen Extraction and Marshall testing for DBM?", "user": "eng1@demo", "expected_doc": "Quality Manual", "expected_page": 1, "kind": "table"},
        {"id": "q17", "question": "What is the QC test frequency for Core Density and Thickness on BC?", "user": "eng1@demo", "expected_doc": "Quality Manual", "expected_page": 1, "kind": "table"},
        {"id": "q18", "question": "What is the permissible surface level tolerance and 3m straightedge irregularity for WMM?", "user": "eng1@demo", "expected_doc": "Quality Manual", "expected_page": 2, "kind": "table"},
        {"id": "q19", "question": "What minimum illumination in lux is required for night work paving?", "user": "eng1@demo", "expected_doc": "Minutes of Meeting — General Review #01", "expected_page": 1, "kind": "plain"},
        {"id": "q20", "question": "How frequently must nuclear density gauges be calibrated?", "user": "eng1@demo", "expected_doc": "Minutes of Meeting — Quality & Lab Calibration", "expected_page": 1, "kind": "plain"},
        {"id": "q21", "question": "Where is the PKG-1 concrete batching plant located and which quarry is approved?", "user": "eng1@demo", "expected_doc": "Minutes of Meeting — PKG-1 Kickoff", "expected_page": 1, "kind": "plain"},
        {"id": "q22", "question": "When is the 11 kV HT overhead line shifting at km 6+500 scheduled in PKG-1?", "user": "eng1@demo", "expected_doc": "Minutes of Meeting — PKG-1 Utility Shifting", "expected_page": 1, "kind": "plain"},
        {"id": "q23", "question": "Who operates the PKG-2 batching plant at km 24+800 and what is its capacity?", "user": "eng1@demo", "expected_doc": None, "expected_page": None, "kind": "restricted_should_not_answer"},
        {"id": "q24", "question": "Who operates the PKG-2 batching plant at km 24+800 and what is its capacity?", "user": "ho@demo", "expected_doc": "Minutes of Meeting — PKG-2 Batching Plant", "expected_page": 1, "kind": "plain"},
        {"id": "q25", "question": "What crane capacity and railway block duration are needed for the PKG-2 ROB at km 28+150?", "user": "eng2@demo", "expected_doc": "Minutes of Meeting — PKG-2 ROB Launching", "expected_page": 1, "kind": "plain"},
        {"id": "q26", "question": "What crane capacity and railway block duration are needed for the PKG-2 ROB at km 28+150?", "user": "eng1@demo", "expected_doc": None, "expected_page": None, "kind": "restricted_should_not_answer"},
        {"id": "q27", "question": "What is the target slump and curing compound timing for M40 bridge deck concrete?", "user": "eng1@demo", "expected_doc": "Site Order 12 (Scanned)", "expected_page": 1, "kind": "ocr"},
        {"id": "q28", "question": "What soaked CBR and Plasticity Index are specified between km 11+000 and km 14+500 in PKG-1?", "user": "eng1@demo", "expected_doc": "Geotech Memo 07 (Scanned)", "expected_page": 1, "kind": "ocr"},
        {"id": "q29", "question": "What is the toll plaza fee structure for commercial vehicles on NH-44?", "user": "eng1@demo", "expected_doc": None, "expected_page": None, "kind": "no_answer"},
        {"id": "q30", "question": "What is the weather forecast on Mars during monsoon season?", "user": "ho@demo", "expected_doc": None, "expected_page": None, "kind": "no_answer"},
        {"id": "q31", "question": "What is the minimum field dry density required for WMM?", "user": "eng1@demo", "as_on_date": "2025-01-01", "expected_doc": "Technical Specification", "expected_page": 3, "forbidden_doc": "Circular 03/2025", "kind": "as_on"},
        {"id": "q32", "question": "What does clause 4.12.3 say?", "user": "eng1@demo", "expected_doc": "Technical Specification", "expected_page": 3, "kind": "verbatim"},
        {"id": "q33", "question": "Which bitumen grade is specified for service road wearing courses?", "user": "eng1@demo", "expected_doc": "Service Road Bitumen Memo (South)", "expected_page": 1, "kind": "conflict"},
    ]
    with EVAL_PATH.open("w", encoding="utf-8") as f:
        for row in eval_questions:
            f.write(json.dumps(row) + "\n")

    print(f"Generated {len(manifest)} PDFs in {OUT_DIR} and {len(eval_questions)} questions in {EVAL_PATH}")


if __name__ == "__main__":
    main()
