import copy
from datetime import datetime, timezone
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from assessment.tests.test_agentes import ConDirectorio, GitHubFalso

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "demo" / "app"
URL_REPO = "https://github.com/full-stack-dev-johncastrosanabria/nextgen-devsecops-assessment"
LINEA_SECRETA = "CLAVE-DE-PRUEBA-QUE-NUNCA-SE-MUESTRA"
PEM = f"-----BEGIN RSA PRIVATE KEY-----\n{LINEA_SECRETA}\n-----END RSA PRIVATE KEY-----\n"
RESPUESTA = {"id": 123, "slug": "nextgen-devsecops-agent", "pem": PEM, "client_secret": "secreto-de-cliente", "webhook_secret": None}

# gh falso: anota los argumentos, responde la conversión y guarda lo que le llega por stdin al secreto.
GH_FALSO = """#!/bin/sh
printf '%s\\n' "$*" >> "$GH_LOG"
case "$1 $2" in
  "api -X")
    if [ -n "$GH_FALLA" ]; then echo '{"message":"Not Found"}'; echo "gh: Not Found (HTTP 404)" >&2; exit 1; fi
    cat "$GH_RESPUESTA" ;;
  "secret set") cat > "$GH_SECRETO" ;;
esac
"""


class _Formulario(HTMLParser):
    def __init__(self):
        super().__init__()
        self.formularios, self.manifiesto, self._dentro = [], "", False

    def handle_starttag(self, tag, attrs):
        datos = dict(attrs)
        if tag == "form":
            self.formularios.append((datos.get("action"), (datos.get("method") or "").lower()))
        self._dentro = tag == "textarea" and datos.get("name") == "manifest"

    def handle_endtag(self, tag):
        if tag == "textarea":
            self._dentro = False

    def handle_data(self, data):
        if self._dentro:
            self.manifiesto += data


class AppDelAgente(unittest.TestCase):
    def manifiesto(self) -> dict:
        return json.loads((APP / "manifiesto.json").read_text(encoding="utf-8"))

    def registrar(self, codigo="0123abcd", falla=False):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (base / "bin").mkdir()
        (base / "tmp").mkdir()
        gh = base / "bin" / "gh"
        gh.write_text(GH_FALSO, encoding="utf-8")
        gh.chmod(0o755)
        (base / "respuesta.json").write_text(json.dumps(RESPUESTA), encoding="utf-8")
        (base / "log").touch()
        entorno = {**os.environ, "PATH": f"{base / 'bin'}{os.pathsep}{os.environ['PATH']}", "TMPDIR": str(base / "tmp"),
                   "GH_LOG": str(base / "log"), "GH_RESPUESTA": str(base / "respuesta.json"), "GH_SECRETO": str(base / "secreto"),
                   "GH_FALLA": "1" if falla else ""}
        entorno.pop("AGENTE_REPO", None)
        corrida = subprocess.run([str(APP / "registrar.sh"), codigo], env=entorno, cwd=base, capture_output=True, text=True, timeout=30)
        return corrida, base

    def test_manifiesto_sin_workflows_ni_webhook(self):
        m = self.manifiesto()
        self.assertEqual(m["name"], "NextGen DevSecOps Agent")
        self.assertEqual((m["url"], m["redirect_url"], m["public"]), (URL_REPO, URL_REPO, False))
        self.assertEqual(m["default_permissions"], {"contents": "write", "pull_requests": "write", "issues": "write", "metadata": "read"})
        self.assertNotIn("workflows", m["default_permissions"])
        self.assertEqual(m["hook_attributes"], {"url": URL_REPO, "active": False})
        self.assertIs(m["hook_attributes"]["active"], False)

    def test_crear_envia_el_mismo_manifiesto(self):
        formulario = _Formulario()
        formulario.feed((APP / "crear.html").read_text(encoding="utf-8"))
        self.assertEqual(formulario.formularios, [("https://github.com/settings/apps/new", "post")])
        self.assertEqual(json.loads(formulario.manifiesto), self.manifiesto())

    def test_registrar_nunca_imprime_la_clave(self):
        corrida, base = self.registrar()
        self.assertEqual(corrida.returncode, 0, corrida.stderr)
        self.assertEqual(corrida.stdout, "✓ App registrada: nextgen-devsecops-agent\n")
        for secreto in (LINEA_SECRETA, "secreto-de-cliente"):
            self.assertNotIn(secreto, corrida.stdout + corrida.stderr)
        llamadas = (base / "log").read_text(encoding="utf-8")
        self.assertNotIn(LINEA_SECRETA, llamadas)  # la clave nunca va en los argumentos, que se ven en ps
        self.assertEqual((base / "secreto").read_text(encoding="utf-8"), PEM)
        repo = "--repo full-stack-dev-johncastrosanabria/nextgen-devsecops-assessment"
        self.assertIn(f"secret set AGENTE_APP_CLAVE {repo}", llamadas)
        self.assertIn(f"variable set AGENTE_APP_ID {repo} --body 123", llamadas)
        self.assertIn(f"variable set AGENTE_APP_LOGIN {repo} --body nextgen-devsecops-agent[bot]", llamadas)
        self.assertEqual(os.listdir(base / "tmp"), [])

    def test_registrar_sin_app_no_guarda_nada(self):
        for codigo, falla in (("0123abcd", True), ("../../user", False)):
            with self.subTest(codigo=codigo, falla=falla):
                corrida, base = self.registrar(codigo, falla)
                self.assertNotEqual(corrida.returncode, 0)
                self.assertNotIn("set", (base / "log").read_text(encoding="utf-8"))
                self.assertFalse((base / "secreto").exists())
                self.assertEqual(os.listdir(base / "tmp"), [])


