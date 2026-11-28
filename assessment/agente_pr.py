"""El agente que arregla una versión: banco de trabajo con alcance, vueltas e intentos. MAF se importa solo al usarlo."""
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import posixpath
import shutil
import socket
import subprocess
import tempfile
import time
from typing import Awaitable, Callable
import urllib.error
import urllib.request
import uuid
import weakref

from .alcance import legible, problema_de_escritura
from .ci import VERIFICADO, matches_expected
from .evidence import Evidence, collect
from .policy import evaluate, source_tests
from .vulnerabilities import scan_vulnerabilities

MAX_VUELTAS = 3
MAX_INTENTOS = 3
PENDIENTES_V3 = {"SEC-DOCKER-001", "SEC-K8S-001", "SEC-WEB-001"}
LIMITE_RESUMEN = 4000
VERSIONES_IMAGEN = ("v1", "v2", "v3")  # el Dockerfile es uno solo: un cambio tiene que servir a las tres
ALTA_DE_PRUEBA = {"numero": "BANCO-001", "cliente": "Banco del agente", "correo": "banco@example.com",
                  "renovacion": "2027-01-15"}  # record Alta(Numero, Cliente, Correo, Renovacion) de Program.cs


def _de_compilacion(ruta: str) -> bool:
    return bool({"bin", "obj"} & set(ruta.split("/")))


def _cola(texto: str, lineas: int = 30) -> str:
    return "\n".join(texto.strip().splitlines()[-lineas:])


def _errores_de_compilacion(log: Path, raiz: Path) -> list[str]:
    """Sin las líneas de error del compilador el modelo no sabe qué arreglar cuando no compila."""
    if not log.is_file():
        return []
    lineas = (linea.strip().replace(f"{raiz}/", "") for linea in log.read_text(encoding="utf-8", errors="replace").splitlines()
              if ": error " in linea)
    return list(dict.fromkeys(lineas))[:20]


