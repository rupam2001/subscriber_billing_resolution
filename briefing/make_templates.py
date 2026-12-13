"""Builds the two templates the briefing fills. Run once (outputs are committed); edit the files in Word /
PowerPoint afterwards if you like: the generator only relies on the styles and slide layouts named below.

    python -m briefing.make_templates

DOCX: styles Title, Subtitle, Heading 1/2, List Bullet, Table Grid; header + "DRAFT" footer; empty body.
PPTX: 16:9, default layouts 0 (title), 1 (title + content), 5 (title only); empty deck.
"""
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor
from pptx import Presentation
from pptx.util import Inches

HERE = Path(__file__).parent / "templates"
INK, ACCENT = RGBColor(0x11, 0x18, 0x27), RGBColor(0x0D, 0x94, 0x88)


def make_docx(path: Path) -> None:
    doc = Document()
    st = doc.styles
    st["Normal"].font.name, st["Normal"].font.size = "Calibri", Pt(10.5)
    for name, size in (("Title", 24), ("Heading 1", 15), ("Heading 2", 12)):
        st[name].font.name, st[name].font.size, st[name].font.color.rgb = "Calibri", Pt(size), INK
    st["Heading 1"].font.color.rgb = ACCENT
    sec = doc.sections[0]
    hp = sec.header.paragraphs[0]
    hp.text = "Billing Resolution Copilot · Weekly billing-quality briefing"
    hp.runs[0].font.size, hp.runs[0].font.color.rgb = Pt(8), RGBColor(0x64, 0x74, 0x8B)
    fp = sec.footer.paragraphs[0]
    fp.text = "DRAFT · for internal review · numbers computed from gold tables, narrative written by an LLM"
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fp.runs[0].font.size = Pt(8)
    body = doc.element.body           # keep sectPr only: the generator writes the body
    for child in list(body):
        if not child.tag.endswith("sectPr"):
            body.remove(child)
    doc.save(path)


def make_pptx(path: Path) -> None:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    prs.save(path)


if __name__ == "__main__":
    HERE.mkdir(parents=True, exist_ok=True)
    make_docx(HERE / "briefing_template.docx")
    make_pptx(HERE / "deck_template.pptx")
    print("wrote", *sorted(p.name for p in HERE.iterdir()))
