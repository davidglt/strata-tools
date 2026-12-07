"""Extended catalog: rasterization, version diff, inventory, layout audit, mark removal, prepress repair."""

import json
import os

import fitz
import numpy as np
import pytest
from PIL import Image

from conftest import MM, ghostscript_available
import pdf_print_mcp as suite


# ------------------------------------------------------------- rasterization / diff

@pytest.mark.raster
def test_render_pdf_pages_writes_one_png_per_page(sample_pdf, tmp_path):
    out = str(tmp_path / "pages")
    msg = suite.render_pdf_pages(sample_pdf, out, dpi=72, start_page=2, end_page=4)
    assert "Rendered 3 page(s)" in msg
    assert sorted(os.listdir(out)) == ["page2.png", "page3.png", "page4.png"]


@pytest.mark.raster
def test_render_pdf_pages_errors_on_missing_file(tmp_path):
    assert suite.render_pdf_pages(str(tmp_path / "none.pdf"), str(tmp_path / "o")).startswith("Error")


@pytest.mark.raster
def test_compare_pdf_versions_flags_page_that_lost_text(pair_of_versions, tmp_path):
    a, b = pair_of_versions
    out = str(tmp_path / "diff")
    report = suite.compare_pdf_versions(a, b, out, dpi=60)
    assert "--- PAGE 3 ---" in report
    assert "missing in B" in report
    assert "Pages to review: [3]" in report
    assert os.path.isfile(os.path.join(out, "diff_page3.png"))


@pytest.mark.raster
def test_compare_pdf_versions_reports_clean_pair(pair_of_versions, tmp_path):
    a, _ = pair_of_versions
    report = suite.compare_pdf_versions(a, a, str(tmp_path / "same"), dpi=60)
    assert "Pages to review: none" in report


def test_compare_pdf_versions_flags_page_count_mismatch(sample_pdf, single_page_pdf, tmp_path):
    report = suite.compare_pdf_versions(sample_pdf, single_page_pdf, str(tmp_path / "n"), dpi=50)
    assert "page count differs" in report


# ------------------------------------------------------------- inventory / styled text

def test_inventory_reports_placement_dpi_and_flags(tmp_path, sample_png):
    path = str(tmp_path / "img.pdf")
    doc = fitz.open()
    page = doc.new_page(width=100 * MM, height=100 * MM)
    page.insert_image(fitz.Rect(10 * MM, 10 * MM, 60 * MM, 50 * MM), filename=sample_png)
    doc.save(path)
    doc.close()
    csv = str(tmp_path / "inv.csv")
    report = suite.inventory_pdf_images(path, csv)
    assert "unique images" in report and "LOW RES" in report
    with open(csv, encoding="utf-8") as fh:
        rows = fh.read().strip().splitlines()
    assert rows[0].startswith("page,xref,px_w,px_h,placed_w_mm")
    assert "50.0,37.5,203,203" in rows[1]   # 400x300 px inside 50 x 40 mm, kept proportional


def test_extract_pdf_text_with_style_lists_fonts_and_sizes(sample_pdf, tmp_path):
    out = str(tmp_path / "style.json")
    summary = suite.extract_pdf_text_with_style(sample_pdf, out, min_fontsize=13)
    assert "fonts" in summary
    payload = json.load(open(out, encoding="utf-8"))
    assert len(payload) == 6
    span = payload[0]["spans"][0]
    assert span["font"] and span["size"] > 0 and span["color"].startswith("#")
    assert "run(s) under 13 pt" in summary


def test_check_layout_margins_flags_violations(tmp_path):
    path = str(tmp_path / "tight.pdf")
    doc = fitz.open()
    page = doc.new_page(width=210 * MM, height=297 * MM)
    page.insert_textbox(fitz.Rect(5 * MM, 5 * MM, 205 * MM, 60 * MM), "Runs into the margins", fontsize=12)
    doc.save(path)
    doc.close()
    report = suite.check_layout_margins(path, 15, 15, 18, 18, multiple_of=4)
    assert "not a multiple of 4" in report
    assert "left 5.0 mm < 15" in report


def test_check_layout_margins_accepts_a_compliant_page(tmp_path):
    path = str(tmp_path / "ok.pdf")
    doc = fitz.open()
    page = doc.new_page(width=210 * MM, height=297 * MM)
    page.insert_textbox(fitz.Rect(15 * MM, 18 * MM, 195 * MM, 120 * MM), "Inside the margins", fontsize=12)
    doc.save(path)
    doc.close()
    assert "Pages violating margins: none" in suite.check_layout_margins(path, 15, 15, 18, 18)


def test_audit_color_operations_detects_rgb_and_cmyk(tmp_path):
    path = str(tmp_path / "colors.pdf")
    doc = fitz.open()
    page = doc.new_page(width=100 * MM, height=100 * MM)
    page.draw_rect(fitz.Rect(10, 10, 60, 60), color=None, fill=(0.2, 0.1, 0.05))   # RGB fill
    page.draw_rect(fitz.Rect(70, 10, 120, 60), color=None, fill=(0, 0, 0))
    page.clean_contents()
    for xref in page.get_contents():
        stream = (doc.xref_stream(xref) or b"").replace(b"0 0 0 rg", b"0 0 0 .9 k")
        doc.update_stream(xref, stream)
    doc.save(path)
    doc.close()
    report = suite.audit_color_operations(path)
    assert "C0.0 M0.0 Y0.0 K0.9" in report
    assert "RGB" in report and "[NOT CMYK-ONLY]" in report


