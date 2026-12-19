"""Del archivo subido (foto, imagen o PDF) a páginas con sus palabras colocadas y un texto por filas.

  · PDF con texto: pdftotext -bbox (exacto y rápido).
  · Fotos, imágenes y PDF escaneados: Tesseract en español con la posición de cada palabra (TSV).

Cada palabra guarda su caja en fracciones de la página (0..1): la web la pinta encima de la vista
previa para enseñar de dónde ha salido cada dato. El texto se rehace por filas (palabras a la misma
altura, de izquierda a derecha), así «TOTAL ........ 121,00» queda en una línea aunque Tesseract
lo vea como dos bloques.

Los programas externos van en su propio proceso con tiempo y memoria limitados: los archivos los
sube cualquiera.
"""

import html
import io
import os
import re
import resource
import shutil
import subprocess
import tempfile

from PIL import Image, ImageOps, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 60_000_000

IDIOMAS = os.environ.get("SFACTURA_OCR_IDIOMAS", "spa+eng")
MAX_PAGINAS = 3              # una factura de gasto rara vez tiene más; el resto no se lee
LADO_VISTA = 1400            # px del lado largo de la vista previa
LADO_OCR = 2200              # px del lado largo de la imagen que lee Tesseract
TIEMPO = 90
MEMORIA = 1536 * 1024 * 1024
MAX_BYTES = 15 * 1024 * 1024

FIRMAS = {
    b"%PDF": "pdf",
    b"\x89PNG": "imagen",
    b"\xff\xd8\xff": "imagen",
    b"RIFF": "imagen",       # WebP
    b"GIF8": "imagen",
    b"II*\x00": "imagen",
    b"MM\x00*": "imagen",
}


class ErrorLectura(Exception):
    pass


