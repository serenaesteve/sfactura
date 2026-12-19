"""Pruebas de sfactura: el núcleo fiscal, VeriFactu, la lectura, la frase y la API de punta a punta.

    python3 -m unittest discover -s pruebas -t .

La API se prueba con un Ollama falso (pruebas/ollama_falso.py): no hace falta GPU ni modelo.
"""

import http.cookiejar
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("SFACTURA_ITERACIONES", "1000")
os.environ["SFACTURA_SILENCIO"] = "1"

import servidor  # noqa: E402
from api import extraer, extras, fiscal, frase, lectura, modelos, trimestre, verifactu  # noqa: E402
from api.comun import Limitador  # noqa: E402
from pruebas import ollama_falso, smtp_falso  # noqa: E402

servidor.ITERACIONES = 1000
EJEMPLOS = Path(__file__).parent / "ejemplos"
PERFIL = {"nombre": "Lucía Ferrer Diseño", "nif": "12345678Z", "iva": 21, "irpf": 15, "vence_dias": 30}


# ── núcleo fiscal ──────────────────────────────────────────────────────

class PruebasFiscal(unittest.TestCase):
    def test_nif(self):
        for bueno in ("12345678Z", "x1234567l", "B98765431", "B-46123451", "Q2826000H"):
            self.assertTrue(fiscal.nif_valido(bueno), bueno)
        for malo in ("12345678A", "B98765430", "", "ABC", "Z0000000A"):
            self.assertFalse(fiscal.nif_valido(malo), malo)

    def test_importes(self):
        self.assertEqual(fiscal.importe_texto("1.234,56"), Decimal("1234.56"))
        self.assertEqual(fiscal.importe_texto("1,234.56"), Decimal("1234.56"))
        self.assertEqual(fiscal.importe_texto("59,82"), Decimal("59.82"))
        self.assertIsNone(fiscal.importe_texto("hola"))

    def test_fechas(self):
        self.assertEqual(fiscal.fecha("09/12/2026"), date(2026, 12, 9))
        self.assertEqual(fiscal.fecha("2026-03-05"), date(2026, 3, 5))
        encontradas = [f for f, _ in fiscal.fechas_en("Valencia, 5 de marzo de 2026. Vence 12-feb-27")]
        self.assertIn(date(2026, 3, 5), encontradas)
        self.assertIn(date(2027, 2, 12), encontradas)
        self.assertEqual(fiscal.trimestre_de(date(2026, 11, 14)), 4)

    def test_calcular_con_dos_tipos_y_retencion(self):
        t = fiscal.calcular([
            {"concepto": "Diseño", "cantidad": 2, "precio": "320", "iva": 21},
            {"concepto": "Libro", "cantidad": 1, "precio": "20", "iva": 4},
        ], irpf=15)
        self.assertEqual(t["base"], Decimal("660.00"))
        self.assertEqual(t["cuota"], Decimal("135.20"))     # 134,40 + 0,80
        self.assertEqual(t["irpf"], Decimal("99.00"))
        self.assertEqual(t["importe"], Decimal("795.20"))   # ImporteTotal de VeriFactu, sin retención
        self.assertEqual(t["total"], Decimal("696.20"))     # lo que se cobra


class PruebasVerifactu(unittest.TestCase):
    def cadena(self, n=3):
        registros, anterior = [], ""
        for i in range(1, n + 1):
            r = verifactu.registro_alta("12345678Z", f"2026-{i:04d}", date(2026, 12, i), "F1", "21.00", "121.00", anterior)
            registros.append(r)
            anterior = r["huella"]
        return registros

    def test_cadena_entera(self):
        regs = self.cadena()
        self.assertIsNone(verifactu.comprobar_cadena(regs))
        self.assertEqual(len(regs[0]["huella"]), 64)
        self.assertIn("FechaExpedicionFactura=01-12-2026", regs[0]["cadena"])
        self.assertEqual(regs[1]["anterior"], regs[0]["huella"])

    def test_cadena_manipulada(self):
        regs = self.cadena()
        regs[1]["importe"] = "1121.00"
        rota = verifactu.comprobar_cadena(regs)
        self.assertEqual(rota["posicion"], 1)

    def test_qr(self):
        url = verifactu.url_qr("12345678Z", "2026-0001", date(2026, 12, 1), "121")
        self.assertTrue(url.startswith(verifactu.URL_COTEJO))
        self.assertIn("numserie=2026-0001", url)
        self.assertIn("fecha=01-12-2026", url)