REPO_GH = "full-stack-dev-johncastrosanabria/nextgen-devsecops-assessment"
TOMA = "demo/toma-20261128-153000"


class AyudantesDeGitHub(ConDirectorio):
    def github(self, respuestas=None):
        from demo import github
        falso = GitHubFalso(respuestas)
        for nombre, valor in (("_http_json", falso), ("_gh_token", lambda _ajustes: "token-falso"), ("load_settings", dict)):
            parche = patch.object(github, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)
        return github, falso

    def test_crear_rama_existente_da_error_claro(self):
        github, falso = self.github({("POST", "/git/refs"): self.error_http(422)})
        with self.assertRaises(github.RamaExistente) as error:
            github.crear_rama(REPO_GH, TOMA, "a" * 40)
        self.assertIn(TOMA, str(error.exception))
        self.assertEqual(falso.posts("/git/refs"),
                         [(f"https://api.github.com/repos/{REPO_GH}/git/refs", {"ref": f"refs/heads/{TOMA}", "sha": "a" * 40})])

    def test_checks_toma_la_ultima_corrida_y_marca_las_pendientes(self):
        corridas = [{"id": 2, "name": "Alcance del agente", "status": "completed", "conclusion": "success"},
                    {"id": 1, "name": "Alcance del agente", "status": "completed", "conclusion": "failure"},
                    {"id": 3, "name": "Evidencia xUnit (v2)", "status": "in_progress", "conclusion": None}]
        github, _ = self.github({("GET", "/check-runs"): {"check_runs": corridas}})
        self.assertEqual(github.checks(REPO_GH, "b" * 40), {"Alcance del agente": "success", "Evidencia xUnit (v2)": "pendiente"})

    def test_issues_con_marca_salta_los_pr_y_los_cuerpos_sin_marca(self):
        from assessment.hallazgos_ci import marca
        datos = {"huella": "h1", "toma": TOMA, "tarea": 7, "version": "v3", "id": "SEC-CI-001"}
        cuerpo = f"texto\n{marca(datos)}"
        issues = [{"number": 5, "title": "[v3] permisos", "labels": [{"name": "hallazgo"}, {"name": "v3"}], "body": cuerpo},
                  {"number": 6, "title": "un PR", "labels": [{"name": "hallazgo"}], "body": cuerpo, "pull_request": {"url": "x"}},
                  {"number": 7, "title": "sin marca", "labels": [{"name": "hallazgo"}], "body": None}]
        github, falso = self.github({("GET", "/issues?"): issues})
        self.assertEqual(github.issues_abiertos_con_marca(REPO_GH),
                         [{"numero": 5, "titulo": "[v3] permisos", "etiquetas": ["hallazgo", "v3"], **datos}])
        consulta = parse_qs(urlsplit(falso.llamadas[0][1]).query)
        self.assertEqual((consulta["state"], consulta["labels"]), (["open"], ["hallazgo"]))

    def test_cancelar_solo_las_que_no_terminaron(self):
        corridas = [{"id": 10, "status": "completed"}, {"id": 11, "status": "in_progress"},
                    {"id": 12, "status": "waiting"}, {"id": 13, "status": "queued"}]
        github, falso = self.github({("GET", "/runs?"): {"workflow_runs": corridas},
                                     ("POST", "/runs/12/cancel"): self.error_http(409)})  # terminó entre la lista y el pedido
        self.assertEqual(github.cancelar_corridas_en_curso(REPO_GH, "devsecops.yml", "workflow_dispatch"), [11, 13])
        self.assertEqual([url.rsplit("/runs/", 1)[1] for url, _ in falso.posts()], ["11/cancel", "12/cancel", "13/cancel"])
        self.assertEqual(parse_qs(urlsplit(falso.llamadas[0][1]).query)["event"], ["workflow_dispatch"])

    def test_corridas_de_filtra_en_la_api(self):
        github, falso = self.github({("GET", "/runs?"): {"workflow_runs": [{"id": 1}]}})
        desde = datetime(2026, 11, 28, 15, 30, tzinfo=timezone.utc)
        self.assertEqual(github.corridas_de(REPO_GH, "agente.yml", "issues", TOMA, desde), [{"id": 1}])
        partes = urlsplit(falso.llamadas[0][1])
        self.assertEqual(partes.path, f"/repos/{REPO_GH}/actions/workflows/agente.yml/runs")
        self.assertEqual(parse_qs(partes.query),
                         {"per_page": ["100"], "event": ["issues"], "branch": [TOMA], "created": [">=2026-11-28T15:30:00Z"]})


