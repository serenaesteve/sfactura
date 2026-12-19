#!/usr/bin/env python3
"""sfactura: haz una foto a tus facturas de gasto y la IA las lee; emite las tuyas en segundos.

    python3 servidor.py                          # http://127.0.0.1:8114, datos en ./datos
    python3 servidor.py --datos /srv/sfactura/datos --publico

Necesita Python 3.10+, los paquetes «cryptography», «Pillow» y «qrcode», SBD (copiado en ./sbd),
Tesseract con el idioma español, Poppler (pdftotext y pdftoppm) y Ollama con qwen2.5:7b.
"""

import argparse
import json
import mimetypes
import os
import re
import signal
import sys
import threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

RAIZ = Path(__file__).resolve().parent
WEB = RAIZ / "web"
sys.path.insert(0, str(RAIZ))

from api import lectura, modelos  # noqa: E402
from api.bd import BaseDatos  # noqa: E402
from api.comun import Desconectado, ErrorApi  # noqa: E402
from api.sfactura import Sfactura, entero  # noqa: E402
from sbd import SBDError  # noqa: E402

COOKIE = "sfactura_sesion"
MAX_JSON = 256 * 1024
ITERACIONES = int(os.environ.get("SFACTURA_ITERACIONES", "0")) or None
ESTATICOS = ("index.html", "css", "js", "fuentes", "iconos", "favicon.svg", "privacidad.html", "404.html", "og.png",
             "manifest.webmanifest", "sw.js")

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/manifest+json", ".webmanifest")


def _nombre_descarga(nombre):
    seguro = re.sub(r"[^\w.\-]", "_", nombre)[:100] or "archivo"
    return f"attachment; filename=\"{seguro}\"; filename*=UTF-8''{quote(nombre[:100])}"