# ── lectura y validación (sin modelo) ─────────────────────────────────

@unittest.skipUnless(lectura.disponible().get("pdf"), "falta poppler-utils")
class PruebasLectura(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.l = lectura.leer((EJEMPLOS / "factura-imprenta.pdf").read_bytes())

    def test_pdf_con_texto(self):
        self.assertEqual(self.l["origen"], "pdf")
        self.assertIn("B46123451", self.l["texto"])
        self.assertTrue(self.l["filas"])

    def test_plan_b_sin_ia(self):
        v = extraer.validar({}, self.l, PERFIL)
        self.assertEqual(v["datos"]["nif"], "B46123451")
        self.assertEqual(v["datos"]["fecha"], "2026-11-14")
        self.assertEqual(Decimal(v["datos"]["total"]), Decimal("238.37"))
        self.assertIn("Imprenta", v["datos"]["proveedor"])

    def test_repara_errores_del_modelo(self):
        malo = {"proveedor": "Lucía Ferrer Diseño", "nif": "12345678Z", "numero": "FT-2026/0412",
                "fecha": "2026-01-01", "bases": [{"base": 238.37, "tipo": 21, "cuota": 41.37}], "total": 238.37}
        v = extraer.validar(malo, self.l, PERFIL)
        d = v["datos"]
        self.assertEqual(d["nif"], "B46123451")             # el propio NIF no vale como proveedor
        self.assertNotEqual(d["proveedor"], "Lucía Ferrer Diseño")
        self.assertEqual(d["fecha"], "2026-11-14")          # la fecha tiene que estar en el papel
        self.assertEqual(Decimal(str(d["bases"][0]["base"])), Decimal("197.00"))
        self.assertTrue(v["cuadra"])
        self.assertIn("fecha", v["revisar"])               # la cambió el código: que la mire

    def test_cajas(self):
        cajas = extraer.cajas_de(self.l, "numero", "FT-2026/0412")
        self.assertEqual(len(cajas), 1)
        self.assertLess(cajas[0][3], 0.4)                   # solo el número, no la fila entera


class PruebasFrase(unittest.TestCase):
    def test_iva_incluido(self):
        p = {"cliente": "Marta Ruiz", "lineas": [{"concepto": "clase de yoga", "cantidad": 1, "precio": 60, "iva": 21}],
             "precios_con_iva": False, "irpf": -1}
        b = frase.borrador(p, "Clase de yoga para Marta Ruiz, 60 euros IVA incluido", PERFIL, [])
        self.assertEqual(b["lineas"][0]["precio"], "49.5868")
        self.assertEqual(b["lineas"][0]["concepto"], "Clase de yoga")
        self.assertTrue(b["cliente_nuevo"])
        self.assertEqual(b["irpf"], "15")
        t = fiscal.calcular(b["lineas"])
        self.assertEqual(t["base"] + t["cuota"], Decimal("60.00"))

    def test_cliente_conocido_y_exento(self):
        clientes = [{"id": 7, "nombre": "Fundación Ágora Valencia", "nif": "G46000001"}]
        p = {"cliente": "fundacion agora", "lineas": [{"concepto": "Taller", "cantidad": 1, "precio": 300, "iva": 0}], "irpf": 0}
        b = frase.borrador(p, "Taller exento de IVA para la fundación Ágora, 300 €", PERFIL, clientes)
        self.assertEqual(b["cliente_id"], 7)
        self.assertEqual(b["lineas"][0]["iva"], "0")
        self.assertEqual(b["irpf"], "0")


class PruebasTrimestre(unittest.TestCase):
    def test_303_y_130(self):
        facturas = [{"id": 1, "codigo": "2026-0001", "cliente": {"nombre": "Ana"}, "estado": "emitida", "fecha": "2026-10-10", "totales": {
            "base": "1000.00", "cuota": "210.00", "irpf": "150.00", "desglose": [{"tipo": "21", "base": "1000.00", "cuota": "210.00"}]}}]
        gastos = [{"id": 1, "datos": {"proveedor": "Imprenta", "fecha": "2026-11-14", "deducir_iva": True, "deducible": 100,
                   "bases": [{"base": "200.00", "tipo": "21", "cuota": "42.00"}], "total": "242.00", "irpf": "0", "categoria": "material"}}]
        r = trimestre.calcular(2026, 4, facturas, gastos)
        self.assertEqual(Decimal(str(r["resultado_303"])), Decimal("168.00"))
        m = trimestre.modelo_130(2026, 4, facturas, gastos)
        # 20 % de (1000 − 200) = 160, menos 150 de retenciones
        self.assertEqual(Decimal(str(m["a_ingresar"])), Decimal("10.00"))


class PruebasArreglos(unittest.TestCase):
    def test_forma_juridica(self):
        casos = {"Combustibles del Saler Ss.": ("Combustibles del Saler S.L.", True), "Imprenta Turia, S.L.": ("Imprenta Turia, S.L.", False),
                 "Acme SL": ("Acme S.L.", True), "Bar, 5.L.U.": ("Bar, S.L.U.", True), "Jose Luis": ("Jose Luis", False)}
        for leido, esperado in casos.items():
            self.assertEqual(extraer.arreglar_sociedad(leido), esperado, leido)

    def test_numero_sin_modelo(self):
        casos = {"N. Ticket: T2-0088173 Fecha: 09/12/2026 Hora: 18:42": "T2-0088173", "Nº de factura: 2026/15": "2026/15",
                 "Factura nº 123 del 2 de enero de 2026": "123", "Fra. A-77 Total 12,10": "A-77", "Ticket 0045123": "0045123",
                 "IVA 21% 10,38 TOTAL 59,82 CP 46012": ""}
        for texto, esperado in casos.items():
            self.assertEqual(extraer.numero_probable(texto), esperado, texto)

    def test_periodos_y_plantillas(self):
        self.assertEqual(extras.sumar_periodo(date(2027, 1, 31), "mes", 31), date(2027, 2, 28))
        self.assertEqual(extras.sumar_periodo(date(2027, 2, 28), "mes", 31), date(2027, 3, 31))
        self.assertEqual(extras.sumar_periodo(date(2026, 11, 15), "trimestre", 15), date(2027, 2, 15))
        self.assertEqual(extras.sumar_periodo(date(2028, 2, 29), "año", 29), date(2029, 2, 28))
        self.assertEqual(extras.rellenar("Cuota de {mes} de {año} ({trimestre})", date(2027, 5, 1)), "Cuota de mayo de 2027 (2T)")

    @unittest.skipUnless(shutil.which("heif-convert"), "falta libheif-examples")
    def test_foto_heic_del_iphone(self):
        l = lectura.leer((EJEMPLOS / "tique-iphone.heic").read_bytes())
        self.assertEqual(l["tipo"], "imagen")
        self.assertIn("B98765431", l["texto"])


# ── la API de punta a punta ───────────────────────────────────────────

class Cliente:
    def __init__(self, base):
        self.base = base
        self.abridor = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def pedir(self, metodo, ruta, datos=None, crudo=None, cabeceras=None, marca=True):
        cab = dict(cabeceras or {})
        if marca:
            cab["X-Sfactura"] = "1"
        cuerpo = crudo
        if datos is not None:
            cuerpo = json.dumps(datos).encode()
            cab["Content-Type"] = "application/json"
        pet = urllib.request.Request(self.base + ruta, cuerpo, cab, method=metodo)
        try:
            with self.abridor.open(pet) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def api(self, metodo, ruta, datos=None, **kw):
        estado, cuerpo = self.pedir(metodo, ruta, datos, **kw)
        return estado, json.loads(cuerpo or b"null")

    def flujo(self, ruta, datos):
        estado, cuerpo = self.pedir("POST", ruta, datos)
        assert estado == 200, cuerpo
        return [json.loads(l) for l in cuerpo.decode().splitlines() if l.strip()]

    def registrar(self, correo, nombre="Lucía"):
        return self.api("POST", "/api/registro", {"nombre": nombre, "correo": correo, "contrasena": "secreto-largo"})

    def subir(self, archivo):
        return self.api("POST", "/api/gastos", crudo=(EJEMPLOS / archivo).read_bytes(), cabeceras={"X-Nombre": archivo})


class PruebasApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ollama = ollama_falso.arrancar()
        modelos.OLLAMA = f"http://127.0.0.1:{cls.ollama.server_address[1]}"
        cls.datos = tempfile.mkdtemp(prefix="sfactura-pruebas-")
        cls.srv, cls.app, cls.bd = servidor.crear_servidor(cls.datos, puerto=0)
        cls.app.limite_registro = Limitador(100, 3600)   # aquí se crean muchas cuentas desde la misma IP
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.ollama.shutdown()
        shutil.rmtree(cls.datos, ignore_errors=True)

    def nueva_cuenta(self, correo):
        c = Cliente(self.base)
        estado, yo = c.registrar(correo)
        self.assertEqual(estado, 200, yo)
        estado, p = c.api("PUT", "/api/perfil", {"nombre": "Lucía Ferrer Diseño", "nif": "12345678Z", "direccion": "C/ de la Paz, 14",
                                                  "cp": "46003", "ciudad": "Valencia", "iban": "ES91 2100 0418 4502 0005 1332"})
        self.assertEqual(estado, 200, p)
        self.assertTrue(p["completo"])
        return c

    def test_proteccion(self):
        c = Cliente(self.base)
        self.assertEqual(c.api("GET", "/api/gastos")[0], 401)
        self.assertEqual(c.api("POST", "/api/registro", {"nombre": "x", "correo": "a@b.es", "contrasena": "12345678"}, marca=False)[0], 403)
        estado, _ = c.api("PUT", "/api/perfil", {"iban": "ES00 0000"})
        self.assertEqual(estado, 401)
        # rutas que mandan los bots: 404 limpio, sin fallo del servidor
        for ruta in ("/vite/@id/" + "a%60" * 400, "/js/" + "x" * 5000 + ".js", "/../servidor.py", "/datos/sfactura.base"):
            self.assertEqual(c.pedir("GET", ruta)[0], 404, ruta[:40])
        self.assertEqual(c.pedir("GET", "/js/app.js")[0], 200)

    def test_gasto_leido_y_confirmado(self):
        c = self.nueva_cuenta("gasto@ejemplo.es")
        estado, g = c.subir("tique-gasolinera.jpg")
        self.assertEqual(estado, 200, g)
        self.assertEqual(g["estado"], "pendiente")
        self.assertGreater(len(g["documento"]["palabras"]), 20)
        eventos = c.flujo(f"/api/gastos/{g['id']}/leer", {})
        self.assertIn("campo", [e["tipo"] for e in eventos])
        fin = eventos[-1]["gasto"]
        self.assertEqual(fin["nif"], "B98765431")
        self.assertEqual(Decimal(str(fin["total"])), Decimal("59.82"))
        self.assertEqual(fin["estado"], "revisar")
        self.assertIn("total", fin["cajas"])
        estado, conf = c.api("PUT", f"/api/gastos/{g['id']}", {"datos": {"proveedor": "Combustibles del Saler S.L."}, "confirmar": True})
        self.assertEqual(conf["estado"], "confirmado")
        self.assertEqual(c.pedir("GET", f"/api/archivos/{g['documento']['id']}/vista/0")[1][:3], b"\xff\xd8\xff")

        # otra cuenta no lo ve, ni su documento
        otra = self.nueva_cuenta("otra@ejemplo.es")
        self.assertEqual(otra.api("GET", f"/api/gastos/{g['id']}")[0], 404)
        self.assertEqual(otra.pedir("GET", f"/api/archivos/{g['documento']['id']}")[0], 404)

    def test_sin_ia_hay_plan_b(self):
        c = self.nueva_cuenta("sinia@ejemplo.es")
        _, g = c.subir("factura-imprenta.pdf")
        self.ollama.caido = True
        try:
            eventos = c.flujo(f"/api/gastos/{g['id']}/leer", {})
        finally:
            self.ollama.caido = False
        fin = eventos[-1]["gasto"]
        self.assertTrue(fin["sin_ia"])
        self.assertEqual(fin["nif"], "B46123451")
        self.assertEqual(Decimal(str(fin["total"])), Decimal("238.37"))

    def test_facturas_y_verifactu(self):
        c = self.nueva_cuenta("factura@ejemplo.es")
        _, cli = c.api("POST", "/api/clientes", {"nombre": "Estudio Norte S.L.", "nif": "B12345674", "direccion": "Av. del Puerto, 120", "ciudad": "Valencia"})
        _, f = c.api("POST", "/api/facturas", {"cliente_id": cli["id"], "lineas": [{"concepto": "Diseño de logo", "cantidad": 1, "precio": 450}]})
        self.assertEqual(f["estado"], "borrador")
        estado, e = c.api("POST", f"/api/facturas/{f['id']}/emitir", {})
        self.assertEqual(estado, 200, e)
        anio = date.today().year
        self.assertEqual(e["codigo"], f"{anio}-0001")
        self.assertEqual(e["tipo"], "F1")
        self.assertEqual(len(e["registro"]["huella"]), 64)

        # una factura emitida ya no se toca ni se borra
        self.assertEqual(c.api("PUT", f"/api/facturas/{f['id']}", {"notas": "cambio"})[0], 409)
        self.assertNotEqual(c.api("DELETE", f"/api/facturas/{f['id']}")[0], 200)

        _, copia = c.api("POST", f"/api/facturas/{f['id']}/duplicar", {})
        _, e2 = c.api("POST", f"/api/facturas/{copia['id']}/emitir", {})
        self.assertEqual(e2["codigo"], f"{anio}-0002")

        _, r = c.api("POST", f"/api/facturas/{f['id']}/rectificar", {"motivo": "El precio era otro"})
        _, r2 = c.api("POST", f"/api/facturas/{r['id']}/emitir", {})
        self.assertEqual(r2["codigo"], f"R{anio}-0001")
        self.assertEqual(r2["tipo"], "R1")
        self.assertEqual(Decimal(str(r2["totales"]["total"])), Decimal(str(e["totales"]["total"])) * -1)

        estado, pdf = c.pedir("GET", f"/api/facturas/{f['id']}/pdf")
        self.assertEqual(estado, 200)
        self.assertTrue(pdf.startswith(b"%PDF-"))
        _, v = c.api("GET", "/api/verifactu")
        self.assertEqual(len(v["registros"]), 3)
        self.assertFalse(v["rota"])

    def test_frase(self):
        c = self.nueva_cuenta("frase@ejemplo.es")
        eventos = c.flujo("/api/frase", {"texto": "3 horas de diseño web a Ana López a 40 €, con IRPF"})
        fin = eventos[-1]
        self.assertEqual(fin["tipo"], "fin", fin)
        self.assertEqual(fin["factura"]["estado"], "borrador")
        self.assertTrue(fin["factura"]["lineas"])

    def test_resumen_libro_exportar_y_baja(self):
        c = self.nueva_cuenta("resumen@ejemplo.es")
        hoy = date.today()
        t = fiscal.trimestre_de(hoy)
        _, f = c.api("POST", "/api/facturas", {"cliente": {"nombre": "Ana López", "nif": "12345678Z"},
                                              "lineas": [{"concepto": "Clases", "cantidad": 1, "precio": 100, "iva": 21}]})
        c.api("POST", f"/api/facturas/{f['id']}/emitir", {})
        estado, r = c.api("GET", f"/api/resumen?anio={hoy.year}&t={t}")
        self.assertEqual(estado, 200, r)
        self.assertEqual(Decimal(str(r["ingresos"])), Decimal("100.00"))
        estado, x = c.pedir("GET", f"/api/libro.xlsx?anio={hoy.year}&t={t}")
        self.assertEqual(estado, 200)
        self.assertTrue(x.startswith(b"PK"))
        _, ex = c.api("GET", "/api/exportar")
        self.assertEqual(len(ex["facturas"]), 1)

        _, g = c.subir("factura-imprenta.pdf")
        carpeta = Path(self.datos) / "archivos"
        antes = len(list(carpeta.rglob("*")))
        estado, _ = c.api("DELETE", "/api/yo", {"contrasena": "secreto-largo"})
        self.assertEqual(estado, 200)
        self.assertLess(len(list(carpeta.rglob("*"))), antes)
        self.assertEqual(c.api("GET", "/api/gastos")[0], 401)


    # ── mejoras: proveedores, cobros, recurrentes, presupuestos y correo ──

    def test_proveedor_recordado_y_lectura_sin_modelo(self):
        c = self.nueva_cuenta("memoria@ejemplo.es")
        _, g = c.subir("tique-gasolinera.jpg")
        c.flujo(f"/api/gastos/{g['id']}/leer", {})
        estado, conf = c.api("PUT", f"/api/gastos/{g['id']}", {"datos": {"proveedor": "Combustibles del Saler S.L.",
                                                                         "categoria": "transporte", "deducible": 50}, "confirmar": True})
        self.assertEqual(estado, 200, conf)
        _, pv = c.api("GET", "/api/proveedores")
        self.assertEqual([(p["nombre"], p["nif"], p["deducible"]) for p in pv["proveedores"]],
                         [("Combustibles del Saler S.L.", "B98765431", 50)])

        # el mismo proveedor otra vez: lo lee el código, sin llamar al modelo
        _, g2 = c.subir("tique-gasolinera.jpg")
        antes = len(self.ollama.llamadas)
        eventos = c.flujo(f"/api/gastos/{g2['id']}/leer", {})
        self.assertEqual(len(self.ollama.llamadas), antes)
        self.assertIn({"tipo": "fase", "fase": "memoria"}, eventos)
        fin = eventos[-1]["gasto"]
        self.assertTrue(fin["rapido"])
        self.assertTrue(fin["recordado"])
        self.assertEqual(fin["proveedor"], "Combustibles del Saler S.L.")
        self.assertEqual((fin["categoria"], fin["deducible"]), ("transporte", 50))
        self.assertEqual(Decimal(str(fin["total"])), Decimal("59.82"))
        self.assertEqual(fin["numero"], "T2-0088173")
        self.assertEqual(fin["duplicado"]["id"], g["id"])

        # la huella del NIF no vale en otra cuenta
        otra = self.nueva_cuenta("memoria2@ejemplo.es")
        self.assertEqual(otra.api("GET", "/api/proveedores")[1]["proveedores"], [])
        self.assertEqual(otra.api("DELETE", f"/api/proveedores/{pv['proveedores'][0]['id']}")[0], 404)
        self.assertEqual(c.api("DELETE", f"/api/proveedores/{pv['proveedores'][0]['id']}")[0], 200)
        self.assertEqual(c.api("GET", "/api/proveedores")[1]["proveedores"], [])

    def emitida(self, c, dias_atras=0, vence=None, precio=100, concepto="Diseño"):
        fecha = date.today() - timedelta(days=dias_atras)
        datos = {"fecha": fecha.isoformat(), "cliente": {"nombre": "Estudio Norte S.L.", "nif": "B12345674", "correo": "norte@ejemplo.es"},
                 "lineas": [{"concepto": concepto, "cantidad": 1, "precio": precio, "iva": 21}], "irpf": 0}
        if vence:
            datos["vencimiento"] = vence.isoformat()
        _, f = c.api("POST", "/api/facturas", datos)
        estado, e = c.api("POST", f"/api/facturas/{f['id']}/emitir", {})
        self.assertEqual(estado, 200, e)
        return e

    def test_cobros(self):
        c = self.nueva_cuenta("cobros@ejemplo.es")
        vieja = self.emitida(c, 40, vence=date.today() - timedelta(days=10))
        nueva = self.emitida(c, 0, vence=date.today() + timedelta(days=30), precio=200)
        self.assertEqual(vieja["cobro"], "vencida")
        self.assertEqual(nueva["cobro"], "pendiente")
        _, l = c.api("GET", "/api/facturas")
        self.assertEqual(l["por_cobrar"], {"n": 2, "total": "363.00", "vencidas": 1, "total_vencido": "121.00"})

        self.assertEqual(c.api("PUT", f"/api/facturas/{vieja['id']}/cobro", {"fecha": (date.today() + timedelta(days=1)).isoformat()})[0], 400)
        estado, cobrada = c.api("PUT", f"/api/facturas/{vieja['id']}/cobro", {})
        self.assertEqual((estado, cobrada["cobro"], cobrada["cobrada_en"]), (200, "cobrada", date.today().isoformat()))
        _, l = c.api("GET", "/api/facturas")
        self.assertEqual(l["por_cobrar"]["vencidas"], 0)
        self.assertEqual(c.api("PUT", f"/api/facturas/{vieja['id']}/cobro", {"cobrada": False})[1]["cobro"], "vencida")

        # una rectificativa que la deja a cero: ya no se debe nada
        _, r = c.api("POST", f"/api/facturas/{nueva['id']}/rectificar", {"motivo": "Anulada"})
        _, r = c.api("POST", f"/api/facturas/{r['id']}/emitir", {})
        _, n2 = c.api("GET", f"/api/facturas/{nueva['id']}")
        self.assertEqual((n2["debe"], n2["cobro"]), ("0.00", None))
        self.assertEqual(c.api("PUT", f"/api/facturas/{r['id']}/cobro", {})[0], 400)
        _, res = c.api("GET", f"/api/resumen?anio={date.today().year}&t={fiscal.trimestre_de(date.today())}")
        self.assertEqual(res["por_cobrar"]["n"], 1)

    def test_facturas_que_se_repiten(self):
        c = self.nueva_cuenta("repite@ejemplo.es")
        e = self.emitida(c, 0, concepto="Mantenimiento web de {mes}")
        self.assertEqual(c.api("POST", "/api/recurrentes", {"factura_id": e["id"], "cada": "semana"})[0], 400)
        self.assertEqual(c.api("POST", "/api/recurrentes", {"factura_id": e["id"], "proxima": "2001-01-01"})[0], 400)
        estado, rec = c.api("POST", "/api/recurrentes", {"factura_id": e["id"], "cada": "mes"})
        self.assertEqual(estado, 200, rec)
        self.assertGreater(rec["proxima"], date.today().isoformat())
        _, rec = c.api("PUT", f"/api/recurrentes/{rec['id']}", {"proxima": date.today().isoformat()})

        _, l = c.api("GET", "/api/facturas")
        self.assertEqual(l["preparadas"], 1)
        borrador = next(f for f in l["facturas"] if f["estado"] == "borrador")
        self.assertEqual(borrador["concepto"], f"Mantenimiento web de {fiscal.NOMBRES_MES[date.today().month - 1]}")
        self.assertEqual(borrador["cliente"]["nombre"], "Estudio Norte S.L.")
        self.assertEqual(c.api("GET", "/api/facturas")[1]["preparadas"], 0)
        _, lr = c.api("GET", "/api/recurrentes")
        self.assertGreater(lr["recurrentes"][0]["proxima"], date.today().isoformat())

        self.assertFalse(c.api("PUT", f"/api/recurrentes/{rec['id']}", {"activa": False})[1]["activa"])
        otra = self.nueva_cuenta("repite2@ejemplo.es")
        self.assertEqual(otra.api("DELETE", f"/api/recurrentes/{rec['id']}")[0], 404)
        self.assertEqual(c.api("DELETE", f"/api/recurrentes/{rec['id']}")[0], 200)

    def test_presupuestos(self):
        c = self.nueva_cuenta("presu@ejemplo.es")
        anio = date.today().year
        datos = {"cliente": {"nombre": "Ana López", "nif": "12345678Z"},
                 "lineas": [{"concepto": "Web de la tienda", "cantidad": 1, "precio": 1200, "iva": 21}], "irpf": 0}
        estado, p = c.api("POST", "/api/presupuestos", datos)
        self.assertEqual(estado, 200, p)
        self.assertEqual((p["codigo"], p["estado"], p["total"]), (f"P{anio}-001", "abierto", "1452.00"))
        self.assertEqual(p["vencimiento"], (date.today() + timedelta(days=30)).isoformat())
        self.assertEqual(c.api("POST", "/api/presupuestos", datos)[1]["codigo"], f"P{anio}-002")
        estado, pdf = c.pedir("GET", f"/api/presupuestos/{p['id']}/pdf")
        self.assertTrue(pdf.startswith(b"%PDF-"))

        estado, r = c.api("POST", f"/api/presupuestos/{p['id']}/facturar", {})
        self.assertEqual(estado, 200, r)
        self.assertEqual(r["presupuesto"]["estado"], "aceptado")
        self.assertEqual(r["factura"]["estado"], "borrador")
        self.assertIn(f"P{anio}-001", r["factura"]["notas"])
        self.assertEqual(r["factura"]["totales"]["total"], "1452.00")
        self.assertEqual(c.api("POST", f"/api/presupuestos/{p['id']}/facturar", {})[0], 409)
        self.assertEqual(c.api("PUT", f"/api/presupuestos/{p['id']}", {"lineas": []})[0], 409)

        otra = self.nueva_cuenta("presu2@ejemplo.es")
        self.assertEqual(otra.api("GET", f"/api/presupuestos/{p['id']}")[0], 404)
        eventos = c.flujo("/api/frase", {"texto": "2 horas de formación a Ana López a 50", "destino": "presupuesto"})
        self.assertEqual(eventos[-1]["presupuesto"]["codigo"], f"P{anio}-003")
        _, l = c.api("GET", "/api/presupuestos")
        self.assertEqual(len(l["presupuestos"]), 3)

    def test_envio_por_correo(self):
        smtp = smtp_falso.arrancar()
        self.app.correo_privado = True
        try:
            c = self.nueva_cuenta("correo@ejemplo.es")
            e = self.emitida(c)
            self.assertEqual(c.api("POST", f"/api/facturas/{e['id']}/enviar", {"para": "norte@ejemplo.es"})[0], 400)
            ajustes = {"host": "127.0.0.1", "puerto": smtp.server_address[1], "seguridad": "ninguna", "usuario": "lucia",
                       "contrasena": "clave-buena", "remitente": "lucia@ejemplo.es"}
            estado, cfg = c.api("PUT", "/api/correo", ajustes)
            self.assertEqual(estado, 200, cfg)
            self.assertTrue(cfg["configurado"] and cfg["tiene_contrasena"])
            self.assertNotIn("clave-buena", json.dumps(c.api("GET", "/api/correo")[1]))

            estado, env = c.api("POST", f"/api/facturas/{e['id']}/enviar", {"para": "norte@ejemplo.es", "mensaje": "Hola"})
            self.assertEqual(estado, 200, env)
            self.assertTrue(env["enviada_en"])
            self.assertEqual(env["envio"]["para"], ["norte@ejemplo.es"])
            m = smtp.mensajes[-1]
            self.assertEqual(m["para"], ["norte@ejemplo.es"])
            adjuntos = [(a.get_filename(), a.get_content()[:5]) for a in m["mensaje"].iter_attachments()]
            self.assertEqual(adjuntos, [(f"factura-{e['codigo']}.pdf", b"%PDF-")])
            self.assertIn(e["codigo"], m["mensaje"]["Subject"])

            _, p = c.api("POST", "/api/presupuestos", {"cliente": {"nombre": "Ana"}, "lineas": [{"concepto": "Web", "precio": 10}]})
            self.assertEqual(c.api("POST", f"/api/presupuestos/{p['id']}/enviar", {"para": "ana@ejemplo.es"})[0], 200)
            self.assertTrue(smtp.mensajes[-1]["mensaje"]["Subject"].startswith("Presupuesto"))
            _, b = c.api("POST", "/api/facturas", {"lineas": [{"concepto": "x", "precio": 1}]})
            self.assertEqual(c.api("POST", f"/api/facturas/{b['id']}/enviar", {"para": "a@ejemplo.es"})[0], 400)
            self.assertEqual(c.api("POST", f"/api/facturas/{e['id']}/enviar", {"para": "no-es-correo"})[0], 400)
            self.assertEqual(c.api("POST", "/api/correo/probar", {})[1]["para"], "correo@ejemplo.es")

            c.api("PUT", "/api/correo", {**ajustes, "contrasena": "otra"})
            estado, err = c.api("POST", "/api/correo/probar", {})
            self.assertEqual(estado, 400)
            self.assertIn("contraseña", err["error"])
            self.app.correo_privado = False
            estado, err = c.api("POST", "/api/correo/probar", {})
            self.assertEqual(estado, 400)
            self.assertIn("internet", err["error"])
        finally:
            self.app.correo_privado = False
            smtp.shutdown()


if __name__ == "__main__":
    unittest.main()
