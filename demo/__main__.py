"""Demo narrada de la consola REN-001 en Chrome a pantalla completa: python -m demo [opciones].

Reinicia el entorno, hace la revisión previa, abre Chrome con el director inyectado, recorre el guion
(grabando pantalla y audio en ~/Movies) y, al salir por cualquier vía, deja el entorno listo para repetir."""
import argparse
import base64
import ctypes
import html
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from dotenv import dotenv_values
from playwright.sync_api import Error as ErrorPlaywright, TimeoutError as TiempoAgotado, sync_playwright

from . import actions, compresion, documento, guion, powerbi, voz
from .toma import BOARDS, RUNS, RUTAS_DEMO, Abortar, Toma, _decimal

DEMO = Path(__file__).resolve().parent
REPO = DEMO.parent
CONSOLA = "http://127.0.0.1:8050"
PUERTO_SANDBOX = 5080  # = assessment.ui.SANDBOX_PORT
PORTAL = f"http://127.0.0.1:{PUERTO_SANDBOX}"
CABECERAS = {"Host": "127.0.0.1:8050", "Origin": CONSOLA, "Content-Type": "application/json"}
REINICIO_COMPLETO = {"corridas": True, "sandbox": True, "boards": True, "codigo": True, "prs": True}
# Al terminar, las tareas de Boards de la toma quedan: los PR y los issues del agente las citan con AB#.
REINICIO_AL_TERMINAR = {**REINICIO_COMPLETO, "boards": False}
TRIVY_META = Path.home() / "Library/Caches/trivy/db/metadata.json"
CACHE_VOZ = DEMO / ".voz"
REGISTROS = DEMO / ".registro"
GRABACIONES = Path.home() / "Movies"
# Con el disco casi lleno, replayd (el servicio de ScreenCaptureKit) corta la grabación sin aviso: en los ensayos 2 y 4
# se detuvo sola con 3,3 GiB libres. shortcut: el umbral sale de reportes de desarrolladores (fallos por debajo de ~8 GB)
# más margen para el swap que crece en la toma, no de Apple; si vuelve a cortarse con más libre, la causa es otra.
ESPACIO_PARA_GRABAR_GIB = 10
ATAJOS_APAGADOS = 'try { localStorage.setItem("nextgen.atajos", "off"); } catch (e) {}'
# GSAP 3.15.1 para las animaciones del director (licencia en demo/vendor/LICENCIA.md). add_init_script corre en
# cada marco; el reporte de Power BI y el portal no lo necesitan, así que solo se define en el principal.
GSAP = "if (window.top === window) {\n" + (DEMO / "vendor" / "gsap.min.js").read_text(encoding="utf-8") + "\n}"

# Una frase en la página: devuelve los segundos de demo que tomó, respiro incluido.
LINEA = ("async ([t, u, d, r]) => { const e = __director.estado(), a = e.transcurrido_s;"
         " await __director.decir(t, u, d, r[String(e.velocidad)] || 0); return __director.estado().transcurrido_s - a; }")
CAPTURA_S = 0.8  # segundos de contenido tras el inicio de la frase: el foco (0,56 s) y la entrada de la slide ya terminaron

# La demo enseña el reporte y el portal en sus propias slides: las pestañas que abre la consola le quitarían la pantalla.
SIN_VENTANAS = ('(() => { const abrir = window.open, propias = ["nextgen_powerbi_web", "nextgen_sandbox_5080"];'
                ' window.open = function (url, nombre, ...resto) {'
                ' return propias.includes(nombre) ? null : abrir.call(window, url, nombre, ...resto); }; })();')
# Chrome ofrecía traducir GitHub (en inglés) en plena grabación. Playwright ya no apaga Translate y otro
# --disable-features pisaría su lista: lo dice cada página, como las que no quieren traducirse.
SIN_TRADUCTOR = ('document.addEventListener("DOMContentLoaded", () => { document.documentElement.setAttribute("translate", "no");'
                 ' const meta = document.createElement("meta"); meta.name = "google"; meta.content = "notranslate";'
                 ' document.head?.append(meta); });')
# En el ensayo 3, el hilo de otro bot de revisión (Vortex) tapaba en el diff el cambio del agente. Se pliega con el botón
# de GitHub: queda en una línea («Comment on line R11»), a la vista pero cerrado. Solo en PR, para no recorrer en cada
# cambio el DOM de Power BI o de los logs de Actions.
HILOS_PLEGADOS = ('new MutationObserver(() => location.pathname.includes("/pull/") && document.querySelectorAll('
                  '\'button[data-telemetry-action="pull_requests.thread.collapse"]\').forEach((b) => b.click()))'
                  '.observe(document, {childList: true, subtree: true});')
OCULTAR_DIRECTOR = "#demo-director{visibility:hidden!important}"
VELOCIDAD_ENSAYO = 6  # fuera del menú: la primera tecla de velocidad vuelve a 0,75/1/1,25
ESPERA_ELEMENTO_MS = 10_000
MAX_REINTENTOS = 3
SONDEO_EXTERNO_S = 5  # a GitHub se le pregunta por una espera externa cada 5 s; la pantalla sigue respondiendo cada 0,5 s
# Si una pestaña cae en una de estas, la sesión de demo/.perfil venció: la toma se corta sin hacer clic ahí.
PAGINAS_DE_LOGIN = {"https://github.com/login": "GitHub", "https://github.com/session": "GitHub",
                    "https://login.microsoftonline.com/": "Azure DevOps", "https://login.live.com/": "Azure DevOps",
                    "https://app.vssps.visualstudio.com/_signin": "Azure DevOps"}
# Al abrir, Boards renueva la sesión de Entra sola: pasa por el login, vuelve y recarga el work item (~4 s), así que el
# primer «load» llega antes de tiempo. Está lista cuando se ve el work item; lo que se inyecte antes se pierde.
LISTA = {BOARDS: ".work-item-form-header"}
ESPERA_PAGINA_MS = 30_000


class Terminar(Exception):
    """El presentador pulsó Terminar (Q dos veces)."""


def _decir(texto: str) -> None:
    """print que no deja la restauración a medias: si la terminal ya se cerró (EIO), sigue en salida.log."""
    try:
        print(texto, flush=True)
    except OSError:
        _sin_terminal()
        print(texto, flush=True)


def _ok(texto: str) -> None:
    _decir(f"  ✓ {texto}")


def _aviso(texto: str) -> None:
    _decir(f"  ! {texto}")


def _ajuste(clave: str) -> str:
    return (os.environ.get(clave) or dotenv_values(REPO / "assessment/.env", interpolate=False).get(clave) or "").strip()


def rutas_sucias(repo: Path) -> list[str]:
    salida = subprocess.run(["git", "status", "--porcelain", "--", *RUTAS_DEMO], cwd=repo,
                            capture_output=True, text=True, check=True).stdout
    return [linea for linea in salida.splitlines() if linea.strip()]


def cambios_ajenos(repo: Path, runs: Path) -> list[str]:
    """Cambios sin commit en las rutas de la demo que no son parches suyos: el reinicio previo los revertiría con git."""
    from assessment.remediation import get_remediation_state
    from assessment.vulnerabilities import get_vuln_state
    parches = [*get_remediation_state(runs)["parches_locales"].values(), *get_vuln_state(runs)["parches_aplicados"].values()]
    propios = {p.get("archivo") for p in parches if isinstance(p, dict) and "contenido_original" in p}
    return [linea for linea in rutas_sucias(repo) if linea[3:] not in propios]


def trivy_vigente(metadata: Path, ahora: datetime) -> bool:
    try:
        return datetime.fromisoformat(json.loads(metadata.read_text(encoding="utf-8"))["NextUpdate"]) > ahora
    except (OSError, ValueError, KeyError, TypeError):
        return False


# ---------- Consola (:8050) ----------

def _consola(metodo: str, ruta: str, cuerpo: dict | None = None, timeout: float = 15) -> dict:
    datos = None if cuerpo is None else json.dumps(cuerpo).encode("utf-8")
    pedido = urllib.request.Request(CONSOLA + ruta, data=datos, method=metodo, headers=CABECERAS if datos else {})
    try:
        with urllib.request.urlopen(pedido, timeout=timeout) as respuesta:
            return json.loads(respuesta.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            detalle = json.loads(exc.read()).get("error")
        except (ValueError, AttributeError):
            detalle = None
        raise RuntimeError(detalle or f"HTTP {exc.code}") from None


def _responde(url: str, timeout: float = 3) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout):
            return True
    except OSError:
        return False


