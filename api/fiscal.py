"""Lo fiscal sin IA: NIF, importes, fechas, tipos de IVA, categorías y el cálculo de una factura.

Todo importe se maneja como Decimal con dos decimales y redondeo «de ticket» (0,005 → 0,01).
"""

import re
import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENTIMO = Decimal("0.01")
CERO = Decimal("0.00")

# Tipos de IVA en vigor para emitir. Al leer gastos se aceptan también los que hubo hace poco.
TIPOS_IVA = (21, 10, 4, 0)
TIPOS_LEIDOS = (21, 10, 5, 4, 2, 0)
IRPF_HABITUALES = (0, 7, 15, 19)

# Las facturas simplificadas (tiques) llegan hasta 400 € (art. 4 del Reglamento de facturación).
LIMITE_SIMPLIFICADA = Decimal("400.00")

CATEGORIAS = {
    "suministros": "Luz, agua y gas",
    "telefono": "Teléfono e internet",
    "software": "Software y suscripciones",
    "material": "Material de oficina",
    "equipos": "Equipos e inversión",
    "alquiler": "Alquiler",
    "transporte": "Transporte y combustible",
    "viajes": "Viajes y alojamiento",
    "comidas": "Comidas y dietas",
    "formacion": "Formación",
    "profesionales": "Gestoría y profesionales",
    "publicidad": "Publicidad",
    "seguros": "Seguros",
    "bancos": "Bancos y comisiones",
    "otros": "Otros gastos",
}

TIPOS_FACTURA = {
    "F1": "Factura completa",
    "F2": "Factura simplificada",
    "R1": "Rectificativa (error o art. 80.1, 80.2 y 80.6)",
    "R4": "Rectificativa (resto de causas)",
}


# =====================================================================
#  dinero
# =====================================================================

def dinero(valor, defecto=None):
    """Cualquier cosa razonable → Decimal con dos decimales (o `defecto` si no es un número)."""
    if valor is None or valor == "":
        return defecto
    if isinstance(valor, Decimal):
        d = valor
    elif isinstance(valor, (int, float)):
        d = Decimal(str(valor))
    else:
        d = importe_texto(str(valor))
        if d is None:
            return defecto
    try:
        if not d.is_finite():
            return defecto
        return d.quantize(CENTIMO, ROUND_HALF_UP)
    except InvalidOperation:
        return defecto


def numero(valor, defecto=None):
    """Cantidades y porcentajes: Decimal sin redondear a céntimos."""
    if valor is None or valor == "":
        return defecto
    try:
        if isinstance(valor, (int, float, Decimal)):
            d = Decimal(str(valor))
        else:
            texto = str(valor).strip().replace(" ", "").replace("%", "")
            if "," in texto and "." in texto:
                texto = texto.replace(".", "").replace(",", ".") if texto.rfind(",") > texto.rfind(".") else texto.replace(",", "")
            else:
                texto = texto.replace(",", ".")
            d = Decimal(texto)
        return d if d.is_finite() else defecto
    except (InvalidOperation, ValueError):
        return defecto


def txt(d):
    """Decimal → «1234.50» (para guardar y para la API)."""
    return format(dinero(d, CERO), "f")


def euros(d, simbolo=True):
    """Decimal → «1.234,50 €» (para leer)."""
    d = dinero(d, CERO)
    signo = "-" if d < 0 else ""
    entero, dec = format(abs(d), "f").split(".")
    grupos = []
    while len(entero) > 3:
        grupos.insert(0, entero[-3:])
        entero = entero[:-3]
    grupos.insert(0, entero)
    return f"{signo}{'.'.join(grupos)},{dec}" + (" €" if simbolo else "")


def porcentaje(d):
    d = numero(d, Decimal(0))
    texto = format(d.normalize(), "f") if d == d.to_integral() else format(d, "f").rstrip("0")
    return texto.replace(".", ",")


# Un importe escrito: 1.234,56 · 1234,56 · 1,234.56 · 12.50 · 12,5 (con dos decimales casi siempre)
IMPORTE = re.compile(r"(?<![\w.,])-?(?:\d{1,3}(?:[.\u00a0 ]\d{3})+|\d+)(?:[.,]\d{1,2})?(?![\d])")