SECRETO_AI = "InstrumentationKey=secreta-de-prueba"
APP_ACA = {"properties": {
    "provisioningState": "Succeeded",
    "configuration": {"activeRevisionsMode": "Single", "ingress": None},
    "template": {
        "revisionSuffix": "", "terminationGracePeriodSeconds": None, "initContainers": None, "volumes": None, "serviceBinds": None,
        "scale": {"maxReplicas": 1, "minReplicas": 0, "rules": None},
        "containers": [{
            "name": "ca-appcontratos", "image": "ghcr.io/x/app-contratos-devsecops-demo:v1",
            "resources": {"cpu": 0.5, "memory": "1Gi"},
            "env": [{"name": "APPLICATIONINSIGHTS_CONNECTION_STRING", "value": SECRETO_AI},
                    {"name": "APP_VERSION", "value": "v1"}, {"name": "APP_COMMIT_SHA", "value": "abc1234"},
                    {"name": "APP_DESPLEGADO", "value": "2026-11-27T10:00:00Z"}]}]}}}


class AzFalso:
    """subprocess.run falso para `az rest`: el GET da la app, el GET con --query su estado, y el PATCH guarda su cuerpo."""

    def __init__(self, app=None, falla=None):
        self.app, self.falla = copy.deepcopy(app or APP_ACA), falla
        self.parches, self.modos, self.rutas = [], [], []

    def __call__(self, args, **_opciones):
        if self.falla:
            return subprocess.CompletedProcess(args, 1, "", self.falla)
        if args[args.index("--method") + 1] == "patch":
            ruta = Path(args[args.index("--body") + 1].removeprefix("@"))
            self.rutas.append(ruta)
            self.modos.append(stat.S_IMODE(ruta.stat().st_mode))
            self.parches.append(json.loads(ruta.read_text(encoding="utf-8")))
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 0, "Succeeded\n" if "--query" in args else json.dumps(self.app), "")


