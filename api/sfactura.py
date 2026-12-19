"""La lógica de sfactura (sin HTTP): cuentas cifradas, perfil fiscal, clientes, gastos leídos con IA,
facturas con numeración correlativa y registro VeriFactu, y el resumen del trimestre."""

import os
import re
import shutil
import threading
import unicodedata
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import cifrado, extraer, fiscal, frase, lectura, modelos, pdf, seguridad, trimestre, verifactu, xlsx
from .extras import Extras
from .cifrado import ClaveIncorrecta
from .comun import ZONA, Desconectado, ErrorApi, Limitador, Turno, ahora, hoy

DURACION_SESION = timedelta(days=30)
CORREO = re.compile(r"^[^@\s]{1,64}@[^@\s.]+(\.[^@\s.]+)+$")
MAX_GASTOS = 5000
MAX_FACTURAS = 5000
MAX_CLIENTES = 1000
MAX_ESPACIO = 400 * 1024 * 1024       # archivos por cuenta
MAX_LINEAS = 60
CAMPOS_PERFIL = {"nombre": 120, "nif": 20, "direccion": 160, "cp": 10, "ciudad": 80, "provincia": 80, "pais": 60,
                 "correo": 120, "telefono": 30, "iban": 40, "pie": 400, "serie": 6, "forma_pago": 120}
CAMPOS_CLIENTE = {"nombre": 120, "nif": 20, "direccion": 160, "cp": 10, "ciudad": 80, "provincia": 80, "pais": 60,
                  "correo": 120}
COLORES = ("#1d6f6a", "#2f4f8f", "#7a3b69", "#9a5b1e", "#2b2b2b", "#4d7c3a")
EXENCION = "Operación exenta de IVA (art. 20 de la Ley 37/1992)"


def normalizar_correo(texto):
    return unicodedata.normalize("NFC", str(texto or "")).strip().lower()


def entero(valor, nombre="El número"):
    try:
        return int(valor)
    except (TypeError, ValueError):
        raise ErrorApi(400, f"{nombre} no es válido.") from None


def _texto(valor, largo):
    return re.sub(r"[ \t]+", " ", str(valor or "")).strip()[:largo]


def codigo_factura(serie, anio, numero):
    return f"{serie}{anio}-{numero:04d}"


