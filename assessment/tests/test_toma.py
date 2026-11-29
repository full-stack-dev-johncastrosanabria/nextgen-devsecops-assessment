import copy
from datetime import datetime, timezone
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock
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

    def test_app_existe_busca_su_usuario_bot(self):
        # La App del agente es privada: /apps/{slug} da 404 con el token del usuario, pero su usuario bot es público.
        bot = "/users/nextgen-devsecops-agent%5Bbot%5D"
        github, falso = self.github({("GET", "/apps/"): self.error_http(404), ("GET", bot): {"type": "Bot"}})
        self.assertTrue(github.app_existe("nextgen-devsecops-agent"))
        self.assertEqual([url for _, url, _ in falso.llamadas], [f"https://api.github.com{bot}"])

    def test_app_sin_usuario_bot_no_existe(self):
        github, _ = self.github({("GET", "/users/"): self.error_http(404)})
        self.assertFalse(github.app_existe("otra-app"))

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


AHORA = datetime(2026, 11, 28, 15, 30, tzinfo=timezone.utc)  # da la rama TOMA
TOMA_VIEJA = "demo/toma-20261127-100000"


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=Prueba", "-c", "user.email=prueba@example.com", "-c", "commit.gpgsign=false", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


CONFIG_GITHUB = {
    "/actions/variables": {"variables": [{"name": n, "value": "nextgen-devsecops-agent[bot]" if n == "AGENTE_APP_LOGIN" else "x"}
                                         for n in ("AGENTE_APP_ID", "AGENTE_APP_LOGIN", "AZURE_TENANT_ID", "AZURE_SUBSCRIPTION_ID",
                                                   "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_CHAT_COMPLETION_MODEL")]},
    "/actions/secrets": {"secrets": [{"name": "AGENTE_APP_CLAVE"}]},
    "/environments": {"environments": [{"name": "produccion"}, {"name": "agentes"}]},
    "/environments/produccion/variables": {"variables": [{"name": "AZURE_CLIENT_ID", "value": "x"}]},
    "/environments/agentes/variables": {"variables": [{"name": "AZURE_CLIENT_ID", "value": "x"}]},
    "/labels": [{"name": n} for n in ("agente:remediar", "hallazgo", "v3", "requiere-persona", "bug")],
    "/rulesets": [{"name": "Tomas de demo", "enforcement": "active"}],
}


