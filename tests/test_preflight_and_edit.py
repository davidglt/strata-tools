"""Preflight, PDF editing, bleed/marks and imposition tests (run on Windows and Linux)."""

import os

import fitz
import pytest

from conftest import BODY_TEXT, MM, PT_MM, TITLE_TEXT, ghostscript_available
import pdf_print_mcp as suite


def page_mm(box):
    rect = getattr(box, "rect", box)
    return round(rect.width * PT_MM, 1), round(rect.height * PT_MM, 1)


# ---------------------------------------------------------------- preflight

def test_inspect_print_pdf_reports_size_and_boxes(sample_pdf):
    report = suite.inspect_print_pdf(sample_pdf)
    assert "Total pages: 6" in report
    assert "MediaBox: 148.0 x 210.0 mm" in report
    assert "Detected Bleed margin: 0.0 mm" in report
    assert "--- PAGE 6 ---" in report


def test_inspect_flags_embedded_images(tmp_path, sample_png):
    path = str(tmp_path / "with_image.pdf")
    doc = fitz.open()
    page = doc.new_page(width=100 * MM, height=60 * MM)
    page.insert_image(fitz.Rect(10 * MM, 10 * MM, 90 * MM, 50 * MM), filename=sample_png)
    doc.save(path)
    doc.close()

    report = suite.inspect_print_pdf(path)
    assert "Embedded images:" in report
    assert "Color:" in report


def test_extract_pdf_text_reads_text_layer(sample_pdf):
    text = suite.extract_pdf_text(sample_pdf)
    assert "=== PAGE 1 ===" in text
    assert f"{TITLE_TEXT} 0" in text
    assert BODY_TEXT.strip() in text


def test_extract_pdf_images_writes_files(tmp_path, sample_png):
    pdf = str(tmp_path / "with_image.pdf")
    doc = fitz.open()
    page = doc.new_page(width=100 * MM, height=60 * MM)
    page.insert_image(fitz.Rect(5 * MM, 5 * MM, 95 * MM, 55 * MM), filename=sample_png)
    doc.save(pdf)
    doc.close()

    out_dir = str(tmp_path / "images")
    result = suite.extract_pdf_images(pdf, out_dir)
    assert "extracted 1 unique images" in result
    files = os.listdir(out_dir)
    assert len(files) == 1
    assert files[0].startswith("page1_img")


def test_overprint_and_ink_check_flags_overprint(overprint_pdf):
    report = suite.check_overprint_and_rich_black(overprint_pdf, analyze_dpi=36)
    assert "Overprint operators: 1 enabled" in report
    assert "Maximum ink coverage (TAC)" in report
    assert "White text characters" in report


def test_overprint_check_reports_rich_black_and_tac(sample_pdf):
    report = suite.check_overprint_and_rich_black(sample_pdf, analyze_dpi=36)
    assert report.count("--- PAGE") == 6
    assert "Rich black pixels" in report


# ---------------------------------------------------------------- merge / split

def test_merge_pdfs(sample_pdf, single_page_pdf, tmp_path):
    out = str(tmp_path / "merged.pdf")
    result = suite.merge_pdfs([sample_pdf, single_page_pdf], out)
    assert "Merged 2 PDFs" in result
    with fitz.open(out) as doc:
        assert len(doc) == 7


def test_split_pdf_extracts_range(sample_pdf, tmp_path):
    out = str(tmp_path / "range.pdf")
    result = suite.split_pdf(sample_pdf, 2, 4, out)
    assert "Saved pages 2 to 4" in result
    with fitz.open(out) as doc:
        assert len(doc) == 3
        assert f"{TITLE_TEXT} 1" in doc[0].get_text()


# ---------------------------------------------------------------- bleed / marks

@pytest.mark.raster
def test_add_bleed_to_pdf_sets_trim_and_bleed_boxes(sample_pdf, tmp_path):
    out = str(tmp_path / "bleed.pdf")
    result = suite.add_bleed_to_pdf(sample_pdf, out, bleed_mm=3.0, render_dpi=150)
    assert "Added 3.0 mm mirror bleed to 6 page(s)" in result
    with fitz.open(out) as doc:
        assert len(doc) == 6
        page = doc[0]
        assert page_mm(page) == (154.0, 216.0)
        assert page_mm(page.trimbox) == (148.0, 210.0)
        assert page_mm(page.bleedbox) == (154.0, 216.0)


def test_set_trim_and_crop_marks_enlarges_sheet(sample_pdf, tmp_path):
    out = str(tmp_path / "marks.pdf")
    result = suite.set_trim_and_crop_marks(sample_pdf, out, bleed_mm=3.0, mark_len_mm=5.0, mark_gap_mm=3.0)
    assert "Crop marks added on 6 page(s)" in result
    with fitz.open(out) as doc:
        page = doc[0]
        assert page_mm(page) == (170.0, 232.0)
        assert page_mm(page.trimbox) == (148.0, 210.0)
        assert page_mm(page.bleedbox) == (154.0, 216.0)
        assert len(page.get_drawings()) >= 4


