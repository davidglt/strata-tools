# PrintProductionSuite MCP for Strata

Python MCP (*Model Context Protocol*) server that gives **Strata** automated **prepress, PDF auditing, layout, imposition, vectorization and image preparation** tools for print production.

---

## 🛠️ Tools included (31 functions)

### 1. Prepress and auditing (*Preflight*)
* **`inspect_print_pdf(pdf_path)`**: Reports exact sizes in millimeters (`MediaBox`, `TrimBox`, `BleedBox`), computes bleed margins, checks whether fonts are embedded, and calculates the effective resolution (DPI) and color space (`RGB` vs `CMYK`) of every image. Also flags RGB operators in the content and fonts carrying a subset prefix.
* **`extract_pdf_text(pdf_path)`**: Extracts all text from a PDF page by page for proofreading or data verification.
* **`extract_pdf_images(pdf_path, output_dir, placement_csv="")`**: Extracts every embedded image from a PDF at its native resolution into a folder, optionally writing a CSV with the page, the placement in mm and the effective DPI of each image.
* **`check_overprint_and_rich_black(pdf_path, analyze_dpi=54)`**: Detects classic press failures: overprint operators (`/OP`, `/OPM`), white text over overprinted areas, type under 6 pt, rich black, and maximum ink coverage (TAC) per page, with a warning above 240 %.

### 2. PDF manipulation, bleed and imposition
* **`merge_pdfs(pdf_paths, output_pdf)`**: Merges several PDF files into a single multi-page document.
* **`split_pdf(pdf_path, start_page, end_page, output_pdf)`**: Extracts a page range (1-based) into a new PDF.
* **`impose_nup_sheet(input_pdf, output_pdf, sheet_width_mm=320, sheet_height_mm=450, gap_mm=4, add_crop_marks=True)`**: Automatic N-up imposition with gutters and crop marks on a press sheet (default **SRA3: 320 × 450 mm**).
* **`impose_booklet_saddle(pdf_path, output_pdf, gap_mm=0, rotate_deg=0, crop_marks=True)`**: Imposes a document for **saddle-stitch binding**: 2 pages per face, real folding order, and blank padding to a multiple of 4. Reports the recommended duplexing (*flip on long edge*).
* **`add_bleed_to_pdf(pdf_path, output_pdf, bleed_mm=3, render_dpi=300)`**: Adds **mirror bleed** to artwork delivered without bleed by rasterizing the edges at the requested DPI, and sets `TrimBox` and `BleedBox` correctly.
* **`set_trim_and_crop_marks(input_pdf, output_pdf, bleed_mm=3, mark_len_mm=5, mark_gap_mm=3, add_reg_marks=True)`**: Keeps the page content as trim size, enlarges the sheet for bleed plus marks, sets `TrimBox`/`BleedBox`, and draws crop marks and CMYK registration marks.
* **`outline_fonts_ghostscript(input_pdf, output_pdf)`**: Converts all fonts in a PDF to vector outlines using Ghostscript (`gswin64c` on Windows, `gs` on Linux/macOS).

### 3. Layout (PDF generation)
* **`render_html_to_pdf(html, output_pdf, page_width_mm=210, page_height_mm=297, margin_mm=10, css="")`**: Layout from HTML/CSS with **automatic pagination**: flyers, price lists, catalog pages or labels written in chat and converted into a print-ready PDF at exact size.
* **`make_proof_contact_sheet(pdf_path, output_pdf, cols=4, rows=4, sheet_width_mm=297, sheet_height_mm=210, label_pages=True)`**: Builds a **proof sheet** with numbered thumbnails of every page, for reviewing a whole layout at a glance or sending a client proof.

### 4. Vectorization, QR codes and image preparation
* **`vectorize_image_to_svg(input_image, output_svg, color_mode)`**: Converts raster logos or artwork (`PNG`/`JPG`) into scalable vectors (`SVG`) with `vtracer` (`'color'` or `'binary'` modes).
* **`generate_vector_qr(data, output_path, border_modules)`**: Generates print-ready vector QR codes in `.svg` or `.pdf` with pure black ink and a transparent background.
* **`prepare_image_for_print(input_image, output_image, target_dpi=300, mirror_bleed_mm=0, convert_to_cmyk=False)`**: Calculates the maximum physical print size at `target_dpi` (300 DPI by default), adds mirror bleed for canvases and banners, and converts to `CMYK`.
* **`convert_image_to_cmyk_icc(input_image, output_image, profile_path="", rendering_intent="relative", target_dpi=300)`**: CMYK conversion with a **real ICC profile** (e.g. `FOGRA39L.icc` / ISO Coated) through LittleCMS, honoring the embedded source profile. When no profile is given it warns that the generic Pillow approximation was used.

