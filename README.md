# PrintProductionSuite MCP para Strata

Servidor MCP (*Model Context Protocol*) desarrollado en Python para dotar a **Strata** de herramientas automatizadas de **preimpresión, auditoría de PDFs, maquetado, imposición, vectorización y preparación de imágenes** para imprenta.

---

## 🛠️ Herramientas incluidas (17 funciones)

### 1. Preimpresión y auditoría (*Preflight*)
* **`inspect_print_pdf(pdf_path)`**: Analiza medidas exactas en milímetros (`MediaBox`, `TrimBox`, `BleedBox`), calcula los márgenes de sangrado, verifica si las tipografías están incrustadas y calcula la resolución efectiva (DPI) junto con el espacio de color (`RGB` vs `CMYK`) de cada imagen.
* **`extract_pdf_text(pdf_path)`**: Extrae todo el texto de un PDF página por página para revisión ortográfica o verificación de datos.
* **`extract_pdf_images(pdf_path, output_dir)`**: Extrae todas las imágenes incrustadas de un PDF en su resolución nativa hacia una carpeta.
* **`check_overprint_and_rich_black(pdf_path, analyze_dpi=54)`**: Detecta los fallos clásicos de prensa: operadores de sobreimpresión (`/OP`, `/OPM`), texto blanco sobre zonas sobreimpresas, tipografías bajo 6 pt, negro rico (*rich black*) y cobertura máxima de tinta (TAC) por página, con aviso cuando supera el 240 %.

### 2. Manipulación de PDFs, sangrado e imposición
* **`merge_pdfs(pdf_paths, output_pdf)`**: Une varios archivos PDF en un único documento multipágina.
* **`split_pdf(pdf_path, start_page, end_page, output_pdf)`**: Extrae un rango de páginas (1-indexado) hacia un nuevo PDF.
* **`impose_nup_sheet(input_pdf, output_pdf, sheet_width_mm=320, sheet_height_mm=450, gap_mm=4, add_crop_marks=True)`**: Realiza imposición N-up automática con separación y marcas de corte sobre un pliego (por defecto **SRA3: 320 × 450 mm**).
* **`impose_booklet_saddle(pdf_path, output_pdf, gap_mm=0, rotate_deg=0, crop_marks=True)`**: Impone un documento para **cosido a cabecera** (grapa): 2 páginas por cara, orden real de plegado y relleno con páginas en blanco hasta un múltiplo de 4. Indica la duplexión recomendada (*flip on long edge*).
* **`add_bleed_to_pdf(pdf_path, output_pdf, bleed_mm=3, render_dpi=300)`**: Añade **sangrado espejado** a artes entregados sin sangrado, rasterizando los rebordes a la DPI indicada, y define correctamente `TrimBox` y `BleedBox`.
* **`set_trim_and_crop_marks(input_pdf, output_pdf, bleed_mm=3, mark_len_mm=5, mark_gap_mm=3, add_reg_marks=True)`**: Mantiene el contenido como tamaño de encuadre, amplía el pliego para sangrado + marcas y define `TrimBox`/`BleedBox`; dibuja marcas de corte y marcas de registro CMYK.
* **`outline_fonts_ghostscript(input_pdf, output_pdf)`**: Convierte todas las tipografías de un PDF a curvas/trazados vectoriales usando Ghostscript (`gswin64c`).

### 3. Maquetado (generación de PDF)
* **`render_html_to_pdf(html, output_pdf, page_width_mm=210, page_height_mm=297, margin_mm=10, css="")`**: Maquetado desde HTML/CSS con **paginación automática**: flyers, listas de precios, páginas de catálogo o etiquetas escritas en el chat y convertidas a PDF de impresión en tamaño exacto.
* **`make_proof_contact_sheet(pdf_path, output_pdf, cols=4, rows=4, sheet_width_mm=297, sheet_height_mm=210, label_pages=True)`**: Genera una **hoja de prueba** con miniaturas numeradas de todas las páginas, para revisar un maquetado completo de un vistazo o enviar prueba a cliente.

