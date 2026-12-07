"""Vectorization, QR, raster preparation, color management and catalog/doc sync tests."""

import asyncio
import os

import fitz
import pytest
from PIL import Image

from conftest import MM, ROOT
import pdf_print_mcp as suite

EXPECTED_TOOLS = 17


def icc_profile_path():
    """Optional ICC profile for the colour-managed test (env var or common locations)."""
    candidates = []
    env = os.environ.get("PRINT_ICC_PROFILE")
    if env:
        candidates.append(env)
    candidates += [
        r"C:\Windows\System32\spool\drivers\color\FOGRA39L.icc",
        r"C:\Windows\System32\spool\drivers\color\ISO Coated v2 300% (ECI).icc",
        "/usr/share/color/icc/FOGRA39L.icc",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


# ---------------------------------------------------------------- vector output

def test_vectorize_image_to_svg_produces_svg(sample_png, tmp_path):
    out = str(tmp_path / "logo.svg")
    result = suite.vectorize_image_to_svg(sample_png, out, color_mode="binary")
    assert "Vectorized" in result
    assert os.path.isfile(out)
    with open(out, "r", encoding="utf-8") as fh:
        content = fh.read()
    assert "<svg" in content
    assert "<path" in content


def test_generate_vector_qr_svg(sample_png, tmp_path):
    out = str(tmp_path / "qr.svg")
    assert "Vector QR code generated" in suite.generate_vector_qr("https://miimprenta.es", out)
    with open(out, "r", encoding="utf-8") as fh:
        assert "<svg" in fh.read()


def test_generate_vector_qr_pdf_is_vector(tmp_path):
    out = str(tmp_path / "qr.pdf")
    assert "Vector QR code generated" in suite.generate_vector_qr("https://miimprenta.es", out, 2)
    with fitz.open(out) as doc:
        assert len(doc) == 1
        assert doc[0].get_images() == []  # vectorial, no rasterizado
        assert len(doc[0].get_drawings()) > 0


# ---------------------------------------------------------------- raster preparation

@pytest.mark.raster
def test_prepare_image_for_print_mirror_bleed_grows(sample_photo, tmp_path):
    out = str(tmp_path / "lona.tif")
    info = suite.prepare_image_for_print(sample_photo, out, target_dpi=150, mirror_bleed_mm=20.0)
    assert "Max physical print size at 150 DPI" in info
    assert "Added 20.0mm" in info
    base = Image.open(sample_photo)
    grown = Image.open(out)
    bleed_px = int(round(150 * 20.0 / 25.4))
    assert grown.width == base.width + 2 * bleed_px
    assert grown.height == base.height + 2 * bleed_px
    assert grown.info.get("dpi") == (150, 150)


@pytest.mark.raster
def test_prepare_image_for_print_cmyk(sample_photo, tmp_path):
    out = str(tmp_path / "cmyk.tif")
    info = suite.prepare_image_for_print(sample_photo, out, target_dpi=150, convert_to_cmyk=True)
    assert "Converted color mode to CMYK" in info
    assert Image.open(out).mode == "CMYK"


def test_prepare_image_for_print_reports_size_without_output(sample_photo):
    info = suite.prepare_image_for_print(sample_photo, "", target_dpi=300)
    assert "67.73 x 50.8 mm" in info


@pytest.mark.raster
def test_convert_image_to_cmyk_icc_falls_back_without_profile(sample_photo, tmp_path):
    out = str(tmp_path / "naive.tif")
    msg = suite.convert_image_to_cmyk_icc(sample_photo, out, "", "relative", 150)
    assert "naive conversion" in msg
    assert Image.open(out).mode == "CMYK"


@pytest.mark.raster
def test_convert_image_to_cmyk_icc_with_profile(sample_photo, tmp_path):
    profile = icc_profile_path()
    if not profile:
        pytest.skip("No ICC CMYK profile available (set PRINT_ICC_PROFILE to run this test)")
    out = str(tmp_path / "perfilado.tif")
    msg = suite.convert_image_to_cmyk_icc(sample_photo, out, profile, "relative", 150)
    assert "ICC profile" in msg
    assert Image.open(out).mode == "CMYK"


def test_color_tools_report_errors_for_missing_input(tmp_path):
    missing = os.path.join(str(tmp_path), "no_existe.png")
    assert suite.convert_image_to_cmyk_icc(missing, str(tmp_path / "x.tif")).startswith("Error")
    assert suite.vectorize_image_to_svg(missing, str(tmp_path / "x.svg")).startswith("Error")


# ---------------------------------------------------------------- catalog consistency

def test_server_exposes_expected_number_of_tools():
    tools = asyncio.run(suite.mcp.list_tools())
    assert len(tools) == EXPECTED_TOOLS


def test_every_tool_is_documented_in_readme():
    readme = os.path.join(ROOT, "README.md")
    assert os.path.isfile(readme), "README.md must document every tool"
    with open(readme, "r", encoding="utf-8") as fh:
        doc = fh.read()
    tools = asyncio.run(suite.mcp.list_tools())
    undocumented = [t.name for t in tools if f"`{t.name}(" not in doc]
    assert not undocumented, f"Herramientas sin documentar en README.md: {undocumented}"


def test_readme_tool_counter_matches_server():
    with open(os.path.join(ROOT, "README.md"), "r", encoding="utf-8") as fh:
        doc = fh.read()
    assert f"Herramientas incluidas ({EXPECTED_TOOLS} funciones)" in doc
