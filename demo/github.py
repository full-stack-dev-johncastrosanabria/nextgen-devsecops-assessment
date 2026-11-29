"""La API de GitHub para la toma: ramas, corridas, PR, checks e issues con marca, con el token del usuario."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
import urllib.error
import urllib.parse

from assessment.hallazgos_ci import leer_marca
from assessment.integrations import _gh_token, _http_json, load_settings

API = "https://api.github.com"


class RamaExistente(RuntimeError):
    def __init__(self, rama: str):
        super().__init__(f"la rama {rama} ya existe en GitHub")
        self.rama = rama


def _pedir(metodo: str, ruta: str, cuerpo: object = None, **consulta: object) -> dict | list:
    cabeceras = {"Accept": "application/vnd.github+json", "User-Agent": "NextGen-DevSecOps-Assessment",
                 "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json"}
    token = _gh_token(load_settings())
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    filtros = {clave: valor for clave, valor in consulta.items() if valor is not None}
    url = f"{API}{ruta}" + (f"?{urllib.parse.urlencode(filtros)}" if filtros else "")
    return _http_json(metodo, url, cabeceras, cuerpo)


def _api(metodo: str, repo: str, ruta: str, cuerpo: object = None, **consulta: object) -> dict | list:
    return _pedir(metodo, f"/repos/{repo}{ruta}", cuerpo, **consulta)


def leer(repo: str, ruta: str, **consulta: object) -> dict | list:
    """GET de una ruta del repo: lo que la toma revisa por nombre (variables, secretos, entornos, etiquetas, rulesets) y el PR."""
    return _api("GET", repo, ruta, **consulta)


def app_existe(slug: str) -> bool:
    """La App del agente es privada: /apps/{slug} da 404 con el token del usuario, pero su usuario bot es público."""
    try:
        _pedir("GET", f"/users/{urllib.parse.quote(slug + '[bot]', safe='')}")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise
    return True


def crear_rama(repo: str, rama: str, sha: str) -> None:
    try:
        _api("POST", repo, "/git/refs", {"ref": f"refs/heads/{rama}", "sha": sha})
    except urllib.error.HTTPError as exc:
        if exc.code == 422:
            raise RamaExistente(rama) from None
        raise


def sha_de(repo: str, ref: str) -> str:
    """SHA de la punta de una rama (`ref` es su nombre, por ejemplo «main»)."""
    return _api("GET", repo, f"/git/ref/heads/{urllib.parse.quote(ref, safe='/')}")["object"]["sha"]


def corrida(repo: str, id_: int) -> dict:
    return _api("GET", repo, f"/actions/runs/{int(id_)}")


def jobs_de(repo: str, id_: int) -> list[dict]:
    return _api("GET", repo, f"/actions/runs/{int(id_)}/jobs", per_page=100)["jobs"]


def corridas_de(repo: str, workflow: str, evento: str | None = None, rama: str | None = None,
                desde: datetime | None = None) -> list[dict]:
    creado = f">={desde.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}" if desde else None
    return _api("GET", repo, f"/actions/workflows/{workflow}/runs",
                per_page=100, event=evento, branch=rama, created=creado)["workflow_runs"]


def job_esperando_aprobacion(repo: str, id_: int) -> bool:
    return bool(_api("GET", repo, f"/actions/runs/{int(id_)}/pending_deployments"))


def prs_abiertos(repo: str) -> list[dict]:
    return _api("GET", repo, "/pulls", state="open", per_page=100)


def pr_de_rama(repo: str, cabeza: str) -> dict | None:
    prs = _api("GET", repo, "/pulls", state="all", head=f"{repo.split('/')[0]}:{cabeza}", per_page=1)
    return prs[0] if prs else None


def checks(repo: str, sha: str) -> dict[str, str]:
    """De nombre de check a su conclusión, o «pendiente»; si un check corrió más de una vez, vale el último."""
    corridas = _api("GET", repo, f"/commits/{sha}/check-runs", per_page=100)["check_runs"]
    return {c["name"]: c["conclusion"] if c["status"] == "completed" else "pendiente"
            for c in sorted(corridas, key=lambda c: c["id"])}


def cerrar_pr(repo: str, n: int, comentario: str) -> None:
    _api("POST", repo, f"/issues/{int(n)}/comments", {"body": comentario})
    _api("PATCH", repo, f"/pulls/{int(n)}", {"state": "closed"})


def cerrar_issue(repo: str, n: int, comentario: str, motivo: Literal["completed", "not_planned"]) -> None:
    _api("POST", repo, f"/issues/{int(n)}/comments", {"body": comentario})
    _api("PATCH", repo, f"/issues/{int(n)}", {"state": "closed", "state_reason": motivo})


def issues_abiertos_con_marca(repo: str) -> list[dict]:
    """Issues abiertos con la etiqueta `hallazgo` y marca válida; GitHub también lista los PR en /issues."""
    abiertos = _api("GET", repo, "/issues", state="open", labels="hallazgo", per_page=100)
    return [{"numero": i["number"], "titulo": i["title"], "etiquetas": [e["name"] for e in i.get("labels") or []], **datos}
            for i in abiertos if "pull_request" not in i and (datos := leer_marca(i.get("body") or ""))]


def cancelar_corridas_en_curso(repo: str, workflow: str, evento: str | None = None) -> list[int]:
    canceladas = []
    for c in corridas_de(repo, workflow, evento):
        if c["status"] == "completed":
            continue
        try:
            _api("POST", repo, f"/actions/runs/{int(c['id'])}/cancel")
        except urllib.error.HTTPError as exc:
            if exc.code != 409:  # 409: terminó entre la lista y el pedido
                raise
            continue
        canceladas.append(c["id"])
    return canceladas