---

### 5. Page rasterization and version comparison
* **`render_pdf_pages(pdf_path, output_dir, dpi=150, start_page=1, end_page=0, grayscale=False)`**: Rasterizes pages to PNG so they can be reviewed visually (client proofs, leftover marks, layout checks).
* **`compare_pdf_versions(pdf_a, pdf_b, output_dir, dpi=110, tolerance_pct=0.5, pixel_threshold=16, start_page=1, end_page=0)`**: Compares two versions page by page — pixel difference percentage plus words present in A and missing in B — and writes a side-by-side proof (A / B / difference map) for every flagged page. This is what catches content lost between revisions.

### 6. Layout audit and inventory
* **`inventory_pdf_images(pdf_path, output_csv="")`**: Full image inventory: page, placement in mm, **effective DPI at that placement**, colour space and how many pages reuse each xref, flagging placements under 300 DPI and RGB images.
* **`extract_pdf_text_with_style(pdf_path, output_json="", min_fontsize=0.0)`**: Text together with font, size, colour and position in mm, plus the font/size table of the whole document, for rebuilding or auditing a layout.
* **`check_layout_margins(pdf_path, left_mm=15, right_mm=15, top_mm=18, bottom_mm=18, multiple_of=0)`**: Verifies a layout spec: every text block and image inside the requested margins, uniform page size, and page count multiple of N (signature imposition).
* **`audit_color_operations(pdf_path)`**: Lists the colour operators really used (CMYK tuples, RGB uses per page, gray) and the fonts with a subset prefix, to prove a file is CMYK-only and text is still editable.

### 7. Removal of stray marks inside artwork (school / brand logos)
* **`find_isolated_marks(image_path, top_band_pct=12, bottom_band_pct=88, max_width_pct=22, max_height_pct=3.5, ink_threshold=720, min_ink_px=80, isolation_pct=1.5)`**: Detects logo captions and symbol leftovers in the header/footer bands — small marks that are **alone on their line** — and returns the boxes without touching the file.
* **`erase_image_region(input_image, output_image, box, box_units="px", mode="sample", ring=12, feather=1)`**: Removes a rectangle filling it with the median colour of the surrounding ring (or white/black), so no patch is visible on dark or light backgrounds.
* **`erase_isolated_marks(input_image, output_image, …, expand_px=6, dry_run=False)`**: Detects and removes those marks in one call; `dry_run` reports the boxes first. Never targets titles or instructions, which have text next to them.
* **`image_contact_sheet(input_dir, output_png, band="top", band_pct=12, rows=3, tile_width_px=520, label=True, max_side_px=8000)`**: Review montage of the top or bottom band of every image in a folder, labelled with the file name and capped at 8000 px so it can be opened.

### 8. Prepress normalization, repair and font names
* **`normalize_pdf_for_prepress(input_pdf, output_pdf, compatibility="1.6", pdf_settings="prepress", embed_all_fonts=True, subset_fonts=False, keep_color=True, auto_rotate=False)`**: Rewrites the PDF through Ghostscript into a plain, well-formed file that CorelDRAW accepts, **keeping text editable** (no outlining), colours untouched and fonts fully embedded; verifies page count and fonts afterwards.
* **`repair_pdf(input_pdf, output_pdf, clean_contents=False)`**: Structural rebuild with garbage collection, reporting dangling resources (`null` font entries, broken references) that make editors claim the file is corrupt.
* **`rename_pdf_font(input_pdf, output_pdf, old_name, new_name)`**: Renames an embedded font (dropping the subset prefix `AAAAAA+`, for instance) without touching resource dictionaries, and lists the resulting font names.
* **`ocr_pdf_page(pdf_path, page=1, dpi=300, lang="")`**: Reads text from scanned or raster pages (activity sheets are usually images) with tesseract, for content verification when there is no text layer. Requires `pytesseract` plus the Tesseract binaries.

