"""Detección de v3 en CI: un issue por hallazgo, sin duplicar los abiertos, y la etiqueta que despierta al agente."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from .alcance import ALCANCE, RAMA_TOMA
from .evidence import collect
from .integrations import _http_json
from .policy import evaluate, source_tests
from .vulnerabilities import scan_vulnerabilities

# Reglas de Trivy que corresponden a cada hallazgo; se amplía solo con reglas comprobadas contra un SARIF real.
REGLAS_TRIVY: dict[str, tuple[str, ...]] = {"SEC-DOCKER-001": ("DS002", "AVD-DS-0002")}
_MARCA = re.compile(r"<!-- hallazgo (\{.*?\}) -->", re.S)
SARIF_TRIVY = Path("trivy-results.sarif")  # lo baja el job «Registrar hallazgos» al directorio de trabajo
_CAMPOS = ("huella", "toma", "tarea", "version", "id")


def huella(version: str, id_: str) -> str:
    return hashlib.sha1(f"{version}|{id_}".encode("utf-8"), usedforsecurity=False).hexdigest()


def extracto(repo: Path, archivo: str, linea: int, alrededor: int = 4) -> str:
    lineas = (repo / archivo).read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lineas[max(linea - 1 - alrededor, 0): linea + alrededor])


def _permisos_raiz(repo: Path) -> str:
    """El bloque raíz «permissions» del workflow: el agente no puede leer .github, así que viaja en el issue."""
    bloque: list[str] = []
    for linea in (repo / ".github/workflows/devsecops.yml").read_text(encoding="utf-8").splitlines():
        if bloque and linea and not linea.startswith((" ", "#")):
            break
        if bloque or linea.startswith("permissions:"):
            bloque.append(linea)
    return "\n".join(bloque).rstrip()


def _linea_de(ruta: Path, texto: str) -> int:
    for numero, linea in enumerate(ruta.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if texto in linea:
            return numero
    return 1


def hallazgos(repo: Path, version: str, salida: Path) -> list[dict]:
    lista: list[dict] = []
    evidencia = collect(repo / version, salida)
    dictamen = evaluate(evidencia, source_tests(evidencia.sources))
    if dictamen["veredicto"] == "EVIDENCIA_INSUFICIENTE":
        archivo = f"{version}/tests/Contratos.Tests/RenovacionesTests.cs"
        lista.append({
            "id": "REN-001",
            "version": version,
            "titulo": 'REN-001: falta una prueba xUnit vinculada con Trait("Criterio", "REN-001")',
            "archivo": archivo,
            "linea": _linea_de(repo / archivo, "REN-001"),
            "herramienta": "Evaluador NextGen (solo evidencia)",
            "evidencia": dictamen["justificacion"],
            "recomendacion": dictamen["siguiente_paso"] or dictamen["justificacion"],
        })
    for h in scan_vulnerabilities(repo, version, con_trivy=False)["hallazgos"]:
        if h["estado"] != "abierta":
            continue
        lista.append({
            "id": h["id"],
            "version": version,  # SEC-CI/DOCKER/K8S viven fuera de vN/: la versión no sale de la ruta
            "titulo": h["titulo"],
            "archivo": h["archivo"],
            "linea": h["linea"],
            "herramienta": f"Escáner NextGen · regla {h['id']}",  # el campo «motor» nombra a SonarQube, que no corrió
            "evidencia": _permisos_raiz(repo) if h["id"] == "SEC-CI-001" else extracto(repo, h["archivo"], h["linea"]),
            "recomendacion": h["remediacion_resumen"],
        })
    return lista


def reglas_trivy(sarif: Path, id_: str, archivo: str) -> list[str]:
    mapeadas = REGLAS_TRIVY.get(id_, ())
    vistas: list[str] = []
    for corrida in json.loads(sarif.read_text(encoding="utf-8")).get("runs", []):
        for resultado in corrida.get("results", []):
            uris = {((loc.get("physicalLocation") or {}).get("artifactLocation") or {}).get("uri")
                    for loc in resultado.get("locations", [])}
            regla = resultado.get("ruleId")
            if regla in mapeadas and archivo in uris and regla not in vistas:
                vistas.append(regla)
    return vistas


def marca(datos: dict) -> str:
    return f"<!-- hallazgo {json.dumps(datos, ensure_ascii=False, sort_keys=True)} -->"


def leer_marca(cuerpo: str) -> dict | None:
    """Los datos que el agente toma del issue; cualquier campo raro descarta la marca entera."""
    encontradas = _MARCA.findall(cuerpo or "")
    if not encontradas:
        return None
    try:
        datos = json.loads(encontradas[-1])  # la del final: la evidencia es texto del repo y podría traer otra
    except json.JSONDecodeError:
        return None
    if (not isinstance(datos, dict) or any(campo not in datos for campo in _CAMPOS)
            or not isinstance(datos["toma"], str) or not RAMA_TOMA.match(datos["toma"])
            or not isinstance(datos["tarea"], int) or isinstance(datos["tarea"], bool)
            or datos["version"] not in ALCANCE or not isinstance(datos["id"], str)
            or not isinstance(datos["huella"], str)):
        return None
    return {campo: datos[campo] for campo in _CAMPOS}


def cuerpo_issue(h: dict, toma: str, tarea: int, reglas: list[str]) -> str:
    version = h["version"]
    trivy = f"\n\nTrivy marca lo mismo: {', '.join(reglas)}." if reglas else ""
    datos = {"huella": huella(version, h["id"]), "toma": toma, "tarea": tarea, "version": version, "id": h["id"]}
    return (
        f"### Qué\n{h['titulo']}\n\n"
        f"### Dónde\n`{h['archivo']}:{h['linea']}`\n\n"
        f"### Detectado por\n{h['herramienta']}\n\n"
        f"### Evidencia\n````\n{h['evidencia']}\n````{trivy}\n\n"
        f"### Recomendación\n{h['recomendacion']}\n\n"
        f"### Tarea\nAB#{tarea}\n\n"
        f"{marca(datos)}\n"
    )


def cabeceras(token: str) -> dict[str, str]:
    """Cabeceras de la API de GitHub con el token de la App."""
    return {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
            "Content-Type": "application/json", "User-Agent": "NextGen-DevSecOps-Assessment",
            "X-GitHub-Api-Version": "2022-11-28"}


def registrar(lista: list[dict], repo: str, token: str, version: str, toma: str, tarea: int) -> list[dict]:
    headers = cabeceras(token)
    base = f"https://api.github.com/repos/{repo}"
    abiertos: dict[str, int] = {}
    for issue in _http_json("GET", f"{base}/issues?state=open&labels=hallazgo&per_page=100", headers):
        datos = None if "pull_request" in issue else leer_marca(issue.get("body") or "")
        if datos:
            abiertos[datos["huella"]] = issue["number"]
    resultado: list[dict] = []
    for h in lista:
        h = {**h, "version": version}  # la huella de la marca y la de la deduplicación salen de la misma versión
        existente = abiertos.get(huella(version, h["id"]))
        if existente:
            _http_json("POST", f"{base}/issues/{existente}/comments", headers, {"body": f"Sigue presente en {toma}."})
            resultado.append({"numero": existente, "id": h["id"], "nuevo": False})
            continue
        creado = _http_json("POST", f"{base}/issues", headers, {
            "title": f"[{version}] {h['titulo']}",
            "body": cuerpo_issue(h, toma, tarea, h.get("reglas") or []),
            "labels": ["hallazgo", version],
        })
        resultado.append({"numero": creado["number"], "id": h["id"], "nuevo": True})
    # La etiqueta despierta al agente: va al final, cuando el lote completo ya existe.
    for r in resultado:
        _http_json("POST", f"{base}/issues/{r['numero']}/labels", headers, {"labels": ["agente:remediar"]})
    return resultado


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Registra los hallazgos de una versión como issues de GitHub.")
    parser.add_argument("--version", required=True, choices=sorted(ALCANCE))
    parser.add_argument("--toma", required=True)
    parser.add_argument("--tarea", required=True, type=int)
    args = parser.parse_args(argv)
    if not RAMA_TOMA.match(args.toma):
        print(f"::error::{args.toma} no es una rama de toma (demo/toma-AAAAMMDD-HHMMSS): no se registra nada.")
        return 1
    with tempfile.TemporaryDirectory() as salida:
        lista = hallazgos(Path.cwd(), args.version, Path(salida))
    for h in lista:
        h["reglas"] = reglas_trivy(SARIF_TRIVY, h["id"], h["archivo"]) if SARIF_TRIVY.is_file() else []
    resultado = registrar(lista, os.environ["GITHUB_REPOSITORY"], os.environ["GH_TOKEN"], args.version,
                          args.toma, args.tarea)
    filas = "\n".join(f"| #{r['numero']} | {r['id']} | {'nuevo' if r['nuevo'] else 'ya abierto'} |" for r in resultado)
    resumen = f"### Hallazgos de {args.version} en {args.toma}\n\n| Issue | Hallazgo | Estado |\n|---|---|---|\n{filas}\n"
    print(resumen)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as archivo:
            archivo.write(resumen)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
