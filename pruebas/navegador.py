"""Prueba de punta a punta en un navegador de verdad (Chromium con Playwright), con el Ollama falso.

    python pruebas/navegador.py [carpeta-capturas]     # por defecto, pruebas/capturas

Arranca sfactura en un puerto libre con una base temporal y hace lo que haría una persona: crear la
cuenta (y guardar la clave de recuperación), rellenar sus datos fiscales, subir un tique y una factura,
ver cómo la IA los lee, confirmar uno, preparar una factura con una frase, emitirla, mirar el registro
VeriFactu y el trimestre, salir y volver a entrar. Hace capturas en escritorio y móvil, en claro y
oscuro, y comprueba que en el móvil no hay scroll horizontal. Falla (código 1) a la primera
comprobación que no se cumpla o si la consola del navegador tiene errores.
"""

import os
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path

os.environ.setdefault("SFACTURA_ITERACIONES", "1000")
os.environ["SFACTURA_SILENCIO"] = "1"
RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from playwright.sync_api import expect, sync_playwright  # noqa: E402

import servidor  # noqa: E402
from api import modelos  # noqa: E402
from pruebas import ollama_falso  # noqa: E402

CAPTURAS = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "capturas"
CAPTURAS.mkdir(parents=True, exist_ok=True)
EJEMPLOS = Path(__file__).resolve().parent / "ejemplos"
servidor.ITERACIONES = 1000
CORREO, CLAVE = "lucia@ejemplo.es", "una-contraseña-larga"


