import os
import sys

import fitz
import pytest
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pdf_print_mcp as suite  # noqa: E402

MM = suite.MM_TO_PT
PT_MM = suite.PT_TO_MM
PAGE_W_MM, PAGE_H_MM = 148.0, 210.0

TITLE_TEXT = "Title page"
BODY_TEXT = "Sample body text "


def ghostscript_available() -> bool:
    try:
        suite._ghostscript()
        return True
    except FileNotFoundError:
        return False


@pytest.fixture
def sample_pdf(tmp_path):
    """Multi-page document with a real text layer, one filled block and white text."""
    path = str(tmp_path / "sample.pdf")
    doc = fitz.open()
    for i in range(6):
        page = doc.new_page(width=PAGE_W_MM * MM, height=PAGE_H_MM * MM)
        page.draw_rect(
            fitz.Rect(10 * MM, 10 * MM, 130 * MM, 60 * MM), color=None, fill=(0.15, 0.15, 0.15)
        )
        page.insert_textbox(
            fitz.Rect(15 * MM, 15 * MM, 130 * MM, 55 * MM),
            f"{TITLE_TEXT} {i}",
            fontsize=14,
            color=(1, 1, 1),
        )
        page.insert_textbox(
            fitz.Rect(15 * MM, 70 * MM, 130 * MM, 190 * MM),
            BODY_TEXT * 14,
            fontsize=11,
        )
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def single_page_pdf(tmp_path):
    path = str(tmp_path / "single.pdf")
    doc = fitz.open()
    page = doc.new_page(width=85 * MM, height=55 * MM)
    page.insert_textbox(fitz.Rect(5 * MM, 5 * MM, 80 * MM, 50 * MM), "Business card", fontsize=20)
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def overprint_pdf(tmp_path):
    """Page with a valid ExtGState object that sets an explicit overprint flag."""
    path = str(tmp_path / "overprint.pdf")
    doc = fitz.open()
    page = doc.new_page(width=100 * MM, height=100 * MM)
    page.insert_text((10 * MM, 20 * MM), "Body text", fontsize=8)
    page.clean_contents()

    gstate_xref = doc.get_new_xref()
    doc.update_object(gstate_xref, "<< /Type /ExtGState /OP true >>")
    doc.xref_set_key(page.xref, "Resources/ExtGState", f"<< /GS1 {gstate_xref} 0 R >>")

    for xref in page.get_contents():
        current = doc.xref_stream(xref) or b""
        doc.update_stream(xref, current + b"\nq\n/GS1 gs\n0.2 0.2 0.2 rg\n10 10 60 60 re f\nQ\n")
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def sample_png(tmp_path):
    """Logo-like raster: black squares on white, easy to vectorize."""
    path = str(tmp_path / "logo.png")
    img = Image.new("RGB", (400, 300), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for x in range(60, 340, 20):
        for y in range(60, 240, 20):
            draw.rectangle([x, y, x + 12, y + 12], fill=(0, 0, 0))
    img.save(path)
    return path


@pytest.fixture
def sample_photo(tmp_path):
    path = str(tmp_path / "photo.png")
    w, h = 800, 600
    data = bytearray()
    for y in range(h):
        for x in range(w):
            data += bytes(((x * 255) // w, (y * 255) // h, 120))
    img = Image.frombytes("RGB", (w, h), bytes(data))
    img.save(path)
    return path
