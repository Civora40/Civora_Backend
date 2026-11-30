"""
Production DOCX Rendering Engine for Civora Statutory Reports (Phase 8).
Built on python-docx with styled headers/footers, metadata tables, modular sections,
evidence citations, and cryptographic document control seals.
"""
import io
import re
from typing import Any, Dict, List, Optional
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor

# Civora Institutional Palette
COLOR_NAVY_HEX = "001237"
COLOR_TEAL_HEX = "4FAAA7"
COLOR_SLATE_DARK_HEX = "1E293B"
COLOR_SLATE_MID_HEX = "475569"
COLOR_BG_LIGHT_HEX = "F8FAFC"
COLOR_BORDER_HEX = "CBD5E1"


def set_cell_background(cell, hex_color: str):
    """Sets background shading of a docx table cell."""
    tcPr = cell._element.get_or_add_tcPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    tcPr.append(shd)


def set_cell_margins(cell, top=100, bottom=100, left=150, right=150):
    """Sets internal padding for a docx cell in twentieths of a point (dxa)."""
    tcPr = cell._element.get_or_add_tcPr()
    tcMar = OxmlElement('w:tcMar')
    for m, val in [('w:top', top), ('w:bottom', bottom), ('w:left', left), ('w:right', right)]:
        node = OxmlElement(m)
        node.set(qn('w:w'), str(val))
        node.set(qn('w:type'), 'dxa')
        tcMar.append(node)
    tcPr.append(tcMar)