# ---------------------------------------------------------------- imposition

def test_impose_nup_sheet_fills_sra3(single_page_pdf, tmp_path):
    out = str(tmp_path / "sheet.pdf")
    result = suite.impose_nup_sheet(single_page_pdf, out, gap_mm=4.0)
    assert "onto 320.0x450.0mm sheet" in result
    with fitz.open(out) as doc:
        assert len(doc) == 1
        assert page_mm(doc[0]) == (320.0, 450.0)


def test_impose_nup_sheet_rejects_oversized_item(single_page_pdf, tmp_path):
    out = str(tmp_path / "sheet_invalid.pdf")
    result = suite.impose_nup_sheet(single_page_pdf, out, sheet_width_mm=60.0, sheet_height_mm=60.0)
    assert result.startswith("Error:")


def test_impose_booklet_saddle_page_order(sample_pdf, tmp_path):
    out = str(tmp_path / "booklet.pdf")
    result = suite.impose_booklet_saddle(sample_pdf, out)
    assert "padded to 8 on 2 sheet(s)" in result
    with fitz.open(out) as doc:
        assert len(doc) == 4
        faces = [doc[i].get_text() for i in range(4)]
        # outer sheet: page 1 on the right, page 8 blank on the left
        assert f"{TITLE_TEXT} 0" in faces[0]
        assert faces[0].count(TITLE_TEXT) == 1
        # inner face: page 2 plus a blank page 7
        assert f"{TITLE_TEXT} 1" in faces[1]
        # second sheet: (6, 3) and (4, 5)
        assert f"{TITLE_TEXT} 5" in faces[2] and f"{TITLE_TEXT} 2" in faces[2]
        assert f"{TITLE_TEXT} 3" in faces[3] and f"{TITLE_TEXT} 4" in faces[3]


def test_impose_booklet_needs_two_pages(single_page_pdf, tmp_path):
    result = suite.impose_booklet_saddle(single_page_pdf, str(tmp_path / "invalid.pdf"))
    assert result.startswith("Error:")


@pytest.mark.raster
def test_make_proof_contact_sheet_labels_pages(sample_pdf, tmp_path):
    out = str(tmp_path / "proof.pdf")
    result = suite.make_proof_contact_sheet(sample_pdf, out, cols=3, rows=2)
    assert "Proof sheet with 6 pages" in result
    with fitz.open(out) as doc:
        assert len(doc) == 1
        assert page_mm(doc[0]) == (297.0, 210.0)
        assert "p.1" in doc[0].get_text()
        assert "p.6" in doc[0].get_text()


# ---------------------------------------------------------------- layout / ghostscript

def test_render_html_to_pdf_paginates(tmp_path):
    short = str(tmp_path / "short.pdf")
    assert "Generated 1 page(s)" in suite.render_html_to_pdf("<h1>Flyer</h1><p>Hello</p>", short, 210, 297, 10)
    with fitz.open(short) as doc:
        assert page_mm(doc[0]) == (210.0, 297.0)
        assert "Flyer" in doc[0].get_text()

    long_doc = str(tmp_path / "long.pdf")
    body = "<h2>Section</h2><p>" + ("catalog copy " * 70 + "</p><p>" * 40)
    assert "Generated " in suite.render_html_to_pdf(body, long_doc, 148, 210, 8)
    with fitz.open(long_doc) as doc:
        assert len(doc) > 1


def test_render_html_to_pdf_respects_margins(tmp_path):
    out = str(tmp_path / "margins.pdf")
    suite.render_html_to_pdf("<p>Side margin</p>", out, 210, 297, 25)
    with fitz.open(out) as doc:
        blocks = doc[0].get_text("blocks")
        assert blocks, "the markup must render some text"
        x0_mm = blocks[0][0] * PT_MM
        assert 24.5 <= x0_mm <= 32.0, f"the 25 mm margin was not honored (x0={x0_mm:.1f} mm)"


@pytest.mark.ghostscript
def test_outline_fonts_ghostscript_removes_fonts(sample_pdf, tmp_path):
    if not ghostscript_available():
        pytest.skip("Ghostscript (gswin64c / gs) is not installed on this runner")
    out = str(tmp_path / "outlined.pdf")
    result = suite.outline_fonts_ghostscript(sample_pdf, out)
    assert "Fonts converted to vector outlines successfully" in result
    with fitz.open(out) as doc:
        assert len(doc) == 6
        assert doc[0].get_fonts(full=True) == []


def test_error_messages_are_captured_for_missing_files(tmp_path):
    missing = os.path.join(str(tmp_path), "missing.pdf")
    assert suite.inspect_print_pdf(missing).startswith("Error inspecting PDF")
    assert suite.split_pdf(missing, 1, 2, str(tmp_path / "out.pdf")).startswith("Error splitting PDF")
