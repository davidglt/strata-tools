import io
import json
import os
import re
import shutil
import subprocess
import fitz  # PyMuPDF
import numpy as np
from PIL import Image, ImageOps, ImageCms
import vtracer
import segno
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("PrintProductionSuite")

PT_TO_MM = 0.352777778
MM_TO_PT = 2.834645669


def _clean(path: str) -> str:
    return path.strip().strip('"').strip("'")


def _graphics_state_text(doc, page) -> str:
    """Page content streams plus the ExtGState dictionaries they reference, where the
    overprint flags (/OP, /op, /OPM) are normally declared."""
    parts = []
    for xref in page.get_contents():
        stream = doc.xref_stream(xref)
        if stream:
            parts.append(stream.decode("latin-1", errors="ignore"))

    res_type, res_value = doc.xref_get_key(page.xref, "Resources/ExtGState")
    if res_value:
        if res_type == "dict":
            parts.append(res_value)
        for _, target in re.findall(r"/(\w+)\s+(\d+)\s+\d+\s+R", res_value):
            obj = doc.xref_object(int(target), compressed=True)
            if obj:
                parts.append(obj)

    return "\n".join(parts)


# =====================================================================
# 1. PREFLIGHT & INSPECTION
# =====================================================================

@mcp.tool()
def inspect_print_pdf(pdf_path: str) -> str:
    """Full print preflight: dimensions (mm), TrimBox, BleedBox, bleed check, fonts, image DPI, and RGB/CMYK color spaces."""
    try:
        path = _clean(pdf_path)
        doc = fitz.open(path)
        report = [f"File: {path}", f"Total pages: {len(doc)}\n"]
        rgb_content = []
        subset_fonts = set()

        for i, page in enumerate(doc):
            media = page.mediabox
            trim = page.trimbox
            bleed = page.bleedbox

            w_mm, h_mm = round(media.width * PT_TO_MM, 2), round(media.height * PT_TO_MM, 2)
            trim_w, trim_h = round(trim.width * PT_TO_MM, 2), round(trim.height * PT_TO_MM, 2)
            bleed_w, bleed_h = round(bleed.width * PT_TO_MM, 2), round(bleed.height * PT_TO_MM, 2)

            bleed_x = round((bleed_w - trim_w) / 2, 2)
            bleed_y = round((bleed_h - trim_h) / 2, 2)

            report.append(f"--- PAGE {i + 1} ---")
            report.append(f"MediaBox: {w_mm} x {h_mm} mm | TrimBox: {trim_w} x {trim_h} mm | BleedBox: {bleed_w} x {bleed_h} mm")
            report.append(f"Detected Bleed margin: {bleed_x} mm (horizontal) / {bleed_y} mm (vertical)")

            fonts = page.get_fonts(full=True)
            font_names = [f"{f[3]} ({f[2]}, embedded={'Yes' if f[1] else 'NO - WARNING'})" for f in fonts]
            for f in fonts:
                if "+" in f[3]:
                    subset_fonts.add(f[3])
            report.append("Fonts: " + (", ".join(font_names) if font_names else "None (outlined to curves)"))

            content = "\n".join(
                (doc.xref_stream(x) or b"").decode("latin-1", errors="ignore") for x in page.get_contents()
            )
            if re.search(r"[\d.]+ [\d.]+ [\d.]+ (rg|RG)\b", content):
                rgb_content.append(i + 1)

            images = page.get_images(full=True)
            if images:
                report.append("Embedded images:")
                for img in images:
                    xref = img[0]
                    px_w, px_h = img[2], img[3]
                    cs = img[5]
                    rects = page.get_image_rects(xref)
                    if rects:
                        r = rects[0]
                        dpi_x = round(px_w / (r.width / 72)) if r.width > 0 else 0
                        dpi_y = round(px_h / (r.height / 72)) if r.height > 0 else 0
                        warn = " [LOW RES < 300 DPI]" if (dpi_x < 280 or dpi_y < 280) else ""
                        cs_warn = " [RGB WARNING]" if "RGB" in str(cs) else ""
                        report.append(f"  - ID {xref}: {px_w}x{px_h} px | Color: {cs}{cs_warn} | {dpi_x}x{dpi_y} DPI{warn}")
            else:
                report.append("Embedded images: None")
            report.append("")

        if rgb_content:
            report.append(f"[WARNING] RGB colour operators in content on pages: {rgb_content}")
        else:
            report.append("Content colours: CMYK/gray only (no RGB operators)")
        if subset_fonts:
            report.append(f"[NOTE] fonts with subset prefix: {', '.join(sorted(subset_fonts))}")
        return "\n".join(report)
    except Exception as e:
        return f"Error inspecting PDF: {type(e).__name__} - {str(e)}"


@mcp.tool()
def extract_pdf_text(pdf_path: str) -> str:
    """Extracts all text content from a PDF page by page for proofreading."""
    try:
        path = _clean(pdf_path)
        doc = fitz.open(path)
        return "\n".join([f"=== PAGE {i + 1} ===\n{p.get_text('text')}" for i, p in enumerate(doc)])
    except Exception as e:
        return f"Error extracting text: {type(e).__name__} - {str(e)}"


@mcp.tool()
def extract_pdf_images(pdf_path: str, output_dir: str, placement_csv: str = "") -> str:
    """Extracts all embedded images from a PDF in their native resolution into output_dir, optionally with a CSV of page, placement in mm and effective DPI."""
    try:
        path = _clean(pdf_path)
        out = _clean(output_dir)
        os.makedirs(out, exist_ok=True)
        doc = fitz.open(path)
        count = 0
        seen_xrefs = set()
        rows = ["file,page,xref,px_w,px_h,placed_w_mm,placed_h_mm,dpi_x,dpi_y,colorspace"]

        for page_idx, page in enumerate(doc):
            for img in page.get_images(full=True):
                xref = img[0]
                if xref in seen_xrefs:
                    continue
                seen_xrefs.add(xref)
                base_image = doc.extract_image(xref)
                ext = base_image["ext"]
                img_bytes = base_image["image"]
                filename = os.path.join(out, f"page{page_idx + 1}_img{xref}.{ext}")
                with open(filename, "wb") as f:
                    f.write(img_bytes)
                count += 1
                rects = page.get_image_rects(xref)
                if rects:
                    r = rects[0]
                    dpi_x = round(img[2] / (r.width / 72)) if r.width else 0
                    dpi_y = round(img[3] / (r.height / 72)) if r.height else 0
                    rows.append(
                        f"{os.path.basename(filename)},{page_idx + 1},{xref},{img[2]},{img[3]},"
                        f"{r.width * PT_TO_MM:.1f},{r.height * PT_TO_MM:.1f},{dpi_x},{dpi_y},{img[5]}"
                    )
                else:
                    rows.append(f"{os.path.basename(filename)},{page_idx + 1},{xref},{img[2]},{img[3]},0,0,0,0,{img[5]}")

        result = f"Successfully extracted {count} unique images to {out}"
        if placement_csv:
            with open(_clean(placement_csv), "w", encoding="utf-8") as fh:
                fh.write("\n".join(rows) + "\n")
            result += f" with placement/DPI data in {_clean(placement_csv)}"
        return result
    except Exception as e:
        return f"Error extracting images: {type(e).__name__} - {str(e)}"


# =====================================================================
# 2. PDF MANIPULATION & IMPOSITION
# =====================================================================

@mcp.tool()
def merge_pdfs(pdf_paths: list[str], output_pdf: str) -> str:
    """Merges a list of PDF file paths into a single output PDF."""
    try:
        out_path = _clean(output_pdf)
        result = fitz.open()
        for p in pdf_paths:
            with fitz.open(_clean(p)) as src:
                result.insert_pdf(src)
        result.save(out_path)
        return f"Merged {len(pdf_paths)} PDFs into {out_path} ({len(result)} total pages)."
    except Exception as e:
        return f"Error merging PDFs: {type(e).__name__} - {str(e)}"


@mcp.tool()
def split_pdf(pdf_path: str, start_page: int, end_page: int, output_pdf: str) -> str:
    """Extracts a page range (1-based inclusive) into a new PDF file."""
    try:
        src_path = _clean(pdf_path)
        out_path = _clean(output_pdf)
        doc = fitz.open(src_path)
        new_doc = fitz.open()
        new_doc.insert_pdf(doc, from_page=start_page - 1, to_page=end_page - 1)
        new_doc.save(out_path)
        return f"Saved pages {start_page} to {end_page} into {out_path}."
    except Exception as e:
        return f"Error splitting PDF: {type(e).__name__} - {str(e)}"


