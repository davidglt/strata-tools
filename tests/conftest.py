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


@pytest.fixture
def marked_png(tmp_path):
    """Worksheet-like raster: a wide title bar outside the header band, plus one isolated
    logo caption inside it and a pair of marks that are not alone on their line."""
    path = str(tmp_path / "worksheet.png")
    w, h = 1600, 1200
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([100, 300, 1100, 348], fill=(20, 20, 20))          # title (must survive)
    draw.rectangle([1250, 20, 1550, 50], fill=(90, 90, 90))           # isolated caption
    draw.rectangle([200, 105, 1500, 133], fill=(30, 30, 30))          # wide line in band
    draw.rectangle([600, 60, 632, 90], fill=(40, 40, 40))             # two marks together
    draw.rectangle([820, 60, 852, 90], fill=(40, 40, 40))
    img.save(path)
    return path


@pytest.fixture
def image_dir(tmp_path):
    """Folder with a few images for the band contact sheet."""
    d = tmp_path / "imgs"
    d.mkdir()
    for i in range(4):
        img = Image.new("RGB", (600, 400), (255, 255, 255))
        ImageDraw.Draw(img).rectangle([20, 20, 200 + i * 40, 44], fill=(0, 0, 0))
        img.save(str(d / f"sheet{i + 1}.png"))
    return str(d)


@pytest.fixture
def null_font_pdf(tmp_path):
    """Page whose font resource was nulled out: the classic CorelDRAW 'corrupt file' artifact."""
    path = str(tmp_path / "nulled.pdf")
    doc = fitz.open()
    page = doc.new_page(width=100 * MM, height=100 * MM)
    page.insert_text((10 * MM, 20 * MM), "Body text", fontsize=11)
    page.clean_contents()
    doc.xref_set_key(page.xref, "Resources/Font/F1", "null")
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def pair_of_versions(tmp_path):
    """Two documents identical except that page 3 of B lost its text layer."""
    a_path = str(tmp_path / "v1.pdf")
    b_path = str(tmp_path / "v2.pdf")
    for path, drop in ((a_path, -1), (b_path, 2)):
        doc = fitz.open()
        for i in range(4):
            page = doc.new_page(width=100 * MM, height=100 * MM)
            if i == drop:
                continue
            page.insert_textbox(fitz.Rect(10 * MM, 10 * MM, 90 * MM, 90 * MM),
                                f"Row content {i} unique words alpha{i} beta{i}", fontsize=11)
        doc.save(path)
        doc.close()
    return a_path, b_path