# ------------------------------------------------------------- stray mark removal

def test_find_isolated_marks_only_picks_the_caption(marked_png):
    report = suite.find_isolated_marks(marked_png)
    assert "1 candidate mark(s)" in report
    assert "1250,20,1551,51" in report


def test_erase_isolated_marks_keeps_title_ink(marked_png, tmp_path):
    out = str(tmp_path / "clean.png")
    msg = suite.erase_isolated_marks(marked_png, out)
    assert "1 mark(s) erased" in msg
    before = np.asarray(Image.open(marked_png).convert("L"))
    after = np.asarray(Image.open(out).convert("L"))
    title_before = int((before[300:348, 100:1100] < 128).sum())
    title_after = int((after[300:348, 100:1100] < 128).sum())
    assert title_after == title_before > 0
    assert int((after[20:50, 1250:1550] < 128).sum()) == 0
    # marks that are not alone on their line are left untouched
    assert int((after[60:90, 600:632] < 128).sum()) > 0


def test_erase_isolated_marks_dry_run_does_not_write(marked_png, tmp_path):
    out = str(tmp_path / "should_not_exist.png")
    msg = suite.erase_isolated_marks(marked_png, out, dry_run=True)
    assert "would be erased" in msg
    assert not os.path.exists(out)


def test_erase_image_region_samples_the_background(tmp_path):
    src = str(tmp_path / "dark.png")
    img = Image.new("RGB", (200, 200), (12, 30, 60))
    img.save(src)
    out = str(tmp_path / "patched.png")
    msg = suite.erase_image_region(src, out, [60, 60, 140, 140], mode="sample")
    assert "Erased box" in msg
    px = Image.open(out).convert("RGB").getpixel((100, 100))
    assert px == (12, 30, 60)


def test_erase_image_region_rejects_an_empty_box(tmp_path, sample_png):
    assert suite.erase_image_region(sample_png, str(tmp_path / "x.png"), [10, 10, 5, 5]).startswith("Error")


def test_image_contact_sheet_labels_files_and_respects_limit(image_dir, tmp_path):
    out = str(tmp_path / "bands.png")
    msg = suite.image_contact_sheet(image_dir, out, band="top", rows=2, tile_width_px=400)
    assert "Contact sheet of 4 image(s)" in msg
    size = Image.open(out).size
    assert max(size) <= 8000


# ------------------------------------------------------------- normalization / repair

@pytest.mark.ghostscript
def test_normalize_pdf_for_prepress_keeps_text_and_pages(sample_pdf, tmp_path):
    if not ghostscript_available():
        pytest.skip("Ghostscript not installed")
    out = str(tmp_path / "norm.pdf")
    msg = suite.normalize_pdf_for_prepress(sample_pdf, out)
    assert "Normalized with" in msg
    assert "pages 6 -> 6" in msg
    assert "none (text may be outlined)" not in msg
    assert len(fitz.open(out)) == 6


def test_repair_pdf_reports_nulled_font_resource(null_font_pdf, tmp_path):
    out = str(tmp_path / "fixed.pdf")
    report = suite.repair_pdf(null_font_pdf, out)
    assert "broken resources" in report
    assert "font /F1 is null" in report
    assert len(fitz.open(out)) == 1


def test_repair_pdf_is_clean_on_a_normal_document(sample_pdf, tmp_path):
    report = suite.repair_pdf(sample_pdf, str(tmp_path / "rebuilt.pdf"))
    assert "no dangling font resources found" in report


def test_rename_pdf_font_drops_the_subset_prefix(single_page_pdf, tmp_path):
    path = str(tmp_path / "subset.pdf")
    doc = fitz.open(single_page_pdf)
    for xref in range(1, doc.xref_length()):
        kind, value = doc.xref_get_key(xref, "BaseFont")
        if kind == "name" and "Helvetica" in value:
            doc.xref_set_key(xref, "BaseFont", value.replace("Helvetica", "AAAAAA+Helvetica"))
    doc.save(path)
    doc.close()
    out = str(tmp_path / "renamed.pdf")
    msg = suite.rename_pdf_font(path, out, "AAAAAA+", "")
    assert "Helvetica" in msg and "AAAAAA+" not in msg.split("Fonts now:")[-1]


def test_rename_pdf_font_reports_unknown_name(single_page_pdf, tmp_path):
    msg = suite.rename_pdf_font(single_page_pdf, str(tmp_path / "x.pdf"), "NotThere", "Other")
    assert msg.startswith("Error:")


def test_ocr_pdf_page_is_graceful_without_tesseract(sample_pdf):
    msg = suite.ocr_pdf_page(sample_pdf, 1, 80)
    assert msg.startswith("OCR page") or msg.startswith("Error: OCR not available")
