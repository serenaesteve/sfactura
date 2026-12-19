"""Un servidor SMTP de mentira para las pruebas: acepta todo y guarda los mensajes en `servidor.mensajes`."""

import base64
import socketserver
import threading
from email import message_from_bytes, policy


class Manejador(socketserver.StreamRequestHandler):
    def decir(self, linea):
        self.wfile.write((linea + "\r\n").encode())

    def handle(self):
        self.decir("220 falso ESMTP")
        remitente, destinos = None, []
        while True:
            linea = self.rfile.readline()
            if not linea:
                return
            orden = linea.decode(errors="replace").strip()
            mayus = orden.upper()
            if mayus.startswith(("EHLO", "HELO")):
                self.decir("250-falso")
                self.decir("250 AUTH PLAIN LOGIN")
            elif mayus.startswith("AUTH"):
                partes = orden.split()
                credenciales = partes[2] if len(partes) > 2 else ""
                try:
                    _, usuario, clave = base64.b64decode(credenciales).decode().split("\0")
                except ValueError:
                    usuario, clave = "", ""
                if clave == self.server.clave:
                    self.decir("235 vale")
                else:
                    self.decir("535 no")
            elif mayus.startswith("MAIL FROM"):
                remitente, destinos = orden[10:].strip(" <>"), []
                self.decir("250 vale")
            elif mayus.startswith("RCPT TO"):
                destinos.append(orden[8:].strip(" <>"))
                self.decir("250 vale")
            elif mayus == "DATA":
                self.decir("354 adelante")
                datos = b""
                while True:
                    trozo = self.rfile.readline()
                    if trozo in (b".\r\n", b""):
                        break
                    datos += trozo[1:] if trozo.startswith(b"..") else trozo
                self.server.mensajes.append({"de": remitente, "para": destinos,
                                             "mensaje": message_from_bytes(datos, policy=policy.default)})
                self.decir("250 enviado")
            elif mayus == "QUIT":
                self.decir("221 adiós")
                return
            else:
                self.decir("250 vale")


class Servidor(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def arrancar(clave="clave-buena"):
    srv = Servidor(("127.0.0.1", 0), Manejador)
    srv.mensajes = []
    srv.clave = clave
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