class ContainerAppDeLaDemo(ConDirectorio):
    def aca(self, falso):
        from demo import aca
        parche = patch("demo.aca.subprocess.run", falso)
        parche.start()
        self.addCleanup(parche.stop)
        return aca, falso

    def test_fijar_revision_conserva_el_resto_del_contenedor(self):
        aca, falso = self.aca(AzFalso())
        imagen = "ghcr.io/x/nextgen-devsecops-assessment@sha256:" + "c" * 64
        aca.fijar_revision(imagen, {"APP_VERSION": "v1", "APP_COMMIT_SHA": "def5678"})
        esperada = copy.deepcopy(APP_ACA["properties"]["template"])
        contenedor = esperada["containers"][0]
        contenedor["image"] = imagen
        contenedor["env"] = [contenedor["env"][0], {"name": "APP_VERSION", "value": "v1"}, {"name": "APP_COMMIT_SHA", "value": "def5678"}]
        self.assertEqual(falso.parches, [{"properties": {"template": esperada}}])
        self.assertEqual(falso.modos, [0o600])
        self.assertFalse(falso.rutas[0].exists())

    def test_asegurar_ingress_devuelve_lo_previo(self):
        aca, falso = self.aca(AzFalso())
        self.assertIsNone(aca.asegurar_ingress())
        aca.restaurar_ingress(None)
        self.assertEqual(falso.parches, [{"properties": {"configuration": {"ingress": {"external": True, "targetPort": 8080}}}},
                                         {"properties": {"configuration": {"ingress": None}}}])

    def test_ingress_ya_publico_no_se_toca(self):
        app = copy.deepcopy(APP_ACA)
        app["properties"]["configuration"]["ingress"] = {"external": True, "targetPort": 8080, "transport": "Auto"}
        aca, falso = self.aca(AzFalso(app))
        previo = aca.asegurar_ingress()
        aca.restaurar_ingress(previo)
        self.assertEqual((previo, falso.parches), ({"external": True, "targetPort": 8080}, []))

    def test_capturar_base_no_guarda_otras_variables(self):
        aca, _ = self.aca(AzFalso())
        destino = self.dir / "aca_base.json"
        salida = io.StringIO()
        with patch.object(aca, "BASE", destino), redirect_stdout(salida):
            self.assertEqual(aca.main(["--capturar-base"]), 0)
        self.assertEqual(json.loads(destino.read_text(encoding="utf-8")),
                         {"imagen": "ghcr.io/x/app-contratos-devsecops-demo:v1", "APP_VERSION": "v1", "APP_COMMIT_SHA": "abc1234"})
        self.assertNotIn("secreta-de-prueba", salida.getvalue())

    def test_estado_no_expone_otras_variables(self):
        aca, _ = self.aca(AzFalso())
        estado = aca.estado()
        self.assertEqual(estado, {"imagen": "ghcr.io/x/app-contratos-devsecops-demo:v1", "ingress": None,
                                  "env": {"APP_VERSION": "v1", "APP_COMMIT_SHA": "abc1234", "APP_DESPLEGADO": "2026-11-27T10:00:00Z"}})
        self.assertNotIn("secreta-de-prueba", json.dumps(estado))

    def test_error_de_az_no_muestra_la_respuesta(self):
        error_arm = f'ERROR: Bad Request({{"error":{{"code":"ContainerAppInvalidSchema","message":"env {SECRETO_AI}"}}}})'
        aca, _ = self.aca(AzFalso(falla=error_arm))
        with self.assertRaises(RuntimeError) as error:
            aca.estado()
        self.assertIn("ContainerAppInvalidSchema", str(error.exception))
        self.assertNotIn("secreta-de-prueba", str(error.exception))


if __name__ == "__main__":
    unittest.main()