def importe_texto(texto):
    """«1.234,56 €» → Decimal('1234.56'). None si no es un importe."""
    t = str(texto).strip().replace("€", "").replace("EUR", "").replace("\u00a0", " ").strip()
    t = re.sub(r"(?<=\d) (?=\d{3}\b)", "", t)
    negativo = t.startswith("-") or (t.startswith("(") and t.endswith(")"))
    t = t.strip("-() ")
    if not re.fullmatch(r"[\d.,]+", t or "x"):
        return None
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        partes = t.split(",")
        t = t.replace(",", ".") if len(partes) == 2 and len(partes[1]) <= 2 else t.replace(",", "")
    elif t.count(".") == 1 and len(t.split(".")[1]) == 3 and len(t.split(".")[0]) <= 3:
        t = t.replace(".", "")      # «1.234» es mil doscientos treinta y cuatro
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return -d if negativo else d


def importes_en(texto):
    """Los importes con céntimos que aparecen en un texto (los enteros sueltos suelen ser otra cosa)."""
    salida = []
    for m in re.finditer(r"(?<![\w.,/-])-?(?:\d{1,3}(?:[.\u00a0 ]\d{3})+|\d+)[.,]\d{2}(?![\d/])", texto):
        d = importe_texto(m.group(0))
        if d is not None:
            salida.append((dinero(d), m.start()))
    return salida


def escrito_en(valor, texto):
    """¿Aparece este importe escrito en el texto? (en cualquiera de sus formas)."""
    d = dinero(valor)
    if d is None:
        return False
    return any(v == d for v, _ in importes_en(texto))


# =====================================================================
#  NIF, NIE y CIF
# =====================================================================

LETRAS_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"
LETRAS_CIF = "ABCDEFGHJNPQRSUVW"


def limpiar_nif(texto):
    t = re.sub(r"[\s.\-/]", "", str(texto or "")).upper()
    if t.startswith("ES") and len(t) == 11:
        t = t[2:]
    return t


def nif_valido(texto):
    """True si es un DNI, NIE, NIF especial (K, L, M) o CIF con su control bien puesto."""
    t = limpiar_nif(texto)
    if len(t) != 9:
        return False
    if re.fullmatch(r"\d{8}[A-Z]", t):
        return LETRAS_DNI[int(t[:8]) % 23] == t[8]
    if re.fullmatch(r"[XYZ]\d{7}[A-Z]", t):
        return LETRAS_DNI[int(str("XYZ".index(t[0])) + t[1:8]) % 23] == t[8]
    if re.fullmatch(r"[KLM]\d{7}[A-Z]", t):
        return LETRAS_DNI[int(t[1:8]) % 23] == t[8]
    if re.fullmatch(r"[" + LETRAS_CIF + r"]\d{7}[0-9A-J]", t):
        digitos = t[1:8]
        pares = sum(int(digitos[i]) for i in (1, 3, 5))
        impares = sum(sum(divmod(int(digitos[i]) * 2, 10)) for i in (0, 2, 4, 6))
        control = (10 - (pares + impares) % 10) % 10
        letra = "JABCDEFGHI"[control]
        if t[0] in "PQRSNW":
            return t[8] == letra
        if t[0] in "ABEH":
            return t[8] == str(control)
        return t[8] in (str(control), letra)
    return False


def es_empresa(nif):
    """Los CIF (sociedades, asociaciones…) empiezan por letra que no es X, Y, Z, K, L ni M."""
    t = limpiar_nif(nif)
    return bool(t) and t[0] in LETRAS_CIF


NIF_EN_TEXTO = re.compile(r"(?<![A-Z0-9])(?:ES[\s-]?)?([A-Z][\s.-]?\d{2}[\s.]?\d{3}[\s.]?\d{2}[\s.-]?[0-9A-J]|"
                          r"\d{2}[\s.]?\d{3}[\s.]?\d{3}[\s.-]?[A-Z]|[XYZ][\s.-]?\d{7}[\s.-]?[A-Z])(?![A-Z0-9])")


def nifs_en(texto):
    """[(nif limpio, posición)] de los NIF válidos que aparecen en un texto, sin repetir."""
    vistos, salida = set(), []
    for m in NIF_EN_TEXTO.finditer(str(texto).upper()):
        nif = limpiar_nif(m.group(1))
        if nif_valido(nif) and nif not in vistos:
            vistos.add(nif)
            salida.append((nif, m.start()))
    return salida


# =====================================================================
#  fechas
# =====================================================================

MESES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "set": 9,
         "oct": 10, "nov": 11, "dic": 12, "jan": 1, "apr": 4, "aug": 8, "dec": 12}
