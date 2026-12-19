"""Un .xlsx sencillo (varias hojas de filas) escrito a mano: lo abren Excel, LibreOffice y shoja.

Cada hoja: {"nombre", "columnas": [(título, ancho, formato)], "filas": [[valor, …]]}
formato: "texto" | "dinero" | "fecha" | "porcentaje" | "numero". Los importes van como número,
no como texto, para que la gestoría pueda sumar.
"""

import io
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal
from xml.sax.saxutils import escape

ESTILOS = {"texto": 0, "cabecera": 1, "dinero": 2, "fecha": 3, "porcentaje": 4, "numero": 5, "total": 6}


def _col(n):
    letras = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        letras = chr(65 + r) + letras
    return letras


def _celda(ref, valor, formato):
    if valor is None or valor == "":
        return ""
    estilo = ESTILOS.get(formato, 0)
    if formato == "fecha":
        if isinstance(valor, str):
            try:
                valor = date.fromisoformat(valor[:10])
            except ValueError:
                return f'<c r="{ref}" t="inlineStr"><is><t>{escape(valor)}</t></is></c>'
        dias = (valor - date(1899, 12, 30)).days
        return f'<c r="{ref}" s="{estilo}"><v>{dias}</v></c>'
    if formato in ("dinero", "porcentaje", "numero", "total"):
        try:
            numero = Decimal(str(valor))
        except Exception:  # noqa: BLE001
            numero = None
        if numero is not None:
            if formato == "porcentaje":
                numero = numero / 100
            return f'<c r="{ref}" s="{estilo}"><v>{numero}</v></c>'
    texto = escape(str(valor)).replace("\n", "&#10;")
    espacio = ' xml:space="preserve"' if texto != texto.strip() else ""
    return f'<c r="{ref}" s="{estilo}" t="inlineStr"><is><t{espacio}>{texto}</t></is></c>'


def _hoja(hoja):
    columnas = hoja["columnas"]
    x = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
         '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
         '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
         '</sheetView></sheetViews>', "<cols>"]
    for i, (_, ancho, _) in enumerate(columnas):
        x.append(f'<col min="{i + 1}" max="{i + 1}" width="{ancho}" customWidth="1"/>')
    x.append("</cols><sheetData>")
    x.append('<row r="1">' + "".join(_celda(f"{_col(i)}1", t, "cabecera") for i, (t, _, _) in enumerate(columnas)) + "</row>")
    for n, fila in enumerate(hoja["filas"], 2):
        formato_fila = hoja.get("estilo_filas", {}).get(n - 2)
        celdas = "".join(_celda(f"{_col(i)}{n}", v, formato_fila if formato_fila and columnas[i][2] == "dinero" else columnas[i][2])
                         for i, v in enumerate(fila))
        x.append(f'<row r="{n}">{celdas}</row>')
    x.append("</sheetData>")
    if hoja["filas"]:
        x.append(f'<autoFilter ref="A1:{_col(len(columnas) - 1)}{len(hoja["filas"]) + 1}"/>')
    x.append("</worksheet>")
    return "".join(x)


ESTILOS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="2"><numFmt numFmtId="164" formatCode="#,##0.00\\ &quot;€&quot;"/><numFmt numFmtId="165" formatCode="dd/mm/yyyy"/></numFmts>
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFEEEDEA"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="7">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>
<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="10" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="4" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="164" fontId="1" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def libro(hojas, titulo="sfactura"):
    salida = io.BytesIO()
    nombres = []
    for h in hojas:
        n = "".join(c for c in h["nombre"] if c not in "[]:*?/\\")[:31] or "Hoja"
        while n in nombres:
            n = n[:28] + f" {len(nombres)}"
        nombres.append(n)
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
                             'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                             for i in range(1, len(hojas) + 1)) + "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                   "</Relationships>")
        ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        z.writestr("docProps/core.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                   'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
                   'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                   f"<dc:title>{escape(titulo)}</dc:title><dc:creator>sfactura</dc:creator>"
                   f'<dcterms:created xsi:type="dcterms:W3CDTF">{ahora}</dcterms:created></cp:coreProperties>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(nombres, 1))
                   + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                             f'Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(hojas) + 1))
                   + f'<Relationship Id="rId{len(hojas) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                   "</Relationships>")
        z.writestr("xl/styles.xml", ESTILOS_XML)
        for i, h in enumerate(hojas, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", _hoja(h))
    return salida.getvalue()
