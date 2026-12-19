"""El trimestre: IVA repercutido y soportado (base para el modelo 303) y pago fraccionado del IRPF
(base para el modelo 130, estimación directa). Es orientativo: no sustituye a la gestoría.

Recibe las facturas emitidas y los gastos confirmados ya descifrados.
"""

from collections import defaultdict
from decimal import Decimal

from . import fiscal

CERO = fiscal.CERO
PORCENTAJE_130 = Decimal(20)


def rango(anio, trimestre):
    return (anio, 3 * trimestre - 2), (anio, 3 * trimestre)


def _en(fecha_txt, anio, meses):
    f = fiscal.fecha(fecha_txt)
    return bool(f) and f.year == anio and meses[0] <= f.month <= meses[1]


def _factura_importes(f):
    t = f["totales"]
    return ([(fiscal.numero(d["tipo"], Decimal(0)), fiscal.dinero(d["base"], CERO), fiscal.dinero(d["cuota"], CERO))
             for d in t["desglose"]], fiscal.dinero(t["irpf"], CERO))


def _gasto_importes(g):
    d = g["datos"]
    deducible = Decimal(d.get("deducible", 100) or 0) / 100
    filas = []
    for b in d.get("bases") or []:
        base = fiscal.dinero(b.get("base"), CERO)
        cuota = fiscal.dinero(b.get("cuota"), CERO)
        filas.append((fiscal.numero(b.get("tipo"), Decimal(0)), fiscal.dinero(base * deducible, CERO),
                      fiscal.dinero(cuota * deducible, CERO) if d.get("deducir_iva", True) else CERO,
                      CERO if d.get("deducir_iva", True) else fiscal.dinero(cuota * deducible, CERO)))
    return filas


def calcular(anio, trimestre, facturas, gastos):
    meses = (3 * trimestre - 2, 3 * trimestre)
    repercutido = defaultdict(lambda: [CERO, CERO])
    soportado = defaultdict(lambda: [CERO, CERO])
    por_mes = {m: {"ingresos": CERO, "gastos": CERO} for m in range(meses[0], meses[1] + 1)}
    por_categoria = defaultdict(lambda: CERO)
    linea = []
    ingresos = retenciones = CERO
    gastos_base = CERO

    for f in facturas:
        if not _en(f.get("fecha"), anio, meses):
            continue
        desglose, irpf = _factura_importes(f)
        base_f = sum((b for _, b, _ in desglose), CERO)
        for tipo, base, cuota in desglose:
            repercutido[tipo][0] += base
            repercutido[tipo][1] += cuota
        ingresos += base_f
        retenciones += irpf
        mes = fiscal.fecha(f["fecha"]).month
        por_mes[mes]["ingresos"] += base_f
        linea.append({"tipo": "factura", "id": f["id"], "fecha": f["fecha"], "importe": fiscal.txt(base_f),
                      "titulo": (f.get("cliente") or {}).get("nombre") or "", "codigo": f.get("codigo")})

    for g in gastos:
        d = g["datos"]
        if not _en(d.get("fecha"), anio, meses):
            continue
        filas = _gasto_importes(g)
        base_g = sum((b + nd for _, b, _, nd in filas), CERO)      # para el IRPF cuenta también el IVA no deducible
        for tipo, base, cuota, _ in filas:
            soportado[tipo][0] += base
            soportado[tipo][1] += cuota
        gastos_base += base_g
        mes = fiscal.fecha(d["fecha"]).month
        por_mes[mes]["gastos"] += base_g
        por_categoria[d.get("categoria") or "otros"] += base_g
        linea.append({"tipo": "gasto", "id": g["id"], "fecha": d["fecha"], "importe": fiscal.txt(base_g),
                      "titulo": d.get("proveedor") or "", "categoria": d.get("categoria")})

    cuota_rep = sum((v[1] for v in repercutido.values()), CERO)
    cuota_sop = sum((v[1] for v in soportado.values()), CERO)
    linea.sort(key=lambda x: x["fecha"])
    return {
        "anio": anio, "trimestre": trimestre,
        "ingresos": ingresos, "gastos": gastos_base, "retenciones": retenciones,
        "repercutido": [{"tipo": t, "base": v[0], "cuota": v[1]} for t, v in sorted(repercutido.items(), reverse=True)],
        "soportado": [{"tipo": t, "base": v[0], "cuota": v[1]} for t, v in sorted(soportado.items(), reverse=True)],
        "iva_repercutido": cuota_rep, "iva_soportado": cuota_sop,
        "resultado_303": cuota_rep - cuota_sop,
        "meses": [{"mes": m, **v} for m, v in por_mes.items()],
        "categorias": sorted(({"categoria": k, "base": v} for k, v in por_categoria.items()), key=lambda x: -x["base"]),
        "linea": linea,
    }


def modelo_130(anio, trimestre, facturas, gastos):
    """Pago fraccionado: 20 % del rendimiento acumulado del año, menos retenciones y pagos anteriores."""
    pagos_anteriores = CERO
    resultado = None
    for t in range(1, trimestre + 1):
        ingresos = gastos_ = retenciones = CERO
        for q in range(1, t + 1):
            r = calcular(anio, q, facturas, gastos)
            ingresos += r["ingresos"]
            gastos_ += r["gastos"]
            retenciones += r["retenciones"]
        rendimiento = ingresos - gastos_
        bruto = fiscal.dinero(max(rendimiento, CERO) * PORCENTAJE_130 / 100, CERO)
        a_ingresar = max(bruto - retenciones - pagos_anteriores, CERO)
        resultado = {"ingresos": ingresos, "gastos": gastos_, "rendimiento": rendimiento, "bruto": bruto,
                     "retenciones": retenciones, "pagos_anteriores": pagos_anteriores, "a_ingresar": a_ingresar}
        pagos_anteriores += a_ingresar
    return resultado


def resumen(anio, trimestre, facturas, gastos):
    r = calcular(anio, trimestre, facturas, gastos)
    r["modelo_130"] = modelo_130(anio, trimestre, facturas, gastos)
    return fiscal.totales_a_texto(_a_texto(r))


def _a_texto(v):
    """Los Decimal de importes → texto con dos decimales; los tipos, sin ceros de más."""
    if isinstance(v, dict):
        return {k: (format(x.normalize(), "f") if k == "tipo" and isinstance(x, Decimal) else
                    fiscal.txt(x) if isinstance(x, Decimal) else _a_texto(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [_a_texto(x) for x in v]
    return v
