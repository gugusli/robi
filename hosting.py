"""Run the original RObi web app with isolated sessions on a public server."""

import atexit
from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace

from flask import Flask, abort, jsonify, make_response, request, send_file
import requests
from waitress import create_server, serve


ROOT = Path(__file__).resolve().parent
COOKIE = "robi_visitante"
IDLE_SECONDS = 20 * 60
MAX_VISITORS = int(os.environ.get("ROBI_MAX_VISITORS", "8"))
APP_FILES = (
    "ai.py", "config.py", "estado.py", "main.py", "memoria.py", "robi_web.py",
    "voz.py", "system_prompt.txt", "actividades", "static", "templates",
)
PUBLIC_READS = {
    "api/estado": {"modo": "ESPERANDO"},
    "api/alumnos": {"alumnos": []},
    "api/docente/alumnos": {"alumnos": []},
    "api/mute": {"muted": False},
}

app = Flask(__name__, static_folder=str(ROOT / "static"))
app.config.update(MAX_CONTENT_LENGTH=8192)


@dataclass
class Visitante:
    directorio: TemporaryDirectory
    proceso: subprocess.Popen
    puerto: int
    ultima_interaccion: float
    lock: threading.Lock

    @classmethod
    def iniciar(cls):
        directorio = TemporaryDirectory(prefix="robi-web-")
        ruta = Path(directorio.name)
        proceso = None
        try:
            for nombre in APP_FILES:
                (ruta / nombre).symlink_to(ROOT / nombre)
            env = {**os.environ, "TMPDIR": str(ruta), "PYTHONDONTWRITEBYTECODE": "1"}
            proceso = subprocess.Popen(
                [sys.executable, str(ROOT / "hosting.py"), "--visitante", str(ruta)],
                env=env, cwd=ruta, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            indicador = ruta / "puerto"
            limite = time.monotonic() + 5
            while time.monotonic() < limite and proceso.poll() is None:
                if indicador.exists():
                    puerto = int(indicador.read_text())
                    return cls(directorio, proceso, puerto, time.monotonic(), threading.Lock())
                time.sleep(0.05)
            raise RuntimeError("El proceso de RObi no arrancó")
        except Exception:
            if proceso is not None and proceso.poll() is None:
                proceso.kill()
                proceso.wait()
            directorio.cleanup()
            raise

    def cerrar(self):
        if self.proceso.poll() is None:
            self.proceso.terminate()
            try:
                self.proceso.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.proceso.kill()
                self.proceso.wait()
        self.directorio.cleanup()


visitantes = {}
visitantes_lock = threading.Lock()


def depurar_visitantes():
    limite = time.monotonic() - IDLE_SECONDS
    with visitantes_lock:
        for llave, visitante in list(visitantes.items()):
            if visitante.proceso.poll() is not None or visitante.ultima_interaccion < limite:
                with visitante.lock:
                    visitante.cerrar()
                del visitantes[llave]


def cerrar_visitantes():
    for visitante in visitantes.values():
        visitante.cerrar()


@app.get("/healthz")
def salud():
    return {"ok": True}


@app.get("/")
def inicio():
    respuesta = make_response(send_file(ROOT / "templates/robi.html"))
    respuesta.headers["Cache-Control"] = "no-store"
    if not request.cookies.get(COOKIE):
        respuesta.set_cookie(COOKIE, secrets.token_urlsafe(32), httponly=True,
                            secure=request.is_secure, samesite="Lax")
    return respuesta


@app.get("/api/imagen/<nombre>")
def imagen(nombre):
    from robi_web import api_imagen

    return api_imagen(nombre)


@app.route("/docente", methods=["GET"])
@app.route("/api/<path:ruta>", methods=["GET", "POST"])
def aplicacion_original(ruta=None):
    from config import CONFIG_DEFAULT

    path = f"api/{ruta}" if ruta is not None else "docente"
    identidad = request.cookies.get(COOKIE, "")
    emitir_cookie = False
    if request.method == "POST" and request.headers.get("Sec-Fetch-Site") == "cross-site":
        abort(403)

    if len(identidad) != 43 or not all(c.isascii() and (c.isalnum() or c in "-_") for c in identidad):
        identidad = secrets.token_urlsafe(32)
        emitir_cookie = True

    visitante = None
    with visitantes_lock:
        visitante = visitantes.get(identidad)
        if visitante is not None and visitante.proceso.poll() is not None:
            visitante.cerrar()
            del visitantes[identidad]
            visitante = None

        if visitante is None and (path == "docente" or request.method == "POST"):
            if len(visitantes) >= MAX_VISITORS:
                return {"error": "RObi está ocupado. Volvé a probar en unos minutos."}, 503
            try:
                visitante = Visitante.iniciar()
            except (OSError, RuntimeError, ValueError):
                app.logger.exception("No se pudo iniciar un proceso de RObi")
                return {"error": "RObi no pudo iniciar. Probá otra vez."}, 503
            visitantes[identidad] = visitante

        if visitante is not None and (request.method == "POST" or path == "docente"):
            visitante.ultima_interaccion = time.monotonic()

    if visitante is None:
        if path == "api/config":
            respuesta = jsonify(CONFIG_DEFAULT)
        elif path in PUBLIC_READS:
            respuesta = jsonify(PUBLIC_READS[path])
        else:
            abort(404)
    else:
        try:
            with visitante.lock, requests.Session() as cliente:
                cliente.trust_env = False
                resultado = cliente.request(
                    request.method, f"http://127.0.0.1:{visitante.puerto}{request.path}",
                    data=request.get_data(), headers={"Content-Type": request.content_type or ""},
                    timeout=6, allow_redirects=False,
                )
            respuesta = make_response(resultado.content, resultado.status_code)
            respuesta.headers["Content-Type"] = resultado.headers.get("Content-Type", "application/json")
        except requests.RequestException:
            return {"error": "No se pudo conectar con RObi. Probá nuevamente."}, 503

    respuesta.headers["Cache-Control"] = "no-store"
    if emitir_cookie:
        respuesta.set_cookie(COOKIE, identidad, httponly=True,
                            secure=request.is_secure, samesite="Lax")
    return respuesta


def atender_visitante(ruta):
    sys.path.insert(0, ruta)
    import config
    import main
    import robi_web
    from voz import Voz

    class VozNavegador(Voz):
        def _iniciar_tts(self):
            self._tts_backend = None

        def hablar(self, texto):
            # main.py publica el saludo final con hablando=True, y el frontend
            # original lo lee en voz alta en los dispositivos remotos.
            time.sleep(2.5)

    voz = VozNavegador(modo_texto=True)
    args = SimpleNamespace(texto=True)

    def ejecutar():
        while True:
            if os.path.isfile(main.NOMBRE_PENDIENTE_PATH):
                main._ejecutar_sesion(voz, args, config.cargar_config())
            else:
                time.sleep(0.2)

    hilo = threading.Thread(target=ejecutar, daemon=True)
    hilo.start()
    servidor = create_server(robi_web.app, host="127.0.0.1", port=0, threads=2)
    indicador = Path(ruta) / "puerto"
    indicador.with_suffix(".tmp").write_text(str(servidor.effective_port))
    indicador.with_suffix(".tmp").replace(indicador)
    servidor.run()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--visitante"]:
        atender_visitante(sys.argv[2])
    else:
        atexit.register(cerrar_visitantes)

        def depurar_periodicamente():
            while True:
                time.sleep(30)
                depurar_visitantes()

        threading.Thread(target=depurar_periodicamente, daemon=True).start()
        serve(app, host=os.environ.get("ROBI_HOST", "127.0.0.1"),
              port=int(os.environ.get("PORT", "5001")), threads=8,
              url_scheme=os.environ.get("ROBI_URL_SCHEME", "http"))
