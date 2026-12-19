"""Lo que va más allá de leer y emitir: proveedores que se recuerdan, cobros, facturas que se repiten,
presupuestos y envío por correo con el SMTP de cada cuenta. Es una parte de la clase Sfactura."""

import calendar
import hashlib
import hmac
import ipaddress
import re
import smtplib
import socket
import ssl
import threading
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from . import fiscal, pdf
from .comun import ErrorApi, Limitador, ahora, hoy

MAX_PRESUPUESTOS = 3000
MAX_RECURRENTES = 50
MAX_PROVEEDORES = 2000
CADA = {"mes": 1, "trimestre": 3, "año": 12}
NOMBRE_CADA = {"mes": "cada mes", "trimestre": "cada trimestre", "año": "cada año"}
PUERTOS_SMTP = (25, 465, 587, 2525)
CORREO = re.compile(r"^[^@\s,;<>\"]{1,64}@[^@\s.,;<>\"]+(\.[^@\s.,;<>\"]+)+$")
DIAS_VALIDEZ = 30


def sumar_periodo(fecha, cada, dia):
    """La fecha un periodo más tarde, en el día `dia` (el 31 se queda en el último día de los meses cortos)."""
    meses = fecha.month - 1 + CADA[cada]
    anio, mes = fecha.year + meses // 12, meses % 12 + 1
    return fecha.replace(year=anio, month=mes, day=min(dia, calendar.monthrange(anio, mes)[1]))


def plantilla(texto, fecha):
    """«Cuota de diciembre de 2026» → «Cuota de {mes} de {año}»: así cada factura repetida dice su mes."""
    mes = fiscal.NOMBRES_MES[fecha.month - 1]

    def poner(m):
        marca = "{Mes}" if m.group(1)[0].isupper() else "{mes}"
        return marca + (m.group(2) + "{año}" if m.group(2) else "")
    return re.sub(rf"\b({mes})\b(\s+(?:de\s+)?(?={fecha.year}\b))?(?:{fecha.year}\b)?", poner, texto, flags=re.I)


def rellenar(texto, fecha):
    """{mes}, {año} y {trimestre} en los conceptos de una factura que se repite."""
    mes = fiscal.NOMBRES_MES[fecha.month - 1]
    return (texto.replace("{mes}", mes).replace("{Mes}", mes.capitalize()).replace("{año}", str(fecha.year))
            .replace("{anio}", str(fecha.year)).replace("{trimestre}", f"{fiscal.trimestre_de(fecha)}T"))


def codigo_presupuesto(anio, numero):
    return f"P{anio}-{numero:03d}"