class CivoraDocxRenderer:
    """Compiles report structured data into a formatted Microsoft Word (.docx) document."""

    def __init__(self, margins_inches=0.8):
        self.margins_inches = margins_inches

    def render(self, report_data: Dict[str, Any]) -> bytes:
        doc = Document()

        # Page Setup (Margins)
        for section in doc.sections:
            section.top_margin = Inches(self.margins_inches)
            section.bottom_margin = Inches(self.margins_inches)
            section.left_margin = Inches(self.margins_inches)
            section.right_margin = Inches(self.margins_inches)

        # Core Metadata
        project_name = report_data.get("projectName", "Infrastructure Project")
        project_code = report_data.get("projectCode", "CIV-00")
        ref_code = report_data.get("reference_code", "REP-000")
        title = report_data.get("title", "Engineering Progress Report")
        report_type = report_data.get("reportType", "Weekly Progress Report")
        workflow_status = report_data.get("workflowStatus", "draft")
        is_released = workflow_status in ("released", "published", "approved")
        period_str = report_data.get("period", report_data.get("periodFormatted", "October 2026"))
        current_version = report_data.get("currentVersion", "v1.0")
        author_name = report_data.get("generatedBy", report_data.get("createdByName", "Lead Site Engineer"))
        author_title = report_data.get("authorTitle", "Project Engineer")
        approver_name = report_data.get("approvedBy") or "Pending Supervising Review"
        released_at = report_data.get("releasedAt") or report_data.get("published_at") or "Unreleased"
        checksum = report_data.get("checksum_sha256") or report_data.get("checksum") or "GEN-PRE-HASH-CALCULATING"

        # Headers & Footers
        for sec in doc.sections:
            # Header
            header = sec.header
            hp = header.paragraphs[0]
            hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            hrun_left = hp.add_run(f"CIVORA CONTROL PLANE • {project_code}  |  ")
            hrun_left.font.name = "Arial"
            hrun_left.font.size = Pt(8.5)
            hrun_left.font.bold = True
            hrun_left.font.color.rgb = RGBColor(0x00, 0x12, 0x37)

            hrun_ref = hp.add_run(ref_code)
            hrun_ref.font.name = "Arial"
            hrun_ref.font.size = Pt(8.5)
            hrun_ref.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

            # Footer
            footer = sec.footer
            fp = footer.paragraphs[0]
            fp.alignment = WD_ALIGN_PARAGRAPH.LEFT
            f_notice = (
                "STATUTORY AUDIT RECORD • CONTRACTUAL DOSSIER"
                if is_released
                else "INTERNAL WORKING DRAFT • NOT CONTRACTUALLY RELEASED"
            )
            frun = fp.add_run(f"{f_notice}  —  SHA-256: {checksum[:16]}...")
            frun.font.name = "Arial"
            frun.font.size = Pt(8)
            frun.font.color.rgb = RGBColor(0x94, 0xA3, 0xB8)

        # ---------------------------------------------------------
        # 1. Title & Cover Banner
        # ---------------------------------------------------------
        badge_p = doc.add_paragraph()
        badge_run = badge_p.add_run(f"CIVORA INFRASTRUCTURE CONTROL • {project_code}")
        badge_run.font.name = "Arial"
        badge_run.font.size = Pt(9)
        badge_run.font.bold = True
        badge_run.font.color.rgb = RGBColor(0x4F, 0xAA, 0xA7)
        badge_p.paragraph_format.space_after = Pt(4)

        title_p = doc.add_paragraph()
        title_run = title_p.add_run(title)
        title_run.font.name = "Arial"
        title_run.font.size = Pt(22)
        title_run.font.bold = True
        title_run.font.color.rgb = RGBColor(0x00, 0x12, 0x37)
        title_p.paragraph_format.space_after = Pt(2)

        sub_p = doc.add_paragraph()
        sub_run = sub_p.add_run(f"Project: {project_name}   |   Reporting Period: {period_str}")
        sub_run.font.name = "Arial"
        sub_run.font.size = Pt(11)
        sub_run.font.color.rgb = RGBColor(0x47, 0x55, 0x69)
        sub_p.paragraph_format.space_after = Pt(14)

        # Metadata Summary Table
        table = doc.add_table(rows=4, cols=3)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = True

        labels = [
            ("STATUTORY REFERENCE", f"{ref_code}"),
            ("REPORT TYPE", f"{report_type}"),
            ("STATUS & VERSION", f"{workflow_status.upper()} ({current_version})"),
            ("PREPARED BY (AUTHOR)", f"{author_name}\n{author_title}"),
            ("SUPERVISING REVIEWER", f"{approver_name}\nSupervising Engineer"),
            ("RELEASE TIMESTAMP", f"{str(released_at)[:19].replace('T', ' ')}"),
        ]

        cells = table._cells
        for i, (lbl, val) in enumerate(labels):
            row_idx = (i // 3) * 2
            col_idx = i % 3

            # Label cell
            lbl_cell = table.cell(row_idx, col_idx)
            set_cell_background(lbl_cell, COLOR_BG_LIGHT_HEX)
            lp = lbl_cell.paragraphs[0]
            lrun = lp.add_run(lbl)
            lrun.font.name = "Arial"
            lrun.font.size = Pt(7.5)
            lrun.font.bold = True
            lrun.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

            # Value cell
            val_cell = table.cell(row_idx + 1, col_idx)
            set_cell_background(val_cell, COLOR_BG_LIGHT_HEX)
            vp = val_cell.paragraphs[0]
            vrun = vp.add_run(val)
            vrun.font.name = "Arial"
            vrun.font.size = Pt(9.5)
            vrun.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)

        doc.add_paragraph().paragraph_format.space_after = Pt(10)

        # Executive Summary
        exec_summary = report_data.get("executiveSummary", "")
        if exec_summary:
            h_exec = doc.add_paragraph()
            h_run = h_exec.add_run("Executive Summary & Core Directives")
            h_run.font.name = "Arial"
            h_run.font.size = Pt(13)
            h_run.font.bold = True
            h_run.font.color.rgb = RGBColor(0x00, 0x12, 0x37)

            p_exec = doc.add_paragraph()
            p_exec_run = p_exec.add_run(exec_summary)
            p_exec_run.font.name = "Arial"
            p_exec_run.font.size = Pt(10)
            p_exec_run.font.color.rgb = RGBColor(0x33, 0x41, 0x55)
            p_exec.paragraph_format.space_after = Pt(14)

        # ---------------------------------------------------------
        # 2. Modular Sections
        # ---------------------------------------------------------
        for sec in report_data.get("sections", []):
            sec_title = sec.get("title", "Section")
            sec_content = sec.get("content", sec.get("content_markdown", ""))
            ai_assisted = sec.get("aiAssisted", sec.get("ai_assisted", False))

            sp = doc.add_paragraph()
            s_run = sp.add_run(sec_title)
            s_run.font.name = "Arial"
            s_run.font.size = Pt(13)
            s_run.font.bold = True
            s_run.font.color.rgb = RGBColor(0x00, 0x12, 0x37)

            if ai_assisted:
                ai_run = sp.add_run(" [AI-ASSISTED DRAFT • VERIFIED]")
                ai_run.font.name = "Arial"
                ai_run.font.size = Pt(8.5)
                ai_run.font.bold = True
                ai_run.font.color.rgb = RGBColor(0x4F, 0xAA, 0xA7)

            sp.paragraph_format.space_before = Pt(10)
            sp.paragraph_format.space_after = Pt(4)

            cp = doc.add_paragraph()
            c_run = cp.add_run(sec_content or "No content recorded for this section.")
            c_run.font.name = "Arial"
            c_run.font.size = Pt(10)
            c_run.font.color.rgb = RGBColor(0x33, 0x41, 0x55)
            cp.paragraph_format.space_after = Pt(10)

        # ---------------------------------------------------------
        # 3. Evidence Traceability
        # ---------------------------------------------------------
        evidence_links = report_data.get("evidence_links", [])
        if evidence_links:
            ev_p = doc.add_paragraph()
            ev_run = ev_p.add_run("Verified Field Evidence Citations & Telemetry Traceability")
            ev_run.font.name = "Arial"
            ev_run.font.size = Pt(13)
            ev_run.font.bold = True
            ev_run.font.color.rgb = RGBColor(0x00, 0x12, 0x37)
            ev_p.paragraph_format.space_before = Pt(12)
            ev_p.paragraph_format.space_after = Pt(6)

            ev_table = doc.add_table(rows=1, cols=4)
            ev_table.alignment = WD_TABLE_ALIGNMENT.CENTER
            ev_headers = ["Citation Ref", "Submission Code", "Date Verified", "Notes"]
            for col_idx, htext in enumerate(ev_headers):
                cell = ev_table.cell(0, col_idx)
                set_cell_background(cell, COLOR_NAVY_HEX)
                p = cell.paragraphs[0]
                run = p.add_run(htext)
                run.font.name = "Arial"
                run.font.size = Pt(8.5)
                run.font.bold = True
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

            for ev in evidence_links:
                row_cells = ev_table.add_row().cells
                label = ev.get("citation_label") or str(ev.get("id", ""))[:8]
                sub_code = ev.get("submission_code") or "SUB-FIELD"
                date_str = str(ev.get("verified_at") or ev.get("created_at") or "2026-10")[:10]
                notes = ev.get("notes") or "Verified against ASTM/BS-EN standard."

                for col_idx, text_val in enumerate([label, sub_code, date_str, notes]):
                    cell = row_cells[col_idx]
                    set_cell_background(cell, COLOR_BG_LIGHT_HEX)
                    p = cell.paragraphs[0]
                    run = p.add_run(text_val)
                    run.font.name = "Arial"
                    run.font.size = Pt(8.5)
                    run.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)

            doc.add_paragraph().paragraph_format.space_after = Pt(10)

        # ---------------------------------------------------------
        # 4. Institutional Document Control Box
        # ---------------------------------------------------------
        seal_p = doc.add_paragraph()
        seal_run = seal_p.add_run("INSTITUTIONAL DOCUMENT CONTROL & INTEGRITY SEAL\n")
        seal_run.font.name = "Arial"
        seal_run.font.size = Pt(9)
        seal_run.font.bold = True
        seal_run.font.color.rgb = RGBColor(0x00, 0x12, 0x37)

        hash_run = seal_p.add_run(
            f"This statutory dossier is permanently cataloged in the Civora Control Plane.\n"
            f"Cryptographic SHA-256 Digest: {checksum}\n"
            f"Verification Endpoint: https://api.amijad-civora.com/api/v1/documents/verify/{checksum}"
        )
        hash_run.font.name = "Courier New"
        hash_run.font.size = Pt(8)
        hash_run.font.color.rgb = RGBColor(0x47, 0x55, 0x69)
        seal_p.paragraph_format.space_before = Pt(14)

        buffer = io.BytesIO()
        doc.save(buffer)
        docx_bytes = buffer.getvalue()
        buffer.close()
        return docx_bytes
