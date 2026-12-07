import io
import os
import re
import shutil
import subprocess
import fitz  # PyMuPDF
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
            report.append("Fonts: " + (", ".join(font_names) if font_names else "None (outlined to curves)"))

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
def extract_pdf_images(pdf_path: str, output_dir: str) -> str:
    """Extracts all embedded images from a PDF in their native resolution into output_dir."""
    try:
        path = _clean(pdf_path)
        out = _clean(output_dir)
        os.makedirs(out, exist_ok=True)
        doc = fitz.open(path)
        count = 0
        seen_xrefs = set()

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

        return f"Successfully extracted {count} unique images to {out}"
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


if __name__ == "__main__":
    mcp.run()

