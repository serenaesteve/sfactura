"""VeriFactu: el registro de facturación encadenado y el código QR de cada factura.

Sigue el Real Decreto 1007/2023 y la Orden HAC/1177/2024:
  · cada factura emitida genera un «registro de alta» con su huella (SHA-256);
  · la huella de un registro incluye la del anterior, así que no se puede quitar ni cambiar una
    factura del medio sin que se rompa la cadena;
  · la factura lleva un QR con el NIF del emisor, el número, la fecha y el importe total.

sfactura NO remite los registros a la AEAT. El QR apunta al servicio de cotejo del entorno de
pruebas y la factura lo dice claramente: es un registro de prueba.
"""

import hashlib
from datetime import datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from . import fiscal

ZONA = ZoneInfo("Europe/Madrid")
# Entorno de pruebas (preproducción) de la AEAT. El de producción es www2.agenciatributaria.gob.es.
URL_COTEJO = "https://prewww2.aeat.es/wlpl/TIKE-CONT/ValidarQR"
LEYENDA = "Registro VeriFactu de prueba · no remitido a la AEAT"


def fecha_aeat(f):
    """date → «dd-mm-aaaa», el formato de fechas de VeriFactu."""
    return f.strftime("%d-%m-%Y")


def momento():
    """«2026-12-18T10:20:30+01:00»: la fecha y hora de generación del registro, con su huso."""
    return datetime.now(ZONA).replace(microsecond=0).isoformat()


def importe_aeat(d):
    return fiscal.txt(d)


def cadena_alta(registro, huella_anterior):
    """El texto exacto sobre el que se calcula la huella de un registro de alta."""
    campos = [
        ("IDEmisorFactura", registro["nif_emisor"]),
        ("NumSerieFactura", registro["numero"]),
        ("FechaExpedicionFactura", registro["fecha"]),
        ("TipoFactura", registro["tipo"]),
        ("CuotaTotal", registro["cuota"]),
        ("ImporteTotal", registro["importe"]),
        ("Huella", huella_anterior or ""),
        ("FechaHoraHusoGenRegistro", registro["generado"]),
    ]
    return "&".join(f"{k}={str(v).strip()}" for k, v in campos)


def huella(cadena):
    return hashlib.sha256(cadena.encode("utf-8")).hexdigest().upper()


def registro_alta(nif_emisor, numero, fecha, tipo, cuota, importe, huella_anterior, generado=None):
    """Crea el registro de alta de una factura emitida, ya encadenado al anterior."""
    registro = {
        "nif_emisor": fiscal.limpiar_nif(nif_emisor),
        "numero": numero,
        "fecha": fecha_aeat(fecha),
        "tipo": tipo,
        "cuota": importe_aeat(cuota),
        "importe": importe_aeat(importe),
        "generado": generado or momento(),
        "anterior": huella_anterior or "",
    }
    registro["cadena"] = cadena_alta(registro, huella_anterior)
    registro["huella"] = huella(registro["cadena"])
    return registro


def comprobar_cadena(registros):
    """Recorre los registros en orden y dice dónde se rompe la cadena (o None si está entera)."""
    anterior = ""
    for i, r in enumerate(registros):
        if r.get("anterior", "") != anterior:
            return {"posicion": i, "numero": r.get("numero"), "motivo": "no apunta al registro anterior"}
        if huella(cadena_alta(r, anterior)) != r.get("huella"):
            return {"posicion": i, "numero": r.get("numero"), "motivo": "sus datos no coinciden con su huella"}
        anterior = r["huella"]
    return None


def url_qr(nif_emisor, numero, fecha, importe):
    """La dirección que va dentro del QR (fecha como date o ya en «dd-mm-aaaa»)."""
    return URL_COTEJO + "?" + urlencode({
        "nif": fiscal.limpiar_nif(nif_emisor),
        "numserie": numero,
        "fecha": fecha if isinstance(fecha, str) else fecha_aeat(fecha),
        "importe": importe_aeat(importe),
    })
