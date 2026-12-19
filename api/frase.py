"""Factura desde una frase: «3 horas de diseño a Ana López a 40 €/h, con IRPF» → un borrador.

El modelo solo separa la frase en piezas (cliente, líneas, tipos). Las cuentas las hace el código,
y el cliente se busca entre los que ya tiene la cuenta.
"""

import json
import re
from datetime import timedelta
from decimal import Decimal

from . import fiscal, modelos
from .comun import hoy

ESQUEMA = {
    "type": "object",
    "properties": {
        "cliente": {"type": "string"},
        "lineas": {
            "type": "array", "minItems": 1, "maxItems": 12,
            "items": {"type": "object",
                      "properties": {"concepto": {"type": "string"}, "cantidad": {"type": "number"},
                                     "precio": {"type": "number"}, "iva": {"type": "number"}},
                      "required": ["concepto", "cantidad", "precio", "iva"]},
        },
        "precios_con_iva": {"type": "boolean"},
        "irpf": {"type": "number"},
        "fecha": {"type": "string"},
        "vence_en_dias": {"type": "integer"},
        "notas": {"type": "string"},
    },
    "required": ["cliente", "lineas", "precios_con_iva", "irpf", "fecha", "vence_en_dias", "notas"],
}

SISTEMA = """Conviertes la frase de un autónomo en el borrador de una factura que va a emitir. Rellena el JSON:
- cliente: a quién se factura, tal cual lo dice (vacío si no lo dice).
- lineas: cada cosa que cobra, con concepto (bien escrito, solo la primera letra en mayúscula), cantidad, precio por unidad sin IVA e iva (21, 10, 4 o 0). «3 horas a 40» es cantidad 3 y precio 40; «un logo por 300» es cantidad 1 y precio 300.
- precios_con_iva: true solo si dice que el precio ya lleva el IVA incluido.
- irpf: el porcentaje de retención si lo menciona («con IRPF» sin número es 15; «nuevo autónomo» es 7); si no, -1.
- fecha: AAAA-MM-DD si dice una fecha («ayer», «el día 3»); si no, vacío.
- vence_en_dias: plazo de pago en días si lo dice («a 30 días»); si no, 0.
- notas: algo más que deba ir en la factura; si no, vacío.
No inventes nada que la frase no diga."""


def _plano(t):
    return re.sub(r"[^0-9a-z ]", "", fiscal.sin_tildes(str(t or "")).lower()).strip()


def buscar_cliente(nombre, clientes):
    """El cliente guardado que mejor encaja con lo que dice la frase (o None)."""
    objetivo = _plano(nombre)
    if not objetivo:
        return None
    palabras = set(objetivo.split())
    mejor, puntos = None, 0.0
    for c in clientes:
        suyo = _plano(c.get("nombre"))
        if not suyo:
            continue
        if suyo == objetivo:
            return c
        comunes = palabras & set(suyo.split())
        p = len(comunes) / max(len(palabras), 1)
        if objetivo in suyo or suyo in objetivo:
            p = max(p, 0.8)
        if p > puntos:
            mejor, puntos = c, p
    return mejor if puntos >= 0.5 else None


def mensajes(frase, perfil, clientes):
    hoy_ = hoy()
    nombres = ", ".join(c["nombre"] for c in clientes[:40] if c.get("nombre"))
    contexto = f"Hoy es {hoy_.isoformat()}. IVA habitual: {perfil.get('iva', 21)} %."
    if nombres:
        contexto += f" Clientes que ya tengo: {nombres}."
    return [{"role": "system", "content": SISTEMA},
            {"role": "user", "content": f"{contexto}\n\nFrase: {frase}"}]


def interpretar(frase, perfil, clientes, al_evento=None):
    """La frase → un borrador {cliente, cliente_id, lineas, irpf, fecha, vencimiento, notas}."""
    acumulado = ""
    for trozo in modelos.conversar(mensajes(frase, perfil, clientes), esquema=ESQUEMA, temperatura=0, max_tokens=500):
        acumulado += trozo
        if al_evento:
            al_evento({"tipo": "escribiendo", "largo": len(acumulado)})
    try:
        p = json.loads(acumulado)
    except ValueError:
        p = {}
    return borrador(p if isinstance(p, dict) else {}, frase, perfil, clientes)