def tipo_de(datos):
    for firma, tipo in FIRMAS.items():
        if datos.startswith(firma):
            if firma == b"RIFF" and datos[8:12] != b"WEBP":
                continue
            return tipo
    # HEIC (iPhone): Pillow no lo lee sin un complemento; se avisa con un mensaje claro
    if datos[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftyphevc"):
        return "heic"
    return None


def disponible():
    return {"ocr": bool(shutil.which("tesseract")), "pdf": bool(shutil.which("pdftotext") and shutil.which("pdftoppm"))}


def _limites():
    resource.setrlimit(resource.RLIMIT_AS, (MEMORIA, MEMORIA))
    resource.setrlimit(resource.RLIMIT_CPU, (TIEMPO * 2, TIEMPO * 2))
    os.nice(5)


def _ejecutar(orden):
    try:
        r = subprocess.run(orden, capture_output=True, timeout=TIEMPO, preexec_fn=_limites,
                           env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OMP_THREAD_LIMIT": "2"})
    except subprocess.TimeoutExpired:
        raise ErrorLectura("Leer el documento ha tardado demasiado.") from None
    except FileNotFoundError:
        raise ErrorLectura("Falta un programa de lectura en el servidor.") from None
    if r.returncode != 0:
        raise ErrorLectura("No se ha podido leer el documento.")
    return r.stdout


# =====================================================================
#  filas: palabras a la misma altura → una línea de texto
# =====================================================================

def inclinacion(palabras, indices, aspecto):
    """Pendiente de las líneas de texto (en fracción de alto por fracción de ancho), con la mediana de
    lo que sube o baja cada palabra respecto a su vecina de la derecha en la misma línea."""
    pendientes = []
    orden = sorted(indices, key=lambda i: palabras[i]["x"])
    for a in orden:
        wa = palabras[a]
        ca = wa["y"] + wa["h"] / 2
        mejor = None
        for b in orden:
            wb = palabras[b]
            dx = wb["x"] - (wa["x"] + wa["w"])
            if b == a or dx < 0 or dx > wa["h"] * 4 / max(aspecto, 1e-6):
                continue
            solape = min(wa["y"] + wa["h"], wb["y"] + wb["h"]) - max(wa["y"], wb["y"])
            if solape < 0.5 * min(wa["h"], wb["h"]) or not 0.6 < wb["h"] / max(wa["h"], 1e-9) < 1.6:
                continue
            if mejor is None or dx < mejor[0]:
                mejor = (dx, b)
        if mejor:
            wb = palabras[mejor[1]]
            cx = (wb["x"] + wb["w"] / 2) - (wa["x"] + wa["w"] / 2)
            if cx > 0:
                pendientes.append(((wb["y"] + wb["h"] / 2) - ca) / cx)
    if len(pendientes) < 3:
        return 0.0
    pendientes.sort()
    return pendientes[len(pendientes) // 2]


def filas(palabras, aspectos=None):
    """Agrupa palabras (con x, y, w, h en fracción de página y su página `p`) en filas ordenadas.

    `aspectos[p]` es alto/ancho de cada página; con él se corrige la inclinación de una foto torcida
    antes de agrupar (se enderezan las coordenadas, no la imagen)."""
    por_pagina = {}
    for i, w in enumerate(palabras):
        por_pagina.setdefault(w["p"], []).append(i)
    salida = []
    for p in sorted(por_pagina):
        pendiente = inclinacion(palabras, por_pagina[p], (aspectos or {}).get(p, 1.414))

        def centro_de(w):
            return w["y"] + w["h"] / 2 - pendiente * (w["x"] + w["w"] / 2)

        indices = sorted(por_pagina[p], key=lambda i: centro_de(palabras[i]))
        actuales = []
        for i in indices:
            w = palabras[i]
            centro = centro_de(w)
            if actuales:
                ult = actuales[-1]
                alto = max(ult["alto"], w["h"])
                if abs(centro - ult["centro"]) <= alto * 0.55:
                    ult["indices"].append(i)
                    n = len(ult["indices"])
                    ult["centro"] = (ult["centro"] * (n - 1) + centro) / n
                    ult["alto"] = max(ult["alto"], w["h"])
                    continue
            actuales.append({"indices": [i], "centro": centro, "alto": w["h"]})
        for fila in actuales:
            fila["indices"].sort(key=lambda i: palabras[i]["x"])
            salida.append({"p": p, "indices": fila["indices"]})
    return salida


def _basura(palabras, fila):
    """Filas que el OCR saca de rayas, sellos o fondos: casi sin letras ni cifras, o sin confianza."""
    texto = "".join(palabras[i]["t"] for i in fila["indices"])
    utiles = sum(c.isalnum() for c in texto)
    confianza = sum(palabras[i].get("c", 100) for i in fila["indices"]) / len(fila["indices"])
    return utiles < 0.6 * len(texto) or confianza < 45


def texto_de_filas(palabras, lista_filas):
    lineas = []
    for fila in lista_filas:
        if _basura(palabras, fila):
            continue
        partes, fin_anterior = [], None
        alto = max((palabras[i]["h"] for i in fila["indices"]), default=0.01) or 0.01
        for i in fila["indices"]:
            w = palabras[i]
            if fin_anterior is not None:
                hueco = (w["x"] - fin_anterior) / alto
                partes.append("   " if hueco > 1.6 else " ")
            partes.append(w["t"])
            fin_anterior = w["x"] + w["w"]
        lineas.append("".join(partes).strip())
    return "\n".join(l for l in lineas if l)


# =====================================================================
#  imágenes
# =====================================================================

def _abrir_imagen(datos):
    try:
        img = Image.open(io.BytesIO(datos))
        img.load()
    except Image.DecompressionBombError:
        raise ErrorLectura("La imagen es demasiado grande.") from None
    except (UnidentifiedImageError, OSError, ValueError):
        raise ErrorLectura("No se ha podido abrir la imagen.") from None
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        fondo = Image.new("RGB", img.size, "white")
        img = img.convert("RGBA")
        fondo.paste(img, mask=img.split()[-1])
        img = fondo
    return img.convert("RGB")


def _vista(img):
    v = img.copy()
    v.thumbnail((LADO_VISTA, LADO_VISTA), Image.LANCZOS)
    out = io.BytesIO()
    v.save(out, "JPEG", quality=82, optimize=True)
    return out.getvalue(), v.size


def _para_ocr(img):
    """Gris, tamaño cómodo para Tesseract y contraste estirado (los tiques térmicos salen pálidos)."""
    g = img.convert("L")
    lado = max(g.size)
    if lado < LADO_OCR * 0.8 or lado > LADO_OCR * 1.3:
        escala = LADO_OCR / lado
        g = g.resize((max(1, round(g.width * escala)), max(1, round(g.height * escala))), Image.LANCZOS)
    return ImageOps.autocontrast(g, cutoff=1)


def _solapa(a, b):
    ancho = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    alto = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    if ancho <= 0 or alto <= 0:
        return False
    return ancho * alto > 0.3 * min(a["w"] * a["h"], b["w"] * b["h"])


def _tesseract_tsv(ruta, p, ancho, alto):
    """Dos pasadas: «texto disperso» (psm 11) encuentra las columnas de importes que el modo normal se
    salta en los tiques; el modo normal (psm 3) lee mejor lo que va en blanco sobre una franja de
    color. Se juntan, sin repetir las palabras que ya estaban."""
    palabras = _pasada(ruta, p, ancho, alto, "11")
    for w in _pasada(ruta, p, ancho, alto, "3"):
        if w["c"] >= 50 and not any(_solapa(w, v) for v in palabras):
            palabras.append(w)
    return palabras


def _pasada(ruta, p, ancho, alto, psm):
    salida = _ejecutar(["tesseract", ruta, "-", "-l", IDIOMAS, "--psm", psm, "tsv"]).decode("utf-8", "replace")
    palabras = []
    for linea in salida.splitlines()[1:]:
        c = linea.split("\t")
        if len(c) < 12 or c[0] != "5":
            continue
        texto = c[11].strip()
        try:
            conf = float(c[10])
            x, y, w, h = (int(v) for v in c[6:10])
        except ValueError:
            continue
        if not texto or conf < 0:
            continue
        palabras.append({"t": texto, "p": p, "x": x / ancho, "y": y / alto, "w": w / ancho, "h": h / alto,
                         "c": round(conf)})
    return palabras


def leer_imagen(datos):
    img = _abrir_imagen(datos)
    vista, (va, vh) = _vista(img)
    ocr = _para_ocr(img)
    with tempfile.TemporaryDirectory(prefix="sfactura-ocr-") as d:
        ruta = os.path.join(d, "pagina.png")
        ocr.save(ruta)
        palabras = _tesseract_tsv(ruta, 0, ocr.width, ocr.height)
    return {"origen": "ocr", "paginas": [{"vista": vista, "ancho": va, "alto": vh}], "palabras": palabras}


# =====================================================================
#  PDF
# =====================================================================

PAGINA = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', re.S)
PALABRA = re.compile(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>', re.S)


def leer_pdf(datos):
    with tempfile.TemporaryDirectory(prefix="sfactura-pdf-") as d:
        ruta = os.path.join(d, "doc.pdf")
        with open(ruta, "wb") as f:
            f.write(datos)
        ultima = str(MAX_PAGINAS)
        xhtml = _ejecutar(["pdftotext", "-q", "-bbox", "-f", "1", "-l", ultima, ruta, "-"]).decode("utf-8", "replace")
        palabras, medidas = [], []
        for p, m in enumerate(PAGINA.finditer(xhtml)):
            ancho, alto = float(m.group(1)), float(m.group(2))
            medidas.append((ancho, alto))
            for w in PALABRA.finditer(m.group(3)):
                x0, y0, x1, y1 = (float(v) for v in w.groups()[:4])
                texto = html.unescape(w.group(5)).strip()
                if texto:
                    palabras.append({"t": texto, "p": p, "x": x0 / ancho, "y": y0 / alto,
                                     "w": (x1 - x0) / ancho, "h": (y1 - y0) / alto, "c": 100})
        if not medidas:
            raise ErrorLectura("El PDF no tiene páginas que leer.")
        _ejecutar(["pdftoppm", "-q", "-r", "110", "-jpeg", "-jpegopt", "quality=82", "-f", "1", "-l", ultima,
                   ruta, os.path.join(d, "vista")])
        vistas = sorted(n for n in os.listdir(d) if n.startswith("vista"))
        paginas = []
        for n in vistas[:len(medidas)]:
            with Image.open(os.path.join(d, n)) as v:
                tam = v.size
            with open(os.path.join(d, n), "rb") as f:
                paginas.append({"vista": f.read(), "ancho": tam[0], "alto": tam[1]})
        origen = "pdf"
        # sin texto (o casi): es un escaneo; se pasa por Tesseract página a página
        if len(palabras) < 8:
            origen, palabras = "ocr", []
            for p in range(len(medidas)):
                base = os.path.join(d, f"ocr{p}")
                _ejecutar(["pdftoppm", "-q", "-r", "250", "-gray", "-png", "-singlefile", "-f", str(p + 1),
                           "-l", str(p + 1), ruta, base])
                with Image.open(base + ".png") as im:
                    ancho, alto = im.size
                palabras += _tesseract_tsv(base + ".png", p, ancho, alto)
                os.remove(base + ".png")
    return {"origen": origen, "paginas": paginas, "palabras": palabras}


def desde_heic(datos):
    """Foto HEIC del iPhone → JPEG, con heif-convert (libheif): Pillow no la abre sin complementos."""
    if not shutil.which("heif-convert"):
        raise ErrorLectura("Las fotos HEIC del iPhone no se pueden leer en este servidor: guárdala como JPG.")
    with tempfile.TemporaryDirectory(prefix="sfactura-heic-") as d:
        origen, destino = os.path.join(d, "foto.heic"), os.path.join(d, "foto.jpg")
        with open(origen, "wb") as f:
            f.write(datos)
        try:
            _ejecutar(["heif-convert", "-q", "92", origen, destino])
        except ErrorLectura:
            raise ErrorLectura("No se ha podido abrir esa foto HEIC. Prueba a guardarla como JPG.") from None
        # con varias imágenes dentro (ráfagas) salen foto-1.jpg, foto-2.jpg…: vale la primera
        salida = destino if os.path.exists(destino) else os.path.join(d, "foto-1.jpg")
        if not os.path.exists(salida):
            raise ErrorLectura("No se ha podido abrir esa foto HEIC. Prueba a guardarla como JPG.")
        with open(salida, "rb") as f:
            return f.read()


def leer(datos):
    """bytes → {origen, paginas: [{vista (JPEG), ancho, alto}], palabras: [...], texto}."""
    if len(datos) > MAX_BYTES:
        raise ErrorLectura("El archivo pasa de 15 MB.")
    tipo = tipo_de(datos)
    if tipo == "heic":
        datos, tipo = desde_heic(datos), "imagen"
    if tipo == "pdf":
        if not disponible()["pdf"]:
            raise ErrorLectura("El servidor no tiene con qué leer PDF.")
        r = leer_pdf(datos)
    elif tipo == "imagen":
        if not disponible()["ocr"]:
            raise ErrorLectura("El servidor no tiene OCR para leer imágenes.")
        r = leer_imagen(datos)
    else:
        raise ErrorLectura("Solo se leen fotos (JPG, PNG, WebP) y PDF.")
    aspectos = {i: pg["alto"] / pg["ancho"] for i, pg in enumerate(r["paginas"])}
    r["filas"] = filas(r["palabras"], aspectos)
    r["texto"] = texto_de_filas(r["palabras"], r["filas"])
    r["tipo"] = tipo
    return r