class CicloDeLaToma(ConDirectorio):
    def setUp(self):
        super().setUp()
        from demo import toma
        self.modulo, self.avisos = toma, []
        base = self.dir / "aca_base.json"
        base.write_text(json.dumps({"imagen": "ghcr.io/x/app:v1", "APP_VERSION": "v1", "APP_COMMIT_SHA": "abc1234"}), encoding="utf-8")
        self.parchar(toma.aca, BASE=base, fijar_revision=mock.Mock(), asegurar_ingress=mock.Mock(return_value=None),
                     restaurar_ingress=mock.Mock())

    def parchar(self, objeto, **reemplazos):
        for nombre, valor in reemplazos.items():
            parche = patch.object(objeto, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)

    def nueva(self, copia=None):
        return self.modulo.Toma(REPO_GH, AHORA, copia=copia or self.dir, runs=self.dir / "runs",
                                ok=lambda _texto: None, aviso=self.avisos.append)

    def repo_con_origen(self):
        origen, copia = self.dir / "origen.git", self.dir / "copia"
        _git(self.dir, "init", "--quiet", "--bare", "-b", "main", str(origen))
        _git(self.dir, "init", "--quiet", "-b", "main", str(copia))
        (copia / "README.md").write_text("demo\n", encoding="utf-8")
        _git(copia, "add", "README.md")
        _git(copia, "commit", "--quiet", "-m", "inicio")
        _git(copia, "remote", "add", "origin", str(origen))
        _git(copia, "push", "--quiet", "origin", "main")
        return origen, copia

    def sin_restos(self, **extra):
        self.parchar(self.modulo.github, **{"cancelar_corridas_en_curso": mock.Mock(return_value=[]), "prs_abiertos": mock.Mock(return_value=[]),
                                            "issues_abiertos_con_marca": mock.Mock(return_value=[]),
                                            "sha_de": mock.Mock(return_value="a" * 40), "crear_rama": mock.Mock(), **extra})

    def test_al_empezar_cancela_corridas_en_curso(self):
        orden = []
        self.sin_restos(cancelar_corridas_en_curso=lambda _repo, workflow, evento=None: orden.append(("cancelar", workflow, evento)) or [],
                        crear_rama=lambda _repo, rama, _sha: orden.append(("crear_rama", rama)))
        self.parchar(self.modulo.Toma, _git=mock.Mock(return_value=""))
        self.nueva().empezar()
        self.assertEqual(orden, [("cancelar", "agente.yml", None), ("cancelar", "devsecops.yml", "workflow_dispatch"), ("crear_rama", TOMA)])

    def test_al_empezar_cierra_restos_como_not_planned(self):
        cerrar_pr, cerrar_issue = mock.Mock(), mock.Mock()
        propio = {"full_name": REPO_GH}
        self.sin_restos(prs_abiertos=mock.Mock(return_value=[
                            {"number": 3, "head": {"ref": "agente/v2-toma-20261127-100000", "repo": propio}},
                            {"number": 4, "head": {"ref": "feat/otra-cosa", "repo": propio}},
                            {"number": 5, "head": {"ref": "agente/v2-toma-20261127-100000", "repo": {"full_name": "otro/fork"}}}]),
                        issues_abiertos_con_marca=mock.Mock(return_value=[{"numero": 8, "toma": TOMA_VIEJA}, {"numero": 9, "toma": TOMA_VIEJA}]),
                        cerrar_pr=cerrar_pr, cerrar_issue=cerrar_issue)
        self.parchar(self.modulo.Toma, _git=mock.Mock(return_value=""))
        self.nueva().empezar()
        comentario = "Cerrado al empezar toma-20261128-153000"
        self.assertEqual(cerrar_pr.call_args_list, [mock.call(REPO_GH, 3, comentario)])
        self.assertEqual(cerrar_issue.call_args_list,
                         [mock.call(REPO_GH, 8, comentario, "not_planned"), mock.call(REPO_GH, 9, comentario, "not_planned")])

    def test_al_terminar_vuelve_a_main_desde_la_rama_de_la_toma(self):
        origen, copia = self.repo_con_origen()
        self.sin_restos(sha_de=mock.Mock(return_value=_git(copia, "rev-parse", "HEAD")),
                        crear_rama=lambda _repo, rama, sha: _git(origen, "branch", rama, sha))
        toma = self.nueva(copia)
        toma.empezar()
        self.assertTrue(toma.empezada)
        self.assertEqual(_git(copia, "rev-parse", "--abbrev-ref", "@{u}"), f"origin/{TOMA}")
        toma.terminar()
        toma.terminar()
        self.assertEqual(_git(copia, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertEqual(_git(copia, "branch", "--list", TOMA), "")
        self.modulo.aca.fijar_revision.assert_called_once_with("ghcr.io/x/app:v1", {"APP_VERSION": "v1", "APP_COMMIT_SHA": "abc1234"})
        self.modulo.aca.restaurar_ingress.assert_called_once_with(None)
        self.assertEqual(self.avisos, [])

    def test_actualizar_copia_espera_el_commit_del_merge(self):
        # Si el merge aún no llegó a GitHub, la copia no avanza y ci-del-merge daría por buena la corrida que disparó
        # la creación de la rama, que tiene el mismo commit: la reevaluación mostraría la versión sin corregir.
        origen, copia = self.repo_con_origen()
        self.sin_restos(sha_de=mock.Mock(return_value=_git(copia, "rev-parse", "HEAD")),
                        crear_rama=lambda _repo, rama, sha: _git(origen, "branch", rama, sha))
        self.parchar(self.modulo, ESPERA_MERGE_S=0.3, PAUSA_S=0.05)
        toma = self.nueva(copia)
        toma.empezar()
        self.addCleanup(toma.terminar)
        with self.assertRaises(self.modulo.Abortar) as error:
            toma.accion("actualizar_copia")
        self.assertIn(TOMA, str(error.exception))
        otro = self.dir / "otro"  # el squash del PR llega a la rama de la toma en GitHub
        _git(self.dir, "clone", "--quiet", "-b", TOMA, str(origen), str(otro))
        (otro / "README.md").write_text("con el parche\n", encoding="utf-8")
        _git(otro, "commit", "--quiet", "-am", "Squash del PR del agente")
        _git(otro, "push", "--quiet", "origin", TOMA)
        toma.accion("actualizar_copia")
        self.assertEqual(_git(copia, "rev-parse", "HEAD"), _git(otro, "rev-parse", "HEAD"))

    def test_la_pestana_espera_a_que_github_liste_la_corrida(self):
        # GitHub tarda unos segundos en listar una corrida recién despachada: la pestaña espera antes de cortar la toma.
        self.parchar(self.modulo, ESPERA_CORRIDA_S=0.3, PAUSA_S=0.05)
        corrida = {"id": 7, "html_url": f"https://github.com/{REPO_GH}/actions/runs/7"}
        listadas = iter([[], [], [corrida]])
        self.parchar(self.modulo.github, corridas_de=mock.Mock(side_effect=lambda *_a, **_k: next(listadas, [corrida])),
                     corrida=mock.Mock(return_value=corrida))
        self.assertEqual(self.nueva().url("corrida:v1"), corrida["html_url"])
        self.parchar(self.modulo.github, corridas_de=mock.Mock(return_value=[]))
        with self.assertRaises(self.modulo.Abortar) as error:
            self.nueva().url("corrida:v1")
        self.assertIn("no aparece la corrida de v1", str(error.exception))

    def test_sin_id_en_la_aprobacion_la_pestana_busca_la_corrida_del_agente(self):
        # Si GitHub no la listó en los 10 s del despacho, la aprobación de v2 queda sin id: se busca en agente.yml.
        self.parchar(self.modulo, ESPERA_CORRIDA_S=0.3, PAUSA_S=0.05)
        self.parchar(self.modulo.Toma, _aprobada=mock.Mock(return_value={"agente_resultado": {"id_corrida": None}}))
        corridas_de = mock.Mock(side_effect=[[], [{"id": 9}]])
        self.parchar(self.modulo.github, corridas_de=corridas_de)
        toma = self.nueva()
        self.assertEqual(toma.url("corrida:agente-v2"), f"https://github.com/{REPO_GH}/actions/runs/9")
        self.assertEqual(corridas_de.call_args.args[1:4], ("agente.yml", "workflow_dispatch", toma.rama))

    def test_terminar_sin_empezar_no_toca_nada(self):
        git = mock.Mock(return_value="")
        self.parchar(self.modulo.Toma, _git=git)
        self.nueva().terminar()
        git.assert_not_called()
        self.modulo.aca.restaurar_ingress.assert_not_called()

    def test_fallo_antes_del_bucle_nombra_job_y_paso(self):
        jobs = [{"name": "Tomar el lote", "conclusion": "failure", "steps": [
                    {"name": "Set up job", "conclusion": "success"}, {"name": "Crear el token de la App", "conclusion": "failure"},
                    {"name": "Tomar el lote", "conclusion": "skipped"}]},
                {"name": "Agente Ingeniero C# y GitOps", "conclusion": "skipped", "steps": []}]
        self.parchar(self.modulo.github, jobs_de=mock.Mock(return_value=jobs))
        corrida = {"id": 5, "name": "Agente Ingeniero C# y GitOps", "status": "completed", "conclusion": "failure", "event": "issues"}
        mensaje = self.nueva().fallo_de_corrida(corrida)
        self.assertIn("«Tomar el lote»", mensaje)
        self.assertIn("«Crear el token de la App»", mensaje)
        self.assertNotIn("no consiguió un parche", mensaje)

    def test_agente_fallido_corta_con_su_mensaje(self):
        jobs = [{"name": "Tomar el lote", "conclusion": "success", "steps": []},
                {"name": "Agente Ingeniero C# y GitOps", "conclusion": "failure",
                 "steps": [{"name": "Trabajar en el lote", "conclusion": "failure"}]}]
        corrida = {"id": 42, "name": "Agente Ingeniero C# y GitOps", "status": "completed", "conclusion": "failure",
                   "event": "workflow_dispatch"}
        self.parchar(self.modulo.github, pr_de_rama=mock.Mock(return_value=None), jobs_de=mock.Mock(return_value=jobs),
                     corrida=mock.Mock(return_value=corrida))
        self.parchar(self.modulo.Toma, corrida_agente_v2=lambda _self: 42)
        with self.assertRaises(self.modulo.Abortar) as error:
            self.nueva().listo("pr-v2")
        self.assertEqual(str(error.exception), "el agente de v2 no consiguió un parche que pase las pruebas")

    def test_check_obligatorio_fallido_corta_nombrandolo(self):
        verdes = dict.fromkeys(self.modulo.CHECKS_OBLIGATORIOS, "success")
        self.parchar(self.modulo.github, pr_de_rama=mock.Mock(return_value={"number": 12, "head": {"sha": "b" * 40}}),
                     checks=mock.Mock(return_value={**verdes, "Alcance del agente": "failure"}))
        with self.assertRaises(self.modulo.Abortar) as error:
            self.nueva().listo("pr-v2")
        self.assertIn("«Alcance del agente»", str(error.exception))

    def test_espera_de_checks_nombra_los_que_faltan(self):
        self.parchar(self.modulo.github, pr_de_rama=mock.Mock(return_value={"number": 12, "head": {"sha": "b" * 40}}),
                     checks=mock.Mock(return_value={"Evidencia xUnit (v1)": "success", "SonarCloud Code Analysis": "failure"}))
        toma = self.nueva()
        self.assertFalse(toma.listo("pr-v2"))
        self.assertEqual(toma.faltantes("pr-v2"), ["Evidencia xUnit (v2)", "Evidencia xUnit (v3)", "Alcance del agente"])

    def corrida_v3(self, issues, compuerta=None, estado="in_progress", conclusion=None, otros=()):
        """Una toma con la corrida de v3 en GitHub: sus jobs, la compuerta (si se pasa) y los issues etiquetados."""
        toma = self.nueva()
        abiertos = [{"numero": n, "toma": toma.rama, "version": "v3", "id": f"H-{n}",
                     "etiquetas": ["hallazgo", "v3", "agente:remediar"]} for n in range(issues)]
        jobs = ([{"name": "Compuerta de evidencia (v3)", **compuerta}] if compuerta else []) + list(otros)
        self.parchar(self.modulo.github, jobs_de=mock.Mock(return_value=jobs),
                     issues_abiertos_con_marca=mock.Mock(return_value=abiertos),
                     corrida=mock.Mock(return_value={"id": 7, "name": "NextGen DevSecOps Pipeline", "status": estado,
                                                     "conclusion": conclusion, "event": "workflow_dispatch"}))
        toma.corridas["v3"] = {"id": 7}
        return toma

    ROJA = {"status": "completed", "conclusion": "failure",
            "steps": [{"name": "Set up job", "conclusion": "success"}, {"name": "Aplicar la política", "conclusion": "failure"}]}

    def test_issues_v3_espera_la_compuerta_en_rojo(self):
        toma = self.corrida_v3(5, {"status": "in_progress", "conclusion": None, "steps": []})
        self.assertFalse(toma.listo("issues-v3"))
        self.assertEqual(toma.faltantes("issues-v3"), ["la compuerta de evidencia de v3"])
        self.assertTrue(self.corrida_v3(5, self.ROJA).listo("issues-v3"))

    def test_compuerta_v3_que_no_queda_en_rojo_corta_la_toma(self):
        # La narración dice que la compuerta deja a v3 en rojo: si no pasó, la toma no puede seguir.
        verde = {"status": "completed", "conclusion": "success", "steps": [{"name": "Aplicar la política", "conclusion": "success"}]}
        with self.assertRaises(self.modulo.Abortar) as corte:
            self.corrida_v3(5, verde).listo("issues-v3")
        self.assertIn("compuerta de v3", str(corte.exception))
        with self.assertRaises(self.modulo.Abortar) as corte:
            self.corrida_v3(5, None, estado="completed", conclusion="success").listo("issues-v3")
        self.assertIn("no trae la compuerta de evidencia", str(corte.exception))

    def test_issues_v3_que_faltan_no_culpan_a_la_compuerta(self):
        registrar = {"name": "Registrar hallazgos como issues", "status": "completed", "conclusion": "failure",
                     "steps": [{"name": "Abrir un issue por hallazgo", "conclusion": "failure"}]}
        with self.assertRaises(self.modulo.Abortar) as corte:
            self.corrida_v3(3, self.ROJA, estado="completed", conclusion="failure", otros=[registrar]).listo("issues-v3")
        self.assertIn("Registrar hallazgos como issues", str(corte.exception))
        self.assertNotIn("Compuerta", str(corte.exception))

    def test_url_de_las_atestaciones(self):
        self.assertEqual(self.nueva().url("atestaciones"), f"https://github.com/{REPO_GH}/attestations")

    def test_cerrar_issues_v3_solo_los_que_ya_no_se_detectan(self):
        ids = ("REN-001", "SEC-CI-001", "SEC-DOCKER-001", "SEC-K8S-001", "SEC-WEB-001")
        issues = [{"numero": 20 + i, "toma": TOMA, "version": "v3", "id": id_, "etiquetas": ["hallazgo", "v3", "agente:remediar"]}
                  for i, id_ in enumerate(ids)]
        issues.append({"numero": 30, "toma": TOMA_VIEJA, "version": "v3", "id": "REN-001", "etiquetas": ["hallazgo", "v3"]})
        cerrar_issue = mock.Mock()
        self.parchar(self.modulo.github, issues_abiertos_con_marca=mock.Mock(return_value=issues), cerrar_issue=cerrar_issue,
                     pr_de_rama=mock.Mock(return_value={"number": 15}))
        self.parchar(self.modulo, hallazgos=mock.Mock(return_value=[{"id": "SEC-CI-001"}]))
        self.nueva().accion("cerrar_issues_v3")
        comentario = f"Resuelto en #15 (rama {TOMA}): la detección ya no lo reporta"
        self.assertEqual(cerrar_issue.call_args_list, [mock.call(REPO_GH, n, comentario, "completed") for n in (20, 22, 23, 24)])
        self.assertEqual(self.modulo.hallazgos.call_args.args[:2], (self.dir, "v3"))

    def test_tarea_aprobada_lee_el_informe_mas_reciente(self):
        def informe(carpeta, version, tarea, corrida, mtime, estado="APROBADA"):
            ruta = self.dir / "runs" / carpeta / "informe.json"
            ruta.parent.mkdir(parents=True)
            ruta.write_text(json.dumps({"ejecucion": {"version": version}, "accion_propuesta": {
                "estado": estado, "boards_resultado": {"work_item_id": tarea}, "agente_resultado": {"id_corrida": corrida}}}),
                encoding="utf-8")
            os.utime(ruta, (mtime, mtime))
        informe("a-v2", "v2", 5, 50, 1000)
        informe("b-v2", "v2", 9, 90, 2000)
        informe("_archivo-v2", "v2", 99, 990, 3000)  # archivada por el reinicio: no cuenta
        informe("c-v3", "v3", 7, None, 2500)
        informe("d-v2", "v2", 11, 110, 2600, estado="PENDIENTE_APROBACION")
        toma = self.nueva()
        self.assertEqual((toma.tarea_aprobada("v2"), toma.tarea_aprobada("v3"), toma.tarea_aprobada("v1")), (9, 7, None))
        self.assertEqual(toma.corrida_agente_v2(), 90)

    def test_revision_previa_exige_main_limpio_e_igual_al_remoto(self):
        _origen, copia = self.repo_con_origen()
        self.parchar(self.modulo, sesion_activa=lambda _comando: True)
        self.parchar(self.modulo.github, sha_de=mock.Mock(return_value=_git(copia, "rev-parse", "HEAD")),
                     leer=lambda _repo, ruta, **_consulta: CONFIG_GITHUB[ruta], app_existe=mock.Mock(return_value=True))
        toma = self.nueva(copia)
        self.assertEqual(toma.revisar(), [])
        (copia / "notas.txt").write_text("sin commit\n", encoding="utf-8")
        (copia / "v1").mkdir()
        (copia / "v1" / "parche.cs").write_text("// lo revisa cambios_ajenos\n", encoding="utf-8")
        problemas = toma.revisar()
        self.assertEqual(len(problemas), 1, problemas)
        self.assertIn("notas.txt", problemas[0])
        self.assertNotIn("v1", problemas[0])

    def test_revision_previa_nombra_lo_que_falta_en_github(self):
        config = copy.deepcopy(CONFIG_GITHUB)
        config["/environments/agentes/variables"] = {"variables": []}
        config["/labels"] = [e for e in config["/labels"] if e["name"] != "requiere-persona"]
        respuestas = {("rev-parse", "--abbrev-ref", "HEAD"): "main", ("rev-parse", "HEAD"): "a" * 40}
        self.parchar(self.modulo.Toma, _git=lambda _self, *args: respuestas.get(args, ""))
        self.parchar(self.modulo, sesion_activa=lambda _comando: True)
        self.parchar(self.modulo.github, sha_de=mock.Mock(return_value="a" * 40), leer=lambda _repo, ruta, **_consulta: config[ruta],
                     app_existe=mock.Mock(return_value=True))
        self.assertEqual(self.nueva().revisar(), ["falta AZURE_CLIENT_ID en el entorno agentes", "falta la etiqueta requiere-persona"])

    def test_solo_revision_no_toca_nada(self):
        from demo import __main__ as runner
        toma = mock.Mock()
        toma.revisar.return_value = []
        salida = io.StringIO()
        with patch.object(runner, "Toma", return_value=toma), patch.object(runner.actions, "repo_origen", return_value=REPO_GH), \
                patch.object(runner, "revision_previa") as previa, patch.object(runner, "reiniciar_por_http") as reinicio, \
                patch.object(runner, "presentar") as presentar, patch.object(runner, "asegurar_consola") as consola, \
                redirect_stdout(salida):
            codigo = runner.main(["--solo-revision"])
        self.assertEqual(codigo, 0)
        previa.assert_called_once_with("agente")
        for llamada in (reinicio, presentar, consola, toma.empezar):
            llamada.assert_not_called()
        self.assertIn("Revisión previa: todo listo", salida.getvalue())

    def test_tarjeta_omite_lo_que_no_llega(self):
        detalle = {"number": 12, "changed_files": 2, "additions": 1400, "deletions": 3, "body": "sin bloque", "head": {"sha": "b" * 40}}
        self.parchar(self.modulo.github, pr_de_rama=mock.Mock(return_value={"number": 12, "head": {"sha": "b" * 40}}),
                     leer=mock.Mock(return_value=detalle),
                     checks=mock.Mock(return_value=dict.fromkeys(self.modulo.CHECKS_OBLIGATORIOS[:3], "success")))
        toma = self.nueva()
        self.assertEqual(toma.datos_tarjeta("v2"), {"titulo": "Agente de v2 · PR #12", "filas": [
            ["Archivos cambiados", "2"], ["Líneas", "+1.400 −3"], ["Checks obligatorios", "3 de 4 en verde"]]})
        informe = {"agente": "x", "modelo": "gpt-4.1-mini", "intentos": 1, "vueltas": 2, "tokens_entrada": 10000,
                   "tokens_salida": 2345, "duracion_s": 204, "corrida": "u", "resueltos": []}
        detalle["body"] = f"texto\n<!-- informe-agente {json.dumps(informe)} -->"
        filas = dict(toma.datos_tarjeta("v2")["filas"])
        self.assertEqual((filas["Vueltas"], filas["Intentos"], filas["Tokens"], filas["Minutos"]), ("2", "1", "12.345", "3,4"))
        detalle["body"] = f"texto\n<!-- informe-agente {json.dumps({**informe, 'tokens_salida': None})} -->"
        filas = dict(toma.datos_tarjeta("v2")["filas"])
        self.assertNotIn("Tokens", filas)
        self.assertEqual(filas["Vueltas"], "2")

    def medido(self, prs, issues, resenas, corrida_v2=None):
        """Una toma con sus PR, issues, reviews y corrida del agente de v2 en un GitHub falso."""
        toma = self.nueva()
        leer = mock.Mock(side_effect=lambda _repo, ruta, **_consulta: issues() if ruta == "/issues" else resenas())
        self.parchar(self.modulo.github, leer=leer, corrida=mock.Mock(return_value=corrida_v2),
                     pr_de_rama=mock.Mock(side_effect=lambda _repo, rama: prs.get(rama)))
        self.parchar(toma, corrida_agente_v2=mock.Mock(return_value=9 if corrida_v2 else None))
        return toma, leer

    def test_tarjeta_de_la_toma_mide_en_github(self):
        from assessment.agente_pr import rama_agente
        from assessment.hallazgos_ci import marca
        toma = self.nueva()
        prs = {rama_agente("v2", toma.rama): {"number": 21, "merged_at": "2026-11-28T15:50:00Z", "created_at": "2026-11-28T15:36:30Z"},
               rama_agente("v3", toma.rama): {"number": 22, "merged_at": "2026-11-28T16:30:00Z", "created_at": "2026-11-28T16:12:30Z"}}
        def issue(n, id_, estado, rama=toma.rama):
            return {"number": n, "state": estado, "created_at": "2026-11-28T16:00:00Z",
                    "body": marca({"huella": f"h{n}", "toma": rama, "tarea": 7, "version": "v3", "id": id_})}
        issues = [issue(30 + n, id_, "open" if id_ == "SEC-CI-001" else "closed")
                  for n, id_ in enumerate(("REN-001", "SEC-CI-001", "SEC-DOCKER-001", "SEC-K8S-001", "SEC-WEB-001"))]
        issues += [issue(40, "REN-001", "closed", rama="demo/toma-20261127-090000"),  # de otra toma: no cuenta
                   {**issue(41, "REN-001", "closed"), "pull_request": {"url": "x"}}]  # GitHub lista los PR en /issues
        resenas = [{"state": "COMMENTED", "user": {"type": "Bot"}}, {"state": "APPROVED", "user": {"type": "User"}}]
        toma, leer = self.medido(prs, lambda: issues, lambda: resenas, corrida_v2={"id": 9, "created_at": "2026-11-28T15:30:00Z"})
        self.assertEqual(toma.datos_tarjeta("toma"), {"titulo": "Lo que midió esta toma", "filas": [
            ["PR de agentes integrados", "2 de 2"], ["Con aprobación de una persona", "2 de 2"], ["Issues de v3 cerrados", "4 de 5"],
            ["Minutos del issue REN-001 a su PR", "12,5"], ["Minutos del agente de v2 a su PR", "6,5"]]})
        self.assertIn(mock.call(REPO_GH, "/issues", state="all", labels="hallazgo", per_page=100), leer.call_args_list)

    def test_tarjeta_de_la_toma_sin_datos_no_inventa_filas(self):
        toma, _ = self.medido({}, lambda: [], lambda: [])
        self.assertEqual(toma.datos_tarjeta("toma"), {"titulo": "Lo que midió esta toma", "filas": []})
        # GitHub caído para issues y reviews: quedan solo las filas que no dependen de esas lecturas.
        from assessment.agente_pr import rama_agente
        def caido():
            raise OSError("GitHub no responde")
        prs = {rama_agente("v2", toma.rama): {"number": 21, "merged_at": "2026-11-28T15:50:00Z", "created_at": "2026-11-28T15:36:30Z"}}
        toma, _ = self.medido(prs, caido, caido, corrida_v2={"id": 9, "created_at": "2026-11-28T15:30:00Z"})
        self.assertEqual(toma.datos_tarjeta("toma")["filas"],
                         [["PR de agentes integrados", "1 de 1"], ["Minutos del agente de v2 a su PR", "6,5"]])

    def test_limpiar_no_manda_boards_a_la_papelera(self):
        from demo import __main__ as runner
        orden = []
        toma = mock.Mock()
        toma.terminar.side_effect = lambda: orden.append("terminar")

        def consola(_metodo, ruta, cuerpo=None, timeout=15):
            orden.append((ruta, cuerpo))
            return {"reinicio": {}}
        comunes = (patch.object(runner, "_consola", consola), patch("assessment.demo_reset.clean_sandbox_data", return_value=[]),
                   patch.object(runner.powerbi, "reponer", return_value=None), patch.object(runner, "rutas_sucias", return_value=[]),
                   patch.object(runner, "puerto_libre", return_value=True), patch.object(runner, "_decir"))
        for parche in comunes:
            parche.start()
            self.addCleanup(parche.stop)
        runner.limpiar(None, True, toma)
        self.assertEqual(orden[0], "terminar")
        self.assertEqual(orden[-1], ("/api/demo/reiniciar", {**runner.REINICIO_COMPLETO, "boards": False}))
        with patch.object(runner, "detener_consola"), patch("assessment.demo_reset.execute_demo_reset", return_value={}) as reinicio:
            runner.limpiar(mock.Mock(), True, toma)
        self.assertIs(reinicio.call_args.kwargs["reset_boards"], False)


def _duracion(ruta: Path) -> float:
    salida = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(ruta)],
                            capture_output=True, text=True, check=True).stdout
    return float(salida)