@mcp.tool()
def impose_nup_sheet(
    input_pdf: str,
    output_pdf: str,
    sheet_width_mm: float = 320.0,
    sheet_height_mm: float = 450.0,
    gap_mm: float = 4.0,
    add_crop_marks: bool = True,
) -> str:
    """Imposes page 1 of input_pdf repeatedly (N-up) onto a press sheet (default SRA3: 320x450 mm) with optional crop marks."""
    try:
        src_path = _clean(input_pdf)
        out_path = _clean(output_pdf)
        src_doc = fitz.open(src_path)
        src_page = src_doc[0]

        item_w = src_page.rect.width
        item_h = src_page.rect.height
        sheet_w = sheet_width_mm * MM_TO_PT
        sheet_h = sheet_height_mm * MM_TO_PT
        gap = gap_mm * MM_TO_PT
        margin = 10 * MM_TO_PT

        cols = int((sheet_w - 2 * margin + gap) // (item_w + gap))
        rows = int((sheet_h - 2 * margin + gap) // (item_h + gap))

        if cols < 1 or rows < 1:
            return f"Error: Item ({round(item_w * PT_TO_MM, 1)}x{round(item_h * PT_TO_MM, 1)}mm) does not fit on {sheet_width_mm}x{sheet_height_mm}mm sheet."

        total_grid_w = cols * item_w + (cols - 1) * gap
        total_grid_h = rows * item_h + (rows - 1) * gap
        start_x = (sheet_w - total_grid_w) / 2
        start_y = (sheet_h - total_grid_h) / 2

        out_doc = fitz.open()
        out_page = out_doc.new_page(width=sheet_w, height=sheet_h)
        shape = out_page.new_shape()
        mark_len = 4 * MM_TO_PT

        for r in range(rows):
            for c in range(cols):
                x0 = start_x + c * (item_w + gap)
                y0 = start_y + r * (item_h + gap)
                x1 = x0 + item_w
                y1 = y0 + item_h
                target_rect = fitz.Rect(x0, y0, x1, y1)
                out_page.show_pdf_page(target_rect, src_doc, 0)

                if add_crop_marks:
                    shape.draw_line((x0 - mark_len, y0), (x0 - 1, y0))
                    shape.draw_line((x0, y0 - mark_len), (x0, y0 - 1))
                    shape.draw_line((x1 + 1, y0), (x1 + mark_len, y0))
                    shape.draw_line((x1, y0 - mark_len), (x1, y0 - 1))
                    shape.draw_line((x0 - mark_len, y1), (x0 - 1, y1))
                    shape.draw_line((x0, y1 + 1), (x0, y1 + mark_len))
                    shape.draw_line((x1 + 1, y1), (x1 + mark_len, y1))
                    shape.draw_line((x1, y1 + 1), (x1, y1 + mark_len))

        if add_crop_marks:
            shape.finish(color=(0, 0, 0), width=0.25)
            shape.commit()

        out_doc.save(out_path)
        return f"Imposed {cols * rows} copies ({cols} cols x {rows} rows) onto {sheet_width_mm}x{sheet_height_mm}mm sheet -> {out_path}"
    except Exception as e:
        return f"Error imposing sheet: {type(e).__name__} - {str(e)}"


def _ghostscript() -> str:
    """Resolves the Ghostscript executable across platforms (Windows: gswin64c, Linux/macOS: gs)."""
    for candidate in ("gswin64c", "gs", "gs-10.08.0", "gs-10", "ghostscript"):
        found = shutil.which(candidate)
        if found:
            return candidate
    raise FileNotFoundError("Ghostscript not found in PATH")


@mcp.tool()
def outline_fonts_ghostscript(input_pdf: str, output_pdf: str) -> str:
    """Converts all fonts in a PDF to vector outlines using Ghostscript (gswin64c on Windows, gs on Linux/macOS) to prevent missing font issues."""
    try:
        in_p = _clean(input_pdf)
        out_p = _clean(output_pdf)
        exe = _ghostscript()
        cmd = [
            exe,
            "-o", out_p,
            "-sDEVICE=pdfwrite",
            "-dNoOutputFonts",
            "-dCompatibilityLevel=1.4",
            in_p,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0:
            return f"Fonts converted to vector outlines successfully with {exe} -> {out_p}"
        return f"Ghostscript error: {res.stderr}"
    except FileNotFoundError:
        return "Error: Ghostscript not found in PATH. On Windows install it with 'winget install ArtifexSoftware.Ghostscript' (gswin64c); on Linux with 'apt-get install ghostscript' (gs)."
    except Exception as e:
        return f"Error outlining fonts: {type(e).__name__} - {str(e)}"


# =====================================================================
# 3. VECTORIZATION, QR CODES & RASTER PREP
# =====================================================================

VTRACER_PARAMS = {
    "hierarchical": "stacked",
    "mode": "spline",
    "filter_speckle": 4,
    "layer_difference": 16,
    "corner_threshold": 60,
    "length_threshold": 4.0,
    "max_iterations": 10,
    "splice_threshold": 45,
    "path_precision": 3,
}


def _vtracer_config(params: dict):
    """Builds a vtracer Config keeping only the options the installed version accepts."""
    accepted = {}
    for key, value in params.items():
        try:
            vtracer.Config(**{key: value})
            accepted[key] = value
        except Exception:
            continue
    return vtracer.Config(**accepted)


@mcp.tool()
def vectorize_image_to_svg(input_image: str, output_svg: str, color_mode: str = "color") -> str:
    """Vectorizes a raster logo/artwork (PNG/JPG) into a clean scalable SVG. color_mode: 'color' or 'binary'."""
    try:
        in_p = _clean(input_image)
        out_p = _clean(output_svg)
        source = in_p
        temp = None
        params = dict(VTRACER_PARAMS)

        if color_mode == "binary":
            # vtracer 1.x no longer exposes 'colormode': threshold the raster to 2 colors
            temp = os.path.join(os.path.dirname(out_p) or ".", f".bw_{os.path.basename(in_p)}")
            Image.open(in_p).convert("L").point(lambda v: 255 if v > 128 else 0).save(temp)
            source = temp
            params["color_precision"] = 1
            params["max_colors"] = 2
        else:
            params["color_precision"] = 6

        try:
            if hasattr(vtracer, "convert_image_to_svg_py"):  # vtracer < 1.0
                vtracer.convert_image_to_svg_py(source, out_p, colormode=color_mode, **params)
            else:  # vtracer >= 1.0 needs an explicit Config
                vtracer.convert_file(source, out_p, _vtracer_config(params))
        finally:
            if temp and os.path.isfile(temp):
                os.remove(temp)

        return f"Vectorized {in_p} into clean SVG ({color_mode}) -> {out_p}"
    except Exception as e:
        return f"Error vectorizing image: {type(e).__name__} - {str(e)}"


@mcp.tool()
def generate_vector_qr(data: str, output_path: str, border_modules: int = 2) -> str:
    """Generates a print-ready vector QR code (.svg or .pdf) with pure black fill and transparent background."""
    try:
        out_p = _clean(output_path)
        qr = segno.make(data, error="H")
        if out_p.lower().endswith(".pdf"):
            qr.save(out_p, kind="pdf", scale=10, border=border_modules, dark="#000000", light=None)
        else:
            if not out_p.lower().endswith(".svg"):
                out_p += ".svg"
            qr.save(out_p, kind="svg", scale=10, border=border_modules, dark="#000000", light=None)
        return f"Vector QR code generated successfully -> {out_p}"
    except Exception as e:
        return f"Error generating QR: {type(e).__name__} - {str(e)}"


@mcp.tool()
def prepare_image_for_print(
    input_image: str,
    output_image: str = "",
    target_dpi: int = 300,
    mirror_bleed_mm: float = 0.0,
    convert_to_cmyk: bool = False,
) -> str:
    """Checks max physical print size at target_dpi, optionally adds mirror bleed (great for canvas/banners) and converts to CMYK."""
    try:
        in_p = _clean(input_image)
        img = Image.open(in_p)
        w_px, h_px = img.size
        max_w_mm = round((w_px / target_dpi) * 25.4, 2)
        max_h_mm = round((h_px / target_dpi) * 25.4, 2)

        info = [
            f"Image: {in_p} ({w_px}x{h_px} px, mode={img.mode})",
            f"Max physical print size at {target_dpi} DPI: {max_w_mm} x {max_h_mm} mm",
        ]

        if output_image:
            out_p = _clean(output_image)
            processed = img.copy()

            if mirror_bleed_mm > 0:
                bleed_px = int(round((mirror_bleed_mm / 25.4) * target_dpi))
                left = ImageOps.mirror(processed.crop((0, 0, bleed_px, processed.height)))
                right = ImageOps.mirror(processed.crop((processed.width - bleed_px, 0, processed.width, processed.height)))
                new_w = processed.width + 2 * bleed_px
                temp = Image.new(processed.mode, (new_w, processed.height))
                temp.paste(left, (0, 0))
                temp.paste(processed, (bleed_px, 0))
                temp.paste(right, (bleed_px + processed.width, 0))

                top = ImageOps.flip(temp.crop((0, 0, temp.width, bleed_px)))
                bottom = ImageOps.flip(temp.crop((0, temp.height - bleed_px, temp.width, temp.height)))
                final_img = Image.new(processed.mode, (temp.width, temp.height + 2 * bleed_px))
                final_img.paste(top, (0, 0))
                final_img.paste(temp, (0, bleed_px))
                final_img.paste(bottom, (0, bleed_px + temp.height))
                processed = final_img
                info.append(f"Added {mirror_bleed_mm}mm ({bleed_px}px) mirror bleed on all sides.")

            if convert_to_cmyk:
                if processed.mode == "RGBA":
                    bg = Image.new("RGB", processed.size, (255, 255, 255))
                    bg.paste(processed, mask=processed.split()[3])
                    processed = bg
                processed = processed.convert("CMYK")
                info.append("Converted color mode to CMYK.")

            processed.save(out_p, dpi=(target_dpi, target_dpi))
            info.append(f"Saved processed file -> {out_p} at {target_dpi} DPI.")

        return "\n".join(info)
    except Exception as e:
        return f"Error processing image: {type(e).__name__} - {str(e)}"


# =====================================================================
# 4. LAYOUT GENERATION (maquetado desde HTML)
# =====================================================================

@mcp.tool()
def render_html_to_pdf(
    html: str,
    output_pdf: str,
    page_width_mm: float = 210.0,
    page_height_mm: float = 297.0,
    margin_mm: float = 10.0,
    css: str = "",
) -> str:
    """Builds a print-ready PDF from an HTML/CSS document (flyers, catalog pages, price lists), paginated automatically."""
    try:
        out_p = _clean(output_pdf)
        w_pt = page_width_mm * MM_TO_PT
        h_pt = page_height_mm * MM_TO_PT
        m_pt = margin_mm * MM_TO_PT

        story = fitz.Story(html=html, user_css=css if css else None)
        writer = fitz.DocumentWriter(out_p)
        mediabox = fitz.Rect(0, 0, w_pt, h_pt)
        bounds = fitz.Rect(m_pt, m_pt, w_pt - m_pt, h_pt - m_pt)

        pages = 0
        more = 1
        while more and pages < 500:
            device = writer.begin_page(mediabox)
            result = story.place(bounds)
            more = result[0] if isinstance(result, tuple) else result
            story.draw(device)
            writer.end_page()
            pages += 1
        writer.close()

        if not pages:
            return "Error: the HTML produced no pages (check the markup)."
        return (
            f"Generated {pages} page(s) at {page_width_mm} x {page_height_mm} mm "
            f"({margin_mm} mm margins) -> {out_p}"
        )
    except Exception as e:
        return f"Error rendering HTML to PDF: {type(e).__name__} - {str(e)}"


@mcp.tool()
def make_proof_contact_sheet(
    pdf_path: str,
    output_pdf: str,
    cols: int = 4,
    rows: int = 4,
    sheet_width_mm: float = 297.0,
    sheet_height_mm: float = 210.0,
    label_pages: bool = True,
) -> str:
    """Builds a thumbnail proof sheet (contact sheet) with page numbers, for reviewing a whole layout at a glance."""
    try:
        src_path = _clean(pdf_path)
        out_path = _clean(output_pdf)
        src = fitz.open(src_path)
        total = len(src)
        per_sheet = max(1, cols * rows)

        sheet_w = sheet_width_mm * MM_TO_PT
        sheet_h = sheet_height_mm * MM_TO_PT
        pad = 8 * MM_TO_PT
        label_h = 5 * MM_TO_PT if label_pages else 0

        out_doc = fitz.open()
        sheets = (total + per_sheet - 1) // per_sheet

        for s in range(sheets):
            page = out_doc.new_page(width=sheet_w, height=sheet_h)
            cell_w = (sheet_w - 2 * pad - (cols - 1) * pad) / cols
            cell_h = (sheet_h - 2 * pad - (rows - 1) * pad) / rows - label_h

            for idx in range(per_sheet):
                p_no = s * per_sheet + idx
                if p_no >= total:
                    break
                c, r = idx % cols, idx // cols
                x0 = pad + c * (cell_w + pad)
                y0 = pad + r * (cell_h + label_h + pad)
                thumb = fitz.Rect(x0, y0, x0 + cell_w, y0 + cell_h)

                src_rect = src[p_no].rect
                scale = min(thumb.width / src_rect.width, thumb.height / src_rect.height)
                tw, th = src_rect.width * scale, src_rect.height * scale
                placed = fitz.Rect(
                    thumb.x0 + (thumb.width - tw) / 2,
                    thumb.y0 + (thumb.height - th) / 2,
                    thumb.x0 + (thumb.width - tw) / 2 + tw,
                    thumb.y0 + (thumb.height - th) / 2 + th,
                )
                page.show_pdf_page(placed, src, p_no)
                page.draw_rect(placed, color=(0.6, 0.6, 0.6), width=0.4)

                if label_pages:
                    page.insert_text(
                        (placed.x0, min(placed.y1 + 12, sheet_h - 2)),
                        f"p.{p_no + 1}",
                        fontsize=9,
                        fontname="helv",
                        color=(0.25, 0.25, 0.25),
                    )

            page.insert_text((pad, sheet_h - 6), f"Proof sheet {s + 1} of {sheets}", fontsize=9, fontname="helv", color=(0.4, 0.4, 0.4))

        out_doc.save(out_path)
        return f"Proof sheet with {total} pages ({cols}x{rows} per sheet, {sheets} sheet(s)) -> {out_path}"
    except Exception as e:
        return f"Error building proof sheet: {type(e).__name__} - {str(e)}"


# =====================================================================
# 5. BLEED, TRIM BOXES, CROP MARKS & BOOKLET IMPOSITION
# =====================================================================

@mcp.tool()
def add_bleed_to_pdf(
    pdf_path: str,
    output_pdf: str,
    bleed_mm: float = 3.0,
    render_dpi: int = 300,
) -> str:
    """Adds mirror bleed around every page of an artwork delivered without bleed, and defines TrimBox/BleedBox correctly."""
    try:
        src_path = _clean(pdf_path)
        out_path = _clean(output_pdf)
        src = fitz.open(src_path)
        b = bleed_mm * MM_TO_PT

        out_doc = fitz.open()
        for page in src:
            w, h = page.rect.width, page.rect.height
            new_page = out_doc.new_page(width=w + 2 * b, height=h + 2 * b)

            pm = page.get_pixmap(matrix=fitz.Matrix(render_dpi / 72, render_dpi / 72), alpha=False)
            img = Image.frombytes("RGB", (pm.width, pm.height), pm.samples)
            strip_px = max(1, int(round(render_dpi * bleed_mm / 25.4)))
            strip_px = min(strip_px, img.width, img.height)

            edges = {
                "left": ImageOps.mirror(img.crop((0, 0, strip_px, img.height))),
                "right": ImageOps.mirror(img.crop((img.width - strip_px, 0, img.width, img.height))),
                "top": ImageOps.flip(img.crop((0, 0, img.width, strip_px))),
                "bottom": ImageOps.flip(img.crop((0, img.height - strip_px, img.width, img.height))),
            }

            rects = {
                "left": fitz.Rect(0, 0, b, h + 2 * b),
                "right": fitz.Rect(b + w, 0, b + w + b, h + 2 * b),
                "top": fitz.Rect(b, 0, b + w, b),
                "bottom": fitz.Rect(b, b + h, b + w, b + h + b),
            }
            for name, edge_img in edges.items():
                buf = io.BytesIO()
                edge_img.save(buf, format="PNG")
                new_page.insert_image(rects[name], stream=buf.getvalue())

            new_page.show_pdf_page(fitz.Rect(b, b, b + w, b + h), src, page.number)
            new_page.set_trimbox(fitz.Rect(b, b, b + w, b + h))
            new_page.set_bleedbox(new_page.rect)

        out_doc.save(out_path)
        return (
            f"Added {bleed_mm} mm mirror bleed to {len(src)} page(s) at {render_dpi} DPI "
            f"-> {out_path} (TrimBox + BleedBox set)"
        )
    except Exception as e:
        return f"Error adding bleed: {type(e).__name__} - {str(e)}"


@mcp.tool()
def set_trim_and_crop_marks(
    input_pdf: str,
    output_pdf: str,
    bleed_mm: float = 3.0,
    mark_len_mm: float = 5.0,
    mark_gap_mm: float = 3.0,
    add_reg_marks: bool = True,
) -> str:
    """Keeps the page content as trim size, enlarges the sheet for bleed plus crop marks, and sets TrimBox/BleedBox."""
    try:
        src_path = _clean(input_pdf)
        out_path = _clean(output_pdf)
        src = fitz.open(src_path)

        bleed_pt = bleed_mm * MM_TO_PT
        mark_pt = mark_len_mm * MM_TO_PT
        gap_pt = mark_gap_mm * MM_TO_PT
        outer = bleed_pt + mark_pt + gap_pt

        out_doc = fitz.open()
        for page in src:
            w, h = page.rect.width, page.rect.height
            sheet = out_doc.new_page(width=w + 2 * outer, height=h + 2 * outer)
            trim = fitz.Rect(outer, outer, outer + w, outer + h)

            sheet.show_pdf_page(trim, src, page.number)
            sheet.set_trimbox(trim)
            sheet.set_bleedbox(
                fitz.Rect(outer - bleed_pt, outer - bleed_pt, outer + w + bleed_pt, outer + h + bleed_pt)
            )

            shape = sheet.new_shape()
            x0, y0, x1, y1 = trim.x0, trim.y0, trim.x1, trim.y1
            for cx, dx in ((x0, -1), (x1, 1)):
                for cy, dy in ((y0, -1), (y1, 1)):
                    shape.draw_line((cx + dx * gap_pt, cy), (cx + dx * (gap_pt + mark_pt), cy))
                    shape.draw_line((cx, cy + dy * gap_pt), (cx, cy + dy * (gap_pt + mark_pt)))
            shape.finish(color=(0, 0, 0), width=0.3)
            shape.commit()

            if add_reg_marks:
                inks = [(0, 1, 1), (1, 0, 1), (1, 1, 0), (0, 0, 0)]
                for side_x in (outer / 2, sheet.rect.width - outer / 2):
                    for i, col in enumerate(inks):
                        cy = sheet.rect.height / 2 + (i - 1.5) * 3 * MM_TO_PT
                        reg = sheet.new_shape()
                        reg.draw_circle((side_x, cy), 1.6 * MM_TO_PT)
                        reg.finish(color=col, fill=col, width=0.2)
                        reg.commit()

        out_doc.save(out_path)
        return (
            f"Crop marks added on {len(src)} page(s): bleed {bleed_mm} mm, marks {mark_len_mm} mm "
            f"at {mark_gap_mm} mm from trim -> {out_path}"
        )
    except Exception as e:
        return f"Error adding trim/crop marks: {type(e).__name__} - {str(e)}"


@mcp.tool()
def impose_booklet_saddle(
    pdf_path: str,
    output_pdf: str,
    gap_mm: float = 0.0,
    rotate_deg: int = 0,
    crop_marks: bool = True,
) -> str:
    """Imposes a document for saddle-stitch binding (2-up per sheet, correct folded page order, blanks padded to a multiple of 4)."""
    try:
        src_path = _clean(pdf_path)
        out_path = _clean(output_pdf)
        src = fitz.open(src_path)
        count = len(src)
        if count < 2:
            return "Error: a booklet needs at least 2 pages."

        n = ((count + 3) // 4) * 4
        sheets = n // 4

        item = src[0].rect
        gap = gap_mm * MM_TO_PT
        outer = 10 * MM_TO_PT
        sheet_w = 2 * item.width + gap + 2 * outer
        sheet_h = item.height + 2 * outer

        out_doc = fitz.open()
        mark_len = 4 * MM_TO_PT

        for k in range(sheets):
            front = [(n - 2 * k) - 1, (2 * k + 1) - 1]
            back = [(2 * k + 2) - 1, (n - 2 * k - 1) - 1]
            for side_pages in (front, back):
                page = out_doc.new_page(width=sheet_w, height=sheet_h)
                shape = page.new_shape()
                for slot, p_no in enumerate(side_pages):
                    x0 = outer + slot * (item.width + gap)
                    y0 = outer
                    rect = fitz.Rect(x0, y0, x0 + item.width, y0 + item.height)
                    if 0 <= p_no < count:
                        page.show_pdf_page(rect, src, p_no, rotate=rotate_deg)
                    if crop_marks:
                        x1, y1 = rect.x1, rect.y1
                        shape.draw_line((x0 - mark_len, y0), (x0 - 1, y0))
                        shape.draw_line((x0, y0 - mark_len), (x0, y0 - 1))
                        shape.draw_line((x1 + 1, y0), (x1 + mark_len, y0))
                        shape.draw_line((x1, y0 - mark_len), (x1, y0 - 1))
                        shape.draw_line((x0 - mark_len, y1), (x0 - 1, y1))
                        shape.draw_line((x0, y1 + 1), (x0, y1 + mark_len))
                        shape.draw_line((x1 + 1, y1), (x1 + mark_len, y1))
                        shape.draw_line((x1, y1 + 1), (x1, y1 + mark_len))
                if crop_marks:
                    shape.finish(color=(0, 0, 0), width=0.25)
                    shape.commit()

        out_doc.save(out_path)
        return (
            f"Booklet imposed: {count} page(s) padded to {n} on {sheets} sheet(s) "
            f"(2-up, {sheet_w * PT_TO_MM:.1f} x {sheet_h * PT_TO_MM:.1f} mm) -> {out_path}. "
            "Print duplex (flip on long edge)."
        )
    except Exception as e:
        return f"Error imposing booklet: {type(e).__name__} - {str(e)}"


# =====================================================================
# 6. ADVANCED PREFLIGHT & COLOR MANAGEMENT
# =====================================================================

@mcp.tool()
def check_overprint_and_rich_black(pdf_path: str, analyze_dpi: int = 54) -> str:
    """Detects the classic press failures: overprint flags, white text over overprinted areas, rich black and maximum ink coverage (TAC) per page."""
    try:
        path = _clean(pdf_path)
        doc = fitz.open(path)
        report = [f"File: {path}", f"Total pages: {len(doc)}\n"]

        for i, page in enumerate(doc):
            text = _graphics_state_text(doc, page)

            op_true = len(re.findall(r"/OP\s+true|/op\s+true", text))
            op_false = len(re.findall(r"/OP\s+false|/op\s+false", text))
            opm = len(re.findall(r"/OPM", text))

            white_chars = 0
            tiny = 0
            for trace in page.get_texttrace():
                col = trace.get("color", (0, 0, 0))
                is_white = all(c > 0.95 for c in col[:3])
                size = trace.get("size", 0)
                for ch in trace.get("chars", []):
                    if is_white:
                        white_chars += 1
                    if size and size < 6:
                        tiny += 1

            pm = page.get_pixmap(colorspace=fitz.csCMYK, matrix=fitz.Matrix(analyze_dpi / 72, analyze_dpi / 72), alpha=False)
            max_tac = 0
            rich_black_px = 0
            sampled = 0
            for row in range(0, pm.height, 2):
                base = row * pm.width * 4
                for col in range(0, pm.width, 2):
                    o = base + col * 4
                    c, m, y, k = pm.samples[o], pm.samples[o + 1], pm.samples[o + 2], pm.samples[o + 3]
                    tac = (c + m + y + k) / 2.55
                    sampled += 1
                    if tac > max_tac:
                        max_tac = tac
                    if k > 90 and (c + m + y) > 30:
                        rich_black_px += 1

            rich_pct = (rich_black_px / sampled * 100) if sampled else 0
            report.append(f"--- PAGE {i + 1} ---")
            report.append(f"Overprint operators: {op_true} enabled / {op_false} disabled ({opm} /OPM settings)")
            report.append(f"White text characters: {white_chars}" + (" [RISK if overprint is enabled]" if white_chars and op_true else ""))
            report.append(f"Text under 6 pt: {tiny} character(s)" + (" [WARNING]" if tiny else ""))
            report.append(f"Maximum ink coverage (TAC): {max_tac:.1f}%" + (" [OVER 240% WARNING]" if max_tac > 240 else ""))
            report.append(f"Rich black pixels: {rich_pct:.1f}%" + (" [RICH BLACK DETECTED]" if rich_pct > 1 else ""))
            report.append("")

        return "\n".join(report)
    except Exception as e:
        return f"Error in overprint/ink check: {type(e).__name__} - {str(e)}"


@mcp.tool()
def convert_image_to_cmyk_icc(
    input_image: str,
    output_image: str,
    profile_path: str = "",
    rendering_intent: str = "relative",
    target_dpi: int = 300,
) -> str:
    """Converts RGB artwork to CMYK with a real ICC profile (e.g. FOGRA39/ISO Coated) instead of the naive Pillow conversion."""
    try:
        in_p = _clean(input_image)
        out_p = _clean(output_image)

        intents = {
            "perceptual": "perceptual",
            "relative": "relative_intent",
            "absolute": "absolute_intent",
            "saturation": "saturation_intent",
        }
        mode = intents.get(rendering_intent.lower(), "relative_intent")

        img = Image.open(in_p)
        if img.mode == "RGBA":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[3])
            img = bg
        elif img.mode not in ("RGB", "L"):
            img = img.convert("RGB")

        src_profile = None
        embedded = img.info.get("icc_profile")
        if embedded:
            try:
                src_profile = ImageCms.getOpenProfile(io.BytesIO(embedded))
            except Exception:
                src_profile = None
        if src_profile is None:
            src_profile = ImageCms.createProfile("sRGB")

        if profile_path:
            dst_profile = ImageCms.getOpenProfile(_clean(profile_path))
            transform = ImageCms.buildTransform(src_profile, dst_profile, "RGB", "CMYK", rendering_mode=mode)
            result = ImageCms.applyTransform(img, transform)
            used = f"ICC profile {_clean(profile_path)} ({mode})"
        else:
            result = img.convert("CMYK")
            used = "no ICC profile supplied: naive conversion (provide an .icc such as FOGRA39L.icc for press-accurate colors)"

        result.save(out_p, dpi=(target_dpi, target_dpi))
        return f"{in_p} -> {out_p} in CMYK at {target_dpi} DPI using {used}."
    except Exception as e:
        return f"Error in ICC CMYK conversion: {type(e).__name__} - {str(e)}"


# =====================================================================
# 7. PAGE RASTERIZATION & VERSION COMPARISON
# =====================================================================

def _page_range(doc, start_page: int, end_page: int):
    """1-based inclusive page range; end_page <= 0 means 'up to the last page'."""
    start = max(1, int(start_page))
    end = len(doc) if int(end_page or 0) <= 0 else min(len(doc), int(end_page))
    return range(start - 1, end)


@mcp.tool()
def render_pdf_pages(
    pdf_path: str,
    output_dir: str,
    dpi: int = 150,
    start_page: int = 1,
    end_page: int = 0,
    grayscale: bool = False,
) -> str:
    """Rasterizes PDF pages to PNG files so they can be reviewed visually (proofs, leftover marks, layout checks)."""
    try:
        path = _clean(pdf_path)
        out = _clean(output_dir)
        os.makedirs(out, exist_ok=True)
        doc = fitz.open(path)
        matrix = fitz.Matrix(float(dpi) / 72.0, float(dpi) / 72.0)
        cs = fitz.csGRAY if grayscale else fitz.csRGB
        written = []
        for idx in _page_range(doc, start_page, end_page):
            pix = doc[idx].get_pixmap(matrix=matrix, colorspace=cs, alpha=False)
            name = os.path.join(out, f"page{idx + 1}.png")
            pix.save(name)
            written.append((idx + 1, pix.width, pix.height))
        doc.close()
        if not written:
            return "No pages in the requested range"
        return (
            f"Rendered {len(written)} page(s) at {dpi} DPI into {out} "
            f"(pages {written[0][0]}-{written[-1][0]}, first page {written[0][1]}x{written[0][2]} px)"
        )
    except Exception as e:
        return f"Error rendering pages: {type(e).__name__} - {str(e)}"


@mcp.tool()
def compare_pdf_versions(
    pdf_a: str,
    pdf_b: str,
    output_dir: str,
    dpi: int = 110,
    tolerance_pct: float = 0.5,
    pixel_threshold: int = 16,
    start_page: int = 1,
    end_page: int = 0,
) -> str:
    """Compares two PDFs page by page (pixels and text) and reports lost or altered content, writing a side-by-side proof for every flagged page."""
    try:
        a = fitz.open(_clean(pdf_a))
        b = fitz.open(_clean(pdf_b))
        out = _clean(output_dir)
        os.makedirs(out, exist_ok=True)
        report = [f"A: {pdf_a} ({len(a)} pages)  vs  B: {pdf_b} ({len(b)} pages)"]
        if len(a) != len(b):
            report.append(f"[WARNING] page count differs: {len(a)} vs {len(b)}")
        matrix = fitz.Matrix(float(dpi) / 72.0, float(dpi) / 72.0)
        flagged = []
        for idx in _page_range(a, start_page, end_page):
            page_no = idx + 1
            if idx >= len(b):
                flagged.append(page_no)
                report.append(f"--- PAGE {page_no} --- missing in B")
                continue
            pa = a[idx].get_pixmap(matrix=matrix, colorspace=fitz.csGRAY, alpha=False)
            pb = b[idx].get_pixmap(matrix=matrix, colorspace=fitz.csGRAY, alpha=False)
            ia = Image.frombytes("L", (pa.width, pa.height), pa.samples)
            ib = Image.frombytes("L", (pb.width, pb.height), pb.samples)
            note = ""
            if ia.size != ib.size:
                note = f" | page size {ia.size[0]}x{ia.size[1]} -> {ib.size[0]}x{ib.size[1]} px"
                ib = ib.resize(ia.size)
            da = np.asarray(ia, dtype=np.int16)
            db = np.asarray(ib, dtype=np.int16)
            diff = np.abs(da - db) > int(pixel_threshold)
            pct = float(diff.mean()) * 100.0
            words_a = set(re.findall(r"\w+", a[idx].get_text().lower()))
            words_b = set(re.findall(r"\w+", b[idx].get_text().lower()))
            lost = sorted(words_a - words_b)
            report.append(
                f"--- PAGE {page_no} --- pixel diff {pct:.2f}% "
                f"[{'CHANGED' if pct > tolerance_pct else 'ok'}]{note}"
            )
            if lost:
                report.append(f"  text present in A and missing in B: {len(lost)} -> {', '.join(lost[:15])}")
            if pct > tolerance_pct or lost:
                flagged.append(page_no)
                heat = Image.frombytes("L", diff.shape[::-1], (diff * 255).astype(np.uint8).tobytes())
                sheet = Image.new("RGB", (ia.width * 3 + 8, ia.height), (255, 255, 255))
                sheet.paste(ia, (0, 0))
                sheet.paste(ib, (ia.width + 4, 0))
                sheet.paste(heat.convert("RGB"), (ia.width * 2 + 8, 0))
                sheet.save(os.path.join(out, f"diff_page{page_no}.png"))
        report.append(f"\nPages to review: {flagged if flagged else 'none'}")
        a.close()
        b.close()
        return "\n".join(report)
    except Exception as e:
        return f"Error comparing PDF versions: {type(e).__name__} - {str(e)}"


# =====================================================================
# 8. LAYOUT AUDIT & INVENTORY
# =====================================================================

@mcp.tool()
def inventory_pdf_images(pdf_path: str, output_csv: str = "") -> str:
    """Image inventory: page, placement in mm, effective DPI at that placement, colour space and how many pages reuse each image."""
    try:
        path = _clean(pdf_path)
        doc = fitz.open(path)
        uses = {}
        for page in doc:
            for img in page.get_images(full=True):
                uses[img[0]] = uses.get(img[0], 0) + 1
        rows = ["page,xref,px_w,px_h,placed_w_mm,placed_h_mm,dpi_x,dpi_y,colorspace,uses,flags"]
        low_res = rgb_count = unplaced = 0
        for idx, page in enumerate(doc):
            for img in page.get_images(full=True):
                xref, px_w, px_h, cs = img[0], img[2], img[3], img[5]
                rects = page.get_image_rects(xref)
                if not rects:
                    unplaced += 1
                    rows.append(f"{idx + 1},{xref},{px_w},{px_h},0,0,0,0,{cs},{uses[xref]},NOT PLACED")
                    continue
                r = rects[0]
                w_mm, h_mm = r.width * PT_TO_MM, r.height * PT_TO_MM
                dpi_x = round(px_w / (r.width / 72)) if r.width else 0
                dpi_y = round(px_h / (r.height / 72)) if r.height else 0
                flags = []
                if dpi_x < 280 or dpi_y < 280:
                    flags.append("LOW RES <300 DPI")
                    low_res += 1
                if "RGB" in str(cs):
                    flags.append("RGB")
                    rgb_count += 1
                rows.append(
                    f"{idx + 1},{xref},{px_w},{px_h},{w_mm:.1f},{h_mm:.1f},"
                    f"{dpi_x},{dpi_y},{cs},{uses[xref]},{' '.join(flags)}"
                )
        summary = (
            f"{len(doc)} pages | {len(uses)} unique images | {low_res} placements under 300 DPI | "
            f"{rgb_count} RGB placements | {unplaced} xrefs referenced but not placed"
        )
        if output_csv:
            with open(_clean(output_csv), "w", encoding="utf-8") as fh:
                fh.write("\n".join(rows) + "\n")
            summary += f" | CSV -> {_clean(output_csv)}"
        return summary + "\n" + "\n".join(rows)
    except Exception as e:
        return f"Error inventorying images: {type(e).__name__} - {str(e)}"


@mcp.tool()
def extract_pdf_text_with_style(pdf_path: str, output_json: str = "", min_fontsize: float = 0.0) -> str:
    """Extracts text together with font, size, colour and position in mm, so a document can be rebuilt or audited (fonts used, tiny type, colour of each run)."""
    try:
        path = _clean(pdf_path)
        doc = fitz.open(path)
        payload = []
        fonts_used = {}
        tiny = 0
        for idx, page in enumerate(doc):
            media = page.mediabox
            spans = []
            for block in page.get_text("dict")["blocks"]:
                if block.get("type") != 0:
                    continue
                for line in block["lines"]:
                    for span in line["spans"]:
                        col = span["color"]
                        hexcol = f"#{col:06x}"
                        size = round(span["size"], 2)
                        fonts_used.setdefault(span["font"], set()).add(size)
                        if min_fontsize and size < min_fontsize:
                            tiny += 1
                        bbox = span["bbox"]
                        spans.append(
                            {
                                "text": span["text"],
                                "font": span["font"],
                                "size": size,
                                "color": hexcol,
                                "x_mm": round((bbox[0] - media.x0) * PT_TO_MM, 2),
                                "y_mm": round((media.y1 - bbox[3]) * PT_TO_MM, 2),
                                "w_mm": round((bbox[2] - bbox[0]) * PT_TO_MM, 2),
                            }
                        )
            payload.append({"page": idx + 1, "spans": spans})
        doc.close()
        fonts = {k: sorted(v) for k, v in fonts_used.items()}
        summary = f"{len(payload)} pages | {len(fonts)} fonts | {sum(len(p['spans']) for p in payload)} text runs"
        if min_fontsize:
            summary += f" | {tiny} run(s) under {min_fontsize} pt"
        if output_json:
            with open(_clean(output_json), "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=1)
            summary += f" | JSON -> {_clean(output_json)}"
        return summary + "\n" + json.dumps(fonts, ensure_ascii=False)
    except Exception as e:
        return f"Error extracting styled text: {type(e).__name__} - {str(e)}"


@mcp.tool()
def check_layout_margins(
    pdf_path: str,
    left_mm: float = 15.0,
    right_mm: float = 15.0,
    top_mm: float = 18.0,
    bottom_mm: float = 18.0,
    multiple_of: int = 0,
) -> str:
    """Verifies a layout spec: every text block and image stays inside the requested margins, page size is uniform, and the page count is a multiple of N."""
    try:
        path = _clean(pdf_path)
        doc = fitz.open(path)
        sizes = {(round(p.mediabox.width * PT_TO_MM, 1), round(p.mediabox.height * PT_TO_MM, 1)) for p in doc}
        report = [f"File: {path}", f"Pages: {len(doc)}", f"Page sizes: {sorted(sizes)}"]
        if len(sizes) > 1:
            report.append("[WARNING] mixed page sizes")
        if multiple_of and len(doc) % multiple_of:
            report.append(f"[WARNING] page count {len(doc)} is not a multiple of {multiple_of}")
        bad = []
        for idx, page in enumerate(doc):
            media = page.mediabox
            boxes = [fitz.Rect(b["bbox"]) for b in page.get_text("dict")["blocks"] if b.get("type") == 0]
            for img in page.get_images(full=True):
                boxes.extend(page.get_image_rects(img[0]))
            if not boxes:
                continue
            x0 = min(b.x0 for b in boxes) - media.x0
            x1 = max(b.x1 for b in boxes) - media.x0
            y0 = max(media.y1 - b.y1 for b in boxes)
            y1 = max(media.y1 - b.y0 for b in boxes)
            problems = []
            if x0 * PT_TO_MM < left_mm - 0.2:
                problems.append(f"left {x0 * PT_TO_MM:.1f} mm < {left_mm}")
            if (media.width - x1) * PT_TO_MM < right_mm - 0.2:
                problems.append(f"right {(media.width - x1) * PT_TO_MM:.1f} mm < {right_mm}")
            if y0 * PT_TO_MM < top_mm - 0.2:
                problems.append(f"top {y0 * PT_TO_MM:.1f} mm < {top_mm}")
            if (media.height - y1) * PT_TO_MM < bottom_mm - 0.2:
                problems.append(f"bottom {(media.height - y1) * PT_TO_MM:.1f} mm < {bottom_mm}")
            if problems:
                bad.append(idx + 1)
                report.append(f"--- PAGE {idx + 1} --- " + "; ".join(problems))
        report.append(f"\nPages violating margins: {bad if bad else 'none'}")
        doc.close()
        return "\n".join(report)
    except Exception as e:
        return f"Error checking layout: {type(e).__name__} - {str(e)}"


@mcp.tool()
def audit_color_operations(pdf_path: str) -> str:
    """Lists the colour operators actually used in the content (CMYK vs RGB tuples, spot/deviceni) and the font names with subset prefixes, to prove the file is CMYK-only and text stays editable."""
    try:
        path = _clean(pdf_path)
        doc = fitz.open(path)
        cmyk_ops = re.compile(r"([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+)\s+([kK])")
        rgb_ops = re.compile(r"([\d.]+) ([\d.]+) ([\d.]+)\s+(rg|RG)")
        gray_ops = re.compile(r"([\d.]+)\s+([gG])\b")
        all_cmyk, all_rgb, all_gray, subset, rgb_pages = {}, {}, {}, set(), []
        for idx, page in enumerate(doc):
            text = "\n".join(
                (doc.xref_stream(x) or b"").decode("latin-1", errors="ignore") for x in page.get_contents()
            )
            for m in cmyk_ops.finditer(text):
                all_cmyk[tuple(round(float(v), 4) for v in m.groups()[:4])] = all_cmyk.get(
                    tuple(round(float(v), 4) for v in m.groups()[:4]), 0
                ) + 1
            rgb_hits = list(rgb_ops.finditer(text))
            if rgb_hits:
                rgb_pages.append(idx + 1)
                for m in rgb_hits:
                    all_rgb[tuple(round(float(v), 3) for v in m.groups()[:3])] = all_rgb.get(
                        tuple(round(float(v), 3) for v in m.groups()[:3]), 0
                    ) + 1
            for m in gray_ops.finditer(text):
                all_gray[round(float(m.group(1)), 3)] = all_gray.get(round(float(m.group(1)), 3), 0) + 1
            for f in page.get_fonts(full=True):
                if "+" in f[3]:
                    subset.add(f[3])
        report = [f"File: {path}", f"Pages: {len(doc)}", "CMYK (k/K) values used:"]
        for vals, n in sorted(all_cmyk.items(), key=lambda kv: -kv[1]):
            report.append(f"  C{vals[0]} M{vals[1]} Y{vals[2]} K{vals[3]}  ({n} uses)")
        report.append(f"RGB (rg/RG) uses: {sum(all_rgb.values())}" + (f" on pages {rgb_pages} [NOT CMYK-ONLY]" if rgb_pages else " (none)"))
        report.append(f"Gray (g/G) uses: {sum(all_gray.values())}")
        report.append("Fonts with subset prefix: " + (", ".join(sorted(subset)) + " [rename for editability]" if subset else "none"))
        doc.close()
        return "\n".join(report)
    except Exception as e:
        return f"Error auditing colours: {type(e).__name__} - {str(e)}"


# =====================================================================
# 9. RASTER MARK REMOVAL (school / brand logos inside artwork)
# =====================================================================

def _components(ink: np.ndarray, limit: int = 400000):
    """Connected components (8-neighbour) of a boolean ink mask, returned as bounding boxes.

    Uses a union-find over the ink coordinates only, so it stays fast on multi-megapixel
    scans. `limit` caps the number of ink pixels processed.
    """
    ys, xs = np.nonzero(ink)
    if len(xs) == 0:
        return []
    if len(xs) > limit:
        keep = np.random.default_rng(0).choice(len(xs), size=limit, replace=False)
        ys, xs = ys[keep], xs[keep]
    parent = {}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    coords = list(zip(xs.tolist(), ys.tolist()))
    for x, y in coords:
        parent[(x, y)] = (x, y)
    seen = set(coords)
    for x, y in coords:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                nb = (x + dx, y + dy)
                if nb in seen:
                    union((x, y), nb)
    groups = {}
    for c in coords:
        groups.setdefault(find(c), []).append(c)
    out = []
    for pts in groups.values():
        gx = [p[0] for p in pts]
        gy = [p[1] for p in pts]
        out.append((min(gx), min(gy), max(gx) + 1, max(gy) + 1, len(pts)))
    return out


def _isolated_marks(a: np.ndarray, top_band_pct: float, bottom_band_pct: float, max_width_pct: float,
                    max_height_pct: float, ink_threshold: int, min_ink_px: int, isolation_pct: float):
    """Candidate stray marks: small components sitting in the header/footer band with an empty line.

    A school logo caption is alone on its row; a title or an instruction always has text
    next to it, so the isolation test is what keeps worksheet content safe.
    """
    h, w = a.shape[:2]
    ink = a.sum(axis=2) < ink_threshold
    candidates = []
    for x0, y0, x1, y1, px in _components(ink):
        if px < min_ink_px:
            continue
        if not (y1 < h * top_band_pct / 100.0 or y0 > h * bottom_band_pct / 100.0):
            continue  # outside the header/footer bands
        if (x1 - x0) > w * max_width_pct / 100.0 or (y1 - y0) > h * max_height_pct / 100.0:
            continue
        rows = ink[max(0, y0 - 2):min(h, y1 + 2)]
        inside = int(rows[:, x0:x1].sum())
        outside = int(rows.sum()) - inside
        if rows.size and (outside / rows.size) * 100.0 > isolation_pct:
            continue  # not alone on its line: real text
        candidates.append({"x0": int(x0), "y0": int(y0), "x1": int(x1), "y1": int(y1),
                           "ink_px": int(px), "outside_pct": round(outside / rows.size * 100.0, 3)})
    return candidates


def _patch_box(a: np.ndarray, box, mode: str, ring: int, feather: int) -> None:
    """Fills a box with the median colour of the ring around it (never a visible white patch)."""
    x0, y0, x1, y1 = box
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(a.shape[1], int(x1)), min(a.shape[0], int(y1))
    if x1 <= x0 or y1 <= y0:
        return
    if mode == "white":
        colour = np.array([255, 255, 255])
    elif mode == "black":
        colour = np.array([0, 0, 0])
    else:
        ring = max(2, int(ring))
        bands = [a[max(0, y0 - ring):y0, x0:x1], a[y1:min(a.shape[0], y1 + ring), x0:x1],
                 a[y0:y1, max(0, x0 - ring):x0], a[y0:y1, x1:min(a.shape[1], x1 + ring)]]
        pixels = np.vstack([b.reshape(-1, 3) for b in bands if b.size])
        if pixels.size == 0:
            return
        colour = np.median(pixels, axis=0)
    a[y0:y1, x0:x1] = colour
    if feather > 0:
        f = max(1, int(feather))
        for edge in (slice(max(0, y0 - f), y0), slice(y1, min(a.shape[0], y1 + f))):
            if a[edge].size:
                a[edge] = colour


@mcp.tool()
def find_isolated_marks(
    image_path: str,
    top_band_pct: float = 12.0,
    bottom_band_pct: float = 88.0,
    max_width_pct: float = 22.0,
    max_height_pct: float = 3.5,
    ink_threshold: int = 720,
    min_ink_px: int = 80,
    isolation_pct: float = 1.5,
) -> str:
    """Detects stray logo/caption marks in the header or footer band of an image (small marks alone on their line) and returns the boxes, without touching the file."""
    try:
        in_p = _clean(image_path)
        img = Image.open(in_p).convert("RGB")
        a = np.asarray(img).astype(np.int32)
        marks = _isolated_marks(a, top_band_pct, bottom_band_pct, max_width_pct, max_height_pct,
                               ink_threshold, min_ink_px, isolation_pct)
        head = (f"{in_p}: {img.width}x{img.height} px | {len(marks)} candidate mark(s)")
        body = [f"  box {m['x0']},{m['y0']},{m['x1']},{m['y1']} | ink {m['ink_px']} px | "
                f"other ink on its line {m['outside_pct']}%" for m in marks]
        return "\n".join([head] + body) if marks else head
    except Exception as e:
        return f"Error detecting marks: {type(e).__name__} - {str(e)}"


@mcp.tool()
def erase_image_region(
    input_image: str,
    output_image: str,
    box: list,
    box_units: str = "px",
    mode: str = "sample",
    ring: int = 12,
    feather: int = 1,
) -> str:
    """Removes a rectangular area from an image by filling it with the median colour of the surrounding ring (or white/black), leaving no visible patch."""
    try:
        in_p = _clean(input_image)
        out_p = _clean(output_image)
        img = Image.open(in_p)
        a = np.asarray(img.convert("RGB")).astype(np.int32)
        h, w = a.shape[:2]
        if len(box) != 4:
            return "Error: box must be [left, top, right, bottom]"
        if box_units == "percent":
            l, t, r, b = [float(v) / 100.0 * (w if i % 2 == 0 else h) for i, v in enumerate(box)]
        else:
            l, t, r, b = [float(v) for v in box]
        if r <= l or b <= t:
            return "Error: box is empty (right/bottom must be greater than left/top)"
        _patch_box(a, (l, t, r, b), mode, ring, feather)
        out = Image.fromarray(a.astype(np.uint8))
        if img.mode in ("RGBA", "LA") and img.split()[-1].getbbox():
            alpha = Image.open(in_p).split()[-1].crop((0, 0, w, h))
            patch = Image.new("L", (int(r - l), int(b - t)), 255)
            alpha.paste(patch, (int(l), int(t)))
            out = out.convert("RGBA")
            out.putalpha(alpha)
        out.save(out_p)
        return (f"Erased box [{l:.0f},{t:.0f},{r:.0f},{b:.0f}] ({mode}) from {in_p} -> {out_p} "
                f"({out.width}x{out.height} px)")
    except Exception as e:
        return f"Error erasing image region: {type(e).__name__} - {str(e)}"


@mcp.tool()
def erase_isolated_marks(
    input_image: str,
    output_image: str,
    top_band_pct: float = 12.0,
    bottom_band_pct: float = 88.0,
    max_width_pct: float = 22.0,
    max_height_pct: float = 3.5,
    ink_threshold: int = 720,
    min_ink_px: int = 80,
    isolation_pct: float = 1.5,
    expand_px: int = 6,
    dry_run: bool = False,
) -> str:
    """Detects and removes the isolated logo/caption marks in the header and footer bands of an image, filling each with the local background. dry_run reports without writing."""
    try:
        in_p = _clean(input_image)
        out_p = _clean(output_image)
        img = Image.open(in_p).convert("RGB")
        a = np.asarray(img).astype(np.int32)
        marks = _isolated_marks(a, top_band_pct, bottom_band_pct, max_width_pct, max_height_pct,
                               ink_threshold, min_ink_px, isolation_pct)
        if not marks:
            return f"{in_p}: no isolated marks found, nothing changed"
        boxes = [(m["x0"] - expand_px, m["y0"] - expand_px, m["x1"] + expand_px, m["y1"] + expand_px)
                 for m in marks]
        if dry_run:
            return (f"{in_p}: {len(boxes)} mark(s) would be erased -> "
                    + "; ".join(f"[{b[0]},{b[1]},{b[2]},{b[3]}]" for b in boxes))
        for box in boxes:
            _patch_box(a, box, "sample", ring=12, feather=1)
        Image.fromarray(a.astype(np.uint8)).save(out_p)
        return (f"{in_p}: {len(boxes)} mark(s) erased -> {out_p} | boxes "
                + "; ".join(f"[{b[0]},{b[1]},{b[2]},{b[3]}]" for b in boxes))
    except Exception as e:
        return f"Error removing isolated marks: {type(e).__name__} - {str(e)}"


@mcp.tool()
def image_contact_sheet(
    input_dir: str,
    output_png: str,
    band: str = "top",
    band_pct: float = 12.0,
    rows: int = 3,
    tile_width_px: int = 520,
    label: bool = True,
    max_side_px: int = 8000,
) -> str:
    """Builds a review montage of the top or bottom band of every image in a folder, with file names, so leftover marks can be checked one by one (respects the 8192 px viewer limit)."""
    try:
        src = _clean(input_dir)
        out_p = _clean(output_png)
        files = sorted(f for f in os.listdir(src) if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff")))
        if not files:
            return f"No images found in {src}"
        strips = []
        for name in files:
            im = Image.open(os.path.join(src, name)).convert("RGB")
            cut = max(1, int(im.height * float(band_pct) / 100.0))
            strips.append((name, im.crop((0, 0, im.width, cut)) if band == "top"
                           else im.crop((0, im.height - cut, im.width, im.height))))
        tiles = []
        for name, strip in strips:
            h = max(1, int(tile_width_px * strip.height / strip.width))
            tiles.append((name, strip.resize((int(tile_width_px), h))))
        cols = max(1, (len(tiles) + rows - 1) // rows)
        tile_h = max(t[1].height for t in tiles)
        sheet_h = rows * (tile_h + 6)
        sheet_w = cols * (int(tile_width_px) + 6)
        scale = min(1.0, float(max_side_px) / max(sheet_w, sheet_h))
        sheet = Image.new("RGB", (int(sheet_w * scale), int(sheet_h * scale)), (255, 255, 255))
        from PIL import ImageDraw
        draw = ImageDraw.Draw(sheet)
        for i, (name, tile) in enumerate(tiles):
            x = (i % cols) * (int(tile_width_px) + 6)
            y = (i // cols) * (tile_h + 6)
            sheet.paste(tile.resize((int(tile.width * scale), int(tile.height * scale))),
                        (int(x * scale), int(y * scale)))
            if label:
                draw.text((int(x * scale) + 3, int(y * scale) + 3), name, fill=(210, 0, 0))
        sheet.save(out_p)
        return (f"Contact sheet of {len(tiles)} image(s) ({band} band, {band_pct}%) -> {out_p} "
                f"({sheet.width}x{sheet.height} px, {cols} columns)")
    except Exception as e:
        return f"Error building image contact sheet: {type(e).__name__} - {str(e)}"


# =====================================================================
# 10. PREPRESS NORMALIZATION, REPAIR AND FONT NAMES
# =====================================================================

@mcp.tool()
def normalize_pdf_for_prepress(
    input_pdf: str,
    output_pdf: str,
    compatibility: str = "1.6",
    pdf_settings: str = "prepress",
    embed_all_fonts: bool = True,
    subset_fonts: bool = False,
    keep_color: bool = True,
    auto_rotate: bool = False,
) -> str:
    """Rewrites a PDF through Ghostscript into a plain, well-formed file that CorelDRAW and other editors accept, keeping text editable (no outlining), colours untouched and fonts fully embedded. Verifies the result."""
    try:
        in_p = _clean(input_pdf)
        out_p = _clean(output_pdf)
        exe = _ghostscript()
        cmd = [exe, "-dBATCH", "-dNOPAUSE", "-q", "-sDEVICE=pdfwrite",
               f"-dPDFSETTINGS=/{pdf_settings}", f"-dCompatibilityLevel={compatibility}",
               f"-dEmbedAllFonts={'true' if embed_all_fonts else 'false'}",
               f"-dSubsetFonts={'true' if subset_fonts else 'false'}",
               f"-dAutoRotatePages={'/PageDirection' if auto_rotate else '/None'}",
               f"-dColorConversionStrategy={'/LeaveColorUnchanged' if keep_color else '/CMYK'}",
               "-dPreserveAnnots=false", "-dDetectDuplicateImages=true",
               "-sOutputFile=" + out_p, "-f", in_p]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            return f"Ghostscript error: {res.stderr.strip()[-600:]}"
        before, after = len(fitz.open(in_p)), len(fitz.open(out_p))
        fonts = sorted({f[3] for p in fitz.open(out_p) for f in p.get_fonts(full=True)})
        msg = (f"Normalized with {exe} -> {out_p} | pages {before} -> {after} | "
               f"fonts: {', '.join(fonts) if fonts else 'none (text may be outlined)'}")
        if before != after:
            msg += " [WARNING] page count changed"
        if res.stderr.strip():
            msg += f"\nGhostscript messages: {res.stderr.strip()[-300:]}"
        return msg
    except FileNotFoundError:
        return "Error: Ghostscript not found in PATH. On Windows install it with 'winget install ArtifexSoftware.Ghostscript' (gswin64c); on Linux with 'apt-get install ghostscript' (gs)."
    except Exception as e:
        return f"Error normalizing PDF: {type(e).__name__} - {str(e)}"


@mcp.tool()
def repair_pdf(input_pdf: str, output_pdf: str, clean_contents: bool = False) -> str:
    """Rebuilds a PDF structurally (garbage collection, optional content-stream cleaning) and reports dangling resources such as null font entries that make CorelDRAW report a corrupt file."""
    try:
        in_p = _clean(input_pdf)
        out_p = _clean(output_pdf)
        doc = fitz.open(in_p)
        broken = []
        for idx, page in enumerate(doc):
            kind, value = doc.xref_get_key(page.xref, "Resources/Font")
            if kind != "null" and value:
                for name, ref in re.findall(r"/(\w+)\s+(\d+)\s+\d+\s+R", value):
                    obj = doc.xref_object(int(ref), compressed=True)
                    if not obj or obj.strip() == "null":
                        broken.append(f"page {idx + 1}: font /{name} -> dangling reference")
                for name in re.findall(r"/(\w+)\s+null", value):
                    broken.append(f"page {idx + 1}: font /{name} is null")
        doc.save(out_p, garbage=4, deflate=True, clean=clean_contents)
        doc.close()
        check = fitz.open(out_p)
        pages = len(check)
        check.close()
        if broken:
            return (f"Rebuilt {out_p} ({pages} pages), but the source has broken resources:\n"
                    + "\n".join(broken[:20]) + "\nFix them with normalize_pdf_for_prepress.")
        return f"Rebuilt {out_p} ({pages} pages), no dangling font resources found."
    except Exception as e:
        return f"Error repairing PDF: {type(e).__name__} - {str(e)}"


@mcp.tool()
def rename_pdf_font(input_pdf: str, output_pdf: str, old_name: str, new_name: str) -> str:
    """Renames an embedded font (for example dropping the subset prefix 'AAAAAA+') so editors list it under the wanted family, without touching the resource dictionaries. Font programs keep the glyphs; the document must still be checked in the target editor."""
    try:
        in_p = _clean(input_pdf)
        out_p = _clean(output_pdf)
        doc = fitz.open(in_p)
        touched = 0
        for xref in range(1, doc.xref_length()):
            for key in ("BaseFont", "FontName"):
                kind, value = doc.xref_get_key(xref, key)
                if kind == "name" and old_name in value:
                    doc.xref_set_key(xref, key, value.replace(old_name, new_name))
                    touched += 1
        doc.save(out_p, garbage=4, deflate=True)
        doc.close()
        check = fitz.open(out_p)
        names = sorted({f[3] for p in check for f in p.get_fonts(full=True)})
        check.close()
        if touched == 0:
            return f"Error: '{old_name}' not found in {in_p}. Fonts present: {', '.join(names)}"
        return f"Renamed '{old_name}' -> '{new_name}' in {touched} font object(s) -> {out_p}. Fonts now: {', '.join(names)}"
    except Exception as e:
        return f"Error renaming font: {type(e).__name__} - {str(e)}"


@mcp.tool()
def ocr_pdf_page(pdf_path: str, page: int = 1, dpi: int = 300, lang: str = "") -> str:
    """Reads text from a scanned or raster page (activity sheets are often images) with tesseract, for content verification when there is no text layer. Requires pytesseract + Tesseract."""
    try:
        import pytesseract
    except ImportError:
        return ("Error: OCR not available. Install with 'pip install pytesseract' and the "
                "Tesseract binaries (Windows: 'winget install UB-Mannheim.TesseractOCR').")
    try:
        doc = fitz.open(_clean(pdf_path))
        idx = max(0, int(page) - 1)
        if idx >= len(doc):
            return f"Error: page {page} does not exist (file has {len(doc)} pages)"
        pix = doc[idx].get_pixmap(matrix=fitz.Matrix(float(dpi) / 72.0, float(dpi) / 72.0), alpha=False)
        text = pytesseract.image_to_string(Image.frombytes("RGB", (pix.width, pix.height), pix.samples),
                                           lang=lang or None)
        doc.close()
        return f"OCR page {page} at {dpi} DPI:\n{text.strip()}"
    except Exception as e:
        return f"Error in OCR: {type(e).__name__} - {str(e)}"


if __name__ == "__main__":
    mcp.run()