def resumen_pruebas(evidencia: Evidence, raiz: Path) -> str:
    totales = Counter(fila.outcome for fila in evidencia.results)
    dictamen = evaluate(evidencia, source_tests(evidencia.sources))
    lineas = [f"xUnit: {dict(totales) or 'sin resultados'} · dotnet test terminó con {evidencia.identity.get('codigo_dotnet')}",
              f"REN-001: {dictamen['veredicto']}. {dictamen['justificacion']}"]
    lineas += [f"{d['codigo']}: {d['detalle']}" for d in evidencia.diagnostics]
    lineas += _errores_de_compilacion(evidencia.directory / "dotnet-test.log", raiz)
    lineas += [f"Falló {fila.method}: {fila.error}" for fila in evidencia.results if fila.outcome == "Failed"]
    return "\n".join(lineas)[:LIMITE_RESUMEN]


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _probar_api(base: str, espera_s: float = 60) -> str | None:
    limite = time.monotonic() + espera_s
    while True:
        try:
            with urllib.request.urlopen(f"{base}/api/salud", timeout=5) as respuesta:
                if respuesta.status == 200:
                    break
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            pass
        if time.monotonic() >= limite:
            return f"/api/salud no respondió 200 en {espera_s:.0f} s"
        time.sleep(1)
    pedido = urllib.request.Request(f"{base}/api/contratos", data=json.dumps(ALTA_DE_PRUEBA).encode("utf-8"),
                                    headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(pedido, timeout=10) as respuesta:
            return None if 200 <= respuesta.status < 300 else f"el alta dio HTTP {respuesta.status}"
    except urllib.error.HTTPError as exc:
        return f"el alta dio HTTP {exc.code}"
    except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
        return f"el alta no respondió: {exc}"


def _probar_imagen(raiz: Path, version: str) -> str | None:
    """Construye y arranca la imagen de una versión; None si salud y alta responden bien."""
    etiqueta = f"banco-agente:{version}"
    construir = subprocess.run(["docker", "build", "-q", "--build-arg", f"APP_VERSION={version}", "-t", etiqueta, str(raiz)],
                               capture_output=True, text=True, timeout=900)
    if construir.returncode:
        return f"docker build falló:\n{_cola(construir.stderr or construir.stdout)}"
    nombre = f"banco-agente-{version}-{uuid.uuid4().hex[:8]}"
    puerto = _puerto_libre()
    try:
        arranque = subprocess.run(["docker", "run", "-d", "--name", nombre, "-p", f"127.0.0.1:{puerto}:8080", etiqueta],
                                  capture_output=True, text=True, timeout=120)
        if arranque.returncode:
            return f"docker run falló:\n{_cola(arranque.stderr)}"
        falla = _probar_api(f"http://127.0.0.1:{puerto}")
        if falla:
            registro = subprocess.run(["docker", "logs", "--tail", "30", nombre], capture_output=True, text=True, timeout=60)
            return f"{falla}\n{_cola(registro.stdout + registro.stderr)}"
        return None
    finally:
        subprocess.run(["docker", "rm", "-f", nombre], capture_output=True, timeout=60)


class Banco:
    """Una copia limpia del repo donde el agente lee, escribe y verifica, dentro de su alcance."""

    def __init__(self, raiz: Path, origen: Path, version: str, issues: dict[int, str], salida: Path):
        self.raiz = raiz
        self.origen = origen
        self.version = version
        self.issues = issues
        self._salida = salida
        self._escritos: set[str] = set()
        self.vueltas = 0
        self.pruebas_ok = False
        self.contenedor_ok = False
        self.comentarios: dict[int, str] = {}

    @classmethod
    def nuevo(cls, origen: Path, version: str, issues: dict[int, str] | None = None) -> "Banco":
        base = Path(tempfile.mkdtemp(prefix=f"banco-{version}-")).resolve()
        raiz = base / "repo"
        listado = subprocess.run(["git", "-C", str(origen), "ls-files", "-z"], capture_output=True, check=True).stdout
        for ruta in filter(None, listado.decode("utf-8").split("\0")):
            fuente = origen / ruta
            if fuente.is_file() and not fuente.is_symlink():
                destino = raiz / ruta
                destino.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(fuente, destino)
        banco = cls(raiz, Path(origen), version, dict(issues or {}), base / "salida")
        weakref.finalize(banco, shutil.rmtree, base, True)
        return banco

    def listar_archivos(self) -> list[str]:
        """Lista los archivos del repo que este agente puede leer (rutas relativas a la raíz)."""
        rutas = []
        for archivo in self.raiz.rglob("*"):
            ruta = archivo.relative_to(self.raiz).as_posix()
            if archivo.is_file() and legible(self.version, ruta) and not _de_compilacion(ruta):
                rutas.append(ruta)
        return sorted(rutas)

    def leer_archivo(self, ruta: str) -> str:
        """Devuelve el contenido de un archivo del repo (ruta relativa a la raíz)."""
        if not legible(self.version, ruta) or _de_compilacion(ruta):
            return f"rechazado: {ruta} está fuera de lo que este agente puede leer"
        archivo = self.raiz / ruta
        return archivo.read_text(encoding="utf-8", errors="replace") if archivo.is_file() else f"no existe: {ruta}"

    def escribir_archivo(self, ruta: str, contenido: str) -> str:
        """Crea o reemplaza un archivo del repo con el contenido completo. Las pruebas nuevas van en archivos nuevos."""
        problema = problema_de_escritura(self.version, ruta, existe=(self.raiz / ruta).exists())
        if problema is None and _de_compilacion(ruta):
            problema = f"{ruta}: bin/ y obj/ son salida de compilación"
        if problema:
            return f"rechazado: {problema}"
        destino = self.raiz / ruta
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(contenido, encoding="utf-8")
        self._escritos.add(posixpath.normpath(ruta))
        self.pruebas_ok = self.contenedor_ok = False
        return f"escrito: {ruta} ({len(contenido)} caracteres)"

    def correr_pruebas(self) -> str:
        """Corre las pruebas xUnit de la versión y resume totales, fallas y dictamen de REN-001. Hay 3 vueltas."""
        if self.vueltas >= MAX_VUELTAS:
            return f"límite de {MAX_VUELTAS} vueltas alcanzado"
        self.vueltas += 1
        evidencia = collect(self.raiz / self.version, self._salida)
        self.pruebas_ok = matches_expected(evidencia, self.version, VERIFICADO)
        return resumen_pruebas(evidencia, self.raiz)

    def probar_contenedor(self) -> str:
        """Construye la imagen de v1, v2 y v3 con el Dockerfile del repo y prueba que arranquen, respondan y acepten un alta."""
        fallas = []
        for version in VERSIONES_IMAGEN:
            try:
                falla = _probar_imagen(self.raiz, version)
            except (OSError, subprocess.SubprocessError) as exc:
                falla = f"{type(exc).__name__}: {exc}"
            if falla:
                fallas.append(f"{version}: {falla}")
        self.contenedor_ok = not fallas
        if fallas:
            return "\n\n".join(fallas)[:LIMITE_RESUMEN]
        return "v1, v2 y v3: la imagen arranca, /api/salud da 200 y el alta da 2xx."

    def _abiertos(self) -> set[str]:
        hallazgos = scan_vulnerabilities(self.raiz, self.version, con_trivy=False)["hallazgos"]
        return {h["id"] for h in hallazgos if h["estado"] == "abierta"}

    def reescanear(self) -> list[str]:
        """Vuelve a correr el escáner sobre el repo y devuelve los hallazgos a cerrar que siguen abiertos."""
        return sorted(self._abiertos() & PENDIENTES_V3)

    def comentar_issue(self, numero: int, texto: str) -> str:
        """Deja un comentario para un issue del lote; se publica junto con el PR."""
        if numero not in self.issues:
            return f"rechazado: el issue #{numero} no es de este lote"
        self.comentarios[numero] = texto
        return f"comentario guardado para #{numero}"

    def herramientas(self) -> list[Callable]:
        base = [self.listar_archivos, self.leer_archivo, self.escribir_archivo, self.correr_pruebas]
        return base + [self.probar_contenedor, self.reescanear, self.comentar_issue] if self.version == "v3" else base

    def cambios(self) -> dict[str, str]:
        resultado = {}
        for ruta in sorted(self._escritos):
            texto = (self.raiz / ruta).read_text(encoding="utf-8")
            original = self.origen / ruta
            if not original.is_file() or original.read_text(encoding="utf-8", errors="replace") != texto:
                resultado[ruta] = texto
        return resultado

    def pendientes(self) -> set[str]:
        pendientes = set() if self.pruebas_ok else {"REN-001"}
        return pendientes | self._abiertos() if self.version == "v3" else pendientes

    @property
    def exito(self) -> bool:
        if not self.pruebas_ok:
            return False
        if self.version != "v3":
            return True
        sec_ci = next((numero for numero, id_ in self.issues.items() if id_ == "SEC-CI-001"), None)
        return (not self.reescanear()
                and (self.contenedor_ok or "Dockerfile" not in self.cambios())
                and (sec_ci is None or sec_ci in self.comentarios))


@dataclass
class Informe:
    version: str
    intentos: int
    vueltas: int
    tokens_entrada: int
    tokens_salida: int
    duracion_s: float
    resumen: str
    archivos: dict[str, str]
    comentarios: dict[int, str]
    resueltos: list[int]


class AgenteSinExito(Exception):
    def __init__(self, intentos: int):
        super().__init__(f"El agente no llegó a un arreglo verificado en {intentos} intentos.")
        self.intentos = intentos


async def trabajar(nuevo_banco: Callable[[], Banco], correr_agente: Callable[[Banco], Awaitable[tuple[str, int, int]]],
                   reloj=time.monotonic) -> Informe:
    """Hasta MAX_INTENTOS intentos, cada uno sobre una copia limpia; sin éxito no hay informe."""
    inicio = reloj()
    entrada = salida = 0
    for intento in range(1, MAX_INTENTOS + 1):
        banco = nuevo_banco()
        resumen, tokens_entrada, tokens_salida = await correr_agente(banco)
        entrada += tokens_entrada
        salida += tokens_salida
        if banco.exito:
            pendientes = banco.pendientes()
            return Informe(version=banco.version, intentos=intento, vueltas=banco.vueltas, tokens_entrada=entrada,
                           tokens_salida=salida, duracion_s=round(reloj() - inicio, 1), resumen=resumen,
                           archivos=banco.cambios(), comentarios=dict(banco.comentarios),
                           resueltos=sorted(n for n, id_ in banco.issues.items() if id_ not in pendientes))
    raise AgenteSinExito(MAX_INTENTOS)
