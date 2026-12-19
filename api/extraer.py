"""De lo leído en un documento a los datos de un gasto: el 7b propone y el código comprueba.

  1. `preparar_texto`: el texto por filas, recortado a lo que el modelo puede leer rápido.
  2. `pedir`: una sola llamada al modelo con un esquema JSON fijo; mientras escribe, se van
     soltando los campos ya completos para que la web los pinte en directo.
  3. `validar`: NIF con su letra de control, fecha que exista en el papel, base + IVA − IRPF = total,
     tipos de IVA que existen… Lo que no cuadra se arregla si el papel lo permite y, si no, se marca
     «revisar». Cada dato trae las cajas de las palabras de donde sale.
"""

import json
import re
from decimal import Decimal

from . import fiscal, modelos
from .comun import hoy

MAX_TEXTO = 3200
PALABRAS_CLAVE = re.compile(r"total|base|iva|i\.v\.a|cuota|irpf|retenc|factura|fecha|n[ºo°.]|nif|cif|importe|pagar",
                            re.I)

ESQUEMA = {
    "type": "object",
    "properties": {
        "proveedor": {"type": "string"},
        "nif": {"type": "string"},
        "numero": {"type": "string"},
        "fecha": {"type": "string"},
        "concepto": {"type": "string"},
        "categoria": {"type": "string", "enum": list(fiscal.CATEGORIAS)},
        "bases": {
            "type": "array", "maxItems": 4,
            "items": {"type": "object",
                      "properties": {"base": {"type": "number"}, "tipo": {"type": "number"}, "cuota": {"type": "number"}},
                      "required": ["base", "tipo", "cuota"]},
        },
        "irpf": {"type": "number"},
        "total": {"type": "number"},
    },
    "required": ["proveedor", "nif", "numero", "fecha", "concepto", "categoria", "bases", "irpf", "total"],
}

SISTEMA = """Lees facturas y tiques de gasto de España a partir del texto que ha sacado un OCR (puede traer erratas). Rellena el JSON con los datos del documento:
- proveedor: la empresa o persona que EMITE la factura y cobra (suele ir arriba). Nunca el cliente.
- nif: el NIF o CIF del proveedor, tal cual aparece.
- numero: el número de la factura o del tique.
- fecha: la fecha de la factura, como AAAA-MM-DD.
- concepto: qué se ha comprado, en 2 a 6 palabras.
- categoria: suministros (luz, agua, gas), telefono (móvil, fibra), software (programas, suscripciones, nube), material (oficina, papelería), equipos (ordenadores, muebles, maquinaria), alquiler, transporte (gasolina, taxi, aparcamiento, peajes), viajes (hotel, avión, tren), comidas (restaurante, cafetería), formacion, profesionales (gestoría, abogados), publicidad, seguros, bancos (comisiones) u otros.
- bases: una entrada por cada tipo de IVA, con su base imponible, el tipo en % y la cuota de IVA. Si solo viene el total con IVA incluido, calcula la base y la cuota.
- irpf: el importe retenido de IRPF si lo hay; si no, 0.
- total: el importe total de la factura.
Los importes, como números con punto decimal (1234.5). Si un dato no aparece, deja el texto vacío."""


def preparar_texto(texto):
    """Si el documento es largo, se quedan las primeras filas y las que hablan de importes o datos fiscales."""
    filas = [re.sub(r" {4,}", "   ", f).strip() for f in texto.splitlines() if f.strip()]
    entero = "\n".join(filas)
    if len(entero) <= MAX_TEXTO:
        return entero
    elegidas, largo = [], 0
    for i, f in enumerate(filas):
        if i < 25 or PALABRAS_CLAVE.search(f) or fiscal.importes_en(f):
            elegidas.append(f)
            largo += len(f) + 1
            if largo > MAX_TEXTO:
                break
    return "\n".join(elegidas)


def mensajes(texto, perfil):
    yo = ""
    if perfil and (perfil.get("nombre") or perfil.get("nif")):
        yo = f"Mis datos (soy el cliente, no el proveedor): {perfil.get('nombre') or ''} · NIF {perfil.get('nif') or ''}\n\n"
    return [{"role": "system", "content": SISTEMA},
            {"role": "user", "content": f"{yo}Texto del documento:\n{preparar_texto(texto)}"}]