### 4. Vectorización, códigos QR y preparación de imágenes
* **`vectorize_image_to_svg(input_image, output_svg, color_mode)`**: Convierte logotipos o gráficos rasterizados (`PNG`/`JPG`) en vectores escalables (`SVG`) mediante `vtracer` (modos `'color'` o `'binary'`).
* **`generate_vector_qr(data, output_path, border_modules)`**: Genera códigos QR vectoriales listos para imprenta en `.svg` o `.pdf` con tinta negra pura y fondo transparente.
* **`prepare_image_for_print(input_image, output_image, target_dpi=300, mirror_bleed_mm=0, convert_to_cmyk=False)`**: Calcula el tamaño físico máximo de impresión a `target_dpi` (por defecto 300 DPI), añade sangrado por efecto espejo (*mirror bleed*) para lonas o bastidores y convierte a modo `CMYK`.
* **`convert_image_to_cmyk_icc(input_image, output_image, profile_path="", rendering_intent="relative", target_dpi=300)`**: Conversión a CMYK con **perfil ICC real** (por ejemplo `FOGRA39L.icc` / ISO Coated) mediante LittleCMS, respetando el perfil embebido del archivo de origen. Si no se indica perfil, avisa de que la conversión es la aproximación genérica de Pillow.

---

## ⚙️ Requisitos e instalación

1. **Python 3.12+** y gestor **`uv`** (recomendado).
2. **Ghostscript** (necesario únicamente para `outline_fonts_ghostscript`). El servidor resuelve el ejecutable según el sistema (`gswin64c` en Windows, `gs` en Linux/macOS):
   ```powershell
   winget install ArtifexSoftware.Ghostscript      # Windows
   ```
   ```bash
   sudo apt-get install -y ghostscript             # Linux
   ```
3. **Perfiles ICC** (opcional, para `convert_image_to_cmyk_icc`): descarga perfiles de printingindustry.org o del propio proveedor (p. ej. `FOGRA39L.icc`) y pasa su ruta como `profile_path`.
4. **Instalación de dependencias en `D:\strata\strata-tools`**:
   ```powershell
   cd D:\strata\strata-tools
   uv add -r requirements.txt          # ejecución
   uv add -r requirements-dev.txt      # tests (pytest)
   ```

---

## 🔌 Conexión con Strata

Añade la siguiente configuración en el archivo de tu modelo (`C:\Users\<usuario>\AppData\Local\Strata\install\strata-<modelo>.json`) o en el panel de herramientas MCP de **Strata Desktop**:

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

> **Nota de permisos en Windows:** Ejecuta siempre Strata y tus comandos de terminal con tu cuenta de usuario estándar (sin privilegios de Administrador) para evitar bloqueos en la carpeta `AppData\Local\Strata\runtime`.

---

## 💬 Ejemplos de uso en el chat de Strata

* **Preflight completo:**
  > *"Audita `D:\trabajos\arte_final.pdf` para imprenta y dime si tiene sangrado, fuentes sin incrustar o imágenes en RGB / baja resolución."*
* **Sobreimpresión y tinta:**
  > *"Revisa `D:\trabajos\catalogo.pdf` buscando texto blanco sobreimpreso, negros ricos y cobertura de tinta por encima de 240 %."*
* **Trazado a curvas:**
  > *"Convierte todas las fuentes de `D:\trabajos\folleto.pdf` a curvas guardándolo en `D:\trabajos\folleto_curvas.pdf` y verifica el resultado."*
* **Sangrado a un arte sin sangrado:**
  > *"Añade 3 mm de sangrado espejado a `D:\trabajos\tarjeta.pdf` en `D:\trabajos\tarjeta_sangrado.pdf` y deja definidos TrimBox y BleedBox."*
* **Marcas de corte y registro:**
  > *"Prepara `D:\trabajos\cartel.pdf` con sangrado de 3 mm, marcas de corte de 5 mm separadas 3 mm y marcas de registro en `D:\trabajos\cartel_marcas.pdf`."*