NOMBRES_MES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
               "octubre", "noviembre", "diciembre"]


def _fecha(a, m, d):
    try:
        if a < 100:
            a += 2000
        return date(a, m, d)
    except ValueError:
        return None


def fecha(valor):
    """«2026-03-05», «05/03/2026», «5-3-26», «5 de marzo de 2026» → date (o None)."""
    if isinstance(valor, date):
        return valor
    t = sin_tildes(str(valor or "")).strip().lower()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        return _fecha(int(m[1]), int(m[2]), int(m[3]))
    encontradas = fechas_en(t)
    return encontradas[0][0] if encontradas else None


def fechas_en(texto):
    """[(date, posición)] de las fechas escritas en un texto."""
    t = sin_tildes(str(texto)).lower()
    salida = []
    for m in re.finditer(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", t):
        f = _fecha(int(m[1]), int(m[2]), int(m[3]))
        if f:
            salida.append((f, m.start()))
    for m in re.finditer(r"(?<![\d/.-])(\d{1,2})\s?[-/.]\s?(\d{1,2})\s?[-/.]\s?(\d{4}|\d{2})(?![\d/.-]*\d)", t):
        f = _fecha(int(m[3]), int(m[2]), int(m[1]))
        if f:
            salida.append((f, m.start()))
    for m in re.finditer(r"(?<!\d)(\d{1,2})(?:\s+de\s+|[\s\-/.]+)([a-z]{3,10})\.?(?:\s+de\s+|[\s\-/.]+)(\d{4}|\d{2})(?!\d)", t):
        mes = MESES.get(m[2][:3])
        if mes:
            f = _fecha(int(m[3]), mes, int(m[1]))
            if f:
                salida.append((f, m.start()))
    salida.sort(key=lambda x: x[1])
    return salida


def fecha_larga(f):
    return f"{f.day} de {NOMBRES_MES[f.month - 1]} de {f.year}"


def trimestre_de(f):
    return (f.month - 1) // 3 + 1


def sin_tildes(texto):
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


# =====================================================================
#  facturas
# =====================================================================

def calcular(lineas, irpf=0):
    """Las líneas de una factura → totales. Cada línea: {concepto, cantidad, precio, iva, descuento}.

    El IVA se calcula por tipo sobre la suma de bases (no línea a línea), como piden las normas de
    facturación: así la cuota de cada tipo es la que figura en la factura.
    """
    irpf = numero(irpf, Decimal(0))
    bases, limpias = {}, []
    for ln in lineas:
        cantidad = numero(ln.get("cantidad"), Decimal(1))
        precio = numero(ln.get("precio"), Decimal(0))
        descuento = numero(ln.get("descuento"), Decimal(0))
        tipo = numero(ln.get("iva"), Decimal(21))
        importe = dinero(cantidad * precio * (Decimal(100) - descuento) / Decimal(100), CERO)
        clave = tipo.normalize()
        bases[clave] = bases.get(clave, CERO) + importe
        limpias.append({**ln, "importe": importe})
    desglose = []
    for tipo in sorted(bases, reverse=True):
        base = dinero(bases[tipo], CERO)
        desglose.append({"tipo": tipo, "base": base, "cuota": dinero(base * tipo / Decimal(100), CERO)})
    base_total = dinero(sum((d["base"] for d in desglose), CERO))
    cuota_total = dinero(sum((d["cuota"] for d in desglose), CERO))
    retencion = dinero(base_total * irpf / Decimal(100), CERO)
    return {
        "lineas": limpias,
        "desglose": desglose,
        "base": base_total,
        "cuota": cuota_total,
        "irpf_tipo": irpf,
        "irpf": retencion,
        "importe": dinero(base_total + cuota_total, CERO),      # «ImporteTotal» de VeriFactu: sin restar la retención
        "total": dinero(base_total + cuota_total - retencion, CERO),   # lo que se cobra
    }


def totales_a_texto(t):
    """Los Decimal de `calcular` → textos, para guardar en JSON."""
    def conv(v, clave=""):
        if isinstance(v, Decimal):
            return txt(v) if clave in IMPORTES else format(v.normalize(), "f")
        if isinstance(v, dict):
            return {k: conv(x, k) for k, x in v.items()}
        if isinstance(v, list):
            return [conv(x, clave) for x in v]
        return v
    return conv(t)


IMPORTES = {"importe", "base", "cuota", "irpf", "total"}
