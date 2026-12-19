"""Crea los documentos de ejemplo de pruebas/ejemplos (datos inventados, NIF con el control bien puesto).

    python3 pruebas/crear_ejemplos.py

  · factura-imprenta.pdf      factura completa con texto (como las que llegan por correo)
  · tique-gasolinera.jpg      foto de un tique térmico, torcida y con sombra
  · factura-escaneada.pdf     PDF que solo es una imagen (hay que pasarle OCR)
"""

import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from api import fiscal, pdf  # noqa: E402

DESTINO = Path(__file__).resolve().parent / "ejemplos"
FUENTES = "/usr/share/fonts/truetype/"


def factura_imprenta():
    emisor = {"nombre": "Imprenta Turia, S.L.", "nif": "B46123451", "direccion": "C/ Sueca, 33", "cp": "46006",
              "ciudad": "Valencia", "correo": "pedidos@imprentaturia.example"}
    lineas = [{"concepto": "Tarjetas de visita 500 uds. papel 350 g", "cantidad": 2, "precio": "38.50", "iva": 21},
              {"concepto": "Carpetas corporativas A4 con solapa", "cantidad": 100, "precio": "1.20", "iva": 21}]
    t = fiscal.totales_a_texto(fiscal.calcular(lineas))
    f = {"codigo": "FT-2026/0412", "fecha": "2026-11-14", "tipo": "F1", "estado": "emitida",
         "cliente": {"nombre": "Lucía Ferrer Diseño", "nif": "12345678Z", "direccion": "C/ de la Paz, 14", "cp": "46003",
                     "ciudad": "Valencia"},
         "totales": t, "forma_pago": "Domiciliación bancaria"}
    datos = pdf.factura(f, emisor, "#3a5a8c")
    (DESTINO / "factura-imprenta.pdf").write_bytes(datos)
    return t


def tique():
    mono = ImageFont.truetype(FUENTES + "dejavu/DejaVuSansMono.ttf", 26)
    negrita = ImageFont.truetype(FUENTES + "dejavu/DejaVuSansMono-Bold.ttf", 30)
    lineas = [
        ("ESTACION DE SERVICIO EL SALER", negrita, "c"),
        ("Combustibles del Saler S.L.", mono, "c"),
        ("CIF: B98765431", mono, "c"),
        ("Ctra. Nazaret-Oliva km 7", mono, "c"),
        ("46012 Valencia", mono, "c"),
        ("", mono, "l"),
        ("FACTURA SIMPLIFICADA", negrita, "c"),
        ("N. Ticket: T2-0088173", mono, "l"),
        ("Fecha: 09/12/2026   Hora: 18:42", mono, "l"),
        ("--------------------------------", mono, "l"),
        ("GASOLINA 95        38,62 L", mono, "l"),
        ("Precio/L                 1,549", mono, "l"),
        ("Importe                  59,82", mono, "l"),
        ("--------------------------------", mono, "l"),
        ("BASE IMPONIBLE           49,44", mono, "l"),
        ("IVA 21%                  10,38", mono, "l"),
        ("TOTAL EUR                59,82", negrita, "l"),
        ("", mono, "l"),
        ("Pago: TARJETA ****4821", mono, "l"),
        ("Gracias por su visita", mono, "c"),
    ]
    ancho, alto = 600, 60 + 40 * len(lineas)
    papel = Image.new("L", (ancho, alto), 246)
    d = ImageDraw.Draw(papel)
    y = 30
    for texto, fuente, al in lineas:
        an = d.textlength(texto, font=fuente)
        x = (ancho - an) / 2 if al == "c" else 26
        d.text((x, y), texto, fill=random.randint(40, 70), font=fuente)
        y += 40
    papel = papel.filter(ImageFilter.GaussianBlur(0.7))
    # sobre una mesa, un poco girado y con sombra a un lado
    mesa = Image.new("RGB", (ancho + 260, alto + 220), (118, 98, 82))
    rgb = Image.merge("RGB", (papel, papel, papel.point(lambda v: max(0, v - 8))))
    rgb = rgb.rotate(3.2, expand=True, fillcolor=(118, 98, 82), resample=Image.BICUBIC)
    mesa.paste(rgb, (120, 90))
    sombra = Image.linear_gradient("L").rotate(90).resize(mesa.size).point(lambda v: int(v * 0.35))
    mesa = Image.composite(Image.new("RGB", mesa.size, (40, 30, 25)), mesa, sombra)
    random.seed(4)
    px = mesa.load()
    for _ in range(9000):
        x, y = random.randrange(mesa.width), random.randrange(mesa.height)
        r, g, b = px[x, y]
        n = random.randint(-28, 28)
        px[x, y] = (max(0, min(255, r + n)), max(0, min(255, g + n)), max(0, min(255, b + n)))
    mesa.save(DESTINO / "tique-gasolinera.jpg", quality=78)


def escaneada():
    """La factura de la imprenta impresa y escaneada: solo imagen, sin capa de texto."""
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(["pdftoppm", "-r", "150", "-gray", "-png", "-singlefile", str(DESTINO / "factura-imprenta.pdf"),
                        f"{d}/p"], check=True)
        img = Image.open(f"{d}/p.png").convert("L").rotate(-0.8, fillcolor=255, resample=Image.BICUBIC)
        img = img.filter(ImageFilter.GaussianBlur(0.5))
        img.save(DESTINO / "factura-escaneada.pdf", "PDF", resolution=150)


if __name__ == "__main__":
    DESTINO.mkdir(exist_ok=True)
    random.seed(7)
    t = factura_imprenta()
    tique()
    escaneada()
    print("Factura de la imprenta:", t["base"], "+", t["cuota"], "=", t["total"])
    print("Ejemplos en", DESTINO)
