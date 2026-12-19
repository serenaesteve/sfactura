"""PDF de una factura, escrito a mano (sin librerías): A4, Helvetica, el QR de VeriFactu en vectores.

Lienzo es lo mínimo para dibujar texto, líneas y rectángulos; `factura()` compone la página.
Si las líneas no caben, la tabla sigue en otra página con su cabecera.
"""

import re
import zlib
from datetime import date

from . import fiscal, metricas, verifactu

ANCHO, ALTO = 595.28, 841.89          # A4 en puntos
MARGEN = 48
TINTA = (0.12, 0.15, 0.17)
GRIS = (0.42, 0.45, 0.47)
SUAVE = (0.93, 0.93, 0.92)
LINEA = (0.82, 0.82, 0.80)


def _hex(color):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(color or ""))
    if not m:
        return (0.11, 0.43, 0.42)
    v = m.group(1)
    return tuple(int(v[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _cp1252(texto):
    t = str(texto).replace("\u2011", "-").replace("\u00ad", "").replace("\t", " ")
    t = re.sub(r"[\r\n]+", " ", t)
    return t.encode("cp1252", "replace")


def ancho_texto(texto, tam, negrita=False):
    tabla = metricas.NEGRITA if negrita else metricas.NORMAL
    return sum(tabla[b - 32] if 32 <= b <= 255 else 556 for b in _cp1252(texto)) * tam / 1000


def partir(texto, ancho, tam, negrita=False):
    """Parte un texto en líneas que caben en `ancho` (respeta los saltos de línea)."""
    lineas = []
    for parrafo in str(texto or "").split("\n"):
        actual = ""
        for palabra in parrafo.split(" "):
            prueba = f"{actual} {palabra}".strip()
            if ancho_texto(prueba, tam, negrita) <= ancho or not actual:
                actual = prueba
                while ancho_texto(actual, tam, negrita) > ancho and len(actual) > 1:   # palabra más larga que la línea
                    corte = len(actual)
                    while corte > 1 and ancho_texto(actual[:corte], tam, negrita) > ancho:
                        corte -= 1
                    lineas.append(actual[:corte])
                    actual = actual[corte:]
            else:
                lineas.append(actual)
                actual = palabra
        lineas.append(actual)
    return lineas


class Lienzo:
    def __init__(self):
        self.paginas = []
        self.ops = None

    def pagina(self):
        self.ops = []
        self.paginas.append(self.ops)

    def _y(self, y):
        return ALTO - y           # se dibuja con y desde arriba, como en una página

    def color(self, rgb, relleno=True):
        self.ops.append("%.3f %.3f %.3f %s" % (*rgb, "rg" if relleno else "RG"))

    def texto(self, x, y, texto, tam=9, negrita=False, color=TINTA, alinear="izq"):
        if alinear == "der":
            x -= ancho_texto(texto, tam, negrita)
        elif alinear == "centro":
            x -= ancho_texto(texto, tam, negrita) / 2
        crudo = _cp1252(texto).replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        self.color(color)
        self.ops.append("BT /%s %.2f Tf %.2f %.2f Td (%s) Tj ET" % ("F2" if negrita else "F1", tam, x, self._y(y),
                                                                  crudo.decode("latin-1")))

    def rect(self, x, y, an, al, color):
        self.color(color)
        self.ops.append("%.2f %.2f %.2f %.2f re f" % (x, self._y(y + al), an, al))

    def linea(self, x1, y1, x2, y2, color=LINEA, grosor=0.6):
        self.color(color, relleno=False)
        self.ops.append("%.2f w %.2f %.2f m %.2f %.2f l S" % (grosor, x1, self._y(y1), x2, self._y(y2)))

    def qr(self, x, y, lado, matriz):
        """Dibuja un QR (lista de filas de booleanos) en un cuadrado de `lado` puntos."""
        n = len(matriz)
        m = lado / n
        self.color(TINTA)
        for fila, celdas in enumerate(matriz):
            col = 0
            while col < n:
                if celdas[col]:
                    inicio = col
                    while col < n and celdas[col]:
                        col += 1
                    self.ops.append("%.3f %.3f %.3f %.3f re" % (x + inicio * m, self._y(y + (fila + 1) * m), (col - inicio) * m, m))
                else:
                    col += 1
        self.ops.append("f")

    def bytes(self, titulo="Factura", autor=""):
        objetos = []

        def obj(contenido):
            objetos.append(contenido if isinstance(contenido, bytes) else contenido.encode("latin-1"))
            return len(objetos)

        catalogo = obj("")             # se rellenan al final
        paginas = obj("")
        f1 = obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        f2 = obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        hijos = []
        for ops in self.paginas:
            datos = zlib.compress("\n".join(ops).encode("latin-1"), 9)
            flujo = obj(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(datos) + datos + b"\nendstream")
            hijos.append(obj(f"<< /Type /Page /Parent {paginas} 0 R /MediaBox [0 0 {ANCHO} {ALTO}] "
                             f"/Resources << /Font << /F1 {f1} 0 R /F2 {f2} 0 R >> >> /Contents {flujo} 0 R >>"))
        objetos[catalogo - 1] = f"<< /Type /Catalog /Pages {paginas} 0 R >>".encode()
        objetos[paginas - 1] = f"<< /Type /Pages /Kids [{' '.join(f'{h} 0 R' for h in hijos)}] /Count {len(hijos)} >>".encode()

        def cadena(t):
            return "(" + _cp1252(t).decode("latin-1").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"

        info = obj(f"<< /Title {cadena(titulo)} /Author {cadena(autor)} /Producer (sfactura) >>")
        salida = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        posiciones = []
        for i, contenido in enumerate(objetos, 1):
            posiciones.append(len(salida))
            salida += f"{i} 0 obj\n".encode() + contenido + b"\nendobj\n"
        xref = len(salida)
        salida += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode()
        for p in posiciones:
            salida += f"{p:010d} 00000 n \n".encode()
        salida += (f"trailer\n<< /Size {len(objetos) + 1} /Root {catalogo} 0 R /Info {info} 0 R >>\n"
                   f"startxref\n{xref}\n%%EOF\n").encode()
        return bytes(salida)


def matriz_qr(texto):
    """El QR (nivel M, como pide la orden de VeriFactu) como lista de filas de booleanos."""
    import qrcode
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0)
    q.add_data(texto)
    q.make(fit=True)
    return q.get_matrix()


# =====================================================================
#  la factura
# =====================================================================

def _direccion(d):
    lineas = []
    if d.get("direccion"):
        lineas.append(d["direccion"])
    lugar = " ".join(x for x in (d.get("cp"), d.get("ciudad")) if x)
    if d.get("provincia") and d.get("provincia") != d.get("ciudad"):
        lugar = f"{lugar} ({d['provincia']})" if lugar else d["provincia"]
    if lugar:
        lineas.append(lugar)
    if d.get("pais") and d["pais"].lower() not in ("españa", "es"):
        lineas.append(d["pais"])
    return lineas


def factura(f, emisor, color=None):
    """`f`: la factura guardada (numero, fecha, tipo, cliente, lineas, totales, notas…); `emisor`: el perfil."""
    acento = _hex(color or emisor.get("color"))
    t = f["totales"]
    lz = Lienzo()
    lz.pagina()
    derecha = ANCHO - MARGEN
    presupuesto = f.get("documento") == "presupuesto"
    emitida = f.get("estado") == "emitida"
    titulo = {"F2": "FACTURA SIMPLIFICADA", "R1": "FACTURA RECTIFICATIVA", "R4": "FACTURA RECTIFICATIVA"}.get(f.get("tipo"), "FACTURA")
    if presupuesto:
        titulo = "PRESUPUESTO"
    elif not emitida:
        titulo = "BORRADOR · " + titulo
    nombre_doc = "Presupuesto" if presupuesto else "Factura"
    fecha = fiscal.fecha(f.get("fecha")) or date.today()

    def cabecera_pagina(n):
        lz.rect(0, 0, ANCHO, 6, acento)
        y = MARGEN + 4
        lz.texto(MARGEN, y + 10, emisor.get("nombre") or "Tu nombre fiscal", 15, True)
        y += 26
        lz.texto(MARGEN, y, f"NIF {emisor.get('nif') or '—'}", 8.5, color=GRIS)
        for ln in _direccion(emisor) + [x for x in (emisor.get("correo"), emisor.get("telefono")) if x]:
            y += 11.5
            lz.texto(MARGEN, y, ln, 8.5, color=GRIS)
        lz.texto(derecha, MARGEN + 2, titulo, 8, True, acento, "der")
        lz.texto(derecha, MARGEN + 26, f.get("codigo") or "Sin número", 20, True, TINTA, "der")
        lz.texto(derecha, MARGEN + 42, f"Fecha: {fiscal.fecha_larga(fecha)}", 8.5, color=GRIS, alinear="der")
        yy = MARGEN + 42
        if f.get("vencimiento") and fiscal.fecha(f["vencimiento"]):
            yy += 11.5
            etq = "Válido hasta" if presupuesto else "Vence"
            lz.texto(derecha, yy, f"{etq}: {fiscal.fecha_larga(fiscal.fecha(f['vencimiento']))}", 8.5, color=GRIS, alinear="der")
        if n > 1:
            yy += 11.5
            lz.texto(derecha, yy, f"Página {n}", 8.5, color=GRIS, alinear="der")
        return max(y, yy) + 24

    y = cabecera_pagina(1)

    # a quién se factura
    cliente = f.get("cliente") or {}
    lz.texto(MARGEN, y, "PARA" if presupuesto else "FACTURAR A", 7.5, True, GRIS)
    y += 15
    lz.texto(MARGEN, y, cliente.get("nombre") or "Cliente", 11, True)
    yc = y
    if cliente.get("nif"):
        yc += 12.5
        lz.texto(MARGEN, yc, f"NIF {cliente['nif']}", 8.5, color=GRIS)
    for ln in _direccion(cliente):
        yc += 11.5
        lz.texto(MARGEN, yc, ln, 8.5, color=GRIS)
    if f.get("rectifica"):
        r = f["rectifica"]
        lz.texto(derecha, y, "RECTIFICA A", 7.5, True, GRIS, "der")
        lz.texto(derecha, y + 13, f"{r.get('codigo', '')} del {r.get('fecha', '')}", 9, True, alinear="der")
        if r.get("motivo"):
            for i, ln in enumerate(partir(r["motivo"], 200, 8)[:3]):
                lz.texto(derecha, y + 25 + i * 10.5, ln, 8, color=GRIS, alinear="der")
    y = max(yc, y + 40) + 24

    # tabla de líneas
    col_importe, col_iva, col_precio, col_cant = derecha, derecha - 78, derecha - 118, derecha - 188
    ancho_concepto = col_cant - 46 - MARGEN

    def cabecera_tabla(y):
        lz.rect(MARGEN, y - 12, ANCHO - 2 * MARGEN, 20, SUAVE)
        for x, txt, al in ((MARGEN + 8, "CONCEPTO", "izq"), (col_cant, "CANT.", "der"), (col_precio, "PRECIO", "der"),
                           (col_iva, "IVA", "der"), (col_importe - 8, "IMPORTE", "der")):
            lz.texto(x, y + 1, txt, 7.5, True, GRIS, al)
        return y + 22

    y = cabecera_tabla(y)
    pagina = 1
    for ln in t["lineas"]:
        trozos = partir(ln.get("concepto") or "—", ancho_concepto, 9)
        alto = 8 + 11.5 * len(trozos)
        if y + alto > ALTO - 170:
            pagina += 1
            lz.pagina()
            y = cabecera_tabla(cabecera_pagina(pagina))
        for i, trozo in enumerate(trozos):
            lz.texto(MARGEN + 8, y + 3 + i * 11.5, trozo, 9)
        cantidad = fiscal.numero(ln.get("cantidad"), 1)
        lz.texto(col_cant, y + 3, fiscal.porcentaje(cantidad), 9, alinear="der")
        precio = fiscal.numero(ln.get("precio"), 0)
        texto_precio = fiscal.euros(precio, False) if precio == fiscal.dinero(precio) else fiscal.porcentaje(precio)
        lz.texto(col_precio, y + 3, texto_precio, 9, alinear="der")
        lz.texto(col_iva, y + 3, f"{fiscal.porcentaje(ln.get('iva', 21))} %", 9, alinear="der")
        desc = fiscal.numero(ln.get("descuento"), 0)
        lz.texto(col_importe - 8, y + 3, fiscal.euros(ln["importe"], False), 9, alinear="der")
        if desc:
            lz.texto(col_importe - 8, y + 14, f"dto. {fiscal.porcentaje(desc)} %", 7.5, color=GRIS, alinear="der")
        y += alto
        lz.linea(MARGEN, y, derecha, y)
        y += 6

    # totales
    if y + 120 + 22 * len(t["desglose"]) > ALTO - 170:
        pagina += 1
        lz.pagina()
        y = cabecera_pagina(pagina)
    y += 14
    x_etq = derecha - 200
    filas = [("Base imponible", fiscal.euros(t["base"]))]
    for d in t["desglose"]:
        tipo = fiscal.numero(d["tipo"], 0)
        etiqueta = f"IVA {fiscal.porcentaje(tipo)} % de {fiscal.euros(d['base'])}" if len(t["desglose"]) > 1 else f"IVA {fiscal.porcentaje(tipo)} %"
        if tipo == 0:
            etiqueta = "IVA 0 % (exento)" if len(t["desglose"]) == 1 else f"Exento: {fiscal.euros(d['base'])}"
        filas.append((etiqueta, fiscal.euros(d["cuota"])))
    if fiscal.dinero(t.get("irpf"), 0):
        filas.append((f"Retención IRPF {fiscal.porcentaje(t['irpf_tipo'])} %", fiscal.euros(-fiscal.dinero(t["irpf"]))))
    y_tot = y
    for etq, valor in filas:
        lz.texto(x_etq, y_tot, etq, 9, color=GRIS)
        lz.texto(derecha - 8, y_tot, valor, 9, alinear="der")
        y_tot += 15
    y_tot += 4
    lz.rect(x_etq - 10, y_tot - 14, derecha - x_etq + 10, 28, acento)
    lz.texto(x_etq, y_tot + 4, "TOTAL", 10, True, (1, 1, 1))
    lz.texto(derecha - 8, y_tot + 5, fiscal.euros(t["total"]), 14, True, (1, 1, 1), "der")

    # notas, exención y forma de pago, a la izquierda de los totales
    yn = y
    ancho_notas = x_etq - MARGEN - 34
    bloques = []
    if any(fiscal.numero(d["tipo"], 0) == 0 for d in t["desglose"]) and f.get("exencion"):
        bloques.append(("EXENCIÓN DE IVA", f["exencion"]))
    pago = []
    if f.get("forma_pago"):
        pago.append(f["forma_pago"])
    if not presupuesto and emisor.get("iban") and (f.get("forma_pago") or "Transferencia").lower().startswith("transf"):
        pago.append(f"IBAN {emisor['iban']}")
    if pago:
        bloques.append(("FORMA DE PAGO", "\n".join(pago)))
    if f.get("notas"):
        bloques.append(("NOTAS", f["notas"]))
    for etq, contenido in bloques:
        lz.texto(MARGEN, yn, etq, 7.5, True, GRIS)
        yn += 12
        for trozo in partir(contenido, ancho_notas, 8.5)[:8]:
            lz.texto(MARGEN, yn, trozo, 8.5)
            yn += 11
        yn += 9

    # pie: QR de VeriFactu (solo en las emitidas) y el texto legal
    pie = ALTO - 150
    if emitida and not presupuesto and f.get("registro"):
        lz.texto(MARGEN, pie - 6, "QR tributario:", 7.5, True, GRIS)
        lado = 34 * 72 / 25.4             # 34 mm: la orden pide entre 30 y 40
        url = verifactu.url_qr(emisor.get("nif", ""), f["codigo"], fecha, t["importe"])
        lz.qr(MARGEN, pie, lado, matriz_qr(url))
        lz.texto(MARGEN + lado + 12, pie + 12, verifactu.LEYENDA, 8, True, acento)
        huella = f["registro"].get("huella", "")
        lz.texto(MARGEN + lado + 12, pie + 25, f"Huella {huella[:32]}", 7, color=GRIS)
        lz.texto(MARGEN + lado + 12, pie + 34, f"            {huella[32:]}", 7, color=GRIS)
        lz.texto(MARGEN + lado + 12, pie + 47, f"Generado {f['registro'].get('generado', '')}", 7, color=GRIS)
    textos_pie = partir(emisor.get("pie") or "", ANCHO - 2 * MARGEN, 7)[:3] if emisor.get("pie") else []

    for n, ops in enumerate(lz.paginas, 1):
        lz.ops = ops
        for i, trozo in enumerate(textos_pie):
            lz.texto(ANCHO / 2, ALTO - 40 - (len(textos_pie) - 1 - i) * 9, trozo, 7, color=GRIS, alinear="centro")
        lz.texto(ANCHO / 2, ALTO - 22, f"{f.get('codigo') or 'Borrador'} · {n} de {len(lz.paginas)}", 7, color=GRIS, alinear="centro")
    return lz.bytes(f"{nombre_doc} {f.get('codigo') or 'borrador'}", emisor.get("nombre", ""))