---

## ⚙️ Requirements and installation

1. **Python 3.12+** and the **`uv`** manager (recommended).
2. **Ghostscript** (needed for `outline_fonts_ghostscript` and `normalize_pdf_for_prepress`). The server resolves the executable per platform (`gswin64c` on Windows, `gs` on Linux/macOS):
   ```powershell
   winget install ArtifexSoftware.Ghostscript      # Windows
   ```
   ```bash
   sudo apt-get install -y ghostscript             # Linux
   ```
3. **ICC profiles** (optional, for `convert_image_to_cmyk_icc`): download profiles from printingindustry.org or from your supplier (e.g. `FOGRA39L.icc`) and pass the path as `profile_path`.
4. **Tesseract** (optional, only for `ocr_pdf_page`): `pip install pytesseract` plus the binaries — `winget install UB-Mannheim.TesseractOCR` on Windows, `apt-get install tesseract-ocr` on Linux. Without it the tool returns an install hint instead of failing.
5. **Install dependencies in `D:\strata\strata-tools`**:
   ```powershell
   cd D:\strata\strata-tools
   uv add -r requirements.txt          # runtime
   uv add -r requirements-dev.txt      # tests (pytest)
   ```

---

## 🔌 Connecting to Strata

Add the following configuration to your model file (`C:\Users\<user>\AppData\Local\Strata\install\strata-<model>.json`) or to the MCP tools panel in **Strata Desktop**:

```json
{
  "mcp_servers": {
    "print-pdf": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "D:\\strata\\strata-tools",
        "pdf_print_mcp.py"
      ]
    }
  }
}
```

> **Windows permissions note:** Always run Strata and your terminal commands under your standard user account (without Administrator privileges) to avoid blocks in the `AppData\Local\Strata\runtime` folder.

---

## 💬 Usage examples in Strata chat

* **Full preflight:**
  > *"Preflight `D:\work\final_art.pdf` for print and tell me whether it has bleed, unembedded fonts or RGB / low-resolution images."*
* **Overprint and ink:**
  > *"Check `D:\work\catalog.pdf` for white overprinted text, rich black and ink coverage above 240 %."*
* **Outlining fonts:**
  > *"Convert all fonts in `D:\work\leaflet.pdf` to curves as `D:\work\leaflet_curves.pdf` and verify the result."*
* **Bleed on artwork without bleed:**
  > *"Add 3 mm of mirror bleed to `D:\work\card.pdf` as `D:\work\card_bleed.pdf` and set TrimBox and BleedBox."*
* **Crop and registration marks:**
  > *"Prepare `D:\work\poster.pdf` with 3 mm bleed, 5 mm crop marks 3 mm away from trim, and registration marks in `D:\work\poster_marks.pdf`."*
* **Imposition on an SRA3 sheet:**
  > *"Impose `D:\work\card.pdf` on an SRA3 sheet with 4 mm gutters and crop marks in `D:\work\sra3_sheet.pdf`."*
* **Saddle-stitched magazine:**
  > *"Impose `D:\work\magazine_24p.pdf` for saddle stitching as `D:\work\magazine_sheets.pdf` and tell me how to duplex-print it."*
* **Layout from HTML:**
  > *"Build an A4 layout in HTML: title, two columns and a price table, and generate it as `D:\work\price_list.pdf`."*
* **Proof sheet:**
  > *"Generate a 4×4 proof sheet with numbered thumbnails of `D:\work\catalog.pdf` in `D:\work\proof.pdf`."*
* **Logo vectorization:**
  > *"Vectorize `D:\work\client_logo.png` to `D:\work\logo_vector.svg`."*
* **Vector QR code:**
  > *"Generate a vector QR in PDF for `https://myprintshop.com` at `D:\work\qr.pdf`."*
* **Mirror bleed for a canvas or banner:**
  > *"Add 30 mm of mirror bleed to `D:\work\photo.jpg` at 300 DPI in CMYK and save it as `D:\work\banner_ready.tif`."*
* **CMYK conversion with a profile:**
  > *"Convert `D:\work\photo.tif` to CMYK with `D:\icc\FOGRA39L.icc` in relative intent and save it as `D:\work\photo_fogra39.tif`."*
