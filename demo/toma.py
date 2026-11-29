"""La toma: cada grabación corre en su propia rama demo/toma-*, con lo que dejó la anterior cerrado, y al final vuelve a main.

`Toma` revisa lo que hace falta antes de tocar nada, prepara la rama y la Container App, y responde lo que el guion consulta
en los actos: la URL de cada pestaña, si una espera ya se cumplió (o por qué la toma se corta) y la tarjeta del agente.
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import subprocess
import tempfile
import time
from typing import Callable
import urllib.parse

from assessment.agente_pr import leer_informe, rama_agente
from assessment.hallazgos_ci import hallazgos, leer_marca
from assessment.integrations import _http_json, despachar_workflow, load_settings

from . import aca, github

REPO = Path(__file__).resolve().parent.parent
RUNS = REPO / "assessment/runs"  # = assessment.ui.OUTPUT; importar ui tarda 5 s
RUTAS_DEMO = ("v1", "v2", "v3", "Dockerfile", "deploy", ".github")
PUBLICA = "https://ca-appcontratos.salmonglacier-8930e016.westus3.azurecontainerapps.io"
BOARDS = "https://dev.azure.com/jcastros0696/AppContratos/_workitems/edit/1"
CHECKS_OBLIGATORIOS = ("Evidencia xUnit (v1)", "Evidencia xUnit (v2)", "Evidencia xUnit (v3)", "Alcance del agente")
NOMBRE_JOB_AGENTE = "Agente Ingeniero C# y GitOps"
PASO_DEL_BUCLE = "Trabajar en el lote"
JOB_DESPLIEGUE = "Desplegar v1 en Azure Container Apps"
ISSUES_V3 = 5
JOB_COMPUERTA = "Compuerta de evidencia ({})"
PASO_COMPUERTA = "Aplicar la política"
VARIABLES_REPO = ("AGENTE_APP_ID", "AGENTE_APP_LOGIN", "AZURE_TENANT_ID", "AZURE_SUBSCRIPTION_ID",
                  "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_CHAT_COMPLETION_MODEL")
SECRETOS = ("AGENTE_APP_CLAVE",)
ENTORNOS = ("produccion", "agentes")
ETIQUETAS = ("agente:remediar", "hallazgo", "v3", "requiere-persona")
RULESET = "Tomas de demo"
SIN_FALLA = ("success", "skipped", "neutral", None)  # None: el job o el paso todavía no terminó
ESPERA_CORRIDA_S = 30  # GitHub tarda unos segundos en listar una corrida recién despachada
ESPERA_MERGE_S = 60  # el squash del PR llega a la rama de la toma unos segundos después del clic
PAUSA_S = 3


class Abortar(Exception):
    """La toma se corta: falló un chequeo bloqueante o algo que la toma espera ya no va a llegar."""


def sesion_activa(comando: list[str]) -> bool:
    try:
        return subprocess.run(comando, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def commit_publico() -> str | None:
    """El commit que informa la app publicada; None mientras no responde (con minReplicas 0 despierta en unos 30 s)."""
    try:
        return _http_json("GET", f"{PUBLICA}/api/salud", {"User-Agent": "NextGen-DevSecOps-Assessment"}, timeout=30).get("commit")
    except (OSError, ValueError, AttributeError):
        return None


def _detalle(exc: Exception) -> str:
    if getattr(exc, "code", None):
        return f"GitHub respondió HTTP {exc.code}"
    return str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__


def _entero(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _decimal(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def _minutos(desde: str, hasta: str) -> str:
    return _decimal((datetime.fromisoformat(hasta) - datetime.fromisoformat(desde)).total_seconds() / 60)


class Toma:
    def __init__(self, repo: str, ahora: datetime | None = None, *, copia: Path = REPO, runs: Path = RUNS,
                 ok: Callable[[str], None] | None = None, aviso: Callable[[str], None] | None = None):
        self.repo, self.copia, self.runs = repo, copia, runs
        self.inicio = ahora or datetime.now().astimezone()
        self.nombre = f"toma-{self.inicio:%Y%m%d-%H%M%S}"
        self.rama = f"demo/{self.nombre}"
        self.ok = ok or (lambda texto: print(f"  ✓ {texto}", flush=True))
        self.aviso = aviso or (lambda texto: print(f"  ! {texto}", flush=True))
        self.empezada = False    # la rama existe en GitHub
        self.en_la_rama = False  # la copia local está en la rama de la toma
        self.ingress_previo: dict | None = None
        self.ingress_asegurado = False
        self.corridas: dict[str, dict] = {}

    def _git(self, *args: str) -> str:
        proc = subprocess.run(["git", *args], cwd=self.copia, capture_output=True, text=True, timeout=300)
        if proc.returncode:
            raise Abortar(f"git {args[0]} falló: {(proc.stderr.strip().splitlines() or [f'código {proc.returncode}'])[-1]}")
        return proc.stdout.rstrip("\n")  # sin strip(): git status --porcelain empieza con espacio

    # ---------- Antes ----------

    def revisar(self) -> list[str]:
        """Lo que impide empezar, sin tocar nada; vacío si está todo listo."""
        problemas = []
        try:
            rama = self._git("rev-parse", "--abbrev-ref", "HEAD")
            if rama != "main":
                problemas.append(f"la copia está en «{rama}», no en main: «git switch main»")
            # Las rutas de la demo las revisa cambios_ajenos: ahí, un parche propio de una corrida anterior lo revierte el reinicio.
            sucios = self._git("status", "--porcelain", "--", ".", *(f":(exclude){ruta}" for ruta in RUTAS_DEMO)).splitlines()
            if sucios:
                problemas.append("hay cambios sin commit fuera de las rutas de la demo: " + ", ".join(l[3:] for l in sucios))
            local = self._git("rev-parse", "HEAD")
        except Abortar as exc:
            return [str(exc)]
        try:
            remoto = github.sha_de(self.repo, "main")
            if local != remoto:
                problemas.append(f"la copia no está igual a origin/main (local {local[:7]}, GitHub {remoto[:7]}): «git pull --ff-only»")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            problemas.append(f"no se pudo leer main en GitHub ({_detalle(exc)})")
        for comando, arreglo in ((["gh", "auth", "status"], "gh auth login"), (["az", "account", "show", "-o", "none"], "az login")):
            if not sesion_activa(comando):
                problemas.append(f"{comando[0]} no tiene sesión: «{arreglo}»")
        problemas += self._faltantes_en_github()
        if not aca.BASE.is_file():
            problemas.append("falta demo/aca_base.json: «python -m demo.aca --capturar-base»")
        return problemas

    def _faltantes_en_github(self) -> list[str]:
        try:
            variables = {v["name"]: v.get("value") for v in github.leer(self.repo, "/actions/variables", per_page=100)["variables"]}
            secretos = {s["name"] for s in github.leer(self.repo, "/actions/secrets", per_page=100)["secrets"]}
            entornos = {e["name"] for e in github.leer(self.repo, "/environments", per_page=100)["environments"]}
            por_entorno = {e: {v["name"] for v in github.leer(self.repo, f"/environments/{e}/variables", per_page=100)["variables"]}
                           for e in ENTORNOS if e in entornos}
            etiquetas = {e["name"] for e in github.leer(self.repo, "/labels", per_page=100)}
            rulesets = github.leer(self.repo, "/rulesets", per_page=100)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return [f"no se pudo leer la configuración del repo en GitHub ({_detalle(exc)})"]
        problemas = [f"falta la variable del repo {n}" for n in VARIABLES_REPO if n not in variables]
        problemas += [f"falta el secreto {n}" for n in SECRETOS if n not in secretos]
        for entorno in ENTORNOS:
            if entorno not in entornos:
                problemas.append(f"falta el entorno {entorno}")
            elif "AZURE_CLIENT_ID" not in por_entorno[entorno]:
                problemas.append(f"falta AZURE_CLIENT_ID en el entorno {entorno}")
        problemas += [f"falta la etiqueta {n}" for n in ETIQUETAS if n not in etiquetas]
        if not any(r.get("name") == RULESET and r.get("enforcement") == "active" for r in rulesets):
            problemas.append(f"falta el ruleset «{RULESET}» activo")
        slug = (variables.get("AGENTE_APP_LOGIN") or "").removesuffix("[bot]")
        if slug:  # con el token del usuario no se ve si está instalada: si no, falla el primer job del agente
            try:
                if not github.app_existe(slug):
                    problemas.append(f"la App {slug} no existe en GitHub (revisá AGENTE_APP_LOGIN)")
            except (OSError, ValueError) as exc:
                problemas.append(f"no se pudo consultar la App {slug} ({_detalle(exc)})")
        return problemas

    # ---------- Al empezar y al terminar ----------

    def empezar(self) -> None:
        try:
            self._empezar()
        except (OSError, ValueError, RuntimeError) as exc:  # RuntimeError: RamaExistente y los errores de az
            raise Abortar(f"no se pudo preparar la toma: {_detalle(exc)}") from None

    def _empezar(self) -> None:
        # Primero, que nada de la toma anterior abra su PR o sus issues después de la limpieza.
        canceladas = [*github.cancelar_corridas_en_curso(self.repo, "agente.yml"),
                      *github.cancelar_corridas_en_curso(self.repo, "devsecops.yml", "workflow_dispatch")]
        if canceladas:
            self.ok(f"{len(canceladas)} corridas de la toma anterior canceladas")
        comentario = f"Cerrado al empezar {self.nombre}"
        prs = [pr for pr in github.prs_abiertos(self.repo)  # de este repo: un fork puede tener su propia rama agente/*
               if pr["head"]["ref"].startswith("agente/") and (pr["head"].get("repo") or {}).get("full_name") == self.repo]
        for pr in prs:
            github.cerrar_pr(self.repo, pr["number"], comentario)
        issues = github.issues_abiertos_con_marca(self.repo)
        for issue in issues:
            github.cerrar_issue(self.repo, issue["numero"], comentario, "not_planned")
        if prs or issues:
            self.ok(f"Restos de tomas anteriores cerrados: {len(prs)} PR y {len(issues)} issues")
        sha = github.sha_de(self.repo, "main")
        github.crear_rama(self.repo, self.rama, sha)  # por API y sin commits propios: el commit desplegado es el evaluado
        self.empezada = True
        self._git("fetch", "--quiet", "origin", self.rama)
        self._git("switch", "--quiet", "-c", self.rama, "--track", f"origin/{self.rama}")
        self.en_la_rama = True
        self.ok(f"Rama {self.rama} creada en {sha[:7]}; la copia ya está en ella")
        base = json.loads(aca.BASE.read_text(encoding="utf-8"))
        aca.fijar_revision(base["imagen"], {clave: valor for clave, valor in base.items() if clave != "imagen"})
        self.ok(f"ca-appcontratos en la revisión base ({base['imagen']}): la etapa 5 arranca pendiente")
        self.ingress_previo = aca.asegurar_ingress()
        self.ingress_asegurado = True
        self.ok("Ingress externo en 8080" + ("" if self.ingress_previo == aca.INGRESS_DEMO else "; al terminar vuelve a como estaba"))

    def terminar(self) -> None:
        """Deshace solo lo que llegó a hacer empezar; se puede llamar más de una vez y nunca lanza."""
        if self.en_la_rama:
            try:
                self._git("switch", "--quiet", "main")
                self._git("branch", "--quiet", "-D", self.rama)
                self.en_la_rama = False
                self.ok(f"Copia de vuelta en main; la rama local {self.rama} se borró (la de GitHub queda)")
            except Exception as exc:  # la restauración sigue con lo demás
                self.aviso(f"No se pudo volver a main ({exc}): «git switch main && git branch -D {self.rama}»")
        if self.ingress_asegurado:
            try:
                aca.restaurar_ingress(self.ingress_previo)
                self.ingress_asegurado = False
                if self.ingress_previo != aca.INGRESS_DEMO:
                    self.ok("Ingress de ca-appcontratos de vuelta a como estaba")
            except Exception as exc:
                self.aviso(f"No se pudo restaurar el ingress de ca-appcontratos ({exc})")

    # ---------- Consultas ----------

    def _aprobada(self, version: str) -> dict:
        """La acción aprobada del informe más reciente de esa versión; como la consola, salta las carpetas «_» (archivadas)."""
        hallados = []
        for informe in self.runs.glob("*/informe.json"):
            if informe.parent.name.startswith("_"):
                continue
            try:
                datos = json.loads(informe.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            accion = datos.get("accion_propuesta") or {}
            if (datos.get("ejecucion") or {}).get("version") == version and accion.get("estado") == "APROBADA":
                hallados.append((informe.stat().st_mtime, accion))
        return max(hallados, key=lambda hallado: hallado[0])[1] if hallados else {}

    def tarea_aprobada(self, version: str) -> int | None:
        tarea = (self._aprobada(version).get("boards_resultado") or {}).get("work_item_id")
        return int(tarea) if tarea else None

    def corrida_agente_v2(self) -> int | None:
        corrida = (self._aprobada("v2").get("agente_resultado") or {}).get("id_corrida")
        if not corrida:  # la consola espera 10 s a que GitHub liste el despacho; si no llegó, la aprobación queda sin id
            lanzadas = github.corridas_de(self.repo, "agente.yml", "workflow_dispatch", self.rama, self.inicio)
            corrida = lanzadas[0]["id"] if lanzadas else None
        return int(corrida) if corrida else None

    def _pr(self, version: str) -> dict | None:
        return github.pr_de_rama(self.repo, rama_agente(version, self.rama))

    def _issues_de_la_toma(self, etiquetados: bool = False) -> list[dict]:
        return [i for i in github.issues_abiertos_con_marca(self.repo)
                if i["toma"] == self.rama and (not etiquetados or "agente:remediar" in i["etiquetas"])]

    def url(self, destino: str) -> str:
        gh = f"https://github.com/{self.repo}"
        tipo, _, resto = destino.partition(":")
        if destino == "publica":
            return PUBLICA
        if destino == "boards":
            return BOARDS
        if destino == "atestaciones":
            return f"{gh}/attestations"
        if destino in ("corrida:v1", "corrida:v3"):
            return self._hasta(lambda: self._al_dia(resto), ESPERA_CORRIDA_S, f"no aparece la corrida de {resto} en GitHub Actions")["html_url"]
        if destino == "corrida:agente-v2":
            id_ = self._hasta(self.corrida_agente_v2, ESPERA_CORRIDA_S, "la aprobación de v2 no trae el id de la corrida del agente")
            return f"{gh}/actions/runs/{id_}"
        if destino == "corrida:agente-v3":
            if "agente-v3" not in self.corridas:
                raise Abortar("todavía no apareció la corrida del agente de v3")
            return self.corridas["agente-v3"]["html_url"]
        if tipo == "pr":
            version, _, pestana = resto.partition(":")
            sufijos = {"": "", "archivos": "/files", "checks": "/checks"}
            if pestana not in sufijos:
                raise ValueError(f"destino desconocido: {destino}")
            pr = self._pr(version)
            if pr is None:
                raise Abortar(f"no hay PR de {rama_agente(version, self.rama)}")
            return pr["html_url"] + sufijos[pestana]
        if destino == "issues:v3":
            return f"{gh}/issues?" + urllib.parse.urlencode({"q": "is:issue is:open label:hallazgo label:v3"})
        if tipo == "issue":
            version, _, id_ = resto.partition(":")
            numero = next((i["numero"] for i in self._issues_de_la_toma() if i["version"] == version and i["id"] == id_), None)
            if numero is None:
                raise Abortar(f"no hay un issue abierto de {id_} en {self.rama}")
            return f"{gh}/issues/{numero}"
        raise ValueError(f"destino desconocido: {destino}")

    @staticmethod
    def _hasta(buscar: Callable[[], object], espera_s: float, motivo: str):
        """Lo que devuelve «buscar» apenas deja de ser None; si no llega en espera_s, corta la toma con el motivo."""
        limite = time.monotonic() + espera_s
        while (hallado := buscar()) is None:
            if time.monotonic() >= limite:
                raise Abortar(motivo)
            time.sleep(PAUSA_S)
        return hallado

    def _al_dia(self, clave: str) -> dict | None:
        """La corrida de devsecops.yml despachada para v1 (en main) o v3 (en la toma), recién leída de GitHub."""
        id_ = (self.corridas.get(clave) or {}).get("id")
        if not id_:
            rama = "main" if clave == "v1" else self.rama
            recientes = github.corridas_de(self.repo, "devsecops.yml", "workflow_dispatch", rama, self.inicio)
            if not recientes:
                return None
            id_ = recientes[0]["id"]
        self.corridas[clave] = github.corrida(self.repo, id_)
        return self.corridas[clave]

    def _corrida_agente(self, version: str) -> dict | None:
        id_ = self.corrida_agente_v2() if version == "v2" else (self.corridas.get("agente-v3") or {}).get("id")
        return github.corrida(self.repo, id_) if id_ else None

    def fallo_de_corrida(self, corrida: dict) -> str | None:
        """Por qué terminó mal una corrida, nombrando el job y el paso; None si no terminó o terminó bien."""
        if corrida.get("status") != "completed" or corrida.get("conclusion") in SIN_FALLA:
            return None
        return (self._primer_fallo(corrida, github.jobs_de(self.repo, corrida["id"]))
                or f"{corrida['name']}: la corrida terminó en {corrida['conclusion']}")

    def _primer_fallo(self, corrida: dict, jobs) -> str | None:
        for job in jobs:
            if job.get("conclusion") in SIN_FALLA:
                continue
            paso = next((p["name"] for p in job.get("steps") or [] if p.get("conclusion") not in SIN_FALLA), None)
            if paso == PASO_DEL_BUCLE:
                version = "v3" if corrida.get("event") == "issues" else "v2"  # v2 se despacha; a v3 lo disparan las etiquetas
                return f"el agente de {version} no consiguió un parche que pase las pruebas"
            return f"{corrida['name']}: falló el job «{job['name']}»" + (f", paso «{paso}»" if paso else "")
        return None

    def _compuerta_en_rojo(self, corrida: dict, jobs: list[dict]) -> bool:
        """La narración dice que la compuerta de v3 quedó en rojo por su política: cualquier otro final corta la toma."""
        compuerta = next((j for j in jobs if j["name"] == JOB_COMPUERTA.format("v3")), None)
        if compuerta is None:
            if corrida["status"] == "completed":
                raise Abortar("la corrida de v3 no trae la compuerta de evidencia")
            return False
        if compuerta.get("status") != "completed":
            return False
        paso = next((p["name"] for p in compuerta.get("steps") or [] if p.get("conclusion") not in SIN_FALLA), None)
        if compuerta.get("conclusion") != "failure" or paso != PASO_COMPUERTA:
            raise Abortar(f"la compuerta de v3 terminó en {compuerta.get('conclusion')}" + (f", paso «{paso}»" if paso else "")
                          + f": se esperaba evidencia insuficiente en «{PASO_COMPUERTA}»")
        return True

    def _sin_fallo(self, corrida: dict) -> None:
        mensaje = self.fallo_de_corrida(corrida)
        if mensaje:
            raise Abortar(mensaje)

    def listo(self, clave: str) -> bool:
        """El predicado de cada espera del guion; lanza Abortar si lo que se espera ya no va a llegar."""
        if clave in ("aprobacion-v1", "desplegado-v1"):
            corrida = self._al_dia("v1")
            if corrida is None:
                return False
            if clave == "aprobacion-v1":
                self._sin_fallo(corrida)
                return github.job_esperando_aprobacion(self.repo, corrida["id"])
            jobs = github.jobs_de(self.repo, corrida["id"])
            despliegue = next((j for j in jobs if j["name"] == JOB_DESPLIEGUE), {})
            if despliegue.get("conclusion") == "success":
                return commit_publico() == corrida["head_sha"]
            if despliegue.get("status") == "completed" or corrida["status"] == "completed":
                raise Abortar(self._primer_fallo(corrida, jobs) or "la corrida de v1 terminó sin desplegar")
            return False
        if clave == "issues-v3":
            corrida = self._al_dia("v3")
            if corrida is None:
                return False
            hallados = len(self._issues_de_la_toma(etiquetados=True))
            if hallados < ISSUES_V3 and corrida["status"] != "completed":
                return False
            jobs = github.jobs_de(self.repo, corrida["id"])
            if hallados >= ISSUES_V3:
                return self._compuerta_en_rojo(corrida, jobs)
            # La compuerta de v3 queda en rojo a propósito: el motivo del corte es otro job.
            otros = [j for j in jobs if j["name"] != JOB_COMPUERTA.format("v3")]
            raise Abortar(self._primer_fallo(corrida, otros) or f"la detección de v3 abrió {hallados} issues; se esperaban {ISSUES_V3}")
        if clave == "corrida-agente-v3":
            # Cada issue etiquetado dispara una corrida; solo la que tomó el lote llega a correr el job del agente.
            for corrida in github.corridas_de(self.repo, "agente.yml", "issues", desde=self.inicio):
                if corrida.get("conclusion") == "skipped":  # las etiquetas hallazgo y v3 también disparan, sin jobs
                    continue
                self._sin_fallo(corrida)
                if any(j["name"] == NOMBRE_JOB_AGENTE and j.get("status") in ("in_progress", "completed")
                       and j.get("conclusion") != "skipped" for j in github.jobs_de(self.repo, corrida["id"])):
                    self.corridas["agente-v3"] = corrida
                    return True
            return False
        if clave in ("pr-v2", "pr-v3"):
            version = clave.removeprefix("pr-")
            pr = self._pr(version)
            if pr is None:
                agente = self._corrida_agente(version)
                if agente is not None:
                    self._sin_fallo(agente)
                return False
            estados = github.checks(self.repo, pr["head"]["sha"])
            for nombre in CHECKS_OBLIGATORIOS:
                if estados.get(nombre, "pendiente") not in ("pendiente", "success"):
                    raise Abortar(f"el check «{nombre}» del PR #{pr['number']} terminó en {estados[nombre]}")
            return all(estados.get(nombre) == "success" for nombre in CHECKS_OBLIGATORIOS)
        if clave == "ci-del-merge":
            cabeza = self._git("rev-parse", "HEAD")
            return any(c["head_sha"] == cabeza for c in github.corridas_de(self.repo, "devsecops.yml", "push", self.rama, self.inicio))
        raise ValueError(f"espera desconocida: {clave}")

    def faltantes(self, clave: str) -> list[str]:
        """Lo que todavía no llegó en una espera, para nombrarlo si se agota."""
        if clave in ("pr-v2", "pr-v3"):
            version = clave.removeprefix("pr-")
            pr = self._pr(version)
            if pr is None:
                return [f"el PR de {rama_agente(version, self.rama)}"]
            estados = github.checks(self.repo, pr["head"]["sha"])
            return [nombre for nombre in CHECKS_OBLIGATORIOS if estados.get(nombre) != "success"]
        if clave == "issues-v3":
            hallados = len(self._issues_de_la_toma(etiquetados=True))
            return ([f"{ISSUES_V3 - hallados} de los {ISSUES_V3} issues de la detección de v3"] if hallados < ISSUES_V3
                    else ["la compuerta de evidencia de v3"])
        return [{
            "aprobacion-v1": f"el pedido de aprobación del job «{JOB_DESPLIEGUE}»",
            "desplegado-v1": f"el despliegue de v1 y su commit en {PUBLICA}/api/salud",
            "corrida-agente-v3": "la corrida de agente.yml que toma el lote de v3",
            "ci-del-merge": "la corrida de devsecops.yml del commit mergeado",
        }[clave]]

    def datos_tarjeta(self, version: str) -> dict:
        """Lo medido del PR del agente, o de toda la toma con «toma»; un dato que no llega no se muestra, nunca se estima."""
        if version == "toma":
            return {"titulo": "Lo que midió esta toma", "filas": self._medido_en_la_toma()}
        pr = self._pr(version)
        if pr is None:
            return {"titulo": f"Agente de {version}", "filas": []}
        try:
            detalle = github.leer(self.repo, f"/pulls/{pr['number']}")
        except (OSError, ValueError):
            detalle = {}
        filas = []
        if isinstance(detalle.get("changed_files"), int):
            filas.append(["Archivos cambiados", _entero(detalle["changed_files"])])
        if isinstance(detalle.get("additions"), int) and isinstance(detalle.get("deletions"), int):
            filas.append(["Líneas", f"+{_entero(detalle['additions'])} −{_entero(detalle['deletions'])}"])
        informe = leer_informe(detalle.get("body") or "") or {}
        numero = lambda *claves: all(isinstance(informe.get(c), (int, float)) and not isinstance(informe.get(c), bool) for c in claves)
        for etiqueta, claves, valor in (("Vueltas", ("vueltas",), lambda: _entero(informe["vueltas"])),
                                        ("Intentos", ("intentos",), lambda: _entero(informe["intentos"])),
                                        ("Tokens", ("tokens_entrada", "tokens_salida"),
                                         lambda: _entero(informe["tokens_entrada"] + informe["tokens_salida"])),
                                        ("Minutos", ("duracion_s",), lambda: _decimal(informe["duracion_s"] / 60))):
            if numero(*claves):
                filas.append([etiqueta, valor()])
        try:
            estados = github.checks(self.repo, pr["head"]["sha"])
            verdes = sum(estados.get(nombre) == "success" for nombre in CHECKS_OBLIGATORIOS)
            filas.append(["Checks obligatorios", f"{verdes} de {len(CHECKS_OBLIGATORIOS)} en verde"])
        except (OSError, ValueError, KeyError):
            pass
        return {"titulo": f"Agente de {version} · PR #{pr['number']}", "filas": filas}

    def _medido_en_la_toma(self) -> list[list[str]]:
        """Lo que GitHub registró en esta toma; una lectura que falla deja fuera sus filas."""
        lectura = (OSError, ValueError)  # las del brief: una lectura que falla deja fuera su fila
        try:
            prs = {v: pr for v in ("v2", "v3") if (pr := self._pr(v))}
        except lectura:
            prs = {}
        try:
            issues = [(i, m) for i in github.leer(self.repo, "/issues", state="all", labels="hallazgo", per_page=100)
                      if "pull_request" not in i and (m := leer_marca(i.get("body") or "")) and m["toma"] == self.rama
                      and m["version"] == "v3"]
        except lectura:
            issues = []
        filas = []
        integrados = [pr for pr in prs.values() if pr.get("merged_at")]
        if prs:
            filas.append(["PR de agentes integrados", f"{len(integrados)} de {len(prs)}"])
        try:
            humanos = sum(any(r.get("state") == "APPROVED" and (r.get("user") or {}).get("type") == "User"
                              for r in github.leer(self.repo, f"/pulls/{pr['number']}/reviews", per_page=100))
                          for pr in integrados)
            if integrados:
                filas.append(["Con aprobación de una persona", f"{humanos} de {len(integrados)}"])
        except lectura:
            pass
        if issues:
            filas.append(["Issues de v3 cerrados", f"{sum(i['state'] == 'closed' for i, _ in issues)} de {len(issues)}"])
        ren = next((i for i, m in issues if m["id"] == "REN-001"), None)
        if ren and "v3" in prs:
            filas.append(["Minutos del issue REN-001 a su PR", _minutos(ren["created_at"], prs["v3"]["created_at"])])
        try:
            if "v2" in prs and (id_ := self.corrida_agente_v2()):
                filas.append(["Minutos del agente de v2 a su PR",
                              _minutos(github.corrida(self.repo, id_)["created_at"], prs["v2"]["created_at"])])
        except lectura:
            pass
        return filas

    # ---------- Acciones ----------

    def _ajustes(self) -> dict[str, str]:
        return {**load_settings(), "GITHUB_REPO": self.repo}

    def _despachar(self, clave: str, ref: str, entradas: dict[str, str]) -> None:
        try:
            self.corridas[clave] = despachar_workflow(self._ajustes(), "devsecops.yml", ref, entradas)
        except (OSError, ValueError, RuntimeError) as exc:
            raise Abortar(f"no se pudo despachar devsecops.yml para {clave} ({_detalle(exc)})") from None

    def accion(self, nombre: str) -> None:
        if nombre == "despachar_v3":
            tarea = self.tarea_aprobada("v3")
            if tarea is None:
                raise Abortar("no hay una tarea aprobada de v3: la detección necesita su AB#")
            self._despachar("v3", self.rama, {"app_version": "v3", "tarea_boards": str(tarea)})
        elif nombre == "despachar_v1":
            self._despachar("v1", "main", {"app_version": "v1", "desplegar": "true"})
        elif nombre == "actualizar_copia":
            # Sin esperar a que la rama avance, ci-del-merge daría por buena la corrida del commit anterior.
            antes = self._git("rev-parse", "HEAD")

            def avanzo() -> bool | None:
                self._git("pull", "--ff-only", "--quiet")
                return True if self._git("rev-parse", "HEAD") != antes else None
            self._hasta(avanzo, ESPERA_MERGE_S, f"la rama {self.rama} no avanzó en {ESPERA_MERGE_S:.0f} s: el merge del PR no llegó a GitHub")
        elif nombre == "cerrar_issues_v3":
            self._cerrar_issues_v3()
        else:
            raise ValueError(f"acción desconocida: {nombre}")

    def _cerrar_issues_v3(self) -> None:
        """GitHub no los cierra solo (la base del PR no es main): se cierran los que la detección ya no ve sobre la copia."""
        pr = self._pr("v3")
        if pr is None:
            raise Abortar(f"no hay PR de {rama_agente('v3', self.rama)} para enlazar el cierre de los issues")
        with tempfile.TemporaryDirectory() as salida:
            vigentes = {h["id"] for h in hallazgos(self.copia, "v3", Path(salida))}
        comentario = f"Resuelto en #{pr['number']} (rama {self.rama}): la detección ya no lo reporta"
        for issue in self._issues_de_la_toma():
            if issue["version"] == "v3" and issue["id"] not in vigentes:
                github.cerrar_issue(self.repo, issue["numero"], comentario, "completed")
