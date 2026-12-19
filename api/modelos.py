"""Cliente de Ollama: respuestas en directo y datos en JSON (qwen2.5:7b, el mismo que usan las demás apps)."""

import json
import os
import sys
import urllib.error
import urllib.request

OLLAMA = os.environ.get("SFACTURA_OLLAMA", "http://127.0.0.1:11434")
CHAT = os.environ.get("SFACTURA_MODELO", "qwen2.5:7b")

# Las mismas opciones que Marea y RagCore: si cambian, Ollama recarga el modelo al pasar de una app
# a otra (unos 8 s). Con 8 hilos el 7b lee el prompt a ~23 tokens/s en vez de ~16.
CONTEXTO = 6144
VIVO = "15m"
HILOS = int(os.environ.get("SFACTURA_HILOS", "8"))


class ErrorModelo(Exception):
    pass


def _medida(que, d):
    """Al registro, solo cifras (nunca el texto): cuánto ha tenido que leer y escribir el modelo."""
    if "prompt_eval_count" not in d:
        return
    ns = 1e9
    leidos, escritos = d.get("prompt_eval_count", 0), d.get("eval_count", 0)
    print(f"ollama {que}: lee {leidos} tokens en {d.get('prompt_eval_duration', 0) / ns:.1f} s, "
          f"escribe {escritos} en {d.get('eval_duration', 0) / ns:.1f} s, total {d.get('total_duration', 0) / ns:.1f} s",
          file=sys.stderr, flush=True)


def _opciones(**o):
    if HILOS:
        o["num_thread"] = HILOS
    return {"num_ctx": CONTEXTO, **o}


def _post(ruta, cuerpo, timeout=600):
    pet = urllib.request.Request(OLLAMA + ruta, json.dumps(cuerpo).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(pet, timeout=timeout)


def conversar(mensajes, esquema=None, temperatura=0.5, max_tokens=800):
    """Genera la respuesta trozo a trozo. Con `esquema`, Ollama obliga al modelo a seguir ese JSON."""
    cuerpo = {"model": CHAT, "messages": mensajes, "stream": True, "keep_alive": VIVO,
              "options": _opciones(temperature=temperatura, num_predict=max_tokens)}
    if esquema:
        cuerpo["format"] = esquema
    try:
        with _post("/api/chat", cuerpo) as r:
            for linea in r:
                if not linea.strip():
                    continue
                d = json.loads(linea)
                if d.get("error"):
                    raise ErrorModelo(d["error"])
                t = d.get("message", {}).get("content", "")
                if t:
                    yield t
                if d.get("done"):
                    _medida("chat", d)
                    return
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ErrorModelo(f"Ollama no responde ({e})") from None


def precalentar(mensajes):
    """Que Ollama lea ya estos mensajes: la siguiente petición que empiece igual se salta esa lectura."""
    cuerpo = {"model": CHAT, "messages": mensajes, "stream": False, "keep_alive": VIVO,
              "options": _opciones(temperature=0, num_predict=1)}
    try:
        with _post("/api/chat", cuerpo, 300) as r:
            _medida("precalentar", json.load(r))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ErrorModelo(f"Ollama no responde ({e})") from None