class Manejador(BaseHTTPRequestHandler):
    server_version = "sfactura/1"
    app: Sfactura = None
    publico = False
    protocol_version = "HTTP/1.1"

    def log_message(self, formato, *args):
        if os.environ.get("SFACTURA_SILENCIO"):
            return
        sys.stderr.write(f"{self.log_date_time_string()} {formato % args}\n")

    def ip(self):
        if self.publico:
            reenviada = self.headers.get("X-Forwarded-For", "")
            if reenviada:
                return reenviada.split(",")[-1].strip()
        return self.client_address[0]

    def galleta(self, nombre):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:  # noqa: BLE001
            return None
        return cookie[nombre].value if nombre in cookie else None

    def cabeceras_seguridad(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        # la cámara, solo para esta web (para fotografiar tiques)
        self.send_header("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
                         "font-src 'self'; connect-src 'self'; media-src 'self' blob:; worker-src 'self'; manifest-src 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

    def responder(self, estado, datos, tipo, cookies=(), cache="no-store", extra=None):
        self.send_response(estado)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", cache)
        self.cabeceras_seguridad()
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        for c in cookies:
            self.send_header("Set-Cookie", c)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(datos)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def json(self, estado, cuerpo, cookies=()):
        self.responder(estado, json.dumps(cuerpo, ensure_ascii=False, default=str).encode("utf-8"),
                       "application/json; charset=utf-8", cookies)

    def flujo(self, trabajo):
        """Respuesta en directo: una línea JSON por evento."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.cabeceras_seguridad()
        self.end_headers()
        self.close_connection = True
        desconectado = [False]

        def enviar(evento):
            # si se cierra la página, el trabajo sigue (y se guarda) pero sin escribir
            if desconectado[0]:
                return
            try:
                self.wfile.write((json.dumps(evento, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                desconectado[0] = True
        try:
            enviar({**(trabajo(enviar) or {}), "tipo": "fin"})
        except Desconectado:
            pass
        except ErrorApi as err:
            enviar({"tipo": "error", "error": err.mensaje})
        except modelos.ErrorModelo as err:
            self.log_message("modelo: %s", err)
            enviar({"tipo": "error", "error": "La IA no responde ahora mismo. Vuelve a intentarlo en un momento."})
        except SBDError as err:
            self.log_message("SBD: %s", err)
            enviar({"tipo": "error", "error": "La base de datos no ha podido guardar el cambio."})
        except Exception as err:  # noqa: BLE001
            self.log_message("flujo: %r", err)
            enviar({"tipo": "error", "error": "Algo ha fallado. Vuelve a intentarlo."})

    def cookie_sesion(self, token):
        segura = "; Secure" if self.publico else ""
        if token is None:
            return f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax{segura}"
        return f"{COOKIE}={token}; Path=/; Max-Age={30 * 86400}; HttpOnly; SameSite=Lax{segura}"

    def cuerpo(self):
        try:
            largo = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            largo = 0
        if largo > MAX_JSON:
            self.close_connection = True
            raise ErrorApi(413, "La petición es demasiado grande.")
        if largo <= 0:
            return {}
        try:
            datos = json.loads(self.rfile.read(largo).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ErrorApi(400, "La petición no trae un JSON válido.") from None
        if not isinstance(datos, dict):
            raise ErrorApi(400, "La petición no trae un JSON válido.")
        return datos

    def archivo(self):
        """El cuerpo tal cual (un archivo), con su nombre en la cabecera X-Nombre (codificado como URL)."""
        try:
            largo = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            largo = 0
        if largo > lectura.MAX_BYTES:
            self.close_connection = True
            raise ErrorApi(413, "El archivo pasa de 15 MB.")
        if largo <= 0:
            raise ErrorApi(400, "El archivo está vacío.")
        datos = self.rfile.read(largo)
        self._archivo_leido = True
        return unquote(self.headers.get("X-Nombre") or "documento"), datos

    def descartar_archivo(self):
        """Lee y tira un archivo rechazado antes de leerlo: si se cierra la conexión con el archivo a medio
        enviar, Apache contesta 502 y la web no ve el error de verdad."""
        try:
            largo = min(int(self.headers.get("Content-Length") or 0), lectura.MAX_BYTES + 1_048_576)
            self.connection.settimeout(30)
            while largo > 0:
                trozo = self.rfile.read(min(largo, 65536))
                if not trozo:
                    break
                largo -= len(trozo)
        except (OSError, ValueError):
            pass

    # ── rutas ─────────────────────────────────────────────────────────

    def do_GET(self):
        partes = urlsplit(self.path)
        if partes.path.startswith("/api/"):
            return self.api("GET")
        return self.estatico(partes.path)

    do_HEAD = do_GET

    def do_POST(self):
        return self.api("POST")

    def do_PUT(self):
        return self.api("PUT")

    def do_DELETE(self):
        return self.api("DELETE")

    def api(self, metodo):
        partes = urlsplit(self.path)
        ruta = partes.path
        subida = ruta == "/api/gastos" and metodo == "POST"
        try:
            self._archivo_leido = False
            if subida:
                self.close_connection = True
            datos = self.cuerpo() if metodo != "GET" and not subida else {}
            consulta = {k: v[-1] for k, v in parse_qs(partes.query).items()}
            self._api(metodo, ruta, datos, consulta)
        except ErrorApi as err:
            if subida and not self._archivo_leido:
                self.descartar_archivo()
            self.json(err.estado, {"error": err.mensaje, **({"campo": err.campo} if err.campo else {})})
        except SBDError as err:
            self.log_message("SBD: %s", err)
            self.json(500, {"error": "La base de datos no ha podido hacer el cambio. No se ha guardado nada."})

    def _api(self, metodo, ruta, datos, consulta):
        app = self.app
        # lo que cambia algo lleva una cabecera propia: un formulario de otra web no puede ponerla
        if metodo != "GET" and self.headers.get("X-Sfactura") != "1":
            raise ErrorApi(403, "Petición rechazada.")

        if ruta == "/api/estado" and metodo == "GET":
            return self.json(200, {"ok": True, "registro": app.registro, **lectura.disponible()})

        # ---- cuentas ----
        if ruta == "/api/registro" and metodo == "POST":
            if not app.limite_registro.permitir(self.ip(), anotar=False):
                raise ErrorApi(429, "Se han creado varias cuentas desde aquí. Prueba dentro de un rato.")
            token, rescate = app.registrar(datos)
            app.limite_registro.anotar(self.ip())
            return self.json(200, {"ok": True, "rescate": rescate}, [self.cookie_sesion(token)])
        if ruta == "/api/entrar" and metodo == "POST":
            if not app.limite_acceso.permitir(self.ip()):
                raise ErrorApi(429, "Demasiados intentos. Espera unos minutos.")
            return self.json(200, {"ok": True}, [self.cookie_sesion(app.entrar(datos))])
        if ruta == "/api/recuperar" and metodo == "POST":
            if not app.limite_rescate.permitir(self.ip()):
                raise ErrorApi(429, "Demasiados intentos. Espera un rato.")
            return self.json(200, {"ok": True}, [self.cookie_sesion(app.recuperar(datos))])
        if ruta == "/api/salir" and metodo == "POST":
            app.salir(self.galleta(COOKIE))
            return self.json(200, {"ok": True}, [self.cookie_sesion(None)])

        token = self.galleta(COOKIE)
        yo = app.usuario_de(token)
        if ruta == "/api/yo" and metodo == "GET":
            if not yo:
                return self.json(200, {"usuario": None, "registro": app.registro})
            return self.json(200, {"usuario": app.publico(yo), "registro": app.registro,
                                   "completo": app.perfil_completo(yo["perfil"])})
        if not yo:
            if ruta == "/api/gastos" and metodo == "POST":
                self.descartar_archivo()
                self._archivo_leido = True
            raise ErrorApi(401, "Tienes que entrar en tu cuenta.")
        if ruta == "/api/yo" and metodo == "PUT":
            return self.json(200, app.cambiar_cuenta(yo, datos, token))
        if ruta == "/api/yo" and metodo == "DELETE":
            return self.json(200, app.borrar_cuenta(yo, datos), [self.cookie_sesion(None)])
        if ruta == "/api/exportar" and metodo == "GET":
            cuerpo = json.dumps(app.exportar(yo), ensure_ascii=False, indent=2, default=str).encode("utf-8")
            return self.responder(200, cuerpo, "application/json; charset=utf-8",
                                  extra={"Content-Disposition": _nombre_descarga("sfactura-mis-datos.json")})
        if ruta == "/api/perfil" and metodo == "PUT":
            return self.json(200, app.cambiar_perfil(yo, datos))

        # ---- clientes ----
        if ruta == "/api/clientes":
            if metodo == "GET":
                return self.json(200, app.clientes(yo))
            if metodo == "POST":
                return self.json(200, app.crear_cliente(yo, datos))
        m = re.fullmatch(r"/api/clientes/(\d+)", ruta)
        if m:
            if metodo == "PUT":
                return self.json(200, app.cambiar_cliente(yo, int(m.group(1)), datos))
            if metodo == "DELETE":
                return self.json(200, app.borrar_cliente(yo, int(m.group(1))))

        # ---- gastos ----
        if ruta == "/api/gastos":
            if metodo == "GET":
                return self.json(200, app.gastos(yo))
            if metodo == "POST":
                nombre, contenido = self.archivo()
                return self.json(200, app.subir_gasto(yo, nombre, contenido))
        if ruta == "/api/gastos/manual" and metodo == "POST":
            return self.json(200, app.crear_gasto(yo, datos))
        m = re.fullmatch(r"/api/gastos/(\d+)", ruta)
        if m:
            gid = int(m.group(1))
            if metodo == "GET":
                return self.json(200, app.gasto(yo, gid))
            if metodo == "PUT":
                return self.json(200, app.cambiar_gasto(yo, gid, datos))
            if metodo == "DELETE":
                return self.json(200, app.borrar_gasto(yo, gid))
        m = re.fullmatch(r"/api/gastos/(\d+)/leer", ruta)
        if m and metodo == "POST":
            if not app.limite_lecturas.permitir(f"u{yo['id']}"):
                raise ErrorApi(429, "Has pedido muchas lecturas seguidas. Espera un rato.")
            return self.flujo(lambda al_evento: app.leer_gasto(yo, int(m.group(1)), al_evento))
        m = re.fullmatch(r"/api/archivos/(\d+)/vista/(\d+)", ruta)
        if m and metodo == "GET":
            datos_img = app.vista(yo, int(m.group(1)), int(m.group(2)))
            return self.responder(200, datos_img, "image/jpeg", cache="private, max-age=86400")
        m = re.fullmatch(r"/api/archivos/(\d+)", ruta)
        if m and metodo == "GET":
            nombre, tipo, contenido = app.original(yo, int(m.group(1)))
            mime = "application/pdf" if tipo == "pdf" else (mimetypes.guess_type(nombre)[0] or "application/octet-stream")
            return self.responder(200, contenido, mime, cache="private, no-store",
                                  extra={"Content-Disposition": _nombre_descarga(nombre)})

        # ---- facturas ----
        if ruta == "/api/facturas":
            if metodo == "GET":
                return self.json(200, app.facturas(yo))
            if metodo == "POST":
                return self.json(200, app.crear_factura(yo, datos))
        m = re.fullmatch(r"/api/facturas/(\d+)", ruta)
        if m:
            fid = int(m.group(1))
            if metodo == "GET":
                return self.json(200, app.factura(yo, fid))
            if metodo == "PUT":
                return self.json(200, app.cambiar_factura(yo, fid, datos))
            if metodo == "DELETE":
                return self.json(200, app.borrar_factura(yo, fid))
        m = re.fullmatch(r"/api/facturas/(\d+)/(emitir|duplicar|rectificar)", ruta)
        if m and metodo == "POST":
            fid, accion = int(m.group(1)), m.group(2)
            if accion == "emitir":
                return self.json(200, app.emitir_factura(yo, fid))
            if accion == "duplicar":
                return self.json(200, app.duplicar_factura(yo, fid))
            return self.json(200, app.rectificar_factura(yo, fid, datos))
        m = re.fullmatch(r"/api/facturas/(\d+)/pdf", ruta)
        if m and metodo == "GET":
            codigo, contenido = app.pdf_factura(yo, int(m.group(1)))
            disposicion = "inline" if consulta.get("ver") else _nombre_descarga(f"factura-{codigo}.pdf")
            return self.responder(200, contenido, "application/pdf", cache="private, no-store",
                                  extra={"Content-Disposition": disposicion})
        m = re.fullmatch(r"/api/facturas/(\d+)/cobro", ruta)
        if m and metodo == "PUT":
            return self.json(200, app.marcar_cobro(yo, int(m.group(1)), datos))
        m = re.fullmatch(r"/api/facturas/(\d+)/enviar", ruta)
        if m and metodo == "POST":
            return self.json(200, app.enviar_factura(yo, int(m.group(1)), datos))
        m = re.fullmatch(r"/api/facturas/(\d+)/qr\.svg", ruta)
        if m and metodo == "GET":
            return self.responder(200, app.qr_svg(yo, int(m.group(1))), "image/svg+xml", cache="private, max-age=86400")
        if ruta == "/api/frase" and metodo == "POST":
            if not app.limite_frases.permitir(f"u{yo['id']}"):
                raise ErrorApi(429, "Has pedido muchas facturas seguidas. Espera un rato.")
            destino = "presupuesto" if datos.get("destino") == "presupuesto" else "factura"
            return self.flujo(lambda al_evento: app.desde_frase(yo, datos.get("texto"), al_evento, destino))
        if ruta == "/api/verifactu" and metodo == "GET":
            return self.json(200, app.verifactu(yo))

        # ---- facturas que se repiten ----
        if ruta == "/api/recurrentes":
            if metodo == "GET":
                return self.json(200, app.recurrentes(yo))
            if metodo == "POST":
                return self.json(200, app.crear_recurrente(yo, datos))
        m = re.fullmatch(r"/api/recurrentes/(\d+)", ruta)
        if m:
            if metodo == "PUT":
                return self.json(200, app.cambiar_recurrente(yo, int(m.group(1)), datos))
            if metodo == "DELETE":
                return self.json(200, app.borrar_recurrente(yo, int(m.group(1))))

        # ---- presupuestos ----
        if ruta == "/api/presupuestos":
            if metodo == "GET":
                return self.json(200, app.presupuestos(yo))
            if metodo == "POST":
                return self.json(200, app.crear_presupuesto(yo, datos))
        m = re.fullmatch(r"/api/presupuestos/(\d+)", ruta)
        if m:
            pid = int(m.group(1))
            if metodo == "GET":
                return self.json(200, app.presupuesto(yo, pid))
            if metodo == "PUT":
                return self.json(200, app.cambiar_presupuesto(yo, pid, datos))
            if metodo == "DELETE":
                return self.json(200, app.borrar_presupuesto(yo, pid))
        m = re.fullmatch(r"/api/presupuestos/(\d+)/(facturar|enviar)", ruta)
        if m and metodo == "POST":
            if m.group(2) == "facturar":
                return self.json(200, app.facturar_presupuesto(yo, int(m.group(1))))
            return self.json(200, app.enviar_presupuesto(yo, int(m.group(1)), datos))
        m = re.fullmatch(r"/api/presupuestos/(\d+)/pdf", ruta)
        if m and metodo == "GET":
            codigo, contenido = app.pdf_presupuesto(yo, int(m.group(1)))
            disposicion = "inline" if consulta.get("ver") else _nombre_descarga(f"presupuesto-{codigo}.pdf")
            return self.responder(200, contenido, "application/pdf", cache="private, no-store",
                                  extra={"Content-Disposition": disposicion})

        # ---- proveedores que recuerdo y correo de salida ----
        if ruta == "/api/proveedores" and metodo == "GET":
            return self.json(200, app.proveedores(yo))
        m = re.fullmatch(r"/api/proveedores/(\d+)", ruta)
        if m and metodo == "DELETE":
            return self.json(200, app.olvidar_proveedor(yo, int(m.group(1))))
        if ruta == "/api/correo":
            if metodo == "GET":
                return self.json(200, app.correo(yo))
            if metodo == "PUT":
                return self.json(200, app.cambiar_correo(yo, datos))
        if ruta == "/api/correo/probar" and metodo == "POST":
            return self.json(200, app.probar_correo(yo))

        # ---- trimestre ----
        if ruta == "/api/resumen" and metodo == "GET":
            return self.json(200, app.resumen(yo, entero(consulta.get("anio"), "El año"), entero(consulta.get("t"), "El trimestre")))
        if ruta == "/api/libro.xlsx" and metodo == "GET":
            trim = entero(consulta["t"], "El trimestre") if consulta.get("t") else None
            nombre, contenido = app.libro_xlsx(yo, entero(consulta.get("anio"), "El año"), trim)
            return self.responder(200, contenido, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  cache="private, no-store", extra={"Content-Disposition": _nombre_descarga(nombre + ".xlsx")})
        raise ErrorApi(404, "Esa dirección de la API no existe.")

    def estatico(self, ruta):
        if ruta in ("/", "") or ruta in ("/gastos", "/facturas", "/trimestre", "/ajustes", "/camara", "/clientes", "/presupuestos"):
            ruta = "/index.html"
        partes = [p for p in ruta.split("/") if p]
        destino = None
        # solo lo que existe en la web: una ruta rara (los bots mandan rutas de kilómetros) es un 404, no un error
        if (partes and partes[0] in ESTATICOS and len(ruta) <= 300
                and not any(p in ("..", ".") or "\\" in p for p in partes)):
            try:
                destino = (WEB / Path(*partes)).resolve()
                if not destino.is_file():
                    destino = None
            except (OSError, ValueError):
                destino = None
        valido = destino is not None and WEB in destino.parents and destino.relative_to(WEB).parts[0] in ESTATICOS
        if not valido:
            pagina = WEB / "404.html"
            return self.responder(404, pagina.read_bytes() if pagina.exists() else b"No encontrado", "text/html; charset=utf-8")
        tipo = mimetypes.guess_type(destino.name)[0] or "application/octet-stream"
        if tipo.startswith("text/") or tipo in ("image/svg+xml", "application/manifest+json"):
            tipo += "; charset=utf-8"
        cache = "public, max-age=604800" if partes[0] in ("fuentes", "iconos") else "no-cache"
        extra = {"Service-Worker-Allowed": "/"} if partes[0] == "sw.js" else None
        self.responder(200, destino.read_bytes(), tipo, cache=cache, extra=extra)


def crear_servidor(dir_datos, host="127.0.0.1", puerto=8114, publico=False):
    Path(dir_datos).mkdir(parents=True, exist_ok=True)
    bd = BaseDatos(dir_datos)
    bd.preparar()
    app = Sfactura(bd, dir_datos, iteraciones=ITERACIONES)
    manejador = type("ManejadorSfactura", (Manejador,), {"app": app, "publico": publico})
    servidor = ThreadingHTTPServer((host, puerto), manejador)
    servidor.daemon_threads = True
    return servidor, app, bd


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--puerto", type=int, default=8114)
    parser.add_argument("--datos", default=str(RAIZ / "datos"), help="carpeta de datos (la base SBD, sus copias y los archivos)")
    parser.add_argument("--publico", action="store_true", help="detrás de un proxy con HTTPS: cookies Secure y X-Forwarded-For")
    parser.add_argument("--sin-registro", action="store_true", help="no deja crear cuentas nuevas desde la web")
    parser.add_argument("--sin-copias", action="store_true", help="no hace la copia diaria de la base")
    args = parser.parse_args()

    servidor, app, bd = crear_servidor(args.datos, args.host, args.puerto, args.publico)
    app.registro = not args.sin_registro
    parar = threading.Event()

    def copias():
        while not parar.is_set():
            try:
                bd.copia_diaria(14)
            except Exception as err:  # noqa: BLE001
                print(f"No se pudo hacer la copia diaria: {err}", file=sys.stderr, flush=True)
            parar.wait(6 * 3600)

    if not args.sin_copias:
        threading.Thread(target=copias, daemon=True).start()

    def al_parar(*_):
        parar.set()
        threading.Thread(target=servidor.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, al_parar)
    signal.signal(signal.SIGINT, al_parar)
    print(f"sfactura en http://{args.host}:{args.puerto} · {bd.descripcion}", flush=True)
    try:
        servidor.serve_forever()
    finally:
        bd.cerrar()


if __name__ == "__main__":
    main()
