"""Un Ollama de mentira para las pruebas: /api/chat en directo, con el JSON que pide cada esquema.

    python3 pruebas/ollama_falso.py 11500

- Leer un gasto (el esquema trae «proveedor»): saca los datos del texto con reglas sencillas, como
  lo haría el modelo con un documento claro. Si el texto dice «ROMPE-IA», devuelve un JSON vacío
  para probar que el código arregla lo que falta.
- Factura desde una frase (el esquema trae «lineas»): «N horas de X a Cliente a P».
- Si `servidor.caido` es True, contesta con un error 500 (para probar el plan B sin IA).
"""

import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _importe(t):
    return float(t.replace(".", "").replace(",", "."))


def leer_gasto(texto):
    if "ROMPE-IA" in texto:
        return {"proveedor": "", "nif": "", "numero": "", "fecha": "", "concepto": "", "categoria": "otros",
                "bases": [], "irpf": 0, "total": 0}
    lineas = [l for l in texto.split("Texto del documento:\n", 1)[-1].splitlines() if l.strip()]
    proveedor = next((l.strip() for l in lineas if sum(c.isalpha() for c in l) > 5 and "FACTURA" not in l.upper()), "")
    nif = re.search(r"(?:NIF|CIF)[:\s]+([A-Z0-9-]{9,11})", texto.split("Texto del documento:")[-1])
    numero = re.search(r"(?:N\. Ticket|Factura n[ºo.]?|FT-)\s*:?\s*([\w/-]+)", texto)
    fecha = re.search(r"(\d{2})/(\d{2})/(\d{4})", texto)
    total = re.search(r"TOTAL[^\d]*([\d.,]+)", texto)
    base = re.search(r"BASE IMPONIBLE[^\d]*([\d.,]+)", texto, re.I)
    iva = re.search(r"IVA (\d+)\s?%[^\d]*([\d.,]+)", texto)
    bases = []
    if base and iva:
        bases = [{"base": _importe(base.group(1)), "tipo": int(iva.group(1)), "cuota": _importe(iva.group(2))}]
    return {
        "proveedor": proveedor, "nif": nif.group(1) if nif else "", "numero": numero.group(1) if numero else "",
        "fecha": f"{fecha.group(3)}-{fecha.group(2)}-{fecha.group(1)}" if fecha else "",
        "concepto": "Gasolina" if "GASOLINA" in texto else "Material", "categoria": "transporte" if "GASOLINA" in texto else "material",
        "bases": bases, "irpf": 0, "total": _importe(total.group(1)) if total else 0,
    }


def frase(texto):
    f = texto.split("Frase:", 1)[-1]
    m = re.search(r"(\d+)\s+horas? de ([\w ]+?) (?:a|para) ([A-ZÁÉÍÓÚ][\w ]+?) a (\d+)", f)
    if m:
        lineas = [{"concepto": m.group(2).capitalize(), "cantidad": int(m.group(1)), "precio": float(m.group(4)), "iva": 21}]
        cliente = m.group(3)
    else:
        lineas = [{"concepto": f.strip().capitalize(), "cantidad": 1, "precio": 100, "iva": 21}]
        cliente = ""
    return {"cliente": cliente, "lineas": lineas, "precios_con_iva": False, "irpf": 15 if "IRPF" in f else -1,
            "fecha": "", "vence_en_dias": 30 if "30 días" in f else 0, "notas": ""}


class Manejador(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.llamadas.append((self.path, cuerpo))
        if self.server.caido:
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": "caido"}')
            return
        texto = "\n".join(m["content"] for m in cuerpo.get("messages", []))
        props = (cuerpo.get("format") or {}).get("properties", {})
        respuesta = leer_gasto(texto) if "proveedor" in props else frase(texto) if "lineas" in props else {"ok": True}
        salida = json.dumps(respuesta, ensure_ascii=False)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        if not cuerpo.get("stream"):
            self.wfile.write(json.dumps({"message": {"content": salida}, "done": True}).encode())
            return
        for i in range(0, len(salida), 9):
            self.wfile.write((json.dumps({"message": {"content": salida[i:i + 9]}, "done": False}) + "\n").encode())
            self.wfile.flush()
            time.sleep(self.server.pausa)
        self.wfile.write((json.dumps({"message": {"content": ""}, "done": True, "prompt_eval_count": 10, "eval_count": 5}) + "\n").encode())


def arrancar(puerto=0, pausa=0.0):
    srv = ThreadingHTTPServer(("127.0.0.1", puerto), Manejador)
    srv.llamadas = []
    srv.caido = False
    srv.pausa = pausa
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    s = arrancar(int(sys.argv[1]) if len(sys.argv) > 1 else 11500, 0.03)
    print(f"Ollama falso en http://127.0.0.1:{s.server_address[1]}")
    threading.Event().wait()