class Extras:
    """Se mezcla en Sfactura: usa self.bd, self._cif, self._des, self.factura, self.crear_factura…"""

    def _preparar_extras(self):
        self.limite_correos = Limitador(40, 3600)
        self.correo_privado = False           # las pruebas lo activan para hablar con un SMTP local
        self._cerrojos_recurrentes = {}
        self._cerrojo_cerrojos = threading.Lock()

    # ================= proveedores que se recuerdan =================

    @staticmethod
    def _clave_proveedor(yo, nif):
        # la base no guarda el NIF en claro: se busca por esta huella, que solo sabe hacer la propia cuenta
        return hmac.new(yo["_clave"], f"proveedor:{nif}".encode(), hashlib.sha256).hexdigest()

    def proveedor_recordado(self, yo, nif, con=None):
        nif = fiscal.limpiar_nif(nif)
        if not fiscal.nif_valido(nif):
            return None
        if con is None:
            with self.bd.conexion() as con_:
                return self.proveedor_recordado(yo, nif, con_)
        fila = con.una("buscar proveedores donde usuario_id = ? y clave = ? mostrar id, datos, veces",
                       [yo["id"], self._clave_proveedor(yo, nif)])
        if not fila:
            return None
        d = self._des(yo, fila["datos"], "proveedor")
        return {**d, "id": fila["id"], "veces": fila["veces"]} if d else None

    def recordado_en_papel(self, yo, texto):
        """El primer proveedor conocido cuyo NIF aparece en el papel (sin contar el propio)."""
        propio = fiscal.limpiar_nif(yo["perfil"].get("nif"))
        with self.bd.conexion() as con:
            for nif, _ in fiscal.nifs_en(texto)[:6]:
                if nif != propio:
                    r = self.proveedor_recordado(yo, nif, con)
                    if r:
                        return r
        return None

    def recordar_proveedor(self, yo, d):
        """Al confirmar un gasto: nombre, categoría y parte deducible quedan para la próxima vez."""
        nif = fiscal.limpiar_nif(d.get("nif"))
        if not fiscal.nif_valido(nif) or nif == fiscal.limpiar_nif(yo["perfil"].get("nif")) or not d.get("proveedor"):
            return
        datos = {"nif": nif, "nombre": d["proveedor"], "categoria": d.get("categoria") or "otros",
                 "concepto": d.get("concepto", ""), "deducible": d.get("deducible", 100),
                 "deducir_iva": d.get("deducir_iva", True)}
        clave = self._clave_proveedor(yo, nif)
        with self.bd.conexion("proveedores") as con:
            fila = con.una("buscar proveedores donde usuario_id = ? y clave = ? mostrar id, veces", [yo["id"], clave])
            if fila:
                con.ejecutar("actualizar proveedores poner datos = ?, veces = ?, usado_en = ? donde id = ?",
                             [self._cif(yo, datos, "proveedor"), fila["veces"] + 1, ahora(), fila["id"]])
            elif con.valor("buscar proveedores donde usuario_id = ? mostrar contar()", [yo["id"]]) < MAX_PROVEEDORES:
                con.ejecutar("insertar en proveedores { usuario_id: ?, clave: ?, datos: ?, veces: 1, usado_en: ? }",
                             [yo["id"], clave, self._cif(yo, datos, "proveedor"), ahora()])

    @staticmethod
    def aplicar_recordado(v, recordado):
        """Lo que se sabe del proveedor manda sobre lo leído: su nombre bien escrito, la categoría y lo deducible."""
        d = v["datos"]
        if not recordado or d.get("nif") != recordado["nif"]:
            return False
        d["proveedor"] = recordado["nombre"]
        d["categoria"] = recordado.get("categoria") or d.get("categoria")
        if not d.get("concepto"):
            d["concepto"] = recordado.get("concepto", "")
        d["deducible"] = recordado.get("deducible", 100)
        if recordado.get("deducir_iva") is False:
            d["deducir_iva"] = False
        v["revisar"] = [c for c in v["revisar"] if c not in ("proveedor", "nif")]
        return True

    def proveedores(self, yo):
        with self.bd.conexion() as con:
            filas = con.consultar("buscar proveedores donde usuario_id = ? ordenar usado_en desc mostrar id, datos, veces, usado_en",
                                  [yo["id"]])
        salida = []
        for f in filas:
            d = self._des(yo, f["datos"], "proveedor")
            if d:
                salida.append({"id": f["id"], "nif": d["nif"], "nombre": d["nombre"], "categoria": d.get("categoria", "otros"),
                               "deducible": d.get("deducible", 100), "veces": f["veces"], "usado_en": f["usado_en"]})
        return {"proveedores": salida}

    def olvidar_proveedor(self, yo, pid):
        with self.bd.conexion("proveedores") as con:
            n = con.ejecutar("borrar de proveedores donde id = ? y usuario_id = ? devolver id", [pid, yo["id"]]).rows
        if not n:
            raise ErrorApi(404, "Ese proveedor no está guardado.")
        return {"olvidado": True}

    # ================= cobros =================

    @staticmethod
    def estado_cobro(f):
        """cobrada, vencida o pendiente, para una factura emitida que no sea rectificativa (None en el resto)."""
        if f["estado"] != "emitida" or f["tipo"] in ("R1", "R4"):
            return None
        if f.get("cobrada_en"):
            return "cobrada"
        if fiscal.dinero(f.get("debe"), fiscal.CERO) <= 0:
            return None                       # una rectificativa la ha dejado a cero
        venc = fiscal.fecha(f.get("vencimiento"))
        return "vencida" if venc and venc < hoy() else "pendiente"

    @staticmethod
    def calcular_debe(facturas):
        """Lo que queda por cobrar de cada factura: su total más el de sus rectificativas emitidas."""
        rectificado = {}
        for f in facturas:
            if f["estado"] == "emitida" and f["tipo"] in ("R1", "R4") and f.get("rectifica_id"):
                rectificado[f["rectifica_id"]] = rectificado.get(f["rectifica_id"], fiscal.CERO) + fiscal.dinero(f["total"], fiscal.CERO)
        for f in facturas:
            f["debe"] = fiscal.txt(fiscal.dinero(f["total"], fiscal.CERO) + rectificado.get(f["id"], fiscal.CERO))
            f["cobro"] = Extras.estado_cobro(f)
        return facturas

    def marcar_cobro(self, yo, fid, datos):
        with self.bd.conexion("cobros") as con:
            f = self._factura_fila(con, yo, fid)
            if f["estado"] != "emitida":
                raise ErrorApi(400, "Solo se cobran facturas emitidas.")
            if f["tipo"] in ("R1", "R4"):
                raise ErrorApi(400, "Una rectificativa no se cobra aparte: lo que cambia es lo que queda de la original.")
            fecha = None
            if datos.get("cobrada", True):
                fecha = fiscal.fecha(datos.get("fecha")) if datos.get("fecha") else hoy()
                if not fecha:
                    raise ErrorApi(400, "Esa fecha no es válida.", "fecha")
                if fecha > hoy():
                    raise ErrorApi(400, "La fecha de cobro no puede ser posterior a hoy.", "fecha")
                if fecha < fiscal.fecha(f["fecha"]):
                    raise ErrorApi(400, "La fecha de cobro no puede ser anterior a la de la factura.", "fecha")
            con.ejecutar("actualizar facturas poner cobrada_en = ?, cambiado_en = ? donde id = ?",
                         [fecha.isoformat() if fecha else None, ahora(), fid])
        return self.factura(yo, fid)

    def por_cobrar(self, facturas):
        pendientes = [f for f in facturas if f.get("cobro") in ("pendiente", "vencida")]
        vencidas = [f for f in pendientes if f["cobro"] == "vencida"]
        suma = lambda xs: fiscal.txt(sum((fiscal.dinero(f["debe"], fiscal.CERO) for f in xs), fiscal.CERO))  # noqa: E731
        return {"n": len(pendientes), "total": suma(pendientes), "vencidas": len(vencidas), "total_vencido": suma(vencidas)}

    # ================= facturas que se repiten =================

    def _cerrojo_de(self, uid):
        with self._cerrojo_cerrojos:
            return self._cerrojos_recurrentes.setdefault(uid, threading.Lock())

    def _recurrente_resumen(self, yo, f):
        d = self._des(yo, f["datos"], "recurrente", {}) or {}
        t = fiscal.totales_a_texto(fiscal.calcular(d.get("lineas", []), d.get("irpf", 0)))
        return {"id": f["id"], "cada": f["cada"], "cada_texto": NOMBRE_CADA[f["cada"]], "proxima": f["proxima"],
                "activa": f["activa"], "cliente": (d.get("cliente") or {}).get("nombre", ""),
                "concepto": rellenar((d.get("lineas") or [{}])[0].get("concepto", ""), fiscal.fecha(f["proxima"])),
                "total": t["total"], "origen": d.get("codigo")}

    def recurrentes(self, yo):
        with self.bd.conexion() as con:
            filas = con.consultar("buscar recurrentes donde usuario_id = ? ordenar proxima mostrar id, cada, proxima, activa, datos",
                                  [yo["id"]])
        return {"recurrentes": [self._recurrente_resumen(yo, f) for f in filas]}

    def _proxima(self, datos, cada, defecto):
        if cada not in CADA:
            raise ErrorApi(400, "Se puede repetir cada mes, cada trimestre o cada año.", "cada")
        if not datos.get("proxima"):
            return defecto
        p = fiscal.fecha(datos["proxima"])
        if not p:
            raise ErrorApi(400, "Esa fecha no es válida.", "proxima")
        if p < hoy():
            raise ErrorApi(400, "La próxima factura no puede ser de una fecha pasada.", "proxima")
        if p > hoy() + timedelta(days=400):
            raise ErrorApi(400, "La próxima factura tiene que ser dentro de un año como mucho.", "proxima")
        return p

    def crear_recurrente(self, yo, datos):
        """A partir de una factura: sus líneas y su cliente se copian en un borrador cada mes, trimestre o año."""
        f = self.factura(yo, int(datos.get("factura_id") or 0))
        if f["tipo"] in ("R1", "R4"):
            raise ErrorApi(400, "Una rectificativa no se repite.")
        cada = datos.get("cada") or "mes"
        base = fiscal.fecha(f["fecha"]) or hoy()
        dia = base.day
        defecto = sumar_periodo(base, cada, dia) if cada in CADA else None
        while defecto and defecto <= hoy():
            defecto = sumar_periodo(defecto, cada, dia)
        proxima = self._proxima(datos, cada, defecto)
        guardar = {k: f.get(k) for k in ("cliente", "lineas", "irpf", "notas", "forma_pago", "exencion")}
        guardar["lineas"] = [{**ln, "concepto": plantilla(ln.get("concepto", ""), base)} for ln in guardar["lineas"] or []]
        guardar.update({"cliente_id": f.get("cliente_id"), "codigo": f.get("codigo"), "dia": proxima.day if datos.get("proxima") else dia})
        with self.bd.conexion("recurrentes") as con:
            if con.valor("buscar recurrentes donde usuario_id = ? mostrar contar()", [yo["id"]]) >= MAX_RECURRENTES:
                raise ErrorApi(400, f"Puedes tener {MAX_RECURRENTES} facturas que se repiten como mucho.")
            rid = con.ejecutar("""insertar en recurrentes { usuario_id: ?, cada: ?, proxima: ?, activa: verdadero, datos: ?,
                                  creado_en: ? } devolver id""",
                               [yo["id"], cada, proxima.isoformat(), self._cif(yo, guardar, "recurrente"), ahora()]).scalar()
            fila = con.una("buscar recurrentes donde id = ? mostrar id, cada, proxima, activa, datos", [rid])
        return self._recurrente_resumen(yo, fila)

    def cambiar_recurrente(self, yo, rid, datos):
        with self.bd.conexion("recurrentes") as con:
            fila = con.una("buscar recurrentes donde id = ? y usuario_id = ? mostrar id, cada, proxima, activa, datos", [rid, yo["id"]])
            if not fila:
                raise ErrorApi(404, "Esa factura que se repite no existe.")
            cada = datos.get("cada") or fila["cada"]
            proxima = self._proxima(datos, cada, fiscal.fecha(fila["proxima"]))
            activa = bool(datos["activa"]) if "activa" in datos else fila["activa"]
            if activa and not fila["activa"] and proxima < hoy():
                # al reanudarla no se recuperan los periodos en pausa: sigue desde hoy
                d = self._des(yo, fila["datos"], "recurrente", {}) or {}
                while proxima < hoy():
                    proxima = sumar_periodo(proxima, cada, d.get("dia", proxima.day))
            con.ejecutar("actualizar recurrentes poner cada = ?, proxima = ?, activa = ? donde id = ?",
                         [cada, proxima.isoformat(), activa, rid])
            fila = con.una("buscar recurrentes donde id = ? mostrar id, cada, proxima, activa, datos", [rid])
        return self._recurrente_resumen(yo, fila)

    def borrar_recurrente(self, yo, rid):
        with self.bd.conexion("recurrentes") as con:
            n = con.ejecutar("borrar de recurrentes donde id = ? y usuario_id = ? devolver id", [rid, yo["id"]]).rows
        if not n:
            raise ErrorApi(404, "Esa factura que se repite no existe.")
        return {"borrada": True}

    def preparar_recurrentes(self, yo):
        """Crea los borradores que tocan (hasta 12 seguidos por serie, si hace tiempo que no se entra).
        Devuelve cuántos ha preparado."""
        cerrojo = self._cerrojo_de(yo["id"])
        if not cerrojo.acquire(blocking=False):
            return 0                           # otra petición ya los está preparando
        try:
            with self.bd.conexion() as con:
                filas = con.consultar("""buscar recurrentes donde usuario_id = ? y activa = verdadero y proxima <= ?
                                         mostrar id, cada, proxima, datos""", [yo["id"], hoy().isoformat()])
            hechas = 0
            for fila in filas:
                d = self._des(yo, fila["datos"], "recurrente", {}) or {}
                proxima = fiscal.fecha(fila["proxima"])
                for _ in range(12):
                    if proxima > hoy():
                        break
                    lineas = [{**ln, "concepto": rellenar(ln.get("concepto", ""), proxima)} for ln in d.get("lineas", [])]
                    datos = {"cliente": d.get("cliente") or {}, "lineas": lineas, "irpf": d.get("irpf", "0"),
                             "notas": rellenar(d.get("notas") or "", proxima), "forma_pago": d.get("forma_pago", ""),
                             "exencion": d.get("exencion", ""), "fecha": proxima.isoformat()}
                    try:
                        if d.get("cliente_id"):
                            self.crear_factura(yo, {**datos, "cliente_id": d["cliente_id"]})
                        else:
                            self.crear_factura(yo, datos)
                    except ErrorApi as err:
                        if err.estado != 404:      # el cliente se ha borrado: va sin enlazar
                            raise
                        self.crear_factura(yo, datos)
                    hechas += 1
                    proxima = sumar_periodo(proxima, fila["cada"], d.get("dia", proxima.day))
                    with self.bd.conexion("recurrentes") as con:
                        con.ejecutar("actualizar recurrentes poner proxima = ? donde id = ?", [proxima.isoformat(), fila["id"]])
            return hechas
        finally:
            cerrojo.release()

    # ================= presupuestos =================

    def _presupuesto_fila(self, con, yo, pid):
        f = con.una("""buscar presupuestos donde id = ? y usuario_id = ?
                       mostrar id, anio, numero, fecha, estado, cliente_id, factura_id, datos""", [pid, yo["id"]])
        if not f:
            raise ErrorApi(404, "Ese presupuesto no existe.")
        return f

    def _presupuesto_resumen(self, yo, f):
        d = self._des(yo, f["datos"], "presupuesto", {}) or {}
        t = d.get("totales") or {}
        valido = fiscal.fecha(d.get("vencimiento"))
        return {"id": f["id"], "codigo": codigo_presupuesto(f["anio"], f["numero"]), "estado": f["estado"], "fecha": f["fecha"],
                "cliente": d.get("cliente") or {}, "cliente_id": f["cliente_id"], "factura_id": f["factura_id"],
                "total": t.get("total", "0.00"), "concepto": (d.get("lineas") or [{}])[0].get("concepto", ""),
                "vencimiento": d.get("vencimiento", ""), "caducado": bool(f["estado"] == "abierto" and valido and valido < hoy()),
                "enviado": d.get("enviado")}

    def presupuestos(self, yo):
        with self.bd.conexion() as con:
            filas = con.consultar("""buscar presupuestos donde usuario_id = ? ordenar fecha desc, numero desc
                                     mostrar id, anio, numero, fecha, estado, cliente_id, factura_id, datos""", [yo["id"]])
        return {"presupuestos": [self._presupuesto_resumen(yo, f) for f in filas]}

    def presupuesto(self, yo, pid):
        with self.bd.conexion() as con:
            f = self._presupuesto_fila(con, yo, pid)
        d = self._des(yo, f["datos"], "presupuesto", {}) or {}
        return {**d, **self._presupuesto_resumen(yo, f), "documento": "presupuesto"}

    def crear_presupuesto(self, yo, datos):
        perfil = yo["perfil"]
        f = fiscal.fecha(datos.get("fecha")) or hoy()
        base = {"cliente": {}, "lineas": [], "irpf": perfil.get("irpf", "0"), "notas": "",
                "forma_pago": perfil.get("forma_pago", ""), "exencion": "",
                "vencimiento": (f + timedelta(days=DIAS_VALIDEZ)).isoformat()}
        cliente_id = datos.get("cliente_id") or None
        with self.bd.conexion("presupuestos") as con:
            if con.valor("buscar presupuestos donde usuario_id = ? mostrar contar()", [yo["id"]]) >= MAX_PRESUPUESTOS:
                raise ErrorApi(400, f"Has llegado a {MAX_PRESUPUESTOS} presupuestos.")
            if cliente_id:
                fila = con.una("buscar clientes donde id = ? y usuario_id = ? mostrar datos", [cliente_id, yo["id"]])
                if not fila:
                    raise ErrorApi(404, "Ese cliente no existe.")
                if "cliente" not in datos:
                    datos = {**datos, "cliente": self._des(yo, fila["datos"], "cliente", {})}
            d = self._datos_factura(yo, datos, base)
            with con.transaccion():
                ultimo = con.valor("buscar presupuestos donde usuario_id = ? y anio = ? mostrar maximo(numero)", [yo["id"], f.year])
                pid = con.ejecutar(
                    """insertar en presupuestos { usuario_id: ?, anio: ?, numero: ?, fecha: ?, estado: "abierto", cliente_id: ?,
                       datos: ?, creado_en: ?, cambiado_en: ? } devolver id""",
                    [yo["id"], f.year, (ultimo or 0) + 1, f.isoformat(), cliente_id, self._cif(yo, d, "presupuesto"),
                     ahora(), ahora()]).scalar()
        return self.presupuesto(yo, pid)

    def cambiar_presupuesto(self, yo, pid, datos):
        with self.bd.conexion("presupuestos") as con:
            f = self._presupuesto_fila(con, yo, pid)
            estado = f["estado"]
            if "estado" in datos:
                if datos["estado"] not in ("abierto", "rechazado"):
                    raise ErrorApi(400, "Para aceptarlo, conviértelo en factura.")
                if f["estado"] == "aceptado":
                    raise ErrorApi(409, "Ese presupuesto ya está aceptado y facturado.")
                estado = datos["estado"]
            cambia_contenido = any(k in datos for k in ("cliente", "lineas", "irpf", "notas", "forma_pago", "exencion",
                                                         "vencimiento", "fecha", "cliente_id"))
            if cambia_contenido and f["estado"] == "aceptado":
                raise ErrorApi(409, "Ese presupuesto ya está aceptado: cambia la factura que salió de él.")
            previo = self._des(yo, f["datos"], "presupuesto", {}) or {}
            cliente_id = f["cliente_id"]
            if "cliente_id" in datos:
                cliente_id = datos["cliente_id"] or None
                if cliente_id:
                    fila = con.una("buscar clientes donde id = ? y usuario_id = ? mostrar datos", [cliente_id, yo["id"]])
                    if not fila:
                        raise ErrorApi(404, "Ese cliente no existe.")
                    if "cliente" not in datos:
                        datos = {**datos, "cliente": self._des(yo, fila["datos"], "cliente", {})}
            fecha = fiscal.fecha(datos["fecha"]) if datos.get("fecha") else fiscal.fecha(f["fecha"])
            if not fecha:
                raise ErrorApi(400, "Esa fecha no es válida.", "fecha")
            d = self._datos_factura(yo, datos, previo)
            con.ejecutar("""actualizar presupuestos poner fecha = ?, estado = ?, cliente_id = ?, datos = ?, cambiado_en = ?
                            donde id = ?""", [fecha.isoformat(), estado, cliente_id, self._cif(yo, d, "presupuesto"), ahora(), pid])
        return self.presupuesto(yo, pid)

    def borrar_presupuesto(self, yo, pid):
        with self.bd.conexion("presupuestos") as con:
            self._presupuesto_fila(con, yo, pid)
            con.ejecutar("borrar de presupuestos donde id = ?", [pid])
        return {"borrado": True}

    def facturar_presupuesto(self, yo, pid):
        """El cliente dice que sí: un borrador de factura con las mismas líneas, y el presupuesto queda aceptado."""
        p = self.presupuesto(yo, pid)
        if p["estado"] == "aceptado" and p.get("factura_id"):
            raise ErrorApi(409, "Ese presupuesto ya se convirtió en factura.")
        notas = "\n".join(x for x in (p.get("notas") or "", f"Según el presupuesto {p['codigo']}.") if x)
        datos = {k: p.get(k) for k in ("cliente", "lineas", "irpf", "forma_pago", "exencion")}
        datos["notas"] = notas[:1000]
        if p.get("cliente_id"):
            datos["cliente_id"] = p["cliente_id"]
        f = self.crear_factura(yo, datos)
        with self.bd.conexion("presupuestos") as con:
            con.ejecutar('actualizar presupuestos poner estado = "aceptado", factura_id = ?, cambiado_en = ? donde id = ?',
                         [f["id"], ahora(), pid])
        return {"factura": f, "presupuesto": self.presupuesto(yo, pid)}

    def pdf_presupuesto(self, yo, pid):
        p = self.presupuesto(yo, pid)
        return p["codigo"], pdf.factura({**p, "estado": "presupuesto"}, yo["perfil"], yo["perfil"].get("color"))

    # ================= correo (el SMTP de cada cuenta) =================

    def _smtp(self, yo):
        with self.bd.conexion() as con:
            texto = con.valor("buscar usuarios donde id = ? mostrar correo_envio", [yo["id"]])
        return self._des(yo, texto, "smtp", {}) or {}

    def correo(self, yo):
        s = self._smtp(yo)
        return {"configurado": bool(s.get("host")), "host": s.get("host", ""), "puerto": s.get("puerto", 587),
                "usuario": s.get("usuario", ""), "seguridad": s.get("seguridad", "starttls"),
                "remitente": s.get("remitente", ""), "tiene_contrasena": bool(s.get("contrasena"))}

    def cambiar_correo(self, yo, datos):
        s = self._smtp(yo)
        if datos.get("borrar"):
            s = {}
        else:
            host = str(datos.get("host") or "").strip().lower()[:120]
            if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", host):
                raise ErrorApi(400, "Escribe el servidor de salida, por ejemplo smtp.gmail.com.", "host")
            try:
                puerto = int(datos.get("puerto") or 587)
            except (TypeError, ValueError):
                puerto = 0
            if puerto not in PUERTOS_SMTP and not self.correo_privado:
                raise ErrorApi(400, "El puerto puede ser 587, 465, 25 o 2525.", "puerto")
            # sin cifrar, solo en las pruebas (un SMTP local): la contraseña no viaja nunca en claro
            seguras = ("ssl", "starttls", "ninguna") if self.correo_privado else ("ssl", "starttls")
            seguridad = datos.get("seguridad") if datos.get("seguridad") in seguras else ("ssl" if puerto == 465 else "starttls")
            usuario = str(datos.get("usuario") or "").strip()[:120]
            remitente = str(datos.get("remitente") or usuario).strip()[:120]
            if not CORREO.match(remitente):
                raise ErrorApi(400, "El remitente tiene que ser una dirección de correo.", "remitente")
            s = {"host": host, "puerto": puerto, "seguridad": seguridad, "usuario": usuario, "remitente": remitente,
                 # la contraseña solo cambia si se escribe una nueva: el navegador nunca la recibe
                 "contrasena": str(datos["contrasena"])[:200] if datos.get("contrasena") else s.get("contrasena", "")}
        with self.bd.conexion("correo") as con:
            con.ejecutar("actualizar usuarios poner correo_envio = ? donde id = ?",
                         [self._cif(yo, s, "smtp") if s else None, yo["id"]])
        return self.correo(yo)

    def _comprobar_destino(self, host, puerto):
        """Solo servidores de correo de internet: nada de la red interna del servidor."""
        try:
            direcciones = {i[4][0] for i in socket.getaddrinfo(host, puerto, type=socket.SOCK_STREAM)}
        except (socket.gaierror, UnicodeError):
            raise ErrorApi(400, f"No encuentro el servidor «{host}». Revisa el nombre.", "host") from None
        if not self.correo_privado:
            for ip in direcciones:
                if not ipaddress.ip_address(ip.split("%")[0]).is_global:
                    raise ErrorApi(400, "Ese servidor de correo no está en internet.", "host")

    def _enviar(self, yo, para, asunto, texto, adjunto=None):
        s = self._smtp(yo)
        if not s.get("host"):
            raise ErrorApi(400, "Configura antes el correo de salida en Ajustes.")
        if not self.limite_correos.permitir(f"u{yo['id']}"):
            raise ErrorApi(429, "Has enviado muchos correos seguidos. Espera un rato.")
        self._comprobar_destino(s["host"], s["puerto"])
        m = EmailMessage()
        nombre = yo["perfil"].get("nombre") or yo.get("nombre") or ""
        m["From"] = formataddr((nombre, s["remitente"])) if nombre else s["remitente"]
        m["To"] = ", ".join(para)
        if yo["perfil"].get("correo") and CORREO.match(yo["perfil"]["correo"]) and yo["perfil"]["correo"] != s["remitente"]:
            m["Reply-To"] = yo["perfil"]["correo"]
        m["Subject"] = asunto
        m["Message-ID"] = make_msgid(domain=s["remitente"].split("@")[1])
        m.set_content(texto)
        if adjunto:
            m.add_attachment(adjunto[1], maintype="application", subtype="pdf", filename=adjunto[0])
        contexto = ssl.create_default_context()
        try:
            if s["seguridad"] == "ssl":
                servidor = smtplib.SMTP_SSL(s["host"], s["puerto"], timeout=20, context=contexto)
            else:
                servidor = smtplib.SMTP(s["host"], s["puerto"], timeout=20)
            with servidor:
                if s["seguridad"] == "starttls":
                    servidor.starttls(context=contexto)
                if s.get("usuario"):
                    servidor.login(s["usuario"], s.get("contrasena", ""))
                servidor.send_message(m)
        except smtplib.SMTPAuthenticationError:
            raise ErrorApi(400, "El servidor de correo no acepta ese usuario o contraseña. En Gmail o Outlook hace falta "
                                "una contraseña de aplicación.") from None
        except smtplib.SMTPRecipientsRefused:
            raise ErrorApi(400, "El servidor de correo ha rechazado la dirección de destino.") from None
        except smtplib.SMTPNotSupportedError:
            raise ErrorApi(400, "Ese servidor no admite STARTTLS: prueba con SSL en el puerto 465.") from None
        except ssl.SSLError:
            raise ErrorApi(400, "No se ha podido abrir una conexión cifrada con el servidor de correo: revisa el puerto "
                                "y la seguridad (587 con STARTTLS o 465 con SSL).") from None
        except (smtplib.SMTPException, OSError):
            raise ErrorApi(400, "No se ha podido enviar: el servidor de correo no responde o no deja enviar.") from None

    @staticmethod
    def _destinatarios(texto):
        para = [x.strip() for x in re.split(r"[,;]", str(texto or "")) if x.strip()]
        if not para:
            raise ErrorApi(400, "¿A qué dirección lo envío?", "para")
        if len(para) > 3:
            raise ErrorApi(400, "Se puede enviar a 3 direcciones como mucho.", "para")
        for x in para:
            if not CORREO.match(x):
                raise ErrorApi(400, f"«{x[:60]}» no parece una dirección de correo.", "para")
        return para

    @staticmethod
    def _texto_correo(datos, defecto_asunto):
        asunto = re.sub(r"[\r\n]+", " ", str(datos.get("asunto") or defecto_asunto)).strip()[:160]
        mensaje = str(datos.get("mensaje") or "").strip()[:4000]
        return asunto, mensaje

    def probar_correo(self, yo):
        destino = yo["perfil"].get("correo") if CORREO.match(yo["perfil"].get("correo") or "") else yo["correo"]
        self._enviar(yo, [destino], "Prueba de sfactura",
                     "Si lees esto, sfactura ya puede enviar tus facturas y presupuestos desde tu correo.")
        return {"enviado": True, "para": destino}

    def enviar_factura(self, yo, fid, datos):
        f = self.factura(yo, fid)
        if f["estado"] != "emitida":
            raise ErrorApi(400, "Emítela antes de enviarla: un borrador no es una factura.")
        para = self._destinatarios(datos.get("para"))
        asunto, mensaje = self._texto_correo(datos, f"Factura {f['codigo']}")
        codigo, contenido = self.pdf_factura(yo, fid)
        self._enviar(yo, para, asunto, mensaje or f"Te adjunto la factura {codigo}.", (f"factura-{codigo}.pdf", contenido))
        envio = {"para": para, "en": ahora()}
        with self.bd.conexion("correo") as con:
            con.ejecutar("actualizar facturas poner enviada_en = ?, envio = ? donde id = ?",
                         [ahora(), self._cif(yo, envio, "envio"), fid])
        return self.factura(yo, fid)

    def enviar_presupuesto(self, yo, pid, datos):
        para = self._destinatarios(datos.get("para"))
        codigo, contenido = self.pdf_presupuesto(yo, pid)
        asunto, mensaje = self._texto_correo(datos, f"Presupuesto {codigo}")
        self._enviar(yo, para, asunto, mensaje or f"Te adjunto el presupuesto {codigo}.", (f"presupuesto-{codigo}.pdf", contenido))
        with self.bd.conexion("presupuestos") as con:
            f = self._presupuesto_fila(con, yo, pid)
            d = self._des(yo, f["datos"], "presupuesto", {}) or {}
            d["enviado"] = {"para": para, "en": ahora()}
            con.ejecutar("actualizar presupuestos poner datos = ? donde id = ?", [self._cif(yo, d, "presupuesto"), pid])
        return self.presupuesto(yo, pid)