def main():
    ollama = ollama_falso.arrancar(pausa=0.02)
    modelos.OLLAMA = f"http://127.0.0.1:{ollama.server_address[1]}"
    datos = tempfile.mkdtemp(prefix="sfactura-navegador-")
    srv, app, bd = servidor.crear_servidor(datos, puerto=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    errores = []
    pasos = 0
    ultima = [None]   # la página abierta, para hacerle una captura si algo falla

    def ok(texto):
        nonlocal pasos
        pasos += 1
        print(f"  ✓ {texto}")

    def vigilar(pag):
        pag.on("console", lambda m: m.type == "error" and "status of 4" not in m.text and errores.append(m.text))
        pag.on("pageerror", lambda e: errores.append(str(e)))

    def entrar(pag):
        pag.goto(base)
        f = pag.locator("#form-entrar")
        f.locator("[name=correo]").fill(CORREO)
        f.locator("[name=contrasena]").fill(CLAVE)
        f.locator("button[type=submit]").click()
        expect(pag.locator("#app")).to_be_visible()

    try:
        with sync_playwright() as p:
            nav = p.chromium.launch()
            try:
                ctx = nav.new_context(viewport={"width": 1440, "height": 900}, locale="es-ES")
                pag = ctx.new_page()
                ultima[0] = pag
                vigilar(pag)

                # ── alta ──
                pag.goto(base)
                expect(pag.locator("#acceso")).to_be_visible()
                pag.wait_for_timeout(1800)          # que termine la demo de la portada
                pag.screenshot(path=CAPTURAS / "01-portada.png")
                pag.click("#ir-registro")
                f = pag.locator("#form-registro")
                f.locator("[name=contrasena]").fill("corta")
                f.locator("[name=nombre]").fill("Lucía Ferrer")
                f.locator("[name=correo]").fill(CORREO)
                f.locator("button[type=submit]").click()
                expect(f.locator(".aviso-form")).to_contain_text("8 caracteres")
                ok("el registro avisa de una contraseña corta")
                f.locator("[name=contrasena]").fill(CLAVE)
                f.locator("button[type=submit]").click()
                modal = pag.locator("#modal")
                expect(modal).to_contain_text("clave de recuperación")
                clave = modal.locator(".clave-rescate").inner_text()
                assert re.fullmatch(r"[A-Z0-9]{4}(-[A-Z0-9]{4}){5}", clave.strip()), clave
                seguir = modal.locator("button.boton-principal")
                expect(seguir).to_be_disabled()
                modal.locator("input[type=checkbox]").check()
                seguir.click()
                expect(pag).to_have_url(re.compile(r"#/ajustes"))
                ok("cuenta creada; la clave de recuperación hay que confirmarla antes de seguir")

                # ── datos fiscales ──
                v = pag.locator("#vista")
                v.locator("[name=nif]").first.fill("12345678A")
                v.locator("form").first.locator("button[type=submit]").click()
                expect(v.locator("form").first).to_contain_text("NIF")
                v.locator("[name=nif]").first.fill("12345678Z")
                v.locator("[name=direccion]").first.fill("C/ de la Paz, 14")
                v.locator("[name=ciudad]").first.fill("Valencia")
                v.locator("[name=cp]").first.fill("46003")
                v.locator("[name=iban]").first.fill("ES91 2100 0418 4502 0005 1332")
                v.locator("form").first.locator("button[type=submit]").click()
                expect(pag.locator(".aviso-flotante").last).to_contain_text("guardados")
                pag.screenshot(path=CAPTURAS / "02-ajustes.png")
                ok("datos fiscales: rechaza un NIF con la letra mal y guarda el bueno")

                # ── gastos: subir dos y dejar que la IA los lea ──
                pag.goto(base + "/#/gastos")
                expect(v).to_contain_text("Sube tus facturas de gasto")
                pag.set_input_files("#archivos", [str(EJEMPLOS / "tique-gasolinera.jpg"), str(EJEMPLOS / "factura-imprenta.pdf")])
                filas = v.locator(".asiento")
                expect(filas).to_have_count(2, timeout=20000)
                expect(v.locator(".estado.revisar")).to_have_count(2, timeout=60000)
                expect(v.locator(".cola")).to_be_hidden()
                expect(pag.locator("#pendientes")).to_have_text("2")
                pag.screenshot(path=CAPTURAS / "03-gastos.png")
                ok("dos documentos subidos y leídos por la IA, uno detrás de otro")

                v.locator(".asiento", has_text="Imprenta").first.click()
                expect(pag).to_have_url(re.compile(r"#/gastos/\d+"))
                expect(v.locator("[name=nif]")).to_have_value("B46123451")
                expect(v.locator(".cuadre")).to_contain_text("Cuadra")
                expect(v.locator(".caja").first).to_be_visible()
                pag.screenshot(path=CAPTURAS / "04-gasto.png")
                v.locator(".ficha-pie button.boton-principal").click()
                expect(v.locator(".estado.confirmado")).to_be_visible()
                expect(pag.locator("#pendientes")).to_have_text("1")
                ok("la ficha marca en el papel lo leído, cuadra y se confirma")

                # ── el mismo proveedor otra vez: se lee sin el modelo ──
                llamadas = len(ollama.llamadas)
                pag.set_input_files("#archivos", [str(EJEMPLOS / "factura-imprenta.pdf")])
                expect(pag).to_have_url(re.compile(r"#/gastos/\d+"), timeout=20000)
                expect(v.locator(".fase.conocido")).to_contain_text("ya conocía a este proveedor", timeout=20000)
                expect(v.locator("[name=nif]")).to_have_value("B46123451")
                assert len(ollama.llamadas) == llamadas, "ha llamado al modelo con un proveedor conocido"
                pag.screenshot(path=CAPTURAS / "04b-gasto-conocido.png")
                ok("un proveedor conocido se lee al momento, sin llamar al modelo")

                # ── factura desde una frase ──
                pag.goto(base + "/#/facturas")
                pag.fill("input[name=frase]", "3 horas de diseño web a Ana López a 40 €")
                pag.press("input[name=frase]", "Enter")
                expect(pag).to_have_url(re.compile(r"#/facturas/\d+"), timeout=30000)
                papel = v.locator(".hoja-factura")
                expect(papel).to_contain_text("BORRADOR")
                v.locator("[name=cliente_nif]").fill("12345678Z")
                v.locator("[name=cliente_direccion]").fill("C/ Mayor, 3")
                pag.wait_for_timeout(1200)          # el guardado automático
                pag.screenshot(path=CAPTURAS / "05-editor.png")
                v.get_by_role("button", name="Emitir factura").click()
                pag.locator("#confirmar-si").click()
                expect(v.locator(".hf-sello")).to_be_visible(timeout=10000)
                expect(papel).to_contain_text(re.compile(r"\d{4}-0001"))
                expect(v.locator(".verifactu")).to_contain_text("Huella")
                pag.screenshot(path=CAPTURAS / "06-emitida.png", full_page=True)
                ok("la frase da un borrador; emitida lleva número 0001, sello y registro VeriFactu")

                with pag.expect_download() as descarga:
                    v.get_by_role("link", name=re.compile("Descargar PDF")).or_(v.get_by_role("button", name=re.compile("Descargar PDF"))).first.click()
                ruta = descarga.value.path()
                assert Path(ruta).read_bytes().startswith(b"%PDF-")
                ok("el PDF se descarga")

                # ── cobro, repetir y enviar ──
                cobro = v.locator(".cobro")
                expect(cobro.locator(".estado")).to_have_text("Por cobrar")
                cobro.get_by_role("button", name="Marcar como cobrada").click()
                expect(cobro.locator(".estado")).to_have_text("Cobrada")
                ok("la factura se marca como cobrada")
                v.get_by_role("button", name="Enviar").click()
                expect(pag.locator("#modal")).to_contain_text("Abrir mi correo")
                pag.keyboard.press("Escape")
                v.get_by_role("button", name="Repetir").click()
                expect(pag.locator("#modal")).to_contain_text("nunca se emite sola")
                pag.screenshot(path=CAPTURAS / "06b-repetir.png")
                pag.locator("#modal button[value=si]").click()
                expect(pag.locator(".aviso-flotante").last).to_contain_text("cada mes")
                pag.goto(base + "/#/facturas")
                expect(v.locator(".repiten")).to_contain_text("cada mes")
                expect(v.locator(".asiento .estado")).to_have_text("Cobrada")
                pag.screenshot(path=CAPTURAS / "06c-facturas.png", full_page=True)
                ok("sin correo conectado ofrece el programa de correo; la factura se repite cada mes")

                # ── presupuesto desde una frase, y a factura ──
                pag.goto(base + "/#/presupuestos")
                expect(v).to_contain_text("Aún no has hecho ningún presupuesto")
                pag.fill("input[name=frase]", "2 horas de formación a Marta Ruiz a 50")
                pag.press("input[name=frase]", "Enter")
                expect(pag).to_have_url(re.compile(r"#/presupuestos/\d+"), timeout=30000)
                expect(v.locator(".hoja-factura")).to_contain_text("PRESUPUESTO")
                expect(v.locator(".hoja-factura")).to_contain_text(re.compile(r"P\d{4}-001"))
                expect(v.locator(".hoja-factura")).to_contain_text("Válido hasta")
                pag.wait_for_timeout(600)
                pag.screenshot(path=CAPTURAS / "08-presupuesto.png")
                v.get_by_role("button", name="Convertir en factura").click()
                pag.locator("#confirmar-si").click()
                expect(pag).to_have_url(re.compile(r"#/facturas/\d+"), timeout=10000)
                expect(v.locator("[name=notas]")).to_have_value(re.compile(r"presupuesto P\d{4}-001"))
                pag.goto(base + "/#/presupuestos")
                expect(v.locator(".asiento .estado")).to_have_text("Aceptado")
                ok("el presupuesto sale de una frase con su número y se convierte en factura")

                # ── ajustes: proveedores recordados ──
                pag.goto(base + "/#/ajustes")
                expect(v.locator("#proveedores")).to_contain_text("B46123451")
                expect(v.locator("#correo")).to_contain_text("Sin conectar")
                ok("ajustes enseña los proveedores recordados y el correo sin conectar")

                # ── trimestre ──
                pag.goto(base + "/#/")
                expect(v.locator(".cifras")).to_contain_text("€")
                expect(v.locator(".rio-marca")).to_have_count(2)
                pag.screenshot(path=CAPTURAS / "07-trimestre.png", full_page=True)
                ok("el trimestre pinta la factura arriba y el gasto confirmado abajo")

                # ── salir y entrar ──
                pag.click("#boton-cuenta")
                pag.click("#boton-salir")
                expect(pag.locator("#acceso")).to_be_visible()
                entrar(pag)
                pag.goto(base + "/#/facturas")
                expect(v.locator(".asiento")).to_have_count(2)
                ok("al volver a entrar, todo sigue ahí (descifrado con la contraseña)")
                ctx.close()

                # ── móvil y modo oscuro ──
                for tema in ("light", "dark"):
                    movil = nav.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True,
                                            has_touch=True, color_scheme=tema, locale="es-ES")
                    pm = movil.new_page()
                    ultima[0] = pm
                    vigilar(pm)
                    entrar(pm)
                    for ruta, nombre in (("#/", "trimestre"), ("#/gastos", "gastos"), ("#/gastos/1", "gasto"),
                                         ("#/facturas", "facturas"), ("#/facturas/nueva", "nueva"), ("#/facturas/1", "emitida"),
                                         ("#/presupuestos", "presupuestos"), ("#/presupuestos/1", "presupuesto"), ("#/ajustes", "ajustes")):
                        pm.goto(f"{base}/{ruta}")
                        pm.wait_for_timeout(900)
                        ancho = pm.evaluate("document.documentElement.scrollWidth")
                        assert ancho <= 390, f"scroll horizontal en {nombre} ({tema}): {ancho}px"
                        pm.screenshot(path=CAPTURAS / f"movil-{tema}-{nombre}.png", full_page=True)
                    movil.close()
                ok("móvil en claro y oscuro, sin scroll horizontal")

            except Exception:
                try:
                    ultima[0].screenshot(path=CAPTURAS / "fallo.png", full_page=True)
                    print(f"  (captura del momento del fallo: {CAPTURAS / 'fallo.png'})")
                except Exception:
                    pass
                raise
            nav.close()
        if errores:
            raise AssertionError("errores en la consola:\n" + "\n".join(errores))
        print(f"\n{pasos} comprobaciones superadas. Capturas en {CAPTURAS}")
        return 0
    except Exception as err:
        print(f"\n✗ {err}")
        return 1
    finally:
        srv.shutdown()
        ollama.shutdown()
        shutil.rmtree(datos, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