CAMPO_TEXTO = re.compile(r'"(proveedor|nif|numero|fecha|concepto|categoria)"\s*:\s*"((?:[^"\\]|\\.)*)"')
CAMPO_NUMERO = re.compile(r'"(irpf|total)"\s*:\s*(-?\d+(?:\.\d+)?)\s*[,}\s]')
BASE = re.compile(r'\{\s*"base"\s*:\s*(-?[\d.]+)\s*,\s*"tipo"\s*:\s*(-?[\d.]+)\s*,\s*"cuota"\s*:\s*(-?[\d.]+)\s*\}')


def parcial(acumulado):
    """Los campos ya escritos del todo en un JSON a medias."""
    salida = {}
    for m in CAMPO_TEXTO.finditer(acumulado):
        try:
            salida[m.group(1)] = json.loads(f'"{m.group(2)}"')
        except ValueError:
            pass
    for m in CAMPO_NUMERO.finditer(acumulado):
        salida[m.group(1)] = m.group(2)
    bases = [{"base": b, "tipo": t, "cuota": c} for b, t, c in BASE.findall(acumulado)]
    if bases:
        salida["bases"] = bases
    return salida


def pedir(texto, perfil, al_evento=None):
    """Llama al modelo y devuelve su JSON (dict). `al_evento({"tipo": "campo", ...})` en directo."""
    acumulado, enviados = "", {}
    for trozo in modelos.conversar(mensajes(texto, perfil), esquema=ESQUEMA, temperatura=0, max_tokens=420):
        acumulado += trozo
        if al_evento:
            for k, v in parcial(acumulado).items():
                if enviados.get(k) != v:
                    enviados[k] = v
                    al_evento({"tipo": "campo", "campo": k, "valor": v})
    try:
        datos = json.loads(acumulado)
    except ValueError:
        datos = parcial(acumulado)
    return datos if isinstance(datos, dict) else {}


# =====================================================================
#  comprobar y arreglar
# =====================================================================

def _plano(texto):
    return re.sub(r"[^0-9a-z]", "", fiscal.sin_tildes(str(texto or "")).lower())


def _caja(palabras, indices):
    ws = [palabras[i] for i in indices]
    x0 = min(w["x"] for w in ws)
    y0 = min(w["y"] for w in ws)
    x1 = max(w["x"] + w["w"] for w in ws)
    y1 = max(w["y"] + w["h"] for w in ws)
    return [ws[0]["p"], round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)]


def _ventanas(lectura, maximo=6):
    """Todas las secuencias de 1..maximo palabras seguidas dentro de una fila."""
    for fila in lectura["filas"]:
        ind = fila["indices"]
        for i in range(len(ind)):
            for n in range(1, min(maximo, len(ind) - i) + 1):
                yield ind[i:i + n]


def cajas_de(lectura, campo, valor):
    """Dónde está escrito un dato en el documento: [[página, x, y, ancho, alto], …] (como mucho 3)."""
    if valor in (None, "", []):
        return []
    palabras = lectura["palabras"]
    encontradas = []

    def anotar(indices):
        caja = _caja(palabras, indices)
        if caja not in encontradas:
            encontradas.append(caja)

    if campo in ("total", "base", "cuota", "irpf"):
        objetivo = fiscal.dinero(valor)
        for i, w in enumerate(palabras):
            t = w["t"].strip("€:*").replace("EUR", "")
            if re.search(r"\d[.,]\d{2}$", t) and fiscal.importe_texto(t) == objetivo:
                anotar([i])
    elif campo == "nif":
        objetivo = fiscal.limpiar_nif(valor)
        for ind in _ventanas(lectura, 3):
            junto = fiscal.limpiar_nif("".join(palabras[i]["t"] for i in ind))
            if junto.endswith(objetivo) and len(junto) - len(objetivo) <= 4:
                anotar(ind)
                break
    elif campo == "fecha":
        objetivo = fiscal.fecha(valor)
        for ind in _ventanas(lectura, 6):
            texto = " ".join(palabras[i]["t"] for i in ind)
            fechas = fiscal.fechas_en(texto)
            if fechas and fechas[0][0] == objetivo and fechas[0][1] == 0 or (
                    len(ind) == 1 and any(f == objetivo for f, _ in fechas)):
                anotar(ind)
                break
    else:
        objetivo = _plano(valor)
        if len(objetivo) < 2:
            return []
        mejor, sobra = None, 0
        for ind in _ventanas(lectura, 8):
            junto = _plano("".join(palabras[i]["t"] for i in ind))
            if not junto:
                continue
            if junto == objetivo:
                mejor = ind
                break
            if campo == "numero" and objetivo in junto and len(junto) <= len(objetivo) + 12:
                # el trozo más corto que lo contiene: «FT-2026/0412», no toda la fila
                if mejor is None or len(junto) < sobra:
                    mejor, sobra = ind, len(junto)
                continue
            if campo == "proveedor" and len(junto) >= 4 and (junto in objetivo or objetivo in junto):
                parecido = min(len(junto), len(objetivo)) / max(len(junto), len(objetivo))
                if parecido > 0.6 and (mejor is None or len(ind) > len(mejor)):
                    mejor = ind
        if mejor:
            anotar(mejor)
    return encontradas[:3]