def informe_reciente(version: str) -> str | None:
    """informe.md de la evaluación más reciente de la versión; como la consola, salta las carpetas «_» (archivo)."""
    hallados = []
    for informe in RUNS.glob("*/informe.json"):
        md = informe.parent / "informe.md"
        if informe.parent.name.startswith("_") or not md.is_file():
            continue
        try:
            if (json.loads(informe.read_text(encoding="utf-8")).get("ejecucion") or {}).get("version") == version:
                hallados.append((informe.stat().st_mtime, md))
        except (OSError, ValueError):
            continue
    return max(hallados)[1].read_text(encoding="utf-8") if hallados else None


def puerto_libre(puerto: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", puerto)) != 0


def asegurar_consola() -> subprocess.Popen | None:
    """None si la consola ya respondía; si no, la lanza y devuelve su proceso (la demo la detiene al salir)."""
    if _responde(CONSOLA + "/"):
        return None
    REGISTROS.mkdir(exist_ok=True)
    with (REGISTROS / "consola.log").open("ab") as log:
        # Fuera del grupo de la terminal: al cerrarla, su SIGHUP la mataba sin su finally y dejaba dotnet en :5080.
        proceso = subprocess.Popen([sys.executable, "-m", "assessment.ui"], cwd=REPO, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=True)
    limite = time.monotonic() + 30
    try:
        while time.monotonic() < limite and proceso.poll() is None:
            if _responde(CONSOLA + "/"):
                return proceso
            time.sleep(0.3)
    except KeyboardInterrupt:  # el Ctrl+C de la terminal ya no le llega: si corta la espera, se la detiene aquí
        detener_consola(proceso)
        raise
    detener_consola(proceso)
    raise Abortar(f"la consola no arrancó; revisa {REGISTROS / 'consola.log'}.")


def detener_consola(proceso: subprocess.Popen) -> None:
    # SIGINT, como Ctrl+C: el finally de assessment.ui detiene el sandbox que haya lanzado.
    if proceso.poll() is None:
        proceso.send_signal(signal.SIGINT)
    try:
        proceso.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proceso.kill()
        proceso.wait(timeout=5)


def resumen_reinicio(r: dict) -> str:
    boards = r.get("boards") or {}
    if boards.get("disponible"):
        metodos = (boards.get("metodo_por_tarea") or {}).values()
        papelera = sum(m == "papelera" for m in metodos)
        tablero = f"Boards: {len(boards.get('tareas_retiradas') or [])} tareas retiradas ({papelera} a la papelera)"
    elif r.get("boards") is None:  # no se pidió: las tareas de la toma quedan
        tablero = "Boards: las tareas de la toma quedan; las retira el reinicio previo de la próxima"
    else:
        tablero = f"Boards: {boards.get('motivo') or 'no disponible'}"
    return " · ".join([
        f"{(r.get('corridas') or {}).get('archivadas', 0)} corridas archivadas",
        f"{len(r.get('codigo_revertido') or [])} archivos revertidos",
        tablero,
    ])


def reiniciar_por_http(cuerpo: dict = REINICIO_COMPLETO) -> dict:
    # 600 s: si hay una evaluación en curso, el servidor responde al soltar EVAL_LOCK
    try:
        return _consola("POST", "/api/demo/reiniciar", cuerpo, timeout=600).get("reinicio") or {}
    except (RuntimeError, OSError) as exc:
        raise Abortar(f"el reinicio de la demo falló ({exc}).") from None


def reiniciar_en_proceso(boards: bool = True) -> dict:
    from assessment.demo_reset import execute_demo_reset
    return execute_demo_reset(REPO, RUNS, reset_runs=True, reset_sandbox=True, reset_boards=boards,
                              reset_code=True, reset_github_prs=True)


# ---------- Revisión previa ----------

def ping_foundry() -> str:
    endpoint, modelo, clave = (_ajuste(k) for k in ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_CHAT_COMPLETION_MODEL", "AZURE_OPENAI_API_KEY"))
    sugerencia = "Lanza la demo con --motor solo-evidencia."
    if not (endpoint and modelo and clave):
        raise Abortar(f"faltan AZURE_OPENAI_* en assessment/.env. {sugerencia}")
    pedido = urllib.request.Request(
        f"{endpoint.rstrip('/')}/openai/deployments/{modelo}/chat/completions?api-version=2024-10-21",
        data=json.dumps({"messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}).encode("utf-8"),
        method="POST",
        headers={"api-key": clave, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(pedido, timeout=30):
            return modelo
    except urllib.error.HTTPError as exc:
        raise Abortar(f"Foundry respondió HTTP {exc.code}. {sugerencia}") from None
    except OSError as exc:
        raise Abortar(f"Foundry no responde ({type(exc).__name__}). {sugerencia}") from None


def revision_previa(motor: str) -> None:
    sucias = rutas_sucias(REPO)
    if sucias:
        raise Abortar("el reinicio no dejó limpias las rutas de la demo:\n" + "\n".join(f"      {l}" for l in sucias))
    _ok("Git limpio en " + " ".join(RUTAS_DEMO))
    if not puerto_libre(PUERTO_SANDBOX):
        raise Abortar(f"algo sigue escuchando en :{PUERTO_SANDBOX} tras el reinicio; ciérralo (lsof -i :{PUERTO_SANDBOX})"
                      " y vuelve a lanzar la demo.")

    from assessment.demo_reset import clean_sandbox_data, wiql_tareas_demo
    for version in ("v1", "v2", "v3"):  # ya compiladas, cada arranque del sandbox tarda segundos
        try:
            hecho = subprocess.run(["dotnet", "build", str(REPO / version / "src" / "Contratos"), "-nologo", "-v", "q"],
                                   capture_output=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Abortar(f"no se pudo compilar {version} ({type(exc).__name__})") from None
        if hecho.returncode:
            raise Abortar(f"{version} no compila; revisa «dotnet build {version}/src/Contratos»")
    _ok(f"v1–v3 compiladas para el sandbox :{PUERTO_SANDBOX}")
    borrados = clean_sandbox_data(REPO)
    _ok("Sandbox sin datos" + (f" (borrados: {', '.join(borrados)})" if borrados else ""))

    from assessment.integrations import (ADO_RESOURCE, ARM_RESOURCE, _ado_headers, _az_token, _http_json,
                                         fetch_azure_runtime, load_settings)
    if not (_az_token(ADO_RESOURCE) and _az_token(ARM_RESOURCE)):
        raise Abortar("la sesión de Azure CLI no está vigente. Ejecuta «az login» y vuelve a lanzar la demo.")
    _ok("Sesión de Azure CLI vigente (Boards, Defender y Resource Graph)")

    if motor == "agente":
        _ok(f"Foundry responde ({ping_foundry()})")

    if trivy_vigente(TRIVY_META, datetime.now(timezone.utc)):
        _ok("Base de Trivy vigente")
    else:
        try:
            subprocess.run(["trivy", "fs", "--download-db-only"], check=True, capture_output=True, timeout=600)
            _ok("Base de Trivy actualizada")
        except (OSError, subprocess.SubprocessError):
            _aviso("No se pudo actualizar la base de Trivy: la Etapa 3 tardará más en cargar")

    cfg = load_settings()
    try:
        url = (fetch_azure_runtime(cfg).get("despliegue") or {}).get("url")
    except Exception:  # solo informa: la demo puede seguir
        url = None
    # Con minReplicas 0, el primer pedido despierta la réplica: medido, 29 s en frío y 0,4 s ya despierta.
    if url and _responde(url + "/api/salud", timeout=45):
        _ok("Ingreso de ACA encendido")
    else:
        _aviso("Ingreso de ACA apagado o sin respuesta: las etapas 5–7 saldrán con evidencia degradada. Para encenderlo:\n"
               f"      az containerapp ingress enable -n {cfg['AZURE_CONTAINER_APP']} -g {cfg['AZURE_RESOURCE_GROUP']}"
               " --type external --target-port 8080 --transport auto")

    try:
        org, proyecto = cfg["AZURE_DEVOPS_ORG_URL"].rstrip("/"), cfg["AZURE_DEVOPS_PROJECT"]
        hallado = _http_json("POST", f"{org}/{urllib.parse.quote(proyecto)}/_apis/wit/wiql?api-version=7.1",
                             _ado_headers(cfg), wiql_tareas_demo(proyecto))
        abiertas = [f"AB#{w['id']}" for w in hallado.get("workItems") or []]
        if abiertas:
            _aviso("Siguen abiertas tareas de demo en Boards: " + ", ".join(abiertas))
        else:
            _ok("Sin tareas de demo abiertas en Boards")
    except Exception as exc:  # solo informa: la demo puede seguir
        _aviso(f"No se pudo consultar Boards ({type(exc).__name__})")

    try:
        _consola("GET", "/api/vulnerabilidades", timeout=600)
        _ok("Escaneo de Trivy en caché para la Etapa 3")
    except (OSError, RuntimeError, ValueError) as exc:
        _aviso(f"No se pudo calentar el escaneo de vulnerabilidades ({exc})")


def preparar_powerbi() -> str:
    """Respalda el dataset y comprueba la sesión del perfil; devuelve el tenant con que se inserta el reporte."""
    try:
        inquilino = powerbi.inquilino(powerbi.token())
        report_id = json.loads(powerbi.ESTADO.read_text(encoding="utf-8"))["report_id"]
        filas = powerbi.respaldar()
    except (RuntimeError, OSError, ValueError, KeyError) as exc:  # HTTPError y URLError son OSError
        raise Abortar(f"no se pudo respaldar el dataset de Power BI ({exc}); sin respaldo la demo no lo sincroniza")
    _ok(f"Dataset de Power BI respaldado ({filas} filas): al restaurar vuelve a quedar como estaba")
    problema = powerbi.problema_sesion(powerbi.url_embebida(report_id, inquilino), CONSOLA)
    if problema:
        raise Abortar(f"{problema}. Inicia sesión una vez con «python -m demo --iniciar-sesion» y vuelve a lanzar la demo.")
    _ok("Sesión de Power BI vigente en el perfil de la demo")
    return inquilino


def preparar_actions() -> dict:
    """Captura la corrida verde más reciente del pipeline en main; sin ella la escena de CI/CD no tiene qué mostrar."""
    try:
        corrida = actions.corrida_verde(actions.repo_origen())
        with sync_playwright() as pw:
            captura = actions.capturar(corrida, REGISTROS, pw)
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError, ErrorPlaywright) as exc:
        raise Abortar(f"no se pudo capturar la corrida de GitHub Actions ({exc})")
    _ok(f"GitHub Actions capturado: corrida verde de main en {corrida['sha'][:7]}, con sus {len(captura['cajas'])} jobs")
    return {"src": f"/__demo/captura/{captura['imagen'].name}", "ancho": captura["ancho"], "alto": captura["alto"],
            "cajas": captura["cajas"], "titulo": f"Corrida verde de main · commit {corrida['sha'][:7]}"}


def preparar_voz(g: dict, sin_voz: bool) -> dict:
    """Tu voz de ElevenLabs si assessment/.env tiene ELEVENLABS_VOICE_ID; si no, la voz neural del guion."""
    voz_propia = _ajuste("ELEVENLABS_VOICE_ID")
    if voz_propia:
        nombre, variable, rotulo = voz.ELEVEN + voz_propia, "ELEVENLABS_API_KEY", "tu voz de ElevenLabs"
    else:
        nombre, variable, rotulo = g["voz"], "AZURE_OPENAI_API_KEY", g["voz"]
    clave = None if sin_voz else (_ajuste(variable) or None)
    if not sin_voz and clave is None:
        raise Abortar(f"falta {variable} en assessment/.env. Usa --sin-voz para presentar solo con subtítulos.")
    textos = guion.lineas(g)
    nuevas = sum(not (CACHE_VOZ / f"{voz.clave_clip(nombre, t)}.mp3").is_file() for t in textos)
    try:
        clips = voz.preparar(textos, nombre, CACHE_VOZ, clave)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        raise Abortar(f"no se pudo generar la voz: {exc} Usa --sin-voz para presentar solo con subtítulos.") from None
    if sin_voz:
        _ok(f"Sin voz: subtítulos con la duración de {rotulo} ({len(textos) - nuevas}/{len(textos)} clips en caché)")
    else:
        _ok(f"Voz: {rotulo} · {len(textos)} líneas ({nuevas} generadas ahora)")
    return clips


def puede_grabar() -> bool:
    try:
        cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(cg.CGPreflightScreenCaptureAccess()) and shutil.which("screencapture") is not None
    except (OSError, AttributeError):
        return False


# ---------- Grabación (pantalla y audio del sistema) ----------

def gib_libres() -> float:
    return shutil.disk_usage(GRABACIONES).free / 2**30  # lo que df da como «Avail»: el caché de replayd vive en el mismo volumen


def grabar(destino: Path) -> subprocess.Popen | None:
    try:
        # Sesión propia: el Ctrl+C de la terminal no le llega; la detiene el runner con un único SIGINT.
        # Sin -V: con tope de tiempo, screencapture muere con SIGINT sin guardar el .mov.
        # shortcut: sin tope, un runner muerto con kill -9 la deja grabando (pkill screencapture); poner un guardián si pasa.
        proceso = subprocess.Popen(["screencapture", "-v", "-A", str(destino)],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
    except OSError:
        _aviso("No se pudo iniciar la grabación")
        return None
    time.sleep(1.2)  # tarda en arrancar: así la portada entra completa
    if proceso.poll() is not None:
        _aviso("screencapture terminó sin grabar")
        return None
    return proceso


def detener_grabacion(proceso: subprocess.Popen) -> None:
    if proceso.poll() is None:
        proceso.send_signal(signal.SIGINT)  # como Ctrl+C: cierra el .mov
    try:
        proceso.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proceso.kill()
    if not Path(proceso.args[-1]).is_file():  # el .mov es el último argumento
        _aviso("La grabación no se guardó: screencapture no dejó el .mov")


# ---------- Presentación ----------

def servir_voz(route) -> None:
    nombre = urllib.parse.urlparse(route.request.url).path.rsplit("/", 1)[-1]
    archivo = CACHE_VOZ / nombre
    if re.fullmatch(r"[0-9a-f]{40}\.mp3", nombre) and archivo.is_file():
        route.fulfill(path=archivo)
    else:
        route.fulfill(status=404, body="")


def servir_captura(route) -> None:
    nombre = urllib.parse.urlparse(route.request.url).path.rsplit("/", 1)[-1]
    archivo = REGISTROS / nombre
    if re.fullmatch(r"actions-\d+\.png", nombre) and archivo.is_file():
        route.fulfill(path=archivo)
    else:
        route.fulfill(status=404, body="")


# Unión de las cajas nombradas de la slide, medida cuando la captura ya terminó de entrar.
UNION_CAJAS_JS = """async (nombres) => {
    const raiz = document.querySelector('#demo-director').shadowRoot;
    const lienzo = raiz.querySelector('.s-captura .lienzo');
    if (lienzo) await Promise.all(lienzo.getAnimations().filter((a) => a.effect.getTiming().iterations !== Infinity).map((a) => a.finished));
    const cajas = [...raiz.querySelectorAll('.s-captura .caja')];
    const els = nombres.map((n) => cajas.find((el) => el.dataset.caja === n));
    if (els.some((el) => !el)) return null;
    const r = els.map((el) => el.getBoundingClientRect());
    const x = Math.min(...r.map((b) => b.left)), y = Math.min(...r.map((b) => b.top));
    return {x, y, width: Math.max(...r.map((b) => b.right)) - x, height: Math.max(...r.map((b) => b.bottom)) - y};
}"""


def pagina_de_login(url: str) -> str | None:
    return next((servicio for prefijo, servicio in PAGINAS_DE_LOGIN.items() if url.startswith(prefijo)), None)


def cargar(pagina, url: str) -> bool:
    """Abre la url y espera a que esté lista; False si no llegó a estarlo (quien llama mira si quedó en el login)."""
    pagina.goto(url, wait_until="load")
    if url not in LISTA:
        return True
    try:
        pagina.locator(LISTA[url]).first.wait_for(timeout=ESPERA_PAGINA_MS)
        return True
    except TiempoAgotado:
        return False


def sesiones_vencidas(contexto) -> list[str]:
    """Antes de la toma: GitHub y Boards tienen que abrir con la sesión del perfil, o no hay aprobación ni pestaña que mostrar."""
    vencidas = []
    for url in ("https://github.com/settings/profile", BOARDS):
        pagina = contexto.new_page()
        try:
            cargar(pagina, url)
            servicio = pagina_de_login(pagina.url)
            if servicio:
                vencidas.append(f"Iniciá sesión en {servicio} dentro de demo/.perfil")
        except ErrorPlaywright as exc:
            vencidas.append(f"no se pudo abrir {url} ({type(exc).__name__})")
        finally:
            pagina.close()
    return vencidas


class Corrida:
    """Recorre el guion en la página y lleva el registro de tiempos por escena."""

    def __init__(self, g: dict, clips: dict, sin_voz: bool, ensayo: bool):
        self.escenas = g["escenas"]
        self.planos = [p for e in self.escenas for p in e.get("pasos") or []]
        self.clips = clips
        self.duraciones = {t: c["duracion"] for t, c in clips.items()}
        self.sin_voz = sin_voz
        self.ensayo = ensayo
        self.page = None
        self.terminar = False
        self.filas: list[dict] = []
        self.fallos: list[str] = []
        self.total_s = 0.0
        self.k = -1
        self.donde = ""
        self.ultimo_clic = time.monotonic()
        self.inquilino: str | None = None  # tenant de Entra para insertar el reporte de Power BI
        self.actions: dict = {}  # captura de GitHub Actions de la revisión previa: src, ancho, alto, cajas y titulo
        self.marco = None  # Frame del portal :5080 mientras hay un paso «app» abierto: clic, narrar y esperar van dentro
        self.toma: Toma | None = None  # la toma de esta grabación: el guion le pide URLs, esperas y acciones
        self.t0_grabacion: float | None = None  # time.monotonic() al arrancar la grabación
        self.grabadora: subprocess.Popen | None = None  # screencapture: si termina antes que la toma, la toma se corta
        self.segmentos: list[dict] = []  # cada espera: inicio_s, voz_fin_s y fin_s, desde t0_grabacion
        self.inicio_director: dict = {}  # lo que recibió __director.iniciar en la consola
        self.ultimo_estado: dict = {"velocidad": 1, "pasoAPaso": False, "transcurrido_s": 0.0, "indice": -1, "escena_desde_s": 0.0}
        self.pestanas: dict = {}  # destino → Page: volver a un destino reutiliza su pestaña
        self.pestana: str | None = None  # destino de la pestaña al frente; None con la consola al frente
        self.pagina_consola = None
        self.carpeta: Path | None = None  # con --sin-voz: una captura por frase y por fallo, para el PDF del recorrido
        self.capturas: list[dict] = []

    def previsto(self) -> dict[str, float]:
        """Total estimado del video por velocidad: toda frase suena, la duración es una referencia."""
        return {str(v): round(guion.proyectar(self.planos, self.duraciones, v, "nominal"), 1) for v in (0.75, 1, 1.25)}

    def al_evento(self, _origen, evento) -> None:
        if (evento or {}).get("tipo") == "terminar":
            self.terminar = True

    def js(self, codigo: str, arg=None, en=None):
        try:
            resultado = (en or self.page).evaluate(codigo, arg)
        except ErrorPlaywright as exc:
            # Un formulario de GitHub o de Boards recarga la pestaña a mitad de un paso: su director nuevo sigue donde iba.
            if en is not None or not self.pestana or "context was destroyed" not in str(exc):
                raise
            self.page.wait_for_load_state("load")
            self.sin_login(self.page)
            self.page.evaluate("(o) => __director.iniciar(o)", self.continuacion(self.ultimo_estado))
            resultado = self.page.evaluate(codigo, arg)
        if self.terminar:
            raise Terminar()
        return resultado

    def estado(self) -> dict:
        est = self.js("() => __director.estado()")
        self.total_s = est["transcurrido_s"]
        self.ultimo_estado = est
        return est

    def grabando(self) -> None:
        # En el ensayo 2 screencapture se detuvo solo y la toma siguió 4 minutos sin video.
        if self.grabadora is not None and self.grabadora.poll() is not None:
            raise Abortar(f"{self.donde}: la grabación se detuvo sola (screencapture terminó con código "
                          f"{self.grabadora.returncode}; quedan {_decimal(gib_libres())} GiB libres en el disco)")

    def turno(self) -> None:
        self.grabando()
        est = self.js("async () => { await __director.turno(); return __director.estado(); }")
        if self.pestana and not est.get("activo", True):  # la pestaña se recargó entre pasos
            self.sin_login(self.page)
            self.js("(o) => __director.iniciar(o)", self.continuacion(self.ultimo_estado))
            est = self.js("() => __director.estado()")
        self.total_s = est["transcurrido_s"]
        self.ultimo_estado = est
        if est.get("terminado"):
            raise Terminar()

    def continuacion(self, estado: dict) -> dict:
        """Lo que recibe el director de la página que pasa al frente para seguir el reloj, la velocidad y la escena."""
        return {**self.inicio_director, **{clave: estado[clave] for clave in
                                           ("velocidad", "pasoAPaso", "transcurrido_s", "indice", "escena_desde_s")}}

    def sin_login(self, pagina) -> None:
        servicio = pagina_de_login(pagina.url)
        if servicio:  # la sesión de demo/.perfil venció a mitad de la toma
            raise Abortar(f"la pestaña {self.pestana} cayó en el login. Iniciá sesión en {servicio} dentro de demo/.perfil")

    def fallo(self, texto: str) -> None:
        self.fallos.append(f"{self.donde}: {texto}")
        _aviso(f"{self.donde}: {texto}")
        self.capturar(texto, error=True)

    def capturar(self, texto: str, error: bool = False) -> None:
        if self.carpeta is None or self.page is None:
            return
        archivo = f"{len(self.capturas) + 1:03d}.png"
        try:
            self.page.screenshot(path=str(self.carpeta / archivo), scale="css")
        except ErrorPlaywright:
            return  # la ventana se cerró: el PDF sale con las capturas que haya
        captura = {"archivo": archivo, "donde": self.donde, "texto": texto, "error": error, "t": self.total_s}
        self.capturas.append(captura)
        with (self.carpeta / "capturas.jsonl").open("a", encoding="utf-8") as f:  # al tomarla: si la corrida se corta, el PDF sale igual
            f.write(json.dumps(captura, ensure_ascii=False) + "\n")

    def recorrer(self) -> None:
        for i, escena in enumerate(self.escenas):
            print(f"  ▸ {i + 1}/{len(self.escenas)} {escena['titulo']}", flush=True)
            self.js("(i) => __director.escena(i)", i)
            fila = {"id": escena["id"], "titulo": escena["titulo"], "narracion_s": 0.0, "espera_s": 0.0}
            self.filas.append(fila)
            for j, paso in enumerate(escena.get("pasos") or [], 1):
                self.k += 1
                self.donde = f"{escena['id']} · paso {j}"
                self.turno()
                getattr(self, "_" + paso["tipo"])(paso, fila)
            fila["transcurrido_s"] = self.estado()["transcurrido_s"]

    # --- piezas comunes ---

    def decir(self, textos, fila: dict) -> None:
        for texto in guion.lista(textos):
            clip = self.clips[texto]
            if self.sin_voz or not clip["archivo"]:
                url = None
            elif self.pestana:  # desde github.com, un mp3 en http://127.0.0.1 choca con el contenido mixto y la red local
                url = "data:audio/mpeg;base64," + base64.b64encode(clip["archivo"].read_bytes()).decode("ascii")
            else:
                url = f"{CONSOLA}/__demo/voz/{clip['archivo'].name}"
            # El respiro se elige en la página por la velocidad en curso, que el presentador puede cambiar.
            linea = [texto, url, clip["duracion"], {str(v): s for v, s in guion.RESPIRO_S.items()}]
            if self.carpeta is None:
                fila["narracion_s"] += self.js(LINEA, linea)
                continue
            # Recorrido con capturas: a mitad de la frase, con su subtítulo y las transiciones ya quietas, sin alargarla.
            self.js(f"(a) => {{ window.__demoLinea = ({LINEA})(a); }}", linea)
            espera_s = min(CAPTURA_S, clip["duracion"] / 2) / self.estado()["velocidad"]
            self.page.wait_for_timeout(1000 * espera_s)
            self.capturar(texto)
            duracion = self.js("() => window.__demoLinea")
            if duracion is None:  # la pestaña se recargó a mitad de la frase y se la llevó: se retoma y se repite
                self.fallo(f"la página se recargó a mitad de la frase «{texto}»; se repitió")
                self.sin_login(self.page)
                self.js("(o) => __director.iniciar(o)", self.continuacion(self.ultimo_estado))
                duracion = self.js(LINEA, linea)
            fila["narracion_s"] += duracion

    def objetivo(self, selector: str, obligatorio: bool = True):
        """El primer elemento del selector, ya en pantalla, y su caja; (None, None) si no aparece."""
        loc = (self.marco or self.page).locator(selector).first  # la caja sale en coordenadas de página
        try:
            loc.scroll_into_view_if_needed(timeout=ESPERA_ELEMENTO_MS)
            caja = loc.bounding_box()
        except TiempoAgotado:
            caja = None
        if not caja:
            if obligatorio and self.pestana and not self.ensayo:  # en GitHub o en Boards, seguir sin ese clic deja la toma a medias
                raise Abortar(f"no apareció «{selector}» en la pestaña {self.pestana}")
            self.fallo(f"no apareció «{selector}»")
            return None, None
        return loc, caja

    def apuntar(self, caja: dict) -> None:
        self.js("([x, y]) => __director.cursor(x, y)", [caja["x"] + caja["width"] / 2, caja["y"] + caja["height"] / 2])
        self.js("() => __director.clic()")

    def pulsar(self, selector: str, confirmar: bool = False) -> None:
        self.js("() => __director.foco(null)")
        loc, caja = self.objetivo(selector)
        if not loc:
            return
        self.apuntar(caja)
        if self.marco:  # un evento del propio frame: el iframe no toma el foco y el teclado sigue siendo del director
            loc.dispatch_event("click")
        else:
            loc.click(timeout=ESPERA_ELEMENTO_MS)
        self.ultimo_clic = time.monotonic()
        if confirmar:
            self.page.wait_for_timeout(600)
            # La consola arma con data-armed lo que pide una segunda pulsación; si no armó, ya actuó.
            if loc.get_attribute("data-armed") == "true":
                self.js("() => __director.clic()")
                loc.click(timeout=ESPERA_ELEMENTO_MS)
                self.ultimo_clic = time.monotonic()

    # --- un ejecutor por tipo de paso ---

    def _slide(self, paso: dict, fila: dict) -> None:
        datos = {c: v for c, v in paso.items() if c not in ("tipo", "plantilla", "voz", "motor", "focos", "informe", "secciones")}
        if paso["plantilla"] == "captura":
            datos = {**self.actions, **datos}
        if paso.get("informe"):
            md = informe_reciente(paso["informe"])
            if md is None:
                self.fallo(f"no hay ningún informe de {paso['informe']} en assessment/runs")
                return
            datos["html"] = documento.a_html(md, paso.get("secciones"))
        self.js("() => __director.foco(null)")
        self.js("([p, d]) => __director.slide(p, d)", [paso["plantilla"], datos])
        focos = paso.get("focos") or []
        for i, texto in enumerate(guion.lista(paso["voz"])):  # cada frase con su foco, si lo tiene
            if i < len(focos):
                self.enfocar_cajas(focos[i])
            self.decir(texto, fila)
        if focos:
            self.js("() => __director.foco(null)")
        if self.k < len(self.planos) - 1:  # la última slide queda en pantalla para las preguntas
            self.js("() => __director.ocultarSlide()")

    def _narrar(self, paso: dict, fila: dict) -> None:
        opciones = {"etiqueta": paso.get("etiqueta")}
        # En el portal y en las pestañas el foco va por caja: el director no ve el iframe por dentro ni entiende role=…
        if (self.marco or self.pestana) and paso.get("foco"):
            _, caja = self.objetivo(paso["foco"], obligatorio=False)  # sin foco, la frase igual se entiende
            if caja:
                self.js("([c, o]) => __director.foco(c, o)", [caja, opciones])
            self.decir(paso["voz"], fila)
            return
        lupa = False
        if paso.get("foco"):
            try:  # como clic y lupa: la pieza puede aparecer tras una llamada al servidor
                self.page.locator(paso["foco"]).first.wait_for(state="visible", timeout=ESPERA_ELEMENTO_MS)
            except TiempoAgotado:
                pass  # foco() devolverá false y quedará como fallo
        if paso.get("lupa"):
            self.js("() => __director.foco(null)")
            lupa = self.lupa(paso["lupa"], opciones)
        elif not self.js("([s, o]) => __director.foco(s, o)", [paso.get("foco"), opciones]) and paso.get("foco"):
            self.fallo(f"el foco «{paso['foco']}» no encontró nada")
        self.decir(paso["voz"], fila)
        if lupa:
            self.js("() => __director.lupa(null)")

    def enfocar_cajas(self, nombres) -> None:
        """Enfoca la unión de las cajas nombradas de la slide (jobs de la captura); sin nombres apaga el foco."""
        nombres = guion.lista(nombres)
        caja = self.js(UNION_CAJAS_JS, nombres) if nombres else None
        if caja or not nombres:
            self.js("(c) => __director.foco(c)", caja)
        else:
            self.fallo("la slide no tiene la caja «" + "», «".join(nombres) + "»")

    def lupa(self, selector: str, opciones: dict) -> bool:
        loc, caja = self.objetivo(selector)
        if not loc:
            return False
        try:
            png = loc.screenshot(style=OCULTAR_DIRECTOR, timeout=ESPERA_ELEMENTO_MS)
        except TiempoAgotado:
            self.fallo(f"no se pudo capturar «{selector}» para la lupa")
            return False
        url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        return bool(self.js("([u, r, o]) => __director.lupa(u, r, o)", [url, caja, opciones]))

    def _clic(self, paso: dict, fila: dict) -> None:
        if paso.get("voz"):
            self.decir(paso["voz"], fila)
        self.pulsar(paso["selector"], bool(paso.get("confirmar")))

    def _elegir(self, paso: dict, fila: dict) -> None:
        self.js("() => __director.foco(null)")
        loc, caja = self.objetivo(paso["selector"])
        if loc:
            self.apuntar(caja)
            loc.select_option(str(paso["valor"]), timeout=ESPERA_ELEMENTO_MS)

    def _escribir(self, paso: dict, fila: dict) -> None:
        self.js("() => __director.foco(null)")
        loc, caja = self.objetivo(paso["selector"])
        if not loc:
            return
        self.apuntar(caja)
        loc.click(timeout=ESPERA_ELEMENTO_MS)
        loc.fill("")
        loc.press_sequentially(str(paso["texto"]), delay=guion.TECLEO_S * 1000 / self.estado()["velocidad"])

    def _sondeo(self, clave: str, comienzo: float):
        """listo() de una espera externa: pregunta a GitHub una vez por tramo de SONDEO_EXTERNO_S, y una caída de la red
        o un 5xx cuentan como «todavía no»; un 4xx no se arregla esperando y corta la toma."""
        ultimo = [None]

        def listo() -> bool:
            tramo = int((time.monotonic() - comienzo) // SONDEO_EXTERNO_S)
            if tramo == ultimo[0]:
                return False
            ultimo[0] = tramo
            try:
                return self.toma.listo(clave)
            except urllib.error.HTTPError as exc:
                if exc.code < 500:
                    raise Abortar(f"GitHub respondió HTTP {exc.code} mientras se esperaba «{clave}»") from None
                return False
            except (OSError, ValueError):
                return False
        return listo

    def _esperar(self, paso: dict, fila: dict, listo=None,
                 aviso: str = "La consola sigue trabajando · Espacio para continuar") -> None:
        inicio = self.estado()["transcurrido_s"]
        comienzo, comienzo_ms = time.monotonic(), time.time() * 1000  # la cola muda se mide en tiempo real
        externo = paso.get("externo")
        if listo is None and externo:
            listo = self._sondeo(externo, comienzo)
        elif listo is None:
            condicion = f"() => {{ try {{ return Boolean({paso['condicion']}); }} catch (e) {{ return false; }} }}"
            listo = lambda: self.js(condicion, en=self.marco)
        relleno = guion.lista(paso.get("relleno"))
        reintentos = 0

        def reintentar() -> None:
            nonlocal reintentos
            selector = paso.get("si_error")
            if selector and reintentos < MAX_REINTENTOS and self.page.locator(selector).first.is_visible():
                reintentos += 1
                self.js("() => __director.aviso('Una entrega respondió con error: se reintenta con Solo evidencia')")
                self.pulsar(selector)

        self.js("([t, o]) => __director.enVivo(t, o)",
                [paso.get("en_vivo") or ("GitHub Actions está trabajando" if externo else "la consola está trabajando"),
                 {"agentes": bool(paso.get("agentes"))}])
        for texto in guion.lista(paso.get("voz_mientras")):
            reintentar()
            self.decir(texto, fila)
        voz_fin, acelerado = time.monotonic(), False  # la cola muda empieza al terminar la última línea dicha
        while not listo():
            self.grabando()
            reintentar()
            if time.monotonic() - self.ultimo_clic >= paso["max_s"]:
                texto = f"la condición siguió pendiente {paso['max_s']} s"
                if externo:
                    try:
                        falta = ", ".join(self.toma.faltantes(externo))
                    except (OSError, ValueError):
                        falta = "no se pudo consultar a GitHub"
                    texto = f"«{externo}» siguió pendiente {paso['max_s']} s; falta: {falta}"
                if self.ensayo:
                    self.fallo(texto)
                    break
                if externo:  # a GitHub no se lo espera para siempre: la toma se corta nombrando lo que faltó
                    raise Abortar(f"{self.donde}: {texto}")
                # Nunca se cancela una evaluación de la consola: la demo se pausa y el presentador decide cuándo seguir.
                self.js("(a) => { __director.pausar(); __director.aviso(a); }", aviso)
                self.turno()
                break
            if relleno:
                self.decir(relleno.pop(0), fila)
                voz_fin = time.monotonic()
                continue
            # Solo en una cola que el video final va a acelerar: en una de hasta 20 s, «⏩» mentiría.
            if not acelerado and time.monotonic() - voz_fin >= guion.TOPE_COLA_S:
                self.js("(d) => __director.acelerado(d)", comienzo_ms)
                acelerado = True
            self.js("() => __director.esperar(500)")
        if acelerado:
            self.js("(d) => __director.acelerado(d)", None)
        self.js("() => __director.enVivo(null)")
        fin = time.monotonic()
        if self.t0_grabacion is not None:
            self.segmentos.append({clave: round(t - self.t0_grabacion, 3) for clave, t in
                                   (("inicio_s", comienzo), ("voz_fin_s", voz_fin), ("fin_s", fin))})
        fila["espera_s"] += self.estado()["transcurrido_s"] - inicio

    def _app(self, paso: dict, fila: dict) -> None:
        """El portal del sandbox dentro de la demo; los pasos hasta {cerrar: true} actúan dentro de él."""
        self.js("() => __director.foco(null)")
        if paso.get("cerrar"):
            self.marco = None
            self.js("() => __director.ocultarSlide()")
            return
        if paso.get("limpiar"):  # el portal lee datos.json en cada petición: la bandeja empieza vacía
            from assessment.demo_reset import clean_sandbox_data
            clean_sandbox_data(REPO)
        self.js("([u, t]) => __director.slide('app', {url: u, titulo: t})", [PORTAL + "/", paso["titulo"]])
        self.marco = self.page.locator("#demo-director .marco-app").element_handle(timeout=ESPERA_ELEMENTO_MS).content_frame()
        try:
            self.marco.wait_for_url(lambda url: url.startswith(PORTAL), timeout=ESPERA_ELEMENTO_MS)
        except TiempoAgotado:
            self.fallo(f"el portal {PORTAL} no cargó")

    def _pestana(self, paso: dict, fila: dict) -> None:
        """Una página real (GitHub, Boards o la app publicada) en su pestaña, con el director encima; los pasos que siguen
        actúan sobre ella hasta {cerrar: true}, que vuelve a la consola."""
        self.js("() => __director.foco(null)")
        estado = self.estado()
        if paso.get("cerrar"):
            self.page, self.pestana = self.pagina_consola, None
            self.page.bring_to_front()
            self.js("(o) => __director.iniciar(o)", self.continuacion(estado))
            return
        url = self.toma.url(paso["destino"])
        if self.pestana is None:
            self.pagina_consola = self.page
        pagina = self.pestanas.get(paso["destino"])
        if pagina is None or pagina.is_closed():
            pagina = self.pagina_consola.context.new_page()
            self.pestanas[paso["destino"]] = pagina
        try:
            listo = cargar(pagina, url)
        except ErrorPlaywright as exc:
            if "closed" in str(exc):
                raise
            raise Abortar(f"la pestaña {paso['destino']} no cargó {url} ({type(exc).__name__})") from None
        servicio = pagina_de_login(pagina.url)
        if servicio:  # nunca al frente ni con clics: la toma se corta y la persona inicia sesión
            raise Abortar(f"la pestaña {paso['destino']} cayó en el login. Iniciá sesión en {servicio} dentro de demo/.perfil")
        if not listo:
            raise Abortar(f"la pestaña {paso['destino']} no terminó de cargar {url} en {ESPERA_PAGINA_MS // 1000} s")
        pagina.bring_to_front()
        self.page, self.pestana = pagina, paso["destino"]
        self.js("(o) => __director.iniciar(o)", self.continuacion(estado))
        self.js("(t) => __director.aviso(t)", paso["titulo"])

    def _accion(self, paso: dict, fila: dict) -> None:
        self.toma.accion(paso["nombre"])

    def _tarjeta(self, paso: dict, fila: dict) -> None:
        """Lo medido del PR del agente, en pantalla mientras suena su voz; un dato que no llega no se muestra."""
        self.js("() => __director.foco(null)")
        self.js("(d) => __director.tarjeta(d)", self.toma.datos_tarjeta(paso["version"]))
        self.decir(paso["voz"], fila)
        self.js("(d) => __director.tarjeta(d)", None)

    def url_reporte(self) -> str:
        return powerbi.url_embebida(json.loads(powerbi.ESTADO.read_text(encoding="utf-8"))["report_id"], self.inquilino)

    def _reporte(self, paso: dict, fila: dict) -> None:
        """Power BI dentro de la demo: la slide inserta el reporte que la consola acaba de sincronizar."""
        url = self.url_reporte()
        self.js("() => __director.foco(null)")
        self.js("([u, t]) => __director.slide('reporte', {url: u, titulo: t})", [url, paso.get("titulo") or "Reporte de Power BI"])
        self.ultimo_clic = time.monotonic()  # max_s cuenta desde que se pide el reporte
        visual = self.page.frame_locator("#demo-director .marco-reporte").locator(powerbi.VISUAL).first

        def dibujado() -> bool:
            try:
                return visual.is_visible()
            except ErrorPlaywright:  # el iframe todavía navega
                return False

        self._esperar({**paso, "en_vivo": paso.get("en_vivo") or "Power BI dibuja el reporte"}, fila, listo=dibujado,
                      aviso="Power BI no termina de dibujar el reporte · Espacio para continuar")
        self.decir(paso["voz"], fila)
        self.js("() => __director.ocultarSlide()")


def presentar(corrida: Corrida, velocidad: float, paso_a_paso: bool, ventana: bool, grabacion: Path | None) -> None:
    css = (DEMO / "director.css").read_text(encoding="utf-8")
    director = (DEMO / "director.js").read_text(encoding="utf-8")
    argumentos = ["--autoplay-policy=no-user-gesture-required", "--window-size=1440,900" if ventana else "--kiosk"]
    grabadora = None
    with sync_playwright() as pw:
        contexto = powerbi.abrir_perfil(pw, argumentos)  # persistente: conserva la sesión de Power BI
        try:
            contexto.route("**/__demo/voz/*", servir_voz)
            contexto.route("**/__demo/captura/*", servir_captura)
            contexto.add_init_script(ATAJOS_APAGADOS)
            contexto.add_init_script(SIN_VENTANAS)
            contexto.add_init_script(SIN_TRADUCTOR)
            contexto.add_init_script(HILOS_PLEGADOS)
            contexto.add_init_script(GSAP)
            contexto.add_init_script(f"window.__DIRECTOR_CSS = {json.dumps(css)};")
            contexto.add_init_script(director)
            contexto.expose_binding("__demoEvento", corrida.al_evento)
            corrida.page = contexto.pages[0] if contexto.pages else contexto.new_page()
            # La sesión de Power BI vale por pestaña: el reporte se abre aquí antes que la consola que lo inserta.
            if corrida.inquilino and not powerbi.entrar(corrida.page, corrida.url_reporte()):
                _aviso("Power BI no abrió la sesión en la pestaña de la demo: el reporte pedirá iniciar sesión")
            # Como en un perfil nuevo: la consola arranca sin nada guardado de corridas anteriores.
            cdp = contexto.new_cdp_session(corrida.page)
            cdp.send("Storage.clearDataForOrigin", {"origin": CONSOLA, "storageTypes": "all"})
            cdp.detach()
            corrida.page.goto(CONSOLA + "/", wait_until="load")
            try:
                corrida.page.wait_for_load_state("networkidle", timeout=15_000)
            except TiempoAgotado:
                pass  # la consola sigue consultando: basta con la carga
            if corrida.toma is not None:  # antes de grabar: la rama, la revisión base y el ingress no salen en el video
                vencidas = sesiones_vencidas(contexto)
                corrida.page.bring_to_front()
                if vencidas:
                    raise Abortar(" · ".join(vencidas))
                corrida.toma.empezar()
            if grabacion:
                grabadora = corrida.grabadora = grabar(grabacion)
                corrida.t0_grabacion = time.monotonic()  # los segmentos de las esperas se miden desde aquí
            corrida.inicio_director = {
                "escenas": [{"id": e["id"], "titulo": e["titulo"],
                             "dur_s": round(guion.proyectar(e.get("pasos") or [], corrida.duraciones, 1), 1)}
                            for e in corrida.escenas],
                "velocidad": velocidad,
                "pasoAPaso": paso_a_paso,
                "total_s": corrida.previsto(),
            }
            corrida.js("(o) => __director.iniciar(o)", corrida.inicio_director)
            corrida.recorrer()
            if not corrida.ensayo:
                corrida.js("() => __director.aviso('Demo terminada · Q para salir')")
                while not corrida.terminar:
                    corrida.page.wait_for_timeout(500)
        finally:
            if grabadora:
                detener_grabacion(grabadora)
            try:
                contexto.close()
            except ErrorPlaywright:
                pass


# ---------- Limpieza y registro ----------

def limpiar(consola: subprocess.Popen | None, tocado: bool, toma: Toma | None = None) -> None:
    if toma is not None:  # primero la copia de vuelta en main y el ingress como estaba; no lanza
        toma.terminar()
    if tocado:
        _decir("\nRestaurando el entorno…")
        try:  # primero el sandbox, mientras vive la consola que lo lanzó
            _consola("POST", "/api/sandbox", {"accion": "detener"})
        except (OSError, RuntimeError, ValueError) as exc:
            _aviso(f"No se pudo detener el sandbox :{PUERTO_SANDBOX} ({exc})")
        try:
            from assessment.demo_reset import clean_sandbox_data
            clean_sandbox_data(REPO)
        except OSError as exc:
            _aviso(f"No se pudieron borrar los datos del sandbox ({exc})")
    if consola is not None:
        detener_consola(consola)
    if not tocado:
        return
    try:
        resumen = reiniciar_en_proceso(boards=False) if consola is not None else reiniciar_por_http(REINICIO_AL_TERMINAR)
        # Sin token de az, Boards responde «no disponible» sin fallar: la tarea de la demo sigue abierta.
        reiniciado = (resumen.get("boards") or {}).get("disponible") is not False
        if reiniciado:
            _ok("Reinicio · " + resumen_reinicio(resumen))
        else:
            _aviso("Reinicio · " + resumen_reinicio(resumen) + ". La tarea de la demo sigue en Boards: "
                   "la retira el reinicio previo de la próxima corrida.")
    except Exception as exc:  # se informa y se sigue: la próxima corrida empieza reiniciando
        _aviso(f"El reinicio falló ({exc}). Vuelve a lanzar la demo: su reinicio previo lo completa.")
        reiniciado = False
    try:
        repuestas = powerbi.reponer()
        if repuestas is not None:
            _ok(f"Power BI repuesto: el dataset vuelve a sus {repuestas} filas")
    except Exception as exc:  # el respaldo queda en disco y la próxima corrida lo repone
        _aviso(f"No se pudo reponer Power BI ({exc}). El respaldo sigue en "
               f"{powerbi.RESPALDO.relative_to(REPO)}: la próxima demo lo repone al terminar.")
        reiniciado = False
    sucias = rutas_sucias(REPO)
    if sucias:
        _aviso("Quedan cambios en las rutas de la demo:\n" + "\n".join(f"      {l}" for l in sucias))
    if not puerto_libre(PUERTO_SANDBOX):
        _aviso(f"Algo sigue escuchando en :{PUERTO_SANDBOX}; ciérralo antes de la próxima demo (lsof -i :{PUERTO_SANDBOX}).")
    elif reiniciado and not sucias:
        _decir("Demo lista para volver a ejecutarse.")


def escribir_registro(corrida: Corrida, args, sello: str, grabacion: Path | None) -> Path:
    REGISTROS.mkdir(exist_ok=True)
    redondear = lambda fila: {c: round(v, 1) if isinstance(v, float) else v for c, v in fila.items()}
    datos = {
        "fecha": sello,
        "velocidad": VELOCIDAD_ENSAYO if args.ensayo else args.velocidad,
        "motor": args.motor,
        "ensayo": args.ensayo,
        "sin_voz": args.sin_voz or args.ensayo,
        "grabacion": str(grabacion) if grabacion and grabacion.is_file() else None,
        "escenas": [redondear({"transcurrido_s": corrida.total_s, **fila}) for fila in corrida.filas],
        "total_s": round(corrida.total_s, 1),
        "previsto_s": corrida.previsto(),
        "fallos": corrida.fallos,
    }
    ruta = REGISTROS / f"{sello}.json"
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    if corrida.segmentos:  # una corrida sin grabar no pisa los de la última toma grabada
        (REGISTROS / "segmentos.json").write_text(json.dumps(
            {"fecha": sello, "grabacion": datos["grabacion"], "segmentos": corrida.segmentos}, indent=2), encoding="utf-8")
    return ruta


def entregar_video(grabacion: Path, segmentos: list[dict], codigo: int) -> Path | None:
    """Tras la limpieza: el .mov tal cual y, si la toma terminó, el .mp4 con las colas mudas comprimidas a 20 s."""
    _decir(f"Grabación: {grabacion}")
    if codigo != 0 or not segmentos:  # una toma cortada se vuelve a grabar: no vale los minutos de ffmpeg
        return None
    _decir("Comprimiendo las esperas largas del video…")
    try:
        mp4 = compresion.comprimir(grabacion, segmentos, grabacion.with_suffix(".mp4"))
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        _aviso(f"No se pudo comprimir el video ({exc}); el .mov queda intacto y los tiempos en {REGISTROS / 'segmentos.json'}")
        return None
    _decir(f"Video final: {mp4}")
    return mp4


PDF_HTML = """<!doctype html><html lang="es"><meta charset="utf-8"><title>Recorrido de la demo</title>
<style>
  @page { size: 1440px 1010px; margin: 0; }
  body { margin: 0; font: 15px/1.4 -apple-system, "Segoe UI", system-ui, sans-serif; color: #0d2b59; }
  figure { display: flex; flex-direction: column; height: 1010px; margin: 0; break-after: page; }
  img { display: block; width: 1440px; height: 900px; object-fit: contain; background: #081c3a; }
  figcaption { display: grid; grid-template-columns: 56px 300px 1fr; gap: 16px; padding: 16px 24px; }
  figcaption span:nth-child(2) { color: #4a6283; }
  .error figcaption { background: #fde8e8; color: #8a1c1c; }
</style>
<body>{figuras}</body></html>"""


def _tamano(png: Path) -> str:
    """Ancho×alto de la captura (cabecera IHDR): el tamaño de la vista en que se tomó."""
    try:
        with png.open("rb") as f:
            ancho, alto = struct.unpack(">II", f.read(24)[16:24])
    except (OSError, struct.error):
        return "?"
    return f"{ancho}×{alto}"


def armar_pdf(carpeta: Path) -> Path:
    """Las capturas del recorrido (capturas.jsonl) en un PDF, una por página con su paso, minuto, tamaño y frase (o el fallo, en rojo)."""
    capturas = [json.loads(l) for l in (carpeta / "capturas.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    figuras = "".join(
        f'<figure class="{"error" if c["error"] else ""}"><img src="{html.escape(c["archivo"])}" alt="">'
        f'<figcaption><b>{i}</b><span>{html.escape(c["donde"])} · {int(c["t"] // 60):02d}:{int(c["t"] % 60):02d}'
        f' · {_tamano(carpeta / c["archivo"])}</span>'
        f'<span>{html.escape(c["texto"])}</span></figcaption></figure>'
        for i, c in enumerate(capturas, 1))
    pagina = carpeta / "recorrido.html"
    pagina.write_text(PDF_HTML.replace("{figuras}", figuras), encoding="utf-8")
    ruta = carpeta / "recorrido.pdf"
    with sync_playwright() as pw:  # después de presentar(): Playwright síncrono no se anida
        navegador = pw.chromium.launch(channel="chrome", headless=True)
        try:
            pestana = navegador.new_page()
            pestana.goto(pagina.resolve().as_uri(), wait_until="load")
            pestana.pdf(path=str(ruta), width="1440px", height="1010px", print_background=True)
        finally:
            navegador.close()
    return ruta


def _argumentos(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m demo", description="Demo narrada de la consola NextGen DevSecOps (REN-001).")
    p.add_argument("--velocidad", type=float, choices=(0.75, 1.0, 1.25), default=1.0, help="velocidad inicial; en vivo, < y >")
    p.add_argument("--paso-a-paso", action="store_true", help="espera «Siguiente» (→ o N) en cada escena")
    p.add_argument("--motor", choices=guion.MOTORES, default="agente", help="motor de la evaluación")
    p.add_argument("--sin-voz", action="store_true",
                   help="solo subtítulos, sin audio; guarda una captura por frase y un PDF del recorrido en demo/.registro")
    p.add_argument("--sin-grabar", action="store_true", help="no grabar pantalla y audio en ~/Movies")
    p.add_argument("--ensayo", action="store_true",
                   help="recorrido rápido (×6, solo evidencia, sin audio ni grabación); genera los clips que falten salvo con --sin-voz")
    p.add_argument("--ventana", action="store_true", help="ventana de 1440×900 en vez de pantalla completa")
    p.add_argument("--guion", type=Path, default=DEMO / "guion.yaml")
    p.add_argument("--solo-revision", action="store_true",
                   help="revisa lo que la toma necesita (copia, sesiones, GitHub, Azure) sin reiniciar ni tocar nada, y sale")
    p.add_argument("--iniciar-sesion", action="store_true",
                   help="abre el reporte de Power BI en el perfil de la demo para iniciar sesión una vez (con MFA), lo comprueba y sale")
    return p.parse_args(argv)


def _como_ctrl_c(_signum, _frame):
    raise KeyboardInterrupt


def _sin_terminal(_signum=None, _frame=None) -> None:
    """La terminal se cerró: cada escritura en ella da EIO y cortaría la restauración. Lo que falta va a salida.log."""
    REGISTROS.mkdir(exist_ok=True)
    registro = os.open(REGISTROS / "salida.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    for fd in (1, 2):  # también git y az, que heredan la terminal
        os.dup2(registro, fd)
    os.close(registro)


def _terminal_cerrada(_signum, _frame):
    _sin_terminal()
    raise KeyboardInterrupt


def proteger_restauracion() -> None:
    """Ya restaurando, ni un segundo Ctrl+C ni un kill la dejan a medias; cerrar la terminal solo le cambia la salida."""
    for corte in (signal.SIGINT, signal.SIGTERM):
        signal.signal(corte, signal.SIG_IGN)
    signal.signal(signal.SIGHUP, _sin_terminal)


def atrapar_cortes() -> None:
    """kill (SIGTERM) y cerrar la terminal (SIGHUP) cortan como Ctrl+C: el finally detiene la grabación antes que nada."""
    signal.signal(signal.SIGTERM, _como_ctrl_c)
    signal.signal(signal.SIGHUP, _terminal_cerrada)


def _repo_github() -> str:
    try:
        return actions.repo_origen()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise Abortar(f"no se pudo leer el remoto origin ({exc})") from None


def _lista(problemas: list[str]) -> str:
    return "\n".join(f"      - {problema}" for problema in problemas)


def solo_revision(motor: str) -> int:
    """La revisión de la toma y la previa, sin reinicio, sin rama y sin tocar la Container App."""
    print("Demo · solo revisión previa", flush=True)
    try:
        problemas = Toma(_repo_github(), ok=_ok, aviso=_aviso).revisar()
    except Abortar as exc:
        problemas = [str(exc)]
    try:
        revision_previa(motor)
    except Abortar as exc:
        problemas.append(str(exc))
    if problemas:
        print("Revisión previa: falta resolver\n" + _lista(problemas), flush=True)
        return 1
    print("Revisión previa: todo listo", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _argumentos(argv)
    if args.solo_revision:
        return solo_revision(args.motor)
    if args.iniciar_sesion:
        try:
            problema = powerbi.iniciar_sesion(CONSOLA)
        except (RuntimeError, OSError, KeyError, ValueError) as exc:
            problema = f"no se pudo abrir el reporte insertado ({type(exc).__name__}: {exc})"
        print(f"✗ {problema}" if problema else "✓ El reporte insertado se dibuja con la sesión del perfil: la demo ya puede mostrarlo.")
        return 1 if problema else 0
    if args.ensayo:
        args.motor, args.sin_grabar = "solo-evidencia", True  # la voz se genera (salvo --sin-voz) pero no suena
    g = guion.cargar(args.guion)
    errores = guion.validar(g)
    if errores:
        print("El guion tiene errores:\n" + "\n".join(f"  - {e}" for e in errores))
        return 2
    g = guion.filtrar(g, args.motor)
    sello = datetime.now().strftime("%Y%m%d-%H%M%S")
    grabacion = None
    atrapar_cortes()
    consola, tocado, corrida, toma, codigo = None, False, None, None, 1
    corte = "Revisión previa detenida"
    print("Demo REN-001 · revisión previa", flush=True)
    try:
        consola = asegurar_consola()
        _ok("Consola lanzada por la demo en :8050" if consola else "Consola ya en marcha en :8050")
        ajenos = cambios_ajenos(REPO, RUNS)
        if ajenos:  # antes del reinicio previo, que los revertiría con git sin preguntar
            raise Abortar("hay cambios sin commit en las rutas de la demo que no dejó una corrida anterior:\n"
                          + "\n".join(f"      {linea}" for linea in ajenos)
                          + "\n  Haz commit o stash antes de presentar; si sobraron de una demo, descártalos con git checkout.")
        if not args.sin_grabar and puede_grabar() and gib_libres() < ESPACIO_PARA_GRABAR_GIB:
            raise Abortar(f"hay {_decimal(gib_libres())} GiB libres en el disco y grabar pide al menos {ESPACIO_PARA_GRABAR_GIB} GiB: "
                          "con menos, macOS corta la grabación sin aviso.\n  Reinicia el Mac (vacía el swap) o libera "
                          "espacio; para ensayar sin video, usa --sin-grabar.")
        toma = Toma(_repo_github(), ok=_ok, aviso=_aviso)
        problemas = toma.revisar()
        if problemas:  # antes del reinicio previo: con algo sin preparar, la demo no toca nada
            raise Abortar("la toma no puede empezar:\n" + _lista(problemas))
        tocado = True
        _ok("Reinicio previo · " + resumen_reinicio(reiniciar_por_http()))
        revision_previa(args.motor)
        inquilino = preparar_powerbi()
        captura_actions = preparar_actions()
        clips = preparar_voz(g, args.sin_voz)
        if not args.sin_grabar:
            if puede_grabar():
                grabacion = GRABACIONES / f"demo-ren-001-{sello}.mov"
                _ok(f"Grabará pantalla y audio en {grabacion} (activa «No molestar» para que no salgan notificaciones)")
            else:
                _aviso("Sin permiso de Grabación de pantalla para esta terminal: la demo no se grabará "
                       "(Ajustes del Sistema → Privacidad y seguridad → Grabación de pantalla y audio del sistema)")
        corrida = Corrida(g, clips, args.sin_voz or args.ensayo, args.ensayo)
        if args.sin_voz:  # recorrido de revisión: capturas para encontrar errores y lo que podría verse mejor
            corrida.carpeta = REGISTROS / sello
            corrida.carpeta.mkdir(parents=True, exist_ok=True)
        corrida.inquilino, corrida.actions, corrida.toma = inquilino, captura_actions, toma
        corte = "La toma se cortó"
        print("Presentando · Espacio pausa · → siguiente · < > velocidad · P paso a paso · Q Q terminar", flush=True)
        presentar(corrida, VELOCIDAD_ENSAYO if args.ensayo else args.velocidad, args.paso_a_paso, args.ventana, grabacion)
        if args.ensayo:
            print(f"Ensayo terminado: {len(corrida.fallos)} fallos de selectores o esperas.", flush=True)
        codigo = 1 if corrida.fallos and args.ensayo else 0
    except Abortar as exc:
        _decir(f"\n{corte}: {exc}")
    except Terminar:
        codigo = 0
    except KeyboardInterrupt:
        _decir("\nInterrumpida con Ctrl+C.")
        codigo = 130
    except ErrorPlaywright as exc:
        if "closed" not in str(exc):
            raise
        _decir("\nLa ventana de la demo se cerró.")
        codigo = 0
    finally:
        proteger_restauracion()
        limpiar(consola, tocado, toma)
        if corrida and corrida.filas:
            _decir(f"Registro de tiempos: {escribir_registro(corrida, args, sello, grabacion).relative_to(REPO)}")
        if grabacion and grabacion.is_file():
            entregar_video(grabacion, corrida.segmentos if corrida else [], codigo)
        if corrida and corrida.capturas:
            try:
                _decir(f"Capturas del recorrido: {armar_pdf(corrida.carpeta).relative_to(REPO)}")
            except ErrorPlaywright as exc:
                _aviso(f"No se pudo armar el PDF ({exc}); las capturas quedan en {corrida.carpeta.relative_to(REPO)}")
    return codigo


if __name__ == "__main__":
    sys.exit(main())