* **Visual proof of every page:**
  > *"Render pages 1-12 of `D:\work\book.pdf` at 120 DPI into `D:\work\proofs\` so I can review them."*
* **Compare two revisions:**
  > *"Compare `D:\work\dos_v3.pdf` with `D:\work\dos_v4.pdf` and tell me which pages lost content."*
* **Image inventory:**
  > *"List every image in `D:\work\unit.pdf` with its placement in mm and the DPI it actually prints at, and save the CSV to `D:\work\images.csv`."*
* **Layout spec check:**
  > *"Check `D:\work\unit_v5.pdf` against 15 mm side margins, 18 mm top and bottom, and a page count multiple of 4."*
* **CMYK-only and editable text proof:**
  > *"Audit the colour operators of `D:\work\unit_v5.pdf` and tell me whether anything is still RGB and whether fonts carry a subset prefix."*
* **Remove a school logo caption from a scanned worksheet:**
  > *"Dry-run `erase_isolated_marks` on `D:\work\activity.png`, show me the boxes, then erase them into `D:\work\activity_clean.png`."*
* **Review leftover marks in a folder:**
  > *"Build a top-band contact sheet of `D:\work\images\` into `D:\work\bands.png` so I can spot leftover logos."*
* **Make CorelDRAW accept the file:**
  > *"Normalize `D:\work\unit.pdf` into `D:\work\unit_press.pdf` keeping text editable and colours untouched, and check it opens cleanly."*
* **Drop a subset font prefix:**
  > *"Rename `AAAAAA+ComicSansMS` to `ComicSansMS` in `D:\work\unit.pdf` as `D:\work\unit_named.pdf`."*
* **Read a scanned activity sheet:**
  > *"OCR page 7 of `D:\work\scanned.pdf` and quote the instructions."*

---

## ✅ Tests and CI

- `tests/` holds **53 tests** under `pytest`, run against documents and images generated inside each test (no artifacts are versioned).
- Structure: `tests/conftest.py` (fixtures: multi-page PDF, single-page PDF, PDF with overprint, logo-like PNG, gradient photo, worksheet-like PNG with an isolated caption, image folder, PDF with a nulled font resource and a pair of document versions) plus three modules: `test_preflight_and_edit.py`, `test_images_and_catalog.py` and `test_extended_tools.py`.
- Local run:
  ```powershell
  python -m pytest            # uses basetemp=.pytest_tmp
  python -m pytest -m "not raster"   # skips page rasterization
  ```
- Markers: `ghostscript` (skipped when no `gswin64c`/`gs` is on `PATH`) and `raster` (slow conversions and rasterization).
- The colour-managed test with a real profile is skipped unless you set `PRINT_ICC_PROFILE` to a CMYK `.icc` file.
- Three tests guard consistency with this document: the server exposes **31** tools, every tool name appears in the README, and the heading counter matches.
- **GitHub Actions** (`.github/workflows/ci.yml`): `windows-latest` + `ubuntu-latest` matrix on Python 3.12, installs Ghostscript on each platform (`apt-get` / `winget`), runs `pip install -r requirements.txt -r requirements-dev.txt` and `python -m pytest -v --junitxml`, uploading the JUnit report as an artifact. Triggered on `push` to `main`, on `pull_request` and manually.

---

## 📝 Maintaining this document

This `.md` is the **only** documentation of the catalog: there is no separate `txt` file with descriptions. When adding a new tool, update all of the following at once:

1. `pdf_print_mcp.py` → the function decorated with `@mcp.tool()` and its English docstring.
2. This document → an entry inside its block (`1. Preflight`, `2. Imposition`, `3. Layout`, `4. Vectorization/image`) with the signature, default parameters and a chat usage example.
3. The heading counter `## 🛠️ Tools included (N functions)`.
4. `requirements.txt` if the new tool needs an extra library.
5. `tests/` with at least one test for the new tool (and its fixture in `conftest.py` if it needs inputs). If the total tool count changes, update `EXPECTED_TOOLS` in `tests/test_images_and_catalog.py`.

Everything in this repository is written in English: code, docstrings, tool output messages, tests and documentation. Chat conversation with the maintainer may be in Spanish.