def _tipo_cercano(tipo):
    t = fiscal.numero(tipo)
    if t is None:
        return None
    if t < 1 and t > 0:          # 0.21 en lugar de 21
        t *= 100
    cerca = min(fiscal.TIPOS_LEIDOS, key=lambda x: abs(Decimal(x) - t))
    return Decimal(cerca) if abs(Decimal(cerca) - t) <= Decimal("0.6") else None


def _cuadra(bases, irpf, total):
    if total is None or not bases:
        return False
    suma = sum((b["base"] + b["cuota"] for b in bases), fiscal.CERO) - (irpf or fiscal.CERO)
    return abs(suma - total) <= Decimal("0.02") * max(1, len(bases))


GENERICAS = re.compile(r"^(factura|fra\.?|ticket|tique|simplificada|original|copia|duplicado|fecha|cliente|"
                       r"facturar a|datos|n[ºo°]|pagina|página|total|concepto)\b", re.I)
SOCIEDAD = re.compile(r"\b(s\.?\s?l\.?u?|s\.?\s?a\.?u?|s\.?\s?coop|c\.?\s?b\.?|s\.?\s?c\.?)\s*$", re.I)


def proveedor_probable(texto, perfil=None):
    """Plan B (sin IA o si no lo da): una de las primeras filas con nombre de empresa."""
    propio = _plano((perfil or {}).get("nombre"))
    filas = []
    for f in texto.splitlines()[:12]:
        f = re.split(r"\s{3,}", f.strip())[0]
        if sum(c.isalpha() for c in f) < 4 or GENERICAS.match(f) or (propio and _plano(f) == propio):
            continue
        if re.search(r"\d{5}|@|www\.|tel[ée]?f|c/|calle|avda|nif|cif", f, re.I):
            continue
        filas.append(f)
    for f in filas:
        if SOCIEDAD.search(f):
            return f[:120]
    return filas[0][:120] if filas else ""


# La forma jurídica al final del nombre, tal como la estropea a veces el OCR: «Ss.», «S.L», «5.L.», «SL,»…
FORMA_LEIDA = re.compile(r"[\s,]+([S5][\s.,]{0,2}[LlIi1sS][\s.,]{0,2}[Uu]?|[S5][\s.,]{0,2}[Aa4][\s.,]{0,2}[Uu]?)[\s.,]*$")


def arreglar_sociedad(nombre):
    """«Combustibles del Saler Ss.» → («Combustibles del Saler S.L.», True). Si ya está bien, (nombre, False)."""
    nombre = re.sub(r"\s+", " ", str(nombre or "")).strip()
    m = FORMA_LEIDA.search(nombre)
    if not m:
        return nombre, False
    letras = re.sub(r"[^A-Za-z0-9]", "", m.group(1)).upper()
    forma = ("S.A." if letras[1] in "A4" else "S.L.") + ("U." if letras.endswith("U") else "")
    arreglado = nombre[:m.start()].rstrip(" ,") + ", " + forma if "," in m.group(0) else nombre[:m.start()].rstrip() + " " + forma
    return arreglado, arreglado != nombre


ETIQUETA_NUMERO = re.compile(r"(factura|fra\.?|ticket|tique|n[º°o]\b|n\.|n[uú]m(?:ero)?\.?|documento)\s*", re.I)
CANDIDATO_NUMERO = re.compile(r"(?<![\w*])([A-Z0-9][A-Z0-9\-/.]{0,23}[A-Z0-9])(?![\w])", re.I)
JUSTO_DETRAS = re.compile(r"(factura|fra|ticket|tique|n[º°o.]|n[uú]m(?:ero)?)\W{0,4}$", re.I)