* **Imposición en pliego SRA3:**
  > *"Monta `D:\trabajos\tarjeta.pdf` en un pliego SRA3 con 4 mm de separación y marcas de corte en `D:\trabajos\pliego_sra3.pdf`."*
* **Revista cosida a cabecera:**
  > *"Impone `D:\trabajos\revista_24p.pdf` para grapa a cabecera en `D:\trabajos\revista_pliegos.pdf` y dime cómo debo imprimir el duplex."*
* **Maquetado desde HTML:**
  > *"Maquetado en A4 con HTML: título, dos columnas y tabla de precios, y genéralo en `D:\trabajos\lista_precios.pdf`."*
* **Hoja de prueba:**
  > *"Genera una hoja de prueba 4×4 con miniaturas numeradas de `D:\trabajos\catalogo.pdf` en `D:\trabajos\prueba.pdf`."*
* **Vectorización de logotipos:**
  > *"Vectoriza `D:\trabajos\logo_cliente.png` a `D:\trabajos\logo_vector.svg`."*
* **Código QR vectorial:**
  > *"Genera un QR vectorial en PDF para `https://miimprenta.es` en `D:\trabajos\qr.pdf`."*
* **Sangrado espejo para lienzo/lona:**
  > *"Añade 30 mm de sangrado por espejo a `D:\trabajos\foto.jpg` a 300 DPI en CMYK y guárdalo en `D:\trabajos\lona_lista.tif`."*
* **Conversión CMYK con perfil:**
  > *"Convierte `D:\trabajos\foto.tif` a CMYK con `D:\icc\FOGRA39L.icc` en intención relativa y guárdalo en `D:\trabajos\foto_fogra39.tif`."*

---

## ✅ Tests y CI

- `tests/` contiene **31 pruebas** con `pytest` sobre documentos e imágenes generados en cada test (no hay artefactos versionados).
- Estructura: `tests/conftest.py` (fixtures: PDF multipágina, PDF de 1 página, PDF con sobreimpresión, PNG tipo logotipo y fotografía de degradado) y dos módulos, `test_preflight_and_edit.py` y `test_images_and_catalog.py`.
- Ejecución local:
  ```powershell
  python -m pytest            # usa basetemp=.pytest_tmp
  python -m pytest -m "not raster"   # evita rasterizar páginas
  ```
- Markers: `ghostscript` (se salta si no hay `gswin64c`/`gs` en el `PATH`) y `raster` (conversiones y rasterizados lentos).
- El test de color management con perfil real se salta salvo que definas `PRINT_ICC_PROFILE` apuntando a un `.icc` CMYK.
- Tres pruebas vigilan la coherencia con este documento: el servidor expone **17** herramientas, cada nombre aparece en el README y el contador del título coincide.
- **GitHub Actions** (`.github/workflows/ci.yml`): matriz `windows-latest` + `ubuntu-latest` en Python 3.12, instala Ghostscript en cada plataforma (`apt-get` / `winget`), `pip install -r requirements.txt -r requirements-dev.txt` y `python -m pytest -v --junitxml`, subiendo el informe JUnit como artifact. Se dispara en `push` a `main`, en `pull_request` y de forma manual.

---

## 📝 Mantenimiento de este documento

Este `.md` es la **única documentación** del catálogo: no existe fichero `txt` de descripciones. Cuando se añada una herramienta nueva hay que actualizar a la vez:

1. `pdf_print_mcp.py` → la función decorada con `@mcp.tool()` y su docstring en inglés.
2. Este documento → entrada en su bloque (`1. Preflight`, `2. Imposición`, `3. Maquetado`, `4. Vectorización/imagen`) con firma, parámetros por defecto y un ejemplo de uso en el chat.
3. El contador del título `## 🛠️ Herramientas incluidas (N funciones)`.
4. `requirements.txt` si la nueva función necesita una librería adicional.
5. `tests/` con al menos una prueba de la herramienta nueva (y su fixture en `conftest.py` si necesita insumos). Si cambia el número total de herramientas, actualiza `EXPECTED_TOOLS` en `tests/test_images_and_catalog.py`.