CON_IVA = re.compile(r"iva\s+incluid|con\s+(el\s+)?iva\b|ivai|iva\s+inc\b", re.I)
SIN_IVA = re.compile(r"exent|sin\s+iva|iva\s+0|0\s*%|\b0\s+de\s+iva|no\s+lleva\s+iva", re.I)
NOMBRE = re.compile(r"\b(?:para|a|al cliente|cliente:?)\s+(?:(?:la|el|los|las)\s+)?((?:[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ.&-]*)"
                    r"(?:\s+(?:de|del|la|las|los|y|[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ.&-]*))*)")


def cliente_en_frase(frase):
    """Plan B si el modelo no da el cliente: un nombre con mayúscula detrás de «para» o «a»."""
    for m in NOMBRE.finditer(frase):
        nombre = re.sub(r"\s+(de|del|la|las|los|y)$", "", m.group(1).strip())
        if len(nombre) > 2:
            return nombre
    return ""


def borrador(p, frase, perfil, clientes):
    iva_defecto = fiscal.numero(perfil.get("iva"), Decimal(21))
    con_iva = bool(p.get("precios_con_iva")) or bool(CON_IVA.search(frase))
    exento = bool(SIN_IVA.search(frase))
    if not str(p.get("cliente") or "").strip():
        p["cliente"] = cliente_en_frase(frase)
    lineas = []
    for ln in (p.get("lineas") or [])[:12]:
        if not isinstance(ln, dict):
            continue
        iva = fiscal.numero(ln.get("iva"), iva_defecto)
        if iva not in [Decimal(t) for t in fiscal.TIPOS_IVA] or (iva == 0 and not exento):
            iva = iva_defecto
        cantidad = fiscal.numero(ln.get("cantidad"), Decimal(1)) or Decimal(1)
        precio = fiscal.numero(ln.get("precio"), Decimal(0))
        if con_iva and iva:
            precio = (precio / (1 + iva / 100)).quantize(Decimal("0.0001"))
            if precio == precio.quantize(fiscal.CENTIMO):
                precio = precio.quantize(fiscal.CENTIMO)
        concepto = re.sub(r"\s+", " ", str(ln.get("concepto") or "")).strip()[:300]
        concepto = concepto[:1].upper() + concepto[1:]
        lineas.append({"concepto": concepto, "cantidad": format(cantidad.normalize(), "f"),
                       "precio": format(precio.normalize(), "f") if precio != precio.to_integral() else format(precio.quantize(fiscal.CENTIMO), "f"),
                       "iva": format(iva.normalize(), "f")})
    irpf = fiscal.numero(p.get("irpf"), Decimal(-1))
    if irpf < 0 or irpf > 50:
        irpf = fiscal.numero(perfil.get("irpf"), Decimal(0))
    cliente = buscar_cliente(p.get("cliente"), clientes)
    f = fiscal.fecha(p.get("fecha")) if p.get("fecha") else None
    if not f or abs((f - hoy()).days) > 366:
        f = hoy()
    dias = p.get("vence_en_dias") if isinstance(p.get("vence_en_dias"), int) else 0
    dias = dias if 0 < dias <= 365 else int(perfil.get("vence_dias") or 0)
    return {
        "cliente_id": cliente["id"] if cliente else None,
        "cliente": cliente or {"nombre": str(p.get("cliente") or "").strip()[:120]},
        "cliente_nuevo": not cliente and bool(str(p.get("cliente") or "").strip()),
        "lineas": lineas or [{"concepto": frase.strip()[:300], "cantidad": "1", "precio": "0", "iva": format(iva_defecto.normalize(), "f")}],
        "irpf": format(irpf.normalize(), "f"),
        "fecha": f.isoformat(),
        "vencimiento": (f + timedelta(days=dias)).isoformat() if dias else "",
        "notas": str(p.get("notas") or "").strip()[:500],
    }