def numero_probable(texto):
    """Plan B para el número de factura: lo que va detrás de «Factura n.º», «N. Ticket»… o un código que se repite."""
    puntos = {}
    for m in CANDIDATO_NUMERO.finditer(texto):
        c = m.group(1).rstrip(".")
        cifras = sum(ch.isdigit() for ch in c)
        detras = bool(JUSTO_DETRAS.search(texto[max(0, m.start() - 14):m.start()]))
        if cifras < 2 or len(c) > 24 or ((cifras < 3 or len(c) < 4) and not detras):
            continue                        # lo corto («123», «A-77») solo vale justo detrás de su etiqueta
        if fiscal.fechas_en(c) or fiscal.nif_valido(c) or re.fullmatch(r"\d{1,3}([.,]\d{3})*[.,]\d{2}|\d{5}|[6-9]\d{8}|\d{1,2}:\d{2}", c):
            continue
        if re.fullmatch(r"\d+([.,]\d+)?", c) and not detras:
            continue                        # una cifra suelta solo vale si va justo detrás de su etiqueta
        p = puntos.get(c, 0)
        antes = texto[max(0, m.start() - 22):m.start()]
        if ETIQUETA_NUMERO.search(antes) and not re.search(r"\b(nif|cif|tel|iban|cp)\b", antes, re.I):
            p += 3
        p += 1 if re.search(r"[A-Z]", c, re.I) and re.search(r"[-/]", c) else 0
        puntos[c] = p + (2 if c in puntos else 0)
    if not puntos:
        return ""
    mejor = max(puntos, key=lambda c: (puntos[c], -len(c)))
    return mejor if puntos[mejor] >= 2 else ""


def fecha_probable(texto):
    """La fecha que va junto a «Fecha» (o «Emisión»); si no hay ninguna así, la primera."""
    fechas = fiscal.fechas_en(texto)
    cerca = [x for x, pos in fechas if re.search(r"fecha|f\.|emisi", texto[max(0, pos - 25):pos], re.I)]
    f = (cerca or [x for x, _ in fechas] or [None])[0]
    return f.isoformat() if f else ""


def propuesta_de_memoria(texto, recordado):
    """Lo que se puede proponer sin el modelo para un proveedor conocido: el resto lo saca validar() del papel."""
    return {"proveedor": recordado.get("nombre", ""), "nif": recordado.get("nif", ""), "numero": numero_probable(texto),
            "fecha": fecha_probable(texto), "concepto": recordado.get("concepto", ""),
            "categoria": recordado.get("categoria", "otros"), "bases": [], "irpf": 0, "total": None}