class Sfactura(Extras):
    def __init__(self, bd, dir_datos, iteraciones=None):
        self.bd = bd
        self.dir_archivos = Path(dir_datos).resolve() / "archivos"
        self.dir_archivos.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir_archivos, 0o700)
        self.iteraciones = iteraciones
        self.registro = True
        self.turno = Turno()
        self.limite_acceso = Limitador(10, 600)
        self.limite_registro = Limitador(5, 3600)
        self.limite_rescate = Limitador(5, 3600)
        self.limite_lecturas = Limitador(60, 3600)
        self.limite_frases = Limitador(40, 3600)
        self.limite_subidas = Limitador(120, 3600)
        self._leyendo = set()
        self._cerrojo_leyendo = threading.Lock()
        self._cerrojo_emitir = threading.Lock()
        self._preparar_extras()
        with self.bd.conexion("arranque") as con:
            # lo que se estaba leyendo cuando se paró el servidor vuelve a la cola
            con.ejecutar('actualizar gastos poner estado = "pendiente" donde estado = "leyendo"')

    # ================= cifrado =================

    @staticmethod
    def _cif(yo, valor, sitio):
        return cifrado.cifrar_json(yo["_clave"], valor, f"{sitio}:{yo['id']}")

    @staticmethod
    def _des(yo, texto, sitio, defecto=None):
        if not texto:
            return defecto
        try:
            return cifrado.descifrar_json(yo["_clave"], texto, f"{sitio}:{yo['id']}")
        except ClaveIncorrecta:
            return defecto

    def _ruta(self, uid, nombre):
        carpeta = self.dir_archivos / str(int(uid))
        carpeta.mkdir(mode=0o700, exist_ok=True)
        return carpeta / nombre

    def _guardar_fichero(self, yo, nombre, datos):
        nonce = os.urandom(12)
        cifrado_ = nonce + AESGCM(yo["_clave"]).encrypt(nonce, datos, f"fichero:{yo['id']}:{nombre}".encode())
        ruta = self._ruta(yo["id"], nombre)
        temporal = ruta.with_suffix(".tmp")
        temporal.write_bytes(cifrado_)
        os.replace(temporal, ruta)

    def _leer_fichero(self, yo, nombre):
        ruta = self._ruta(yo["id"], nombre)
        try:
            crudo = ruta.read_bytes()
            return AESGCM(yo["_clave"]).decrypt(crudo[:12], crudo[12:], f"fichero:{yo['id']}:{nombre}".encode())
        except (OSError, InvalidTag, ValueError):
            raise ErrorApi(404, "Ese archivo ya no está.") from None

    def _borrar_ficheros(self, uid, aid):
        carpeta = self.dir_archivos / str(int(uid))
        for f in carpeta.glob(f"{int(aid)}.*"):
            f.unlink(missing_ok=True)

    # ================= cuentas =================

    @staticmethod
    def _lugar(correo, uso):
        return f"usuario:{correo}:{uso}"

    def usuario_de(self, token):
        """La persona de la sesión, con su clave de datos abierta en `_clave` (nunca sale de aquí)."""
        if not token:
            return None
        with self.bd.conexion() as con:
            fila = con.una(
                """buscar sesiones como s unir usuarios como u en u.id = s.usuario_id
                   donde s.token_hash = ? y s.expira_en > ?
                   mostrar u.id como id, u.correo como correo, u.nombre como nombre, u.perfil como perfil,
                           s.clave como clave""",
                [seguridad.huella_token(token), ahora()])
        if not fila:
            return None
        try:
            clave = cifrado.abrir_con_token(fila.pop("clave"), token, fila["id"])
        except ClaveIncorrecta:
            return None
        fila["_clave"] = clave
        fila["perfil"] = self._des(fila, fila["perfil"], "perfil", {}) or {}
        return fila

    @staticmethod
    def publico(yo):
        return {k: v for k, v in yo.items() if not k.startswith("_")} if yo else None

    def _abrir_sesion(self, con, uid, clave):
        token = seguridad.nuevo_token()
        limite = (datetime.now(ZONA) + DURACION_SESION).strftime("%Y-%m-%d %H:%M:%S")
        con.ejecutar("borrar de sesiones donde expira_en < ?", [ahora()])
        con.ejecutar("insertar en sesiones { token_hash: ?, usuario_id: ?, clave: ?, expira_en: ? }",
                     [seguridad.huella_token(token), uid, cifrado.envolver_con_token(clave, token, uid), limite])
        con.ejecutar("actualizar usuarios poner ultimo_acceso = ? donde id = ?", [ahora(), uid])
        return token

    @staticmethod
    def _comprobar_contrasena_nueva(contrasena, campo="contrasena"):
        if len(contrasena) < 8:
            raise ErrorApi(400, "La contraseña necesita 8 caracteres como mínimo.", campo)
        if len(contrasena) > 200:
            raise ErrorApi(400, "La contraseña es demasiado larga.", campo)

    def registrar(self, datos):
        """Devuelve (token, clave de recuperación). La clave de recuperación solo se ve esta vez."""
        if not self.registro:
            raise ErrorApi(403, "Ahora mismo no se pueden crear cuentas nuevas.")
        correo = normalizar_correo(datos.get("correo"))
        nombre = re.sub(r"\s+", " ", str(datos.get("nombre") or "")).strip()
        contrasena = str(datos.get("contrasena") or "")
        if not nombre:
            raise ErrorApi(400, "Dime cómo te llamas.", "nombre")
        if len(nombre) > 80:
            raise ErrorApi(400, "El nombre es demasiado largo (80 caracteres como mucho).", "nombre")
        if len(correo) > 120 or not CORREO.match(correo):
            raise ErrorApi(400, "Ese correo no parece válido: falta la @ o el dominio.", "correo")
        self._comprobar_contrasena_nueva(contrasena)
        clave = cifrado.nueva_clave()
        rescate = cifrado.nueva_clave_rescate()
        resumen = seguridad.cifrar_contrasena(contrasena, self.iteraciones)
        envuelta = cifrado.envolver_con_secreto(clave, contrasena, self._lugar(correo, "contrasena"), self.iteraciones)
        envuelta_rescate = cifrado.envolver_con_secreto(clave, rescate, self._lugar(correo, "rescate"), self.iteraciones)
        with self.bd.conexion("registro") as con:
            with con.transaccion():
                if con.una("buscar usuarios donde correo = ? mostrar id", [correo]):
                    raise ErrorApi(409, "Ya hay una cuenta con ese correo. Entra con tu contraseña.", "correo")
                uid = con.ejecutar(
                    """insertar en usuarios { correo: ?, nombre: ?, hash_contrasena: ?, clave_contrasena: ?,
                       clave_rescate: ?, creado_en: ? } devolver id""",
                    [correo, nombre, resumen, envuelta, envuelta_rescate, ahora()]).scalar()
                perfil = {"nombre": nombre, "correo": correo, "iva": "21", "irpf": "15", "serie": "",
                          "color": COLORES[0], "vence_dias": 30, "forma_pago": "Transferencia bancaria"}
                con.ejecutar("actualizar usuarios poner perfil = ? donde id = ?",
                             [cifrado.cifrar_json(clave, perfil, f"perfil:{uid}"), uid])
                return self._abrir_sesion(con, uid, clave), rescate

    def entrar(self, datos):
        correo = normalizar_correo(datos.get("correo"))
        contrasena = str(datos.get("contrasena") or "")
        with self.bd.conexion("acceso") as con:
            fila = con.una("buscar usuarios donde correo = ? mostrar id, hash_contrasena, clave_contrasena", [correo])
            ok = seguridad.comprobar_contrasena(contrasena, fila["hash_contrasena"] if fila else seguridad.hash_senuelo())
            if not fila or not ok:
                raise ErrorApi(401, "El correo o la contraseña no coinciden.")
            try:
                clave = cifrado.abrir_con_secreto(fila["clave_contrasena"], contrasena, self._lugar(correo, "contrasena"))
            except ClaveIncorrecta:
                raise ErrorApi(500, "No se ha podido abrir tu cuenta. No se ha cambiado nada.") from None
            with con.transaccion():
                return self._abrir_sesion(con, fila["id"], clave)

    def recuperar(self, datos):
        """Contraseña olvidada: con la clave de recuperación se pone una nueva y se cierran las demás sesiones."""
        correo = normalizar_correo(datos.get("correo"))
        rescate = cifrado.normalizar_rescate(datos.get("rescate"))
        nueva = str(datos.get("nueva") or "")
        self._comprobar_contrasena_nueva(nueva, "nueva")
        with self.bd.conexion("recuperar") as con:
            fila = con.una("buscar usuarios donde correo = ? mostrar id, clave_rescate", [correo])
            try:
                if not fila:
                    raise ClaveIncorrecta()
                clave = cifrado.abrir_con_secreto(fila["clave_rescate"], rescate, self._lugar(correo, "rescate"))
            except ClaveIncorrecta:
                raise ErrorApi(401, "El correo o la clave de recuperación no coinciden.", "rescate") from None
            with con.transaccion():
                con.ejecutar("actualizar usuarios poner hash_contrasena = ?, clave_contrasena = ? donde id = ?",
                             [seguridad.cifrar_contrasena(nueva, self.iteraciones),
                              cifrado.envolver_con_secreto(clave, nueva, self._lugar(correo, "contrasena"), self.iteraciones),
                              fila["id"]])
                con.ejecutar("borrar de sesiones donde usuario_id = ?", [fila["id"]])
                return self._abrir_sesion(con, fila["id"], clave)

    def salir(self, token):
        if token:
            with self.bd.conexion() as con:
                con.ejecutar("borrar de sesiones donde token_hash = ?", [seguridad.huella_token(token)])

    def _comprobar(self, con, yo, contrasena, campo="contrasena", mensaje="La contraseña no es correcta."):
        resumen = con.valor("buscar usuarios donde id = ? mostrar hash_contrasena", [yo["id"]])
        if not seguridad.comprobar_contrasena(str(contrasena or ""), resumen):
            raise ErrorApi(401, mensaje, campo)

    def cambiar_cuenta(self, yo, datos, token=None):
        resultado = {"ok": True}
        with self.bd.conexion("cuenta") as con:
            if "nombre" in datos:
                nombre = re.sub(r"\s+", " ", str(datos.get("nombre") or "")).strip()
                if not nombre or len(nombre) > 80:
                    raise ErrorApi(400, "El nombre lleva de 1 a 80 caracteres.", "nombre")
                con.ejecutar("actualizar usuarios poner nombre = ? donde id = ?", [nombre, yo["id"]])
            if datos.get("nueva"):
                self._comprobar(con, yo, datos.get("actual"), "actual", "La contraseña actual no es correcta.")
                nueva = str(datos["nueva"])
                self._comprobar_contrasena_nueva(nueva, "nueva")
                with con.transaccion():
                    con.ejecutar("actualizar usuarios poner hash_contrasena = ?, clave_contrasena = ? donde id = ?",
                                 [seguridad.cifrar_contrasena(nueva, self.iteraciones),
                                  cifrado.envolver_con_secreto(yo["_clave"], nueva, self._lugar(yo["correo"], "contrasena"),
                                                               self.iteraciones), yo["id"]])
                    con.ejecutar("borrar de sesiones donde usuario_id = ? y token_hash != ?",
                                 [yo["id"], seguridad.huella_token(token or "")])
            if datos.get("rescate_nueva"):
                self._comprobar(con, yo, datos.get("actual"), "actual", "La contraseña actual no es correcta.")
                rescate = cifrado.nueva_clave_rescate()
                con.ejecutar("actualizar usuarios poner clave_rescate = ? donde id = ?",
                             [cifrado.envolver_con_secreto(yo["_clave"], rescate, self._lugar(yo["correo"], "rescate"),
                                                           self.iteraciones), yo["id"]])
                resultado["rescate"] = rescate
        return resultado

    def borrar_cuenta(self, yo, datos):
        with self.bd.conexion("baja") as con:
            self._comprobar(con, yo, datos.get("contrasena"), mensaje="La contraseña no es correcta: no se ha borrado nada.")
            with con.transaccion():
                con.ejecutar("borrar de usuarios donde id = ?", [yo["id"]])
        shutil.rmtree(self.dir_archivos / str(int(yo["id"])), ignore_errors=True)
        return {"borrada": True}

    # ================= perfil =================

    def cambiar_perfil(self, yo, datos):
        perfil = dict(yo["perfil"])
        for campo, largo in CAMPOS_PERFIL.items():
            if campo in datos:
                perfil[campo] = _texto(datos[campo], largo) if campo != "pie" else str(datos[campo] or "").strip()[:largo]
        if "nif" in datos:
            perfil["nif"] = fiscal.limpiar_nif(perfil["nif"])
            if perfil["nif"] and not fiscal.nif_valido(perfil["nif"]):
                raise ErrorApi(400, "Ese NIF no es válido: revisa la letra o el dígito de control.", "nif")
        if "iban" in datos:
            iban = re.sub(r"\s", "", perfil["iban"]).upper()
            if iban and not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", iban):
                raise ErrorApi(400, "Ese IBAN no parece válido.", "iban")
            if iban and not self._iban_valido(iban):
                raise ErrorApi(400, "Ese IBAN no es válido: algún número está mal.", "iban")
            perfil["iban"] = " ".join(iban[i:i + 4] for i in range(0, len(iban), 4))
        if "serie" in datos:
            perfil["serie"] = re.sub(r"[^A-Z0-9]", "", perfil["serie"].upper())[:6]
            if perfil["serie"] == "R":
                raise ErrorApi(400, "La serie «R» es la de las rectificativas: elige otra.", "serie")
        if "iva" in datos:
            iva = fiscal.numero(datos["iva"])
            if iva is None or int(iva) not in fiscal.TIPOS_IVA:
                raise ErrorApi(400, "El IVA puede ser 21, 10, 4 o 0 %.", "iva")
            perfil["iva"] = str(int(iva))
        if "irpf" in datos:
            irpf = fiscal.numero(datos["irpf"])
            if irpf is None or not 0 <= irpf <= 50:
                raise ErrorApi(400, "La retención va de 0 a 50 %.", "irpf")
            perfil["irpf"] = format(irpf.normalize(), "f")
        if "vence_dias" in datos:
            perfil["vence_dias"] = max(0, min(365, entero(datos["vence_dias"] or 0, "El plazo de pago")))
        if "color" in datos:
            perfil["color"] = datos["color"] if datos["color"] in COLORES else COLORES[0]
        with self.bd.conexion("perfil") as con:
            con.ejecutar("actualizar usuarios poner perfil = ? donde id = ?", [self._cif(yo, perfil, "perfil"), yo["id"]])
        yo["perfil"] = perfil
        return {"perfil": perfil, "completo": self.perfil_completo(perfil)}

    @staticmethod
    def _iban_valido(iban):
        mover = iban[4:] + iban[:4]
        numero = "".join(str(int(c, 36)) for c in mover)
        return int(numero) % 97 == 1

    @staticmethod
    def perfil_completo(perfil):
        faltan = [c for c in ("nombre", "nif", "direccion", "cp", "ciudad") if not perfil.get(c)]
        return {"ok": not faltan, "faltan": faltan}

    # ================= clientes =================

    def _cliente_limpio(self, datos):
        c = {k: _texto(datos.get(k), largo) for k, largo in CAMPOS_CLIENTE.items()}
        if not c["nombre"]:
            raise ErrorApi(400, "El cliente necesita un nombre.", "nombre")
        c["nif"] = fiscal.limpiar_nif(c["nif"])
        if c["nif"] and not fiscal.nif_valido(c["nif"]) and not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{4,14}", c["nif"]):
            raise ErrorApi(400, "Ese NIF no es válido: revisa la letra o el dígito de control.", "nif")
        if c["correo"] and not CORREO.match(c["correo"]):
            raise ErrorApi(400, "Ese correo no parece válido.", "correo")
        return c

    def _clientes(self, con, yo):
        filas = con.consultar("buscar clientes donde usuario_id = ? mostrar id, datos, usado_en ordenar usado_en desc nulos ultimo",
                              [yo["id"]])
        salida = []
        for f in filas:
            d = self._des(yo, f["datos"], "cliente")
            if d:
                salida.append({"id": f["id"], **d, "usado_en": f["usado_en"]})
        return salida

    def clientes(self, yo):
        with self.bd.conexion() as con:
            return {"clientes": self._clientes(con, yo)}

    def crear_cliente(self, yo, datos, con=None):
        c = self._cliente_limpio(datos)
        if con is None:
            with self.bd.conexion("clientes") as con_:
                return self.crear_cliente(yo, datos, con_)
        if con.valor("buscar clientes donde usuario_id = ? mostrar contar()", [yo["id"]]) >= MAX_CLIENTES:
            raise ErrorApi(400, f"Has llegado a {MAX_CLIENTES} clientes.")
        cid = con.ejecutar("insertar en clientes { usuario_id: ?, datos: ?, creado_en: ?, usado_en: ? } devolver id",
                           [yo["id"], self._cif(yo, c, "cliente"), ahora(), ahora()]).scalar()
        return {"id": cid, **c}

    def cambiar_cliente(self, yo, cid, datos):
        c = self._cliente_limpio(datos)
        with self.bd.conexion("clientes") as con:
            if not con.una("buscar clientes donde id = ? y usuario_id = ? mostrar id", [cid, yo["id"]]):
                raise ErrorApi(404, "Ese cliente no existe.")
            con.ejecutar("actualizar clientes poner datos = ? donde id = ?", [self._cif(yo, c, "cliente"), cid])
        return {"id": cid, **c}

    def borrar_cliente(self, yo, cid):
        with self.bd.conexion("clientes") as con:
            n = con.ejecutar("borrar de clientes donde id = ? y usuario_id = ? devolver id", [cid, yo["id"]]).rows
        if not n:
            raise ErrorApi(404, "Ese cliente no existe.")
        return {"borrado": True}

    # ================= archivos =================

    def _espacio(self, con, yo):
        return con.valor("buscar archivos donde usuario_id = ? mostrar sumar(bytes)", [yo["id"]]) or 0

    def vista(self, yo, aid, pagina):
        with self.bd.conexion() as con:
            fila = con.una("buscar archivos donde id = ? y usuario_id = ? mostrar paginas", [aid, yo["id"]])
        if not fila or not 0 <= pagina < (fila["paginas"] or 1):
            raise ErrorApi(404, "Esa página no existe.")
        return self._leer_fichero(yo, f"{aid}.v{pagina}")

    def original(self, yo, aid):
        with self.bd.conexion() as con:
            fila = con.una("buscar archivos donde id = ? y usuario_id = ? mostrar nombre, tipo", [aid, yo["id"]])
        if not fila:
            raise ErrorApi(404, "Ese archivo no existe.")
        nombre = cifrado.descifrar_texto(yo["_clave"], fila["nombre"], f"nombre:{yo['id']}")
        return nombre, fila["tipo"], self._leer_fichero(yo, f"{aid}.orig")

    # ================= gastos =================

    def _gasto_resumen(self, yo, f):
        d = self._des(yo, f["datos"], "gasto", {}) or {}
        datos = d.get("datos") or {}
        return {"id": f["id"], "estado": f["estado"], "fecha": f["fecha"], "archivo": f["archivo_id"],
                "proveedor": datos.get("proveedor", ""), "nif": datos.get("nif", ""), "numero": datos.get("numero", ""),
                "concepto": datos.get("concepto", ""), "categoria": datos.get("categoria", "otros"),
                "total": datos.get("total", ""), "bases": datos.get("bases", []), "irpf": datos.get("irpf", "0.00"),
                "revisar": d.get("revisar", []), "nombre": d.get("nombre", ""), "error": d.get("error"),
                "deducible": datos.get("deducible", 100), "deducir_iva": datos.get("deducir_iva", True),
                "creado_en": f["creado_en"]}

    def gastos(self, yo):
        with self.bd.conexion() as con:
            filas = con.consultar("""buscar gastos donde usuario_id = ? ordenar fecha desc nulos primero, id desc
                                     mostrar id, estado, fecha, archivo_id, datos, creado_en""", [yo["id"]])
        return {"gastos": [self._gasto_resumen(yo, f) for f in filas]}

    def _gasto_fila(self, con, yo, gid):
        f = con.una("buscar gastos donde id = ? y usuario_id = ? mostrar id, estado, fecha, archivo_id, datos, creado_en",
                    [gid, yo["id"]])
        if not f:
            raise ErrorApi(404, "Ese gasto no existe.")
        return f

    def gasto(self, yo, gid):
        with self.bd.conexion() as con:
            f = self._gasto_fila(con, yo, gid)
            arch = con.una("buscar archivos donde id = ? mostrar id, paginas, tipo, lectura, nombre",
                           [f["archivo_id"]]) if f["archivo_id"] else None
        g = self._gasto_resumen(yo, f)
        d = self._des(yo, f["datos"], "gasto", {}) or {}
        g["cajas"] = d.get("cajas", {})
        g["cuadra"] = d.get("cuadra")
        g["sin_ia"] = d.get("sin_ia", False)
        g["rapido"] = d.get("rapido", False)
        g["recordado"] = d.get("recordado", False)
        g["simplificada"] = (d.get("datos") or {}).get("simplificada", False)
        if arch:
            lect = self._des(yo, arch["lectura"], "lectura", {}) or {}
            g["documento"] = {"id": arch["id"], "tipo": arch["tipo"], "paginas": lect.get("paginas", []),
                              "palabras": [[w["t"], w["p"], round(w["x"], 4), round(w["y"], 4), round(w["w"], 4), round(w["h"], 4)]
                                           for w in lect.get("palabras", [])][:1500],
                              "origen": lect.get("origen")}
        g["duplicado"] = self._duplicado(yo, g)
        return g

    def _duplicado(self, yo, g):
        if not g.get("nif") or not g.get("numero"):
            return None
        for otro in self.gastos(yo)["gastos"]:
            if otro["id"] != g["id"] and otro["nif"] == g["nif"] and extraer._plano(otro["numero"]) == extraer._plano(g["numero"]):
                return {"id": otro["id"], "fecha": otro["fecha"], "proveedor": otro["proveedor"]}
        return None

    def subir_gasto(self, yo, nombre, contenido):
        """Guarda el documento (cifrado), lo pasa por el OCR y deja el gasto pendiente de leer con la IA."""
        if not self.limite_subidas.permitir(f"u{yo['id']}"):
            raise ErrorApi(429, "Has subido muchos documentos seguidos. Espera un rato.")
        nombre = _texto(os.path.basename(nombre or "documento"), 140) or "documento"
        with self.bd.conexion() as con:
            if con.valor("buscar gastos donde usuario_id = ? mostrar contar()", [yo["id"]]) >= MAX_GASTOS:
                raise ErrorApi(400, f"Has llegado a {MAX_GASTOS} gastos.")
            if self._espacio(con, yo) + len(contenido) > MAX_ESPACIO:
                raise ErrorApi(400, "Tus documentos ya ocupan todo el espacio de la cuenta. Borra alguno que no necesites.")
        try:
            leido = lectura.leer(contenido)
        except lectura.ErrorLectura as e:
            raise ErrorApi(400, str(e)) from None
        guardar = {k: leido[k] for k in ("origen", "palabras", "filas", "texto")}
        guardar["paginas"] = [{"ancho": p["ancho"], "alto": p["alto"]} for p in leido["paginas"]]
        with self.bd.conexion("subir") as con:
            with con.transaccion():
                aid = con.ejecutar(
                    """insertar en archivos { usuario_id: ?, nombre: ?, tipo: ?, bytes: ?, paginas: ?, lectura: ?, creado_en: ? }
                       devolver id""",
                    [yo["id"], cifrado.cifrar_texto(yo["_clave"], nombre, f"nombre:{yo['id']}"), leido["tipo"],
                     len(contenido), len(leido["paginas"]), self._cif(yo, guardar, "lectura"), ahora()]).scalar()
                try:
                    self._guardar_fichero(yo, f"{aid}.orig", contenido)
                    for i, p in enumerate(leido["paginas"]):
                        self._guardar_fichero(yo, f"{aid}.v{i}", p["vista"])
                except OSError:
                    self._borrar_ficheros(yo["id"], aid)
                    raise ErrorApi(500, "No se ha podido guardar el archivo.") from None
                gid = con.ejecutar(
                    """insertar en gastos { usuario_id: ?, archivo_id: ?, estado: "pendiente", datos: ?, creado_en: ?, cambiado_en: ? }
                       devolver id""",
                    [yo["id"], aid, self._cif(yo, {"nombre": nombre, "datos": {}}, "gasto"), ahora(), ahora()]).scalar()
        if len(leido["texto"].split()) < 3:
            self._guardar_gasto(yo, gid, "error", None, {"nombre": nombre, "datos": {},
                                                          "error": "No se ve texto en el documento. Prueba con otra foto o rellénalo a mano."})
        return self.gasto(yo, gid)

    def _guardar_gasto(self, yo, gid, estado, fecha, contenido):
        with self.bd.conexion("gastos") as con:
            con.ejecutar("actualizar gastos poner estado = ?, fecha = ?, datos = ?, cambiado_en = ? donde id = ? y usuario_id = ?",
                         [estado, fecha or None, self._cif(yo, contenido, "gasto"), ahora(), gid, yo["id"]])

    def leer_gasto(self, yo, gid, al_evento):
        """Lee un gasto pendiente con la IA. Eventos: cola, fase, campo (en directo) y el gasto al final."""
        with self._cerrojo_leyendo:
            if (yo["id"], gid) in self._leyendo:
                raise ErrorApi(409, "Ese gasto ya se está leyendo.")
            self._leyendo.add((yo["id"], gid))
        try:
            with self.bd.conexion() as con:
                f = self._gasto_fila(con, yo, gid)
                if not f["archivo_id"]:
                    raise ErrorApi(400, "Ese gasto no tiene documento que leer.")
                lect = self._des(yo, con.valor("buscar archivos donde id = ? mostrar lectura", [f["archivo_id"]]), "lectura", {})
                con.ejecutar('actualizar gastos poner estado = "leyendo" donde id = ?', [gid])
            previo = self._des(yo, f["datos"], "gasto", {}) or {}
            if not lect or not lect.get("texto"):
                raise ErrorApi(400, "No hay texto que leer en ese documento.")
            sin_ia = rapido = False
            recordado = self.recordado_en_papel(yo, lect["texto"])
            v = self._leer_de_memoria(yo, lect, recordado, al_evento) if recordado else None
            if v:
                rapido = True
            else:
                try:
                    with self.turno.esperar(al_evento):
                        al_evento({"tipo": "fase", "fase": "ia"})
                        propuesta = extraer.pedir(lect["texto"], yo["perfil"], al_evento)
                except modelos.ErrorModelo:
                    propuesta, sin_ia = {}, True
                    al_evento({"tipo": "aviso", "texto": "La IA no responde ahora mismo: he sacado lo que he podido del texto. Revísalo."})
                v = extraer.validar(propuesta, lect, yo["perfil"])
            datos = v["datos"]
            datos["deducible"] = 100
            datos["deducir_iva"] = not datos.get("simplificada") or fiscal.limpiar_nif(yo["perfil"].get("nif")) in fiscal.limpiar_nif(lect["texto"].replace(" ", ""))
            if not recordado and datos.get("nif"):
                recordado = self.proveedor_recordado(yo, datos["nif"])
            conocido = self.aplicar_recordado(v, recordado)
            contenido = {"nombre": previo.get("nombre", ""), "datos": datos, "revisar": v["revisar"], "cajas": v["cajas"],
                         "cuadra": v["cuadra"], "sin_ia": sin_ia, "rapido": rapido, "recordado": conocido}
            self._guardar_gasto(yo, gid, "revisar", datos.get("fecha"), contenido)
            return {"gasto": self.gasto(yo, gid)}
        except (ErrorApi, Desconectado):
            with self.bd.conexion() as con:
                con.ejecutar('actualizar gastos poner estado = "pendiente" donde id = ? y estado = "leyendo"', [gid])
            raise
        except Exception:
            with self.bd.conexion() as con:
                con.ejecutar('actualizar gastos poner estado = "pendiente" donde id = ? y estado = "leyendo"', [gid])
            raise
        finally:
            with self._cerrojo_leyendo:
                self._leyendo.discard((yo["id"], gid))

    def _leer_de_memoria(self, yo, lect, recordado, al_evento):
        """Proveedor conocido: si el código saca del papel un gasto que cuadra, no hace falta el modelo."""
        al_evento({"tipo": "fase", "fase": "memoria"})
        v = extraer.validar(extraer.propuesta_de_memoria(lect["texto"], recordado), lect, yo["perfil"])
        d = v["datos"]
        if not (v["cuadra"] and d.get("nif") == recordado["nif"] and d.get("fecha") and set(v["revisar"]) <= {"numero", "proveedor"}):
            return None
        for campo in ("proveedor", "nif", "numero", "fecha", "concepto", "categoria", "bases", "total", "irpf"):
            al_evento({"tipo": "campo", "campo": campo, "valor": recordado["nombre"] if campo == "proveedor" else d[campo]})
        return v

    def _datos_gasto(self, datos, previos):
        d = dict(previos)
        for campo, largo in (("proveedor", 120), ("numero", 60), ("concepto", 80)):
            if campo in datos:
                d[campo] = _texto(datos[campo], largo)
        if "nif" in datos:
            d["nif"] = fiscal.limpiar_nif(datos["nif"])[:20]
        if "fecha" in datos:
            f = fiscal.fecha(datos["fecha"]) if datos["fecha"] else None
            if datos["fecha"] and not f:
                raise ErrorApi(400, "Esa fecha no es válida.", "fecha")
            d["fecha"] = f.isoformat() if f else ""
        if "categoria" in datos:
            d["categoria"] = datos["categoria"] if datos["categoria"] in fiscal.CATEGORIAS else "otros"
        if "bases" in datos:
            bases = []
            for b in (datos["bases"] or [])[:6]:
                base = fiscal.dinero(b.get("base"))
                tipo = fiscal.numero(b.get("tipo"), Decimal(0))
                if base is None:
                    continue
                cuota = fiscal.dinero(b.get("cuota"))
                if cuota is None:
                    cuota = fiscal.dinero(base * tipo / 100)
                bases.append({"base": fiscal.txt(base), "tipo": format(tipo.normalize(), "f"), "cuota": fiscal.txt(cuota)})
            d["bases"] = bases
        if "irpf" in datos:
            d["irpf"] = fiscal.txt(fiscal.dinero(datos["irpf"], fiscal.CERO))
        if "total" in datos:
            t = fiscal.dinero(datos["total"])
            d["total"] = fiscal.txt(t) if t is not None else ""
        if "deducible" in datos:
            d["deducible"] = max(0, min(100, entero(datos["deducible"], "El porcentaje deducible")))
        if "deducir_iva" in datos:
            d["deducir_iva"] = bool(datos["deducir_iva"])
        return d

    def crear_gasto(self, yo, datos):
        """Un gasto escrito a mano, sin documento."""
        d = self._datos_gasto(datos, {"proveedor": "", "nif": "", "numero": "", "fecha": hoy().isoformat(), "concepto": "",
                                      "categoria": "otros", "bases": [], "irpf": "0.00", "total": "", "deducible": 100,
                                      "deducir_iva": True})
        with self.bd.conexion("gastos") as con:
            if con.valor("buscar gastos donde usuario_id = ? mostrar contar()", [yo["id"]]) >= MAX_GASTOS:
                raise ErrorApi(400, f"Has llegado a {MAX_GASTOS} gastos.")
            gid = con.ejecutar(
                """insertar en gastos { usuario_id: ?, estado: "revisar", fecha: ?, datos: ?, creado_en: ?, cambiado_en: ? }
                   devolver id""",
                [yo["id"], d["fecha"] or None, self._cif(yo, {"nombre": "", "datos": d, "revisar": []}, "gasto"), ahora(), ahora()]).scalar()
        return self.gasto(yo, gid)

    def cambiar_gasto(self, yo, gid, datos):
        with self.bd.conexion() as con:
            f = self._gasto_fila(con, yo, gid)
        if f["estado"] == "leyendo":
            raise ErrorApi(409, "Ese gasto se está leyendo: espera a que acabe.")
        previo = self._des(yo, f["datos"], "gasto", {}) or {}
        d = self._datos_gasto(datos.get("datos") or {}, previo.get("datos") or {})
        estado = f["estado"] if f["estado"] in ("revisar", "confirmado") else "revisar"
        if isinstance(datos.get("revisar"), list):
            revisar = [c for c in datos["revisar"] if c in previo.get("revisar", [])]
        else:
            revisar = [c for c in previo.get("revisar", []) if c not in (datos.get("datos") or {})]
        if datos.get("confirmar"):
            faltan = [n for c, n in (("proveedor", "el proveedor"), ("fecha", "la fecha"), ("total", "el total")) if not d.get(c)]
            if faltan:
                raise ErrorApi(400, "Para confirmarlo falta " + " y ".join(faltan) + ".")
            estado = "confirmado"
            revisar = []
        elif datos.get("confirmar") is False:
            estado = "revisar"
        bases = [{"base": fiscal.dinero(b["base"]), "cuota": fiscal.dinero(b["cuota"])} for b in d.get("bases", [])]
        cuadra = extraer._cuadra(bases, fiscal.dinero(d.get("irpf"), fiscal.CERO), fiscal.dinero(d.get("total")))
        contenido = {**previo, "datos": d, "revisar": revisar, "cuadra": cuadra}
        self._guardar_gasto(yo, gid, estado, d.get("fecha"), contenido)
        if datos.get("confirmar"):
            self.recordar_proveedor(yo, d)
        return self.gasto(yo, gid)

    def borrar_gasto(self, yo, gid):
        with self.bd.conexion("gastos") as con:
            f = self._gasto_fila(con, yo, gid)
            if f["estado"] == "leyendo":
                raise ErrorApi(409, "Ese gasto se está leyendo: espera a que acabe.")
            with con.transaccion():
                con.ejecutar("borrar de gastos donde id = ?", [gid])
                if f["archivo_id"]:
                    con.ejecutar("borrar de archivos donde id = ? y usuario_id = ?", [f["archivo_id"], yo["id"]])
        if f["archivo_id"]:
            self._borrar_ficheros(yo["id"], f["archivo_id"])
        return {"borrado": True}

    # ================= facturas =================

    def _factura_resumen(self, yo, f):
        d = self._des(yo, f["datos"], "factura", {}) or {}
        t = d.get("totales") or {}
        return {"id": f["id"], "estado": f["estado"], "tipo": f["tipo"], "fecha": f["fecha"], "codigo": d.get("codigo"),
                "cliente": d.get("cliente") or {}, "cliente_id": f["cliente_id"], "total": t.get("total", "0.00"),
                "base": t.get("base", "0.00"), "cuota": t.get("cuota", "0.00"), "irpf": t.get("irpf", "0.00"),
                "rectifica_id": f["rectifica_id"], "concepto": (d.get("lineas") or [{}])[0].get("concepto", ""),
                "emitida_en": f["emitida_en"], "vencimiento": d.get("vencimiento", ""), "cobrada_en": f.get("cobrada_en"),
                "enviada_en": f.get("enviada_en")}

    def _facturas(self, yo):
        with self.bd.conexion() as con:
            filas = con.consultar("""buscar facturas donde usuario_id = ? ordenar fecha desc, numero desc nulos primero, id desc
                                     mostrar id, estado, tipo, fecha, cliente_id, rectifica_id, datos, emitida_en, cobrada_en,
                                             enviada_en""", [yo["id"]])
        return self.calcular_debe([self._factura_resumen(yo, f) for f in filas])

    def facturas(self, yo):
        preparadas = self.preparar_recurrentes(yo)
        lista = self._facturas(yo)
        return {"facturas": lista, "preparadas": preparadas, "por_cobrar": self.por_cobrar(lista),
                "recurrentes": self.recurrentes(yo)["recurrentes"]}

    def _factura_fila(self, con, yo, fid):
        f = con.una("""buscar facturas donde id = ? y usuario_id = ?
                       mostrar id, estado, tipo, serie, anio, numero, fecha, cliente_id, rectifica_id, datos, emitida_en,
                               cobrada_en, enviada_en, envio""",
                    [fid, yo["id"]])
        if not f:
            raise ErrorApi(404, "Esa factura no existe.")
        return f

    def factura(self, yo, fid):
        with self.bd.conexion() as con:
            f = self._factura_fila(con, yo, fid)
            reg = con.una("buscar registros donde factura_id = ? mostrar datos, orden", [fid])
            rectificativas = con.consultar("buscar facturas donde rectifica_id = ? y usuario_id = ? mostrar id, estado, datos",
                                           [fid, yo["id"]])
        rectificada_por = [r["id"] for r in rectificativas]
        d = self._des(yo, f["datos"], "factura", {}) or {}
        salida = {**self._factura_resumen(yo, f), **d, "id": f["id"], "estado": f["estado"], "tipo": f["tipo"],
                  "fecha": f["fecha"], "rectificada_por": rectificada_por, "envio": self._des(yo, f["envio"], "envio")}
        rectificado = sum((fiscal.dinero(((self._des(yo, r["datos"], "factura", {}) or {}).get("totales") or {}).get("total"), fiscal.CERO)
                           for r in rectificativas if r["estado"] == "emitida"), fiscal.CERO)
        salida["debe"] = fiscal.txt(fiscal.dinero(salida["totales"]["total"]) + rectificado)
        salida["cobro"] = self.estado_cobro(salida)
        if reg:
            salida["registro"] = self._des(yo, reg["datos"], "registro", {})
            salida["registro"]["orden"] = reg["orden"]
            salida["qr"] = verifactu.url_qr(yo["perfil"].get("nif", ""), d.get("codigo"), fiscal.fecha(f["fecha"]),
                                            d["totales"]["importe"])
        return salida

    def _datos_factura(self, yo, datos, previos):
        d = dict(previos)
        if "cliente" in datos:
            c = datos["cliente"] or {}
            d["cliente"] = {k: _texto(c.get(k), largo) for k, largo in CAMPOS_CLIENTE.items()}
            d["cliente"]["nif"] = fiscal.limpiar_nif(d["cliente"]["nif"])
        if "lineas" in datos:
            lineas = []
            for ln in (datos["lineas"] or [])[:MAX_LINEAS]:
                if not isinstance(ln, dict):
                    continue
                concepto = str(ln.get("concepto") or "").strip()[:500]
                cantidad = fiscal.numero(ln.get("cantidad"), Decimal(1))
                precio = fiscal.numero(ln.get("precio"), Decimal(0))
                iva = fiscal.numero(ln.get("iva"), Decimal(yo["perfil"].get("iva") or 21))
                descuento = fiscal.numero(ln.get("descuento"), Decimal(0))
                if not concepto and not precio:
                    continue
                if int(iva) not in fiscal.TIPOS_IVA or iva != int(iva):
                    raise ErrorApi(400, "El IVA de cada línea puede ser 21, 10, 4 o 0 %.", "lineas")
                if not 0 <= descuento <= 100:
                    raise ErrorApi(400, "El descuento va de 0 a 100 %.", "lineas")
                if abs(cantidad) > 10 ** 7 or abs(precio) > 10 ** 8:
                    raise ErrorApi(400, "Ese importe es demasiado grande.", "lineas")
                lineas.append({"concepto": concepto, "cantidad": format(cantidad.normalize(), "f"),
                               "precio": format(precio.quantize(Decimal("0.0001")).normalize(), "f"),
                               "iva": str(int(iva)), "descuento": format(descuento.normalize(), "f")})
            d["lineas"] = lineas
        if "irpf" in datos:
            irpf = fiscal.numero(datos["irpf"], Decimal(0))
            if not 0 <= irpf <= 50:
                raise ErrorApi(400, "La retención va de 0 a 50 %.", "irpf")
            d["irpf"] = format(irpf.normalize(), "f")
        for campo, largo in (("notas", 1000), ("forma_pago", 120), ("exencion", 200)):
            if campo in datos:
                d[campo] = str(datos[campo] or "").strip()[:largo]
        if "vencimiento" in datos:
            v = fiscal.fecha(datos["vencimiento"]) if datos["vencimiento"] else None
            d["vencimiento"] = v.isoformat() if v else ""
        if "motivo" in datos and d.get("rectifica"):
            d["rectifica"]["motivo"] = str(datos["motivo"] or "").strip()[:300]
        d["totales"] = fiscal.totales_a_texto(fiscal.calcular(d.get("lineas", []), d.get("irpf", 0)))
        return d

    def crear_factura(self, yo, datos):
        perfil = yo["perfil"]
        base = {"cliente": {}, "lineas": [], "irpf": perfil.get("irpf", "0"), "notas": "",
                "forma_pago": perfil.get("forma_pago", ""), "exencion": "", "vencimiento": ""}
        f = fiscal.fecha(datos.get("fecha")) or hoy()
        if perfil.get("vence_dias") and "vencimiento" not in datos:
            base["vencimiento"] = (f + timedelta(days=int(perfil["vence_dias"]))).isoformat()
        cliente_id = datos.get("cliente_id")
        with self.bd.conexion("facturas") as con:
            if con.valor("buscar facturas donde usuario_id = ? mostrar contar()", [yo["id"]]) >= MAX_FACTURAS:
                raise ErrorApi(400, f"Has llegado a {MAX_FACTURAS} facturas.")
            if cliente_id:
                fila = con.una("buscar clientes donde id = ? y usuario_id = ? mostrar datos", [cliente_id, yo["id"]])
                if not fila:
                    raise ErrorApi(404, "Ese cliente no existe.")
                if "cliente" not in datos:
                    datos = {**datos, "cliente": self._des(yo, fila["datos"], "cliente", {})}
            d = self._datos_factura(yo, datos, base)
            fid = con.ejecutar(
                """insertar en facturas { usuario_id: ?, estado: "borrador", tipo: "F1", fecha: ?, cliente_id: ?, datos: ?,
                   creado_en: ?, cambiado_en: ? } devolver id""",
                [yo["id"], f.isoformat(), cliente_id or None, self._cif(yo, d, "factura"), ahora(), ahora()]).scalar()
        return self.factura(yo, fid)

    def cambiar_factura(self, yo, fid, datos):
        with self.bd.conexion("facturas") as con:
            f = self._factura_fila(con, yo, fid)
            if f["estado"] != "borrador":
                raise ErrorApi(409, "Una factura emitida no se puede cambiar: si hay un error, hazle una rectificativa.")
            previo = self._des(yo, f["datos"], "factura", {}) or {}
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
            con.ejecutar("actualizar facturas poner fecha = ?, cliente_id = ?, datos = ?, cambiado_en = ? donde id = ?",
                         [fecha.isoformat(), cliente_id, self._cif(yo, d, "factura"), ahora(), fid])
        return self.factura(yo, fid)

    def borrar_factura(self, yo, fid):
        with self.bd.conexion("facturas") as con:
            f = self._factura_fila(con, yo, fid)
            if f["estado"] != "borrador":
                raise ErrorApi(409, "Una factura emitida no se puede borrar: la numeración tiene que seguir completa. "
                                    "Si no vale, hazle una rectificativa.")
            con.ejecutar("borrar de facturas donde id = ?", [fid])
        return {"borrada": True}

    def duplicar_factura(self, yo, fid):
        original = self.factura(yo, fid)
        datos = {k: original.get(k) for k in ("cliente", "lineas", "irpf", "notas", "forma_pago", "exencion")}
        datos["cliente_id"] = original.get("cliente_id")
        return self.crear_factura(yo, datos)

    def rectificar_factura(self, yo, fid, datos):
        """Borrador de rectificativa por diferencias: las mismas líneas en negativo, para corregirlas."""
        original = self.factura(yo, fid)
        if original["estado"] != "emitida":
            raise ErrorApi(400, "Solo se rectifican facturas emitidas; un borrador se cambia sin más.")
        if original["tipo"] in ("R1", "R4"):
            raise ErrorApi(400, "Esa ya es una rectificativa: rectifica la factura original.")
        lineas = [{**ln, "cantidad": format((-fiscal.numero(ln["cantidad"], Decimal(1))).normalize(), "f")}
                  for ln in original["lineas"]]
        motivo = str(datos.get("motivo") or "").strip()[:300] or "Corrección de la factura original"
        with self.bd.conexion("facturas") as con:
            d = self._datos_factura(yo, {"cliente": original["cliente"], "lineas": lineas, "irpf": original.get("irpf", "0"),
                                         "notas": "", "forma_pago": original.get("forma_pago", ""),
                                         "exencion": original.get("exencion", "")}, {})
            d["rectifica"] = {"id": original["id"], "codigo": original["codigo"],
                              "fecha": fiscal.fecha(original["fecha"]).strftime("%d/%m/%Y"), "motivo": motivo}
            tipo = "R1" if datos.get("causa") != "otra" else "R4"
            nuevo = con.ejecutar(
                """insertar en facturas { usuario_id: ?, estado: "borrador", tipo: ?, fecha: ?, cliente_id: ?, rectifica_id: ?,
                   datos: ?, creado_en: ?, cambiado_en: ? } devolver id""",
                [yo["id"], tipo, hoy().isoformat(), original.get("cliente_id"), original["id"], self._cif(yo, d, "factura"),
                 ahora(), ahora()]).scalar()
        return self.factura(yo, nuevo)

    def comprobar_para_emitir(self, yo, factura):
        """Lo que falta para poder emitir (lista de textos; vacía si se puede)."""
        faltan = []
        p = yo["perfil"]
        if not self.perfil_completo(p)["ok"]:
            faltan.append("Completa tus datos fiscales (nombre, NIF y dirección) en Ajustes.")
        elif not fiscal.nif_valido(p.get("nif")):
            faltan.append("Tu NIF no es válido: revísalo en Ajustes.")
        t = factura["totales"]
        if not factura.get("lineas"):
            faltan.append("Añade al menos una línea.")
        if any(not ln.get("concepto") for ln in factura.get("lineas", [])):
            faltan.append("Cada línea necesita su concepto.")
        c = factura.get("cliente") or {}
        rectificativa = factura["tipo"] in ("R1", "R4")
        if not rectificativa and fiscal.dinero(t["total"]) <= 0:
            faltan.append("El total tiene que ser mayor que cero.")
        if rectificativa and not (factura.get("rectifica") or {}).get("motivo"):
            faltan.append("Explica el motivo de la rectificación.")
        if c.get("nif") and not fiscal.nif_valido(c["nif"]) and not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{4,14}", c["nif"]):
            faltan.append("El NIF del cliente no es válido: revisa la letra o el dígito de control.")
        completa = c.get("nombre") and c.get("nif")
        if not completa:
            if rectificativa or abs(fiscal.dinero(t["importe"])) > fiscal.LIMITE_SIMPLIFICADA:
                faltan.append("El cliente necesita nombre y NIF (sin ellos solo se puede hacer una factura simplificada "
                              "de hasta 400 €).")
        if any(fiscal.numero(d["tipo"], 0) == 0 for d in t["desglose"]) and not factura.get("exencion"):
            faltan.append("Hay líneas sin IVA: indica por qué (por ejemplo, «" + EXENCION + "»).")
        f = fiscal.fecha(factura["fecha"])
        if f and f > hoy():
            faltan.append("La fecha no puede ser posterior a hoy.")
        return faltan

    def emitir_factura(self, yo, fid):
        """Le da el siguiente número de su serie, crea su registro VeriFactu encadenado y la cierra."""
        with self._cerrojo_emitir:
            factura = self.factura(yo, fid)
            if factura["estado"] != "borrador":
                raise ErrorApi(409, "Esa factura ya está emitida.")
            faltan = self.comprobar_para_emitir(yo, factura)
            if faltan:
                raise ErrorApi(400, " ".join(faltan))
            rectificativa = factura["tipo"] in ("R1", "R4")
            c = factura.get("cliente") or {}
            tipo = factura["tipo"] if rectificativa else ("F1" if c.get("nombre") and c.get("nif") else "F2")
            serie = "R" if rectificativa else (yo["perfil"].get("serie") or "")
            fecha = fiscal.fecha(factura["fecha"])
            with self.bd.conexion("emitir") as con:
                with con.transaccion():
                    ultima = con.una("""buscar facturas donde usuario_id = ? y serie = ? y anio = ? y numero no es nulo
                                        ordenar numero desc limite 1 mostrar numero, fecha""", [yo["id"], serie, fecha.year])
                    if ultima and fiscal.fecha(ultima["fecha"]) > fecha:
                        raise ErrorApi(400, f"La última factura de esta serie es del {fiscal.fecha(ultima['fecha']).strftime('%d/%m/%Y')}: "
                                            "la numeración tiene que seguir el orden de las fechas.")
                    numero = (ultima["numero"] if ultima else 0) + 1
                    codigo = codigo_factura(serie, fecha.year, numero)
                    previo = con.una("buscar registros donde usuario_id = ? ordenar orden desc limite 1 mostrar orden, huella",
                                     [yo["id"]])
                    t = factura["totales"]
                    reg = verifactu.registro_alta(yo["perfil"]["nif"], codigo, fecha, tipo, fiscal.dinero(t["cuota"]),
                                                  fiscal.dinero(t["importe"]), previo["huella"] if previo else "")
                    datos = {k: factura.get(k) for k in ("cliente", "lineas", "irpf", "notas", "forma_pago", "exencion",
                                                         "vencimiento", "totales", "rectifica")}
                    datos["codigo"] = codigo
                    datos["emisor"] = {k: yo["perfil"].get(k, "") for k in CAMPOS_PERFIL if k not in ("serie", "forma_pago")}
                    con.ejecutar("""actualizar facturas poner estado = "emitida", tipo = ?, serie = ?, anio = ?, numero = ?,
                                    datos = ?, emitida_en = ?, cambiado_en = ? donde id = ? y estado = "borrador" """,
                                 [tipo, serie, fecha.year, numero, self._cif(yo, datos, "factura"), ahora(), ahora(), fid])
                    con.ejecutar("""insertar en registros { usuario_id: ?, factura_id: ?, orden: ?, huella: ?, anterior: ?,
                                    datos: ?, creado_en: ? }""",
                                 [yo["id"], fid, (previo["orden"] if previo else 0) + 1, reg["huella"], reg["anterior"],
                                  self._cif(yo, reg, "registro"), ahora()])
                    # el cliente nuevo pasa a la agenda; el de siempre sube arriba
                    if factura.get("cliente_id"):
                        con.ejecutar("actualizar clientes poner usado_en = ? donde id = ?", [ahora(), factura["cliente_id"]])
                    elif c.get("nombre"):
                        nuevo = self.crear_cliente(yo, c, con)
                        con.ejecutar("actualizar facturas poner cliente_id = ? donde id = ?", [nuevo["id"], fid])
        return self.factura(yo, fid)

    def pdf_factura(self, yo, fid):
        f = self.factura(yo, fid)
        emisor = {**yo["perfil"], **(f.get("emisor") or {})} if f["estado"] == "emitida" else yo["perfil"]
        return (f.get("codigo") or "borrador"), pdf.factura(f, emisor, yo["perfil"].get("color"))

    def qr_svg(self, yo, fid):
        f = self.factura(yo, fid)
        if not f.get("qr"):
            raise ErrorApi(404, "Esa factura no tiene QR: solo lo llevan las emitidas.")
        m = pdf.matriz_qr(f["qr"])
        n = len(m)
        trazos = "".join(f"M{x},{y}h1v1h-1z" for y, fila in enumerate(m) for x, v in enumerate(fila) if v)
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-2 -2 {n + 4} {n + 4}" shape-rendering="crispEdges">'
                f'<rect x="-2" y="-2" width="{n + 4}" height="{n + 4}" fill="#fff"/><path d="{trazos}" fill="#1f2a30"/></svg>').encode()

    def desde_frase(self, yo, texto, al_evento, destino="factura"):
        texto = str(texto or "").strip()
        if len(texto) < 4:
            raise ErrorApi(400, "Escribe qué quieres facturar, por ejemplo: «3 horas de diseño a Ana López a 40 €/h».")
        if len(texto) > 600:
            raise ErrorApi(400, "La frase es demasiado larga (600 caracteres como mucho).")
        clientes = self.clientes(yo)["clientes"]
        try:
            with self.turno.esperar(al_evento):
                al_evento({"tipo": "fase", "fase": "ia"})
                b = frase.interpretar(texto, yo["perfil"], clientes, al_evento)
        except modelos.ErrorModelo:
            raise ErrorApi(503, "La IA no responde ahora mismo. Puedes hacer la factura a mano y probar luego.") from None
        datos = {"cliente": b["cliente"], "lineas": b["lineas"], "irpf": b["irpf"], "notas": b["notas"], "fecha": b["fecha"]}
        if b["vencimiento"]:
            datos["vencimiento"] = b["vencimiento"]
        if b["cliente_id"]:
            datos["cliente_id"] = b["cliente_id"]
        if any(ln["iva"] == "0" for ln in b["lineas"]):
            datos["exencion"] = EXENCION
        if destino == "presupuesto":
            datos.pop("vencimiento", None)
            return {"presupuesto": self.crear_presupuesto(yo, datos), "cliente_nuevo": b["cliente_nuevo"]}
        f = self.crear_factura(yo, datos)
        return {"factura": f, "cliente_nuevo": b["cliente_nuevo"]}

    def verifactu(self, yo):
        """Los registros encadenados de la cuenta y si la cadena está entera."""
        with self.bd.conexion() as con:
            filas = con.consultar("buscar registros donde usuario_id = ? ordenar orden mostrar orden, factura_id, huella, anterior, datos, creado_en",
                                  [yo["id"]])
        registros = []
        for f in filas:
            r = self._des(yo, f["datos"], "registro", {}) or {}
            registros.append({**r, "orden": f["orden"], "factura_id": f["factura_id"], "huella": f["huella"], "anterior": f["anterior"]})
        return {"registros": registros, "rota": verifactu.comprobar_cadena(registros), "leyenda": verifactu.LEYENDA}

    # ================= trimestre y exportar =================

    def _todo(self, yo):
        with self.bd.conexion() as con:
            fs = con.consultar('buscar facturas donde usuario_id = ? y estado = "emitida" mostrar id, fecha, datos, tipo', [yo["id"]])
            gs = con.consultar('buscar gastos donde usuario_id = ? y estado = "confirmado" mostrar id, fecha, datos', [yo["id"]])
        facturas = []
        for f in fs:
            d = self._des(yo, f["datos"], "factura")
            if d:
                facturas.append({"id": f["id"], "fecha": str(f["fecha"]), "tipo": f["tipo"], **d})
        gastos = []
        for g in gs:
            d = self._des(yo, g["datos"], "gasto")
            if d:
                gastos.append({"id": g["id"], "datos": d.get("datos") or {}})
        return facturas, gastos

    def resumen(self, yo, anio, trim):
        if not 2000 <= anio <= 2100 or trim not in (1, 2, 3, 4):
            raise ErrorApi(400, "Ese trimestre no es válido.")
        self.preparar_recurrentes(yo)
        facturas, gastos = self._todo(yo)
        r = trimestre.resumen(anio, trim, facturas, gastos)
        r["por_cobrar"] = self.por_cobrar(self._facturas(yo))
        with self.bd.conexion() as con:
            r["pendientes"] = con.valor('buscar gastos donde usuario_id = ? y estado != "confirmado" mostrar contar()', [yo["id"]])
            r["borradores"] = con.valor('buscar facturas donde usuario_id = ? y estado = "borrador" mostrar contar()', [yo["id"]])
        anios = sorted({fiscal.fecha(f["fecha"]).year for f in facturas} | {fiscal.fecha(g["datos"]["fecha"]).year for g in gastos
                                                                          if fiscal.fecha(g["datos"].get("fecha"))} | {hoy().year})
        r["anios"] = anios
        return r

    def libro_xlsx(self, yo, anio, trim=None):
        facturas, gastos = self._todo(yo)

        def dentro(fecha_txt):
            f = fiscal.fecha(fecha_txt)
            return bool(f) and f.year == anio and (trim is None or fiscal.trimestre_de(f) == trim)

        emitidas = []
        for f in sorted((f for f in facturas if dentro(f["fecha"])), key=lambda f: (f["fecha"], f.get("codigo") or "")):
            for d in f["totales"]["desglose"]:
                emitidas.append([f["fecha"], f.get("codigo"), f["tipo"], (f.get("cliente") or {}).get("nif", ""),
                                 (f.get("cliente") or {}).get("nombre", ""), d["base"], d["tipo"], d["cuota"],
                                 f["totales"]["irpf"] if d is f["totales"]["desglose"][0] else "",
                                 f["totales"]["total"] if d is f["totales"]["desglose"][0] else ""])
        recibidas = []
        for g in sorted((g for g in gastos if dentro(g["datos"].get("fecha"))), key=lambda g: g["datos"]["fecha"]):
            d = g["datos"]
            bases = d.get("bases") or [{"base": d.get("total"), "tipo": "0", "cuota": "0"}]
            for i, b in enumerate(bases):
                recibidas.append([d["fecha"], d.get("numero", ""), d.get("nif", ""), d.get("proveedor", ""),
                                  fiscal.CATEGORIAS.get(d.get("categoria"), "Otros gastos"), b["base"], b["tipo"], b["cuota"],
                                  d.get("irpf") if i == 0 else "", d.get("total") if i == 0 else "",
                                  "Sí" if d.get("deducir_iva", True) else "No", d.get("deducible", 100)])
        hojas = []
        if trim:
            r = trimestre.resumen(anio, trim, facturas, gastos)
            filas = [["Ingresos (bases imponibles)", r["ingresos"]], ["Gastos deducibles", r["gastos"]],
                     ["Rendimiento del trimestre", fiscal.txt(fiscal.dinero(r["ingresos"]) - fiscal.dinero(r["gastos"]))], ["", ""]]
            for x in r["repercutido"]:
                filas.append([f"IVA repercutido al {x['tipo']} % (base {fiscal.euros(x['base'])})", x["cuota"]])
            for x in r["soportado"]:
                filas.append([f"IVA soportado deducible al {x['tipo']} % (base {fiscal.euros(x['base'])})", x["cuota"]])
            filas += [["Resultado del 303 (repercutido − soportado)", r["resultado_303"]], ["", ""]]
            m = r["modelo_130"]
            filas += [["130 · rendimiento acumulado del año", m["rendimiento"]], ["130 · 20 % del rendimiento", m["bruto"]],
                      ["130 · retenciones acumuladas", m["retenciones"]], ["130 · pagos de trimestres anteriores", m["pagos_anteriores"]],
                      ["130 · a ingresar", m["a_ingresar"]], ["", ""],
                      ["Cálculo orientativo hecho con sfactura: revísalo con tu gestoría antes de presentar nada.", ""]]
            hojas.append({"nombre": f"{trim}T {anio}", "columnas": [("Concepto", 58, "texto"), ("Importe", 16, "dinero")], "filas": filas})
        hojas.append({"nombre": "Facturas emitidas", "filas": emitidas, "columnas": [
            ("Fecha", 12, "fecha"), ("Número", 14, "texto"), ("Tipo", 6, "texto"), ("NIF cliente", 13, "texto"),
            ("Cliente", 34, "texto"), ("Base", 13, "dinero"), ("IVA %", 7, "numero"), ("Cuota IVA", 12, "dinero"),
            ("IRPF", 11, "dinero"), ("Total", 13, "dinero")]})
        hojas.append({"nombre": "Gastos", "filas": recibidas, "columnas": [
            ("Fecha", 12, "fecha"), ("Número", 18, "texto"), ("NIF proveedor", 14, "texto"), ("Proveedor", 34, "texto"),
            ("Categoría", 22, "texto"), ("Base", 13, "dinero"), ("IVA %", 7, "numero"), ("Cuota IVA", 12, "dinero"),
            ("IRPF", 11, "dinero"), ("Total", 13, "dinero"), ("IVA deducible", 8, "texto"), ("% deducible", 8, "numero")]})
        nombre = f"sfactura-{anio}" + (f"-{trim}T" if trim else "")
        return nombre, xlsx.libro(hojas, nombre)

    def exportar(self, yo):
        """Todos los datos de la cuenta, descifrados (derecho de acceso y portabilidad)."""
        gastos = []
        for g in self.gastos(yo)["gastos"]:
            gastos.append({k: g[k] for k in ("id", "estado", "fecha", "proveedor", "nif", "numero", "concepto", "categoria",
                                             "bases", "irpf", "total", "deducible", "deducir_iva", "nombre")})
        return {"cuenta": {"correo": yo["correo"], "nombre": yo["nombre"]}, "perfil": yo["perfil"],
                "clientes": self.clientes(yo)["clientes"],
                "facturas": [self.factura(yo, f["id"]) for f in self._facturas(yo)],
                "presupuestos": [self.presupuesto(yo, p["id"]) for p in self.presupuestos(yo)["presupuestos"]],
                "recurrentes": self.recurrentes(yo)["recurrentes"], "proveedores": self.proveedores(yo)["proveedores"],
                "gastos": gastos, "verifactu": self.verifactu(yo)["registros"]}