def _volumen_maximo(ruta: Path, desde: float, dura: float) -> float:
    proc = subprocess.run(["ffmpeg", "-nostdin", "-v", "info", "-ss", str(desde), "-t", str(dura), "-i", str(ruta),
                           "-vn", "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True, check=True)
    return float(re.search(r"max_volume: (\S+) dB", proc.stderr).group(1))


class CompresionDeColas(unittest.TestCase):
    def test_cola_larga_queda_en_20_s(self):
        from demo.compresion import MARGEN_S, TOPE_S, plan
        tramos = plan([{"inicio_s": 5, "voz_fin_s": 10, "fin_s": 210}], 300)
        # Los bordes de la cola quedan a 1× (MARGEN_S = 1,5 s) y el resto se acelera para que la cola entera dure 20 s.
        self.assertEqual(tramos, [(0, 11.5, 1), (11.5, 208.5, 197 / 17), (208.5, 300, 1)])
        cola = sum((fin - inicio) / factor for inicio, fin, factor in tramos if 10 <= inicio and fin <= 210)
        self.assertAlmostEqual(cola + 2 * MARGEN_S, TOPE_S)

    def test_cola_corta_queda_intacta(self):
        from demo.compresion import plan
        self.assertEqual(plan([{"inicio_s": 5, "voz_fin_s": 10, "fin_s": 25}], 60), [(0, 60, 1)])
        self.assertEqual(plan([], 60), [(0, 60, 1)])

    def test_tramo_con_voz_nunca_se_acelera(self):
        from demo.compresion import MARGEN_S, plan
        segmentos = [{"inicio_s": 120, "voz_fin_s": 125, "fin_s": 400}, {"inicio_s": 0, "voz_fin_s": 30, "fin_s": 100},
                     {"inicio_s": 480, "voz_fin_s": 490, "fin_s": 900}]  # la grabación se cortó a mitad de esta espera
        tramos = plan(segmentos, 600)
        self.assertEqual([t[0] for t in tramos[1:]], [t[1] for t in tramos[:-1]])  # contiguos, de 0 al final
        self.assertEqual((tramos[0][0], tramos[-1][1]), (0, 600))
        acelerados = [(inicio, fin) for inicio, fin, factor in tramos if factor != 1]
        self.assertEqual(len(acelerados), 3)
        for inicio, fin in acelerados:  # cada uno dentro de una cola muda, nunca sobre [inicio_s, voz_fin_s]
            self.assertTrue(any(s["voz_fin_s"] + MARGEN_S <= inicio and fin <= min(s["fin_s"], 600) - MARGEN_S
                                for s in segmentos), (inicio, fin))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "sin ffmpeg")
    def test_comprimir_un_video_real(self):
        from demo.compresion import comprimir
        with tempfile.TemporaryDirectory() as tmp:
            mov, mp4 = Path(tmp) / "toma.mov", Path(tmp) / "toma.mp4"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
                            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "60", "-ac", "2",
                            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(mov)], check=True)
            antes = (mov.stat().st_size, mov.stat().st_mtime_ns)
            self.assertEqual(comprimir(mov, [{"inicio_s": 5, "voz_fin_s": 10, "fin_s": 50}], mp4), mp4)
            self.assertAlmostEqual(_duracion(mp4), 40, delta=1)  # 10 s a 1×, la cola de 40 s en 20 s y 10 s a 1×
            self.assertEqual((mov.stat().st_size, mov.stat().st_mtime_ns), antes)  # el original no se toca
            self.assertAlmostEqual(_duracion(mov), 60, delta=0.2)
            self.assertLess(_volumen_maximo(mp4, 13, 14), -60)  # la cola acelerada va muda
            self.assertGreater(_volumen_maximo(mp4, 1, 8), -40)  # el tramo a 1× conserva el audio
            with self.assertRaises(ValueError):
                comprimir(mov, [], mov)

    def test_solo_una_toma_terminada_entrega_el_video_comprimido(self):
        from demo import __main__ as runner
        segmentos = [{"inicio_s": 5.0, "voz_fin_s": 10.0, "fin_s": 210.0}]
        with tempfile.TemporaryDirectory() as tmp:
            mov = Path(tmp) / "demo.mov"
            mov.write_bytes(b"mov")
            with mock.patch.object(runner.compresion, "comprimir", return_value=mov.with_suffix(".mp4")) as comprimir, \
                    mock.patch.object(runner, "_decir"), mock.patch.object(runner, "_aviso") as aviso:
                runner.entregar_video(mov, segmentos, codigo=1)  # cortada: se vuelve a grabar, no vale minutos de ffmpeg
                runner.entregar_video(mov, [], codigo=0)  # sin esperas registradas
                comprimir.assert_not_called()
                self.assertEqual(runner.entregar_video(mov, segmentos, codigo=0), mov.with_suffix(".mp4"))
                comprimir.assert_called_once_with(mov, segmentos, mov.with_suffix(".mp4"))
                comprimir.side_effect = RuntimeError("ffmpeg falló: x")
                self.assertIsNone(runner.entregar_video(mov, segmentos, codigo=0))  # no lanza: queda el .mov
                self.assertIn("ffmpeg falló", aviso.call_args.args[0])

    def test_registro_guarda_los_segmentos(self):
        from argparse import Namespace
        from demo import __main__ as runner
        corrida = runner.Corrida({"escenas": []}, {}, sin_voz=True, ensayo=False)
        corrida.segmentos = [{"inicio_s": 5.0, "voz_fin_s": 10.0, "fin_s": 210.0}]
        args = Namespace(ensayo=False, velocidad=1, motor="evidencia", sin_voz=True)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(runner, "REGISTROS", Path(tmp)):
            runner.escribir_registro(corrida, args, "20261128-153000", None)
            datos = json.loads((Path(tmp) / "segmentos.json").read_text(encoding="utf-8"))
        self.assertEqual(datos, {"fecha": "20261128-153000", "grabacion": None, "segmentos": corrida.segmentos})


if __name__ == "__main__":
    unittest.main()