def validar(propuesta, lectura, perfil=None):
    """La propuesta del modelo → {datos, revisar: [campos], cajas: {campo: [...]}, cuadra}."""
    texto = lectura.get("texto", "")
    propio = fiscal.limpiar_nif((perfil or {}).get("nif"))
    revisar = set()
    d = {}

    # proveedor
    d["proveedor"] = re.sub(r"\s+", " ", str(propuesta.get("proveedor") or "")).strip()[:120]
    if not d["proveedor"] or (perfil and _plano(d["proveedor"]) == _plano(perfil.get("nombre"))):
        d["proveedor"] = proveedor_probable(texto, perfil)
        revisar.add("proveedor")
    d["proveedor"], arreglado = arreglar_sociedad(d["proveedor"])
    if arreglado:
        revisar.add("proveedor")          # el OCR había estropeado la forma jurídica: que se mire

    # NIF: el del modelo si es válido y no es el propio; si no, uno válido del papel
    nif = fiscal.limpiar_nif(propuesta.get("nif"))
    en_papel = [n for n, _ in fiscal.nifs_en(texto) if n != propio]
    if fiscal.nif_valido(nif) and nif != propio:
        d["nif"] = nif
        if nif not in en_papel:
            revisar.add("nif")
    elif en_papel:
        d["nif"] = en_papel[0]
        if len(en_papel) > 1:
            revisar.add("nif")
    else:
        d["nif"] = nif if nif != propio else ""
        revisar.add("nif")

    # número
    d["numero"] = str(propuesta.get("numero") or "").strip()[:60] or numero_probable(texto)
    if not d["numero"] or _plano(d["numero"]) not in _plano(texto):
        revisar.add("numero")

    # fecha: la del modelo si está escrita en el papel; si no, la que vaya junto a «fecha» o la primera
    fechas = fiscal.fechas_en(texto)
    f = fiscal.fecha(propuesta.get("fecha"))
    if not f or f not in [x for x, _ in fechas]:
        cerca = [x for x, pos in fechas if re.search(r"fecha|f\.|emisi", texto[max(0, pos - 25):pos], re.I)]
        f = (cerca or [x for x, _ in fechas] or [f])[0]
        revisar.add("fecha")
    if f and f > hoy():
        revisar.add("fecha")
    d["fecha"] = f.isoformat() if f else ""

    d["concepto"] = re.sub(r"\s+", " ", str(propuesta.get("concepto") or "")).strip()[:80]
    d["categoria"] = propuesta.get("categoria") if propuesta.get("categoria") in fiscal.CATEGORIAS else "otros"

    # importes
    bases = []
    for b in (propuesta.get("bases") or [])[:4]:
        if not isinstance(b, dict):
            continue
        base, cuota = fiscal.dinero(b.get("base")), fiscal.dinero(b.get("cuota"))
        tipo = _tipo_cercano(b.get("tipo"))
        if tipo is None and base and cuota:
            tipo = _tipo_cercano(cuota * 100 / base)
        if tipo is None:
            continue
        if base is None and cuota is not None and tipo:
            base = fiscal.dinero(cuota * 100 / tipo)
        if base is None:
            continue
        calculada = fiscal.dinero(base * tipo / 100)
        if cuota is None or abs(cuota - calculada) > Decimal("0.03"):
            if cuota is not None and base and _tipo_cercano(cuota * 100 / base) is not None:
                tipo = _tipo_cercano(cuota * 100 / base)         # el tipo estaba mal, no la cuota
            else:
                cuota = calculada
        if base or cuota:
            bases.append({"base": base, "tipo": tipo, "cuota": cuota})
    irpf = fiscal.dinero(propuesta.get("irpf"), fiscal.CERO)
    if irpf < 0:
        irpf = -irpf
    total = fiscal.dinero(propuesta.get("total"))
    if not total:
        total = None             # un total de 0 es que no lo ha encontrado
    importes_papel = {v for v, _ in fiscal.importes_en(texto)}

    if not _cuadra(bases, irpf, total):
        # 1) el total del papel manda: si hay un solo tipo, se rehace la base desde el total
        candidatos = [total] if total in importes_papel else []
        candidatos += sorted((v for v in importes_papel if v > 0), reverse=True)[:1]
        arreglado = False
        tipo = bases[0]["tipo"] if len(bases) == 1 else None
        if tipo is None and not bases:
            m = re.search(r"(?:iva|i\.v\.a\.?)\D{0,6}(21|10|4|5|2)\s*%", texto, re.I)
            tipo = Decimal(m.group(1)) if m else Decimal(21)
        for t_total in candidatos:
            if tipo is None or t_total is None:
                break
            base = fiscal.dinero((t_total + irpf) / (1 + tipo / 100))
            cuota = fiscal.dinero(t_total + irpf - base)
            if base in importes_papel or cuota in importes_papel or not bases:
                bases = [{"base": base, "tipo": tipo, "cuota": cuota}]
                total = t_total
                arreglado = True
                break
        # 2) si las bases están en el papel, el total es su suma
        if not arreglado and bases and all(b["base"] in importes_papel for b in bases):
            total = fiscal.dinero(sum((b["base"] + b["cuota"] for b in bases), fiscal.CERO) - irpf)
            arreglado = True
        revisar.update({"total", "bases"} if not arreglado else {"total"} if total not in importes_papel else set())
    if total is not None and total not in importes_papel:
        revisar.add("total")
    for b in bases:
        if b["base"] not in importes_papel and b["cuota"] not in importes_papel:
            revisar.add("bases")
    if not bases:
        revisar.add("bases")

    d["bases"] = [{"base": fiscal.txt(b["base"]), "tipo": format(b["tipo"].normalize(), "f"), "cuota": fiscal.txt(b["cuota"])}
                  for b in bases]
    d["irpf"] = fiscal.txt(irpf)
    d["total"] = fiscal.txt(total) if total is not None else ""
    d["simplificada"] = bool(re.search(r"simplificad|tique|ticket", texto, re.I))

    cajas = {}
    for campo in ("proveedor", "nif", "numero", "fecha", "total", "irpf"):
        c = cajas_de(lectura, campo, d[campo] if campo != "irpf" or irpf else None)
        if c:
            cajas[campo] = c
    for i, b in enumerate(bases):
        for k in ("base", "cuota"):
            c = cajas_de(lectura, k, b[k])
            if c:
                cajas[f"bases.{i}.{k}"] = c
    cuadra = _cuadra(bases, irpf, total)
    if not cuadra:
        revisar.add("total")
    return {"datos": d, "revisar": sorted(revisar), "cajas": cajas, "cuadra": cuadra}
