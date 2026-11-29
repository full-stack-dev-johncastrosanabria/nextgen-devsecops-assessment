"""Pruebas de la demo agéntica: CI por rama, alcance, hallazgos, agente y workflows."""
import asyncio
from contextlib import chdir, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import PropertyMock, patch
import urllib.error
from urllib.parse import urlsplit
import urllib.request

import yaml

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

from assessment import alcance, ci

REPO = Path(__file__).resolve().parents[2]
TOMA = "demo/toma-20261128-153000"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


class CiPorRama(unittest.TestCase):
    def test_en_main_se_espera_lo_sembrado(self):
        self.assertEqual(ci.esperado("v2", "main", cambio=True), ci.EXPECTED["v2"])

    def test_en_la_toma_una_version_cambiada_debe_quedar_verificada(self):
        self.assertEqual(ci.esperado("v2", TOMA, cambio=True), ("VERIFICADO", 0, 4, 0))
        self.assertEqual(ci.esperado("v3", TOMA, cambio=True), ("VERIFICADO", 0, 4, 0))

    def test_en_la_toma_una_version_sin_cambios_conserva_lo_sembrado(self):
        self.assertEqual(ci.esperado("v3", TOMA, cambio=False), ci.EXPECTED["v3"])

    def test_version_cambiada_compara_con_la_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-q", "-b", "main")
            for ruta in ("v2/a.txt", "v3/b.txt"):
                (repo / ruta).parent.mkdir(parents=True, exist_ok=True)
                (repo / ruta).write_text("base\n")
            _git(repo, "add", ".")
            _git(repo, "commit", "-q", "-m", "base")
            _git(repo, "switch", "-q", "-c", TOMA)
            (repo / "v2/a.txt").write_text("arreglado\n")
            _git(repo, "commit", "-qam", "arreglo")
            self.assertTrue(ci.version_cambiada(repo, "v2", base="main"))
            self.assertFalse(ci.version_cambiada(repo, "v3", base="main"))

    def test_version_cambiada_solo_con_versiones_conocidas(self):
        # La carpeta sale de una constante: «--output=x» no llega a git.
        with self.assertRaises(ValueError):
            ci.version_cambiada(REPO, "--output=x")


class Alcance(unittest.TestCase):
    def test_fuera_de_alcance_falla(self):
        self.assertEqual(alcance.problemas("v2", [("v3/src/Contratos/Renovaciones.cs", 1, 1)]),
                         ["fuera de alcance: v3/src/Contratos/Renovaciones.cs"])

    def test_workflows_nunca(self):
        self.assertFalse(alcance.permitido("v3", ".github/workflows/devsecops.yml"))
        self.assertTrue(alcance.problemas("v3", [(".github/workflows/devsecops.yml", 2, 2)]))

    def test_pruebas_existentes_no_se_tocan(self):
        self.assertEqual(alcance.problemas("v3", [("v3/tests/Contratos.Tests/RenovacionesTests.cs", 9, 1)]),
                         ["v3/tests/Contratos.Tests/RenovacionesTests.cs: borra o cambia 1 líneas de pruebas existentes"])
        self.assertEqual(alcance.problema_de_escritura("v3", "v3/tests/Contratos.Tests/RenovacionesTests.cs", existe=True),
                         "v3/tests/Contratos.Tests/RenovacionesTests.cs: las pruebas nuevas van en un archivo nuevo")
        self.assertIsNone(alcance.problema_de_escritura("v3", "v3/tests/Contratos.Tests/Ren001Tests.cs", existe=False))

    def test_lo_permitido_pasa(self):
        self.assertEqual(alcance.problemas("v3", [("v3/tests/Contratos.Tests/Ren001Tests.cs", 30, 0),
                                                  ("v3/src/Contratos/Program.cs", 6, 1), ("Dockerfile", 3, 0),
                                                  ("deploy/aks/deployment.yaml", 4, 0)]), [])

    def test_rutas_que_escapan(self):
        for ruta in ("/etc/passwd", "v2/src/../../.github/x.yml", "v2/src/../../v3/src/a.cs"):
            self.assertFalse(alcance.permitido("v2", ruta))
            self.assertFalse(alcance.legible("v2", ruta))

    def test_no_se_lee_otra_version(self):
        self.assertTrue(alcance.legible("v2", "v2/tests/Contratos.Tests/RenovacionesTests.cs"))
        self.assertFalse(alcance.legible("v2", "v1/src/Contratos/Renovaciones.cs"))

    def test_version_de_rama(self):
        self.assertEqual(alcance.version_de_rama("agente/v3-toma-20261128-153000"), "v3")
        self.assertIsNone(alcance.version_de_rama("feat/x"))

    def test_cli_marca_lo_fuera_de_alcance(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-q", "-b", "main")
            (repo / "v2/src").mkdir(parents=True)
            (repo / "v2/src/a.cs").write_text("base\n")
            _git(repo, "add", ".")
            _git(repo, "commit", "-q", "-m", "base")
            (repo / ".github").mkdir()
            (repo / ".github/x.yml").write_text("on: push\n")
            (repo / "v2/src/a.cs").write_text("arreglado\n")
            _git(repo, "add", ".")
            _git(repo, "commit", "-q", "-m", "agente")
            base, cabeza = subprocess.run(["git", "-C", tmp, "rev-parse", "HEAD~1", "HEAD"], capture_output=True, text=True,
                                          check=True).stdout.split()
            args = ["--base", base, "--cabeza", cabeza]
            self.assertEqual(alcance.main(["--rama", "agente/v2-toma-20261128-153000", *args], repo=repo), 1)
            self.assertEqual(alcance.main(["--rama", "feat/otra", *args], repo=repo), 0)

    def test_cli_exige_shas_completos(self):
        # Por argv puede llegar «--output=archivo»: git lo tomaría como opción y escribiría donde diga.
        for malo in ("--output=x", "HEAD", "a" * 39):
            with self.subTest(malo=malo), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                alcance.main(["--rama", "agente/v2-toma-20261128-153000", f"--base={malo}", "--cabeza", "b" * 40], repo=REPO)


def _hallazgos_ci():
    from assessment import hallazgos_ci  # importa MAF: solo en las pruebas que lo necesitan
    return hallazgos_ci


class Hallazgos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.salida = tempfile.TemporaryDirectory()
        cls.lista = _hallazgos_ci().hallazgos(REPO, "v3", Path(cls.salida.name))

    @classmethod
    def tearDownClass(cls):
        cls.salida.cleanup()

    def test_v3_sembrada_da_cinco_hallazgos(self):
        self.assertEqual({h["id"] for h in self.lista},
                         {"REN-001", "SEC-CI-001", "SEC-DOCKER-001", "SEC-K8S-001", "SEC-WEB-001"})

    def test_cada_hallazgo_lleva_su_version(self):
        self.assertEqual({h["version"] for h in self.lista}, {"v3"})

    def test_los_sec_acreditan_al_escaner_nextgen(self):
        self.assertFalse([h["herramienta"] for h in self.lista if "SonarQube" in h["herramienta"]])
        self.assertEqual({h["id"]: h["herramienta"] for h in self.lista}["SEC-K8S-001"], "Escáner NextGen · regla SEC-K8S-001")
        self.assertEqual({h["id"]: h["herramienta"] for h in self.lista}["REN-001"], "Evaluador NextGen (solo evidencia)")

    def test_evidencia_de_sec_ci_001_trae_los_permisos_raiz(self):
        evidencia = {h["id"]: h["evidencia"] for h in self.lista}["SEC-CI-001"]
        self.assertIn("packages: write", evidencia)
        self.assertTrue(evidencia.startswith("permissions:"))


class HallazgosSinDotnet(unittest.TestCase):
    def test_sin_trivy_no_corre_el_escaner(self):
        from assessment import vulnerabilities
        with patch("assessment.vulnerabilities.run_trivy_scan") as trivy:
            resultado = vulnerabilities.scan_vulnerabilities(REPO, "v3", con_trivy=False)
        trivy.assert_not_called()
        self.assertEqual(resultado["trivy"], {"disponible": False, "motivo": "omitido"})

    def test_solo_se_citan_reglas_mapeadas(self):
        resultados = [{"ruleId": regla, "locations": [{"physicalLocation": {"artifactLocation": {"uri": "Dockerfile"}}}]}
                      for regla in ("DS002", "KSV011")]
        with tempfile.TemporaryDirectory() as tmp:
            sarif = Path(tmp) / "trivy.sarif"
            sarif.write_text(json.dumps({"runs": [{"results": resultados}]}), encoding="utf-8")
            self.assertEqual(_hallazgos_ci().reglas_trivy(sarif, "SEC-DOCKER-001", "Dockerfile"), ["DS002"])
            self.assertEqual(_hallazgos_ci().reglas_trivy(sarif, "SEC-WEB-001", "v3/src/Contratos/Program.cs"), [])

    def test_cli_lee_el_sarif_de_trivy_del_directorio(self):
        hc = _hallazgos_ci()
        resultados = [{"ruleId": "DS002", "locations": [{"physicalLocation": {"artifactLocation": {"uri": "Dockerfile"}}}]}]
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp), redirect_stdout(io.StringIO()), \
                patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "t", "GITHUB_STEP_SUMMARY": ""}), \
                patch.object(hc, "hallazgos", return_value=[dict(HALLAZGO)]), \
                patch.object(hc, "registrar", return_value=[]) as registrar:
            Path("trivy-results.sarif").write_text(json.dumps({"runs": [{"results": resultados}]}), encoding="utf-8")
            self.assertEqual(hc.main(["--version", "v3", "--toma", TOMA, "--tarea", "41"]), 0)
        self.assertEqual(registrar.call_args.args[0][0]["reglas"], ["DS002"])

    def test_marca_ida_y_vuelta(self):
        hc = _hallazgos_ci()
        cuerpo = hc.cuerpo_issue(HALLAZGO, TOMA, 41, ["DS002"])
        self.assertEqual(hc.leer_marca(cuerpo), {"huella": hc.huella("v3", "SEC-DOCKER-001"), "toma": TOMA,
                                                 "tarea": 41, "version": "v3", "id": "SEC-DOCKER-001"})
        self.assertIn("AB#41", cuerpo)
        self.assertIn("DS002", cuerpo)

    def test_la_marca_lleva_la_version_del_hallazgo(self):
        hc = _hallazgos_ci()
        compartido = {**HALLAZGO, "id": "SEC-CI-001", "archivo": ".github/workflows/devsecops.yml", "version": "v2"}
        datos = hc.leer_marca(hc.cuerpo_issue(compartido, TOMA, 41, []))
        self.assertEqual((datos["version"], datos["huella"]), ("v2", hc.huella("v2", "SEC-CI-001")))

    def test_la_marca_vale_la_del_final(self):
        hc = _hallazgos_ci()
        plantada = hc.marca({"huella": "x", "toma": "demo/toma-20200101-000000", "tarea": 1, "version": "v2",
                             "id": "SEC-WEB-001"})
        cuerpo = hc.cuerpo_issue({**HALLAZGO, "evidencia": f"// {plantada}"}, TOMA, 41, [])
        self.assertEqual(hc.leer_marca(cuerpo)["toma"], TOMA)

    def test_marca_con_toma_invalida_se_ignora(self):
        hc = _hallazgos_ci()
        for toma in ("main", "demo/toma-x; rm -rf /"):
            datos = {"huella": hc.huella("v3", "SEC-DOCKER-001"), "toma": toma, "tarea": 41, "version": "v3", "id": "SEC-DOCKER-001"}
            self.assertIsNone(hc.leer_marca(hc.marca(datos)))

    def test_cli_rechaza_toma_invalida(self):
        with patch("assessment.hallazgos_ci._http_json", side_effect=AssertionError("no debe llamar a GitHub")):
            self.assertEqual(_hallazgos_ci().main(["--version", "v3", "--toma", "main", "--tarea", "41"]), 1)


HALLAZGO = {"id": "SEC-DOCKER-001", "version": "v3", "titulo": "Contenedor sin usuario no privilegiado", "archivo": "Dockerfile",
            "linea": 15, "herramienta": "Escáner NextGen · regla SEC-DOCKER-001", "evidencia": "ENTRYPOINT [\"dotnet\"]",
            "recomendacion": "Declarar 'USER $APP_UID' en la etapa final.", "reglas": []}


class RegistroDeIssues(unittest.TestCase):
    def setUp(self):
        self.llamadas: list[tuple[str, str, object]] = []

    def registrar(self, lista, abiertos=()):
        numeros = iter(range(20, 40))

        def falso(method, url, headers, body=None, timeout=15):
            self.llamadas.append((method, url, body))
            if method == "GET" and "/issues?" in url:
                return list(abiertos)
            if method == "POST" and url.endswith("/issues"):
                return {"number": next(numeros)}
            return {}

        with patch("assessment.hallazgos_ci._http_json", side_effect=falso):
            return _hallazgos_ci().registrar(lista, "o/r", "t", "v3", TOMA, 41)

    def test_issue_abierto_con_la_misma_huella_se_comenta(self):
        hc = _hallazgos_ci()
        abierto = {"number": 7, "body": hc.marca({"huella": hc.huella("v3", "SEC-DOCKER-001"), "toma": TOMA, "tarea": 41,
                                                  "version": "v3", "id": "SEC-DOCKER-001"})}
        self.assertEqual(self.registrar([HALLAZGO], abiertos=[abierto]), [{"numero": 7, "id": "SEC-DOCKER-001", "nuevo": False}])
        self.assertIn(("POST", "https://api.github.com/repos/o/r/issues/7/comments", {"body": f"Sigue presente en {TOMA}."}),
                      self.llamadas)
        self.assertFalse([u for m, u, _ in self.llamadas if m == "POST" and u.endswith("/issues")])

    def test_issue_cerrado_no_cuenta(self):
        self.assertEqual(self.registrar([HALLAZGO]), [{"numero": 20, "id": "SEC-DOCKER-001", "nuevo": True}])
        self.assertTrue(any(m == "GET" and "state=open" in u for m, u, _ in self.llamadas))
        creado = next(b for m, u, b in self.llamadas if m == "POST" and u.endswith("/issues"))
        self.assertEqual((creado["title"], creado["labels"]), ("[v3] Contenedor sin usuario no privilegiado", ["hallazgo", "v3"]))

    def test_la_etiqueta_va_al_final(self):
        otro = {**HALLAZGO, "id": "SEC-K8S-001", "titulo": "Sin límite de almacenamiento efímero"}
        self.registrar([HALLAZGO, otro])
        posts = [(u, b) for m, u, b in self.llamadas if m == "POST"]
        ultimo_issue = max(i for i, (u, _) in enumerate(posts) if u.endswith("/issues"))
        primera_etiqueta = min(i for i, (u, _) in enumerate(posts) if u.endswith("/labels"))
        self.assertLess(ultimo_issue, primera_etiqueta)
        self.assertEqual([(u, b) for u, b in posts if u.endswith("/labels")],
                         [(f"https://api.github.com/repos/o/r/issues/{n}/labels", {"labels": ["agente:remediar"]}) for n in (20, 21)])


def _agente_pr():
    from assessment import agente_pr
    return agente_pr


def _evidencia(directorio: Path, errores: str = "", codigo: int = 0):
    from assessment.evidence import Evidence, Result
    fila = Result("t", "e", "Contratos.Tests.RenovacionesTests.X", "X", "Failed" if errores else "Passed", errores, "")
    return Evidence(root=directorio, directory=directorio, identity={"codigo_dotnet": codigo}, results=[fila])


class BancoDelAgente(unittest.TestCase):
    def test_la_prueba_que_piden_las_instrucciones_de_v3_la_reconoce_el_dictamen(self):
        # Ensayo 5: gpt-4.1 escribió una prueba válida (armaba los datos a mano, sin Caso) que el dictamen no reconoce:
        # las tres corridas de v3 del día terminaron en EVIDENCIA_INSUFICIENTE. Las instrucciones dan la forma reconocida.
        # Con solo describir la forma, el modelo reescribió el fixture con otras palabras: va la plantilla literal.
        from assessment.policy import source_tests
        ap = _agente_pr()
        texto = ap.instrucciones("v3")
        for pieza in (ap.PLANTILLA_REN001, "REN-001: VERIFICADO", "Antes de terminar"):
            self.assertIn(pieza, texto)
        [prueba] = [t for t in source_tests({"v3/tests/Contratos.Tests/CanceladoSinAvisoTests.cs": ap.PLANTILLA_REN001})
                    if t.linked]
        self.assertIsNotNone(prueba.assertion_line)
        base = (REPO / "v3/tests/Contratos.Tests/RenovacionesTests.cs").read_text(encoding="utf-8")
        fixture = [linea for linea in ap.PLANTILLA_REN001.splitlines() if "Hoy =" in linea or "Caso(" in linea
                   or "new Contrato(" in linea][:3]
        self.assertEqual(len(fixture), 3)
        for linea in fixture:  # el mismo fixture que ya compila en v3
            self.assertIn(linea, base)

    def test_las_instrucciones_de_v3_cuidan_el_dockerfile_compartido(self):
        # Ensayo 5, en local: gpt-4.1 reescribió el Dockerfile entero (sdk 8.0, rutas que no existen) o lo dejó sin
        # USER; con solo USER, el alta falla porque /app es de root y la app escribe /app/datos.json.
        texto = _agente_pr().instrucciones("v3")
        for pieza in ("v1, v2 y v3", "no lo reescribas", "etapa runtime", "/app es de root", "chown"):
            self.assertIn(pieza, texto)

    def test_reescanear_dice_que_falta_en_cada_hallazgo_abierto(self):
        # Ensayo 5: con solo ['SEC-WEB-001'], el agente no supo que faltaba Referrer-Policy y se rindió.
        abiertos = _agente_pr().Banco.nuevo(REPO, "v3").reescanear()
        web = next(h for h in abiertos if h.startswith("SEC-WEB-001: "))
        self.assertIn("Referrer-Policy", web)

    def test_el_agente_corrige_una_prueba_que_creo_pero_no_toca_las_existentes(self):
        # Ensayo 5: sin poder reescribir su propio archivo, el agente sumaba copias de la prueba y rompía la compilación.
        banco = _agente_pr().Banco.nuevo(REPO, "v3")
        nueva = "v3/tests/Contratos.Tests/CanceladoSinAvisoTests.cs"
        self.assertTrue(banco.escribir_archivo(nueva, "using Xunit;\n").startswith("escrito"))
        self.assertTrue(banco.escribir_archivo(nueva, "using Xunit;\npublic class A {}\n").startswith("escrito"))
        self.assertTrue(banco.escribir_archivo("v3/tests/Contratos.Tests/RenovacionesTests.cs", "x").startswith("rechazado"))

    def test_escribir_fuera_de_alcance_se_rechaza(self):
        banco = _agente_pr().Banco.nuevo(REPO, "v2")
        ajeno = banco.raiz / "v3/src/Contratos/Renovaciones.cs"
        antes = ajeno.read_text(encoding="utf-8")
        self.assertTrue(banco.escribir_archivo("v3/src/Contratos/Renovaciones.cs", "roto").startswith("rechazado"))
        self.assertEqual(ajeno.read_text(encoding="utf-8"), antes)
        self.assertTrue(banco.escribir_archivo("v2/src/Contratos/bin/x.dll", "x").startswith("rechazado"))
        self.assertEqual(banco.cambios(), {})

    def test_leer_otra_version_se_rechaza(self):
        banco = _agente_pr().Banco.nuevo(REPO, "v2")
        self.assertTrue(banco.leer_archivo("v1/src/Contratos/Renovaciones.cs").startswith("rechazado"))
        self.assertFalse([r for r in banco.listar_archivos() if r.startswith("v1/")])
        self.assertIn("v2/src/Contratos/Renovaciones.cs", banco.listar_archivos())
        self.assertEqual([h.__name__ for h in banco.herramientas()],
                         ["listar_archivos", "leer_archivo", "escribir_archivo", "correr_pruebas"])

    def test_en_tests_solo_archivos_nuevos(self):
        banco = _agente_pr().Banco.nuevo(REPO, "v3")
        self.assertTrue(banco.escribir_archivo("v3/tests/Contratos.Tests/RenovacionesTests.cs", "x").startswith("rechazado"))
        self.assertFalse(banco.escribir_archivo("v3/tests/Contratos.Tests/Ren001Tests.cs", "// nueva").startswith("rechazado"))
        self.assertEqual(banco.cambios(), {"v3/tests/Contratos.Tests/Ren001Tests.cs": "// nueva"})

    def test_escribir_reinicia_las_verificaciones(self):
        banco = _agente_pr().Banco.nuevo(REPO, "v3")
        banco.pruebas_ok = banco.contenedor_ok = True
        banco.escribir_archivo("Dockerfile", "FROM scratch\n")
        self.assertEqual((banco.pruebas_ok, banco.contenedor_ok), (False, False))

    def test_cuarta_vuelta_no_corre(self):
        banco = _agente_pr().Banco.nuevo(REPO, "v2")
        with tempfile.TemporaryDirectory() as tmp, \
                patch("assessment.agente_pr.collect", return_value=_evidencia(Path(tmp))) as collect:
            for _ in range(3):
                banco.correr_pruebas()
            self.assertEqual(banco.correr_pruebas(), "límite de 3 vueltas alcanzado")
        self.assertEqual((collect.call_count, banco.vueltas), (3, 3))

    def test_resumen_de_pruebas_recortado(self):
        banco = _agente_pr().Banco.nuevo(REPO, "v2")
        errores = "Assert.Empty() Failure: la bandeja trae un aviso. " * 250
        with tempfile.TemporaryDirectory() as tmp, \
                patch("assessment.agente_pr.collect", return_value=_evidencia(Path(tmp), errores, codigo=1)):
            resumen = banco.correr_pruebas()
        self.assertGreater(len(errores), 10_000)
        self.assertLessEqual(len(resumen), 4000)
        self.assertIn("Failed", resumen)
        self.assertIn("REN-001", resumen)
        self.assertFalse(banco.pruebas_ok)

    def test_exito_v3_exige_contenedor_y_comentario(self):
        ap = _agente_pr()
        banco = ap.Banco.nuevo(REPO, "v3", issues={20: "SEC-DOCKER-001", 23: "SEC-CI-001"})
        banco.escribir_archivo("Dockerfile", (REPO / "Dockerfile").read_text(encoding="utf-8") + "USER $APP_UID\n")
        banco.pruebas_ok = True
        with patch.object(ap.Banco, "reescanear", return_value=[]):
            self.assertFalse(banco.exito)
            with patch("assessment.agente_pr._probar_imagen", return_value=None):
                self.assertIn("v1, v2 y v3", banco.probar_contenedor())
            self.assertFalse(banco.exito)
            self.assertTrue(banco.comentar_issue(99, "x").startswith("rechazado"))
            banco.comentar_issue(23, "Los permisos raíz del workflow los cambia una persona.")
            self.assertTrue(banco.exito)
        self.assertEqual(banco.comentarios, {23: "Los permisos raíz del workflow los cambia una persona."})

    def test_el_contenedor_se_borra_aunque_falle(self):
        ap = _agente_pr()
        llamadas = []

        def docker(args, **kwargs):
            llamadas.append(args)
            return subprocess.CompletedProcess(args, 0, stdout="cid\n", stderr="")

        with patch("assessment.agente_pr.subprocess.run", side_effect=docker), \
                patch("assessment.agente_pr._probar_api", side_effect=RuntimeError("caído")):
            with self.assertRaises(RuntimeError):
                ap._probar_imagen(REPO, "v3")
        self.assertEqual(llamadas[-1][:3], ["docker", "rm", "-f"])


class BucleDelAgente(unittest.TestCase):
    def test_sin_exito_en_tres_intentos_no_hay_informe(self):
        ap = _agente_pr()
        bancos = []

        def nuevo():
            bancos.append(ap.Banco.nuevo(REPO, "v2"))
            return bancos[-1]

        async def agente(banco):
            return "sin arreglo", 10, 5

        with self.assertRaises(ap.AgenteSinExito) as error:
            asyncio.run(ap.trabajar(nuevo, agente))
        self.assertEqual((error.exception.intentos, len(bancos)), (3, 3))

    def test_el_banco_verifica_el_ultimo_estado_aunque_el_modelo_no_corra_las_pruebas(self):
        # Ensayo 5: el agente de v3 corrió las pruebas, cambió Program.cs después y terminó; el intento contó como fallido.
        ap = _agente_pr()
        arreglo = (REPO / "v1/src/Contratos/Renovaciones.cs").read_text(encoding="utf-8")

        async def agente(banco):
            banco.escribir_archivo("v2/src/Contratos/Renovaciones.cs", arreglo)
            return "arreglado sin correr las pruebas", 0, 0

        informe = asyncio.run(ap.trabajar(lambda: ap.Banco.nuevo(REPO, "v2"), agente))
        self.assertEqual((informe.intentos, list(informe.archivos)), (1, ["v2/src/Contratos/Renovaciones.cs"]))
        self.assertEqual(informe.vueltas, 1)  # el PR cuenta también la corrida del banco: no dice «0 vueltas»

    def test_exito_al_segundo_intento(self):
        ap = _agente_pr()
        verdes = iter([False, True])

        async def agente(banco):
            banco.escribir_archivo("v2/src/Contratos/Renovaciones.cs", "// arreglo")
            banco.pruebas_ok = next(verdes)
            banco.ultimas_pruebas = "corridas por el agente sobre este estado"  # lo que deja correr_pruebas
            return "arreglado", 100, 40

        relojes = iter([0.0, 12.5])
        informe = asyncio.run(ap.trabajar(lambda: ap.Banco.nuevo(REPO, "v2"), agente, reloj=lambda: next(relojes)))
        self.assertEqual((informe.intentos, informe.tokens_entrada, informe.tokens_salida), (2, 200, 80))
        self.assertEqual((informe.archivos, informe.duracion_s), ({"v2/src/Contratos/Renovaciones.cs": "// arreglo"}, 12.5))

    def test_cada_intento_parte_de_una_copia_limpia(self):
        ap = _agente_pr()
        vistos = []

        async def agente(banco):
            vistos.append((banco.raiz / "v2/src/Contratos/Nuevo.cs").exists())
            banco.escribir_archivo("v2/src/Contratos/Nuevo.cs", "// del intento")
            return "", 0, 0

        with self.assertRaises(ap.AgenteSinExito):
            asyncio.run(ap.trabajar(lambda: ap.Banco.nuevo(REPO, "v2"), agente))
        self.assertEqual(vistos, [False, False, False])

    def test_resueltos_son_los_que_ya_no_se_detectan(self):
        ap = _agente_pr()

        async def agente(banco):
            return "", 0, 0

        with patch.object(ap.Banco, "exito", new_callable=PropertyMock, return_value=True), \
                patch.object(ap.Banco, "pendientes", return_value={"SEC-CI-001"}):
            informe = asyncio.run(ap.trabajar(
                lambda: ap.Banco.nuevo(REPO, "v3", issues={20: "SEC-DOCKER-001", 23: "SEC-CI-001", 21: "REN-001"}), agente))
        self.assertEqual(informe.resueltos, [20, 21])


APP = "nextgen-agente[bot]"
RAMA_V2 = "agente/v2-toma-20261128-153000"
RAMA_V3 = "agente/v3-toma-20261128-153000"
CIERRE = re.compile(r"\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\s+#\d+", re.I)  # palabras con que GitHub cierra issues


class GitHubFalso:
    """Registra cada llamada y responde según (método, fragmento de la URL), en el orden dado."""

    def __init__(self, respuestas=None):
        self.respuestas = respuestas or {}
        self.llamadas: list[tuple[str, str, object]] = []

    def __call__(self, method, url, headers, body=None, timeout=15):
        self.llamadas.append((method, url, body))
        for (metodo, fragmento), respuesta in self.respuestas.items():
            if metodo == method and fragmento in url:
                if isinstance(respuesta, Exception):
                    raise respuesta
                return respuesta
        return {}

    def posts(self, fragmento=""):
        return [(url, body) for metodo, url, body in self.llamadas if metodo == "POST" and fragmento in url]


class ConDirectorio(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def error_http(self, codigo):
        error = urllib.error.HTTPError("https://api.github.com", codigo, "error", {}, None)
        self.addCleanup(error.close)
        return error


class LoteDelAgente(ConDirectorio):
    def setUp(self):
        super().setUp()
        self.salida = self.dir / "github_output"
        self.salida.write_text("", encoding="utf-8")

    def correr_lote(self, gh, **entorno):
        base = {"GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "t", "AGENTE_APP_LOGIN": APP, "GITHUB_EVENT_NAME": "workflow_dispatch",
                "ENTRADA_VERSION": "v2", "ENTRADA_TAREA": "41", "ENTRADA_BASE": TOMA, "GITHUB_OUTPUT": str(self.salida)}
        with patch.dict(os.environ, {**base, **entorno}), patch("assessment.agente_pr._http_json", side_effect=gh):
            return _agente_pr().main(["lote", "--lote", str(self.dir / "lote.json")])

    def evento(self, remitente=APP, autor=APP, etiqueta="agente:remediar", cuerpo=""):
        ruta = self.dir / "evento.json"
        ruta.write_text(json.dumps({"sender": {"login": remitente}, "label": {"name": etiqueta},
                                    "issue": {"number": 20, "user": {"login": autor}, "body": cuerpo}}), encoding="utf-8")
        return {"GITHUB_EVENT_NAME": "issues", "GITHUB_EVENT_PATH": str(ruta), "ENTRADA_VERSION": "", "ENTRADA_TAREA": "",
                "ENTRADA_BASE": ""}

    def test_el_lote_lo_toma_una_sola_corrida(self):
        ap = _agente_pr()
        primera = GitHubFalso({("POST", "/git/refs"): {}})
        with patch("assessment.agente_pr._http_json", side_effect=primera):
            self.assertTrue(ap.tomar_lote("o/r", "t", RAMA_V2, "abc"))
        self.assertEqual(primera.posts(), [("https://api.github.com/repos/o/r/git/refs", {"ref": f"refs/heads/{RAMA_V2}", "sha": "abc"})])
        segunda = GitHubFalso({("GET", "/git/ref/heads/"): {"object": {"sha": "abc"}}, ("POST", "/git/refs"): self.error_http(422)})
        self.assertEqual(self.correr_lote(segunda), 0)
        self.assertIn("tomado=false", self.salida.read_text(encoding="utf-8"))

    def test_el_lote_de_v2_queda_escrito(self):
        gh = GitHubFalso({("GET", "/git/ref/heads/"): {"object": {"sha": "abc"}}, ("POST", "/git/refs"): {}})
        self.assertEqual(self.correr_lote(gh), 0)
        self.assertEqual(json.loads((self.dir / "lote.json").read_text(encoding="utf-8")),
                         {"version": "v2", "tarea": 41, "toma": TOMA, "rama": RAMA_V2, "sha_base": "abc", "issues": []})
        self.assertEqual(self.salida.read_text(encoding="utf-8").split(), ["tomado=true", "sha_base=abc"])

    def test_base_fuera_de_una_toma_se_rechaza(self):
        gh = GitHubFalso()
        self.assertEqual(self.correr_lote(gh, ENTRADA_BASE="main"), 1)
        self.assertEqual(gh.posts(), [])

    def test_issue_de_otro_autor_se_ignora(self):
        hc = _hallazgos_ci()
        marca = hc.marca({"huella": hc.huella("v3", "SEC-K8S-001"), "toma": TOMA, "tarea": 41, "version": "v3", "id": "SEC-K8S-001"})
        issues = [{"number": 21, "title": "[v3] B", "body": marca, "user": {"login": "otro"}},
                  {"number": 20, "title": "[v3] A", "body": marca, "user": {"login": APP}}]
        with patch("assessment.agente_pr._http_json", side_effect=GitHubFalso({("GET", "/issues?"): issues})):
            lote = _agente_pr().issues_del_lote("o/r", "t", TOMA, APP)
        self.assertEqual(lote, [{"numero": 20, "id": "SEC-K8S-001", "titulo": "[v3] A", "cuerpo": marca}])

    def test_evento_de_un_tercero_no_arranca(self):
        gh = GitHubFalso()
        self.assertEqual(self.correr_lote(gh, **self.evento(remitente="intruso")), 0)
        self.assertEqual(self.correr_lote(gh, **self.evento(etiqueta="requiere-persona")), 0)
        self.assertEqual(gh.llamadas, [])

    def test_evento_de_la_app_toma_el_lote_de_v3(self):
        hc = _hallazgos_ci()
        marca = hc.marca({"huella": hc.huella("v3", "SEC-K8S-001"), "toma": TOMA, "tarea": 41, "version": "v3", "id": "SEC-K8S-001"})
        issues = [{"number": 20, "title": "[v3] A", "body": marca, "user": {"login": APP}}]
        gh = GitHubFalso({("GET", "/git/ref/heads/"): {"object": {"sha": "abc"}}, ("POST", "/git/refs"): {},
                          ("GET", "/issues?"): issues})
        self.assertEqual(self.correr_lote(gh, **self.evento(cuerpo=marca)), 0)
        lote = json.loads((self.dir / "lote.json").read_text(encoding="utf-8"))
        self.assertEqual((lote["version"], lote["tarea"], lote["rama"], [i["numero"] for i in lote["issues"]]),
                         ("v3", 41, RAMA_V3, [20]))


SHA_BASE = "a" * 40
LOTE_V3 = {"version": "v3", "tarea": 41, "toma": TOMA, "rama": RAMA_V3, "sha_base": SHA_BASE,
           "issues": [{"numero": 20, "id": "SEC-DOCKER-001", "titulo": "[v3] Docker", "cuerpo": ""},
                      {"numero": 23, "id": "SEC-CI-001", "titulo": "[v3] Permisos", "cuerpo": ""}]}


class PublicarDelAgente(ConDirectorio):
    def setUp(self):
        super().setUp()
        (self.dir / "lote.json").write_text(json.dumps(LOTE_V3), encoding="utf-8")
        (self.dir / "resultado").mkdir()

    def informe(self, archivos, comentarios=None):
        datos = {"version": "v3", "intentos": 1, "vueltas": 2, "tokens_entrada": 1000, "tokens_salida": 200, "duracion_s": 300.0,
                 "resumen": "Agregué USER.", "archivos": archivos, "comentarios": comentarios or {}, "resueltos": [20]}
        (self.dir / "resultado" / "informe.json").write_text(json.dumps(datos), encoding="utf-8")

    def github(self):
        return GitHubFalso({
            ("GET", "/git/trees/"): {"tree": [{"path": "v3/tests/Contratos.Tests/RenovacionesTests.cs", "type": "blob"},
                                             {"path": "Dockerfile", "type": "blob"}], "truncated": False},
            ("GET", "/git/commits/"): {"tree": {"sha": "t0"}},
            ("POST", "/git/trees"): {"sha": "t1"},
            ("POST", "/git/commits"): {"sha": "c1"},
            ("POST", "/pulls"): {"number": 30, "html_url": "https://github.com/o/r/pull/30"},
        })

    def correr(self, gh):
        entorno = {"GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "t", "GITHUB_RUN_ID": "7", "GITHUB_SERVER_URL": "https://github.com",
                   "AZURE_OPENAI_CHAT_COMPLETION_MODEL": "gpt-4.1-mini-1"}
        with patch.dict(os.environ, entorno), patch("assessment.agente_pr._http_json", side_effect=gh):
            return _agente_pr().main(["publicar", "--lote", str(self.dir / "lote.json"), "--resultado", str(self.dir / "resultado")])

    def test_publicar_exige_un_sha_de_base_completo(self):
        # El lote llega como artefacto: su SHA va a URLs de la API y no puede traer «../».
        self.informe({"Dockerfile": "FROM x\nUSER app\n"})
        for malo in ("../../issues", "abc", None):
            (self.dir / "lote.json").write_text(json.dumps({**LOTE_V3, "sha_base": malo}), encoding="utf-8")
            gh = self.github()
            with redirect_stdout(io.StringIO()):
                self.assertEqual(self.correr(gh), 1, malo)
            self.assertEqual(gh.llamadas, [], malo)

    def test_publicar_revalida_el_alcance(self):
        for archivos in ({".github/workflows/x.yml": "on: push"}, {"v3/tests/Contratos.Tests/RenovacionesTests.cs": "x"},
                         {"v3/tests/Contratos.Tests/./RenovacionesTests.cs": "x"}, {}):
            gh = self.github()
            self.informe(archivos)
            self.assertEqual(self.correr(gh), 1, archivos)
            self.assertEqual(gh.posts("/git/trees"), [])

    def test_comentarios_y_etiqueta_solo_al_publicar(self):
        gh = self.github()
        self.informe({"Dockerfile": "FROM x\nUSER $APP_UID\n"}, {"23": "Mover los permisos de escritura a cada job."})
        self.assertEqual(self.correr(gh), 0)
        arbol = gh.posts("/git/trees")[0][1]
        self.assertEqual((arbol["base_tree"], [e["path"] for e in arbol["tree"]]), ("t0", ["Dockerfile"]))
        commit = gh.posts("/git/commits")[0][1]
        self.assertEqual((commit["tree"], commit["parents"], "author" in commit, "committer" in commit), ("t1", [SHA_BASE], False, False))
        self.assertIn(("PATCH", f"https://api.github.com/repos/o/r/git/refs/heads/{RAMA_V3}", {"sha": "c1", "force": False}),
                      gh.llamadas)
        pr = gh.posts("/pulls")[0][1]
        self.assertEqual((pr["head"], pr["base"]), (RAMA_V3, TOMA))
        self.assertIn("AB#41", pr["title"])
        [(_, comentario)] = gh.posts("/issues/23/comments")
        self.assertIn("Mover los permisos de escritura a cada job.", comentario["body"])
        self.assertEqual(gh.posts("/issues/23/labels"), [("https://api.github.com/repos/o/r/issues/23/labels",
                                                          {"labels": ["requiere-persona"]})])

    def test_publicar_descarta_comentarios_fuera_del_lote(self):
        gh = self.github()
        self.informe({"Dockerfile": "FROM x\n"}, {"999": "spam", "23": "Sugerencia."})
        self.assertEqual(self.correr(gh), 0)
        self.assertEqual(gh.posts("/issues/999/"), [])
        self.assertEqual(len(gh.posts("/issues/23/comments")), 1)


class TrabajoDelAgente(ConDirectorio):
    def lote(self):
        ruta = self.dir / "lote.json"
        ruta.write_text(json.dumps({"version": "v2", "tarea": 41, "toma": TOMA, "rama": RAMA_V2, "sha_base": "abc", "issues": []}),
                        encoding="utf-8")
        return ruta

    def test_sin_exito_no_hay_pr(self):
        ap = _agente_pr()

        async def sin_exito(*args, **kwargs):
            raise ap.AgenteSinExito(3)

        with patch("assessment.agente_pr.trabajar", side_effect=sin_exito), \
                patch("assessment.agente_pr.cliente_modelo", return_value=object()):
            self.assertEqual(ap.main(["trabajar", "--lote", str(self.lote()), "--salida", str(self.dir / "resultado")]), 1)
        self.assertFalse((self.dir / "resultado" / "informe.json").exists())

    def test_con_exito_queda_el_informe(self):
        ap = _agente_pr()
        informe = ap.Informe(version="v2", intentos=1, vueltas=2, tokens_entrada=10, tokens_salida=5, duracion_s=9.0,
                             resumen="Excluí los cancelados.", archivos={"v2/src/Contratos/Renovaciones.cs": "x"}, comentarios={},
                             resueltos=[])

        async def con_exito(*args, **kwargs):
            return informe

        with patch("assessment.agente_pr.trabajar", side_effect=con_exito), \
                patch("assessment.agente_pr.cliente_modelo", return_value=object()):
            self.assertEqual(ap.main(["trabajar", "--lote", str(self.lote()), "--salida", str(self.dir / "resultado")]), 0)
        datos = json.loads((self.dir / "resultado" / "informe.json").read_text(encoding="utf-8"))
        self.assertEqual((datos["archivos"], datos["vueltas"]), ({"v2/src/Contratos/Renovaciones.cs": "x"}, 2))

    def test_correr_con_maf_pasa_las_herramientas_del_banco_y_suma_tokens(self):
        ap = _agente_pr()
        banco = ap.Banco.nuevo(REPO, "v2")
        recibido = {}

        class Agente:
            def create_session(self):
                return "sesión"

            async def run(self, mensaje, session=None):
                herramientas = {h.__name__: h for h in recibido["tools"]}
                herramientas["escribir_archivo"]("v2/src/Contratos/Nuevo.cs", "// x")
                herramientas["correr_pruebas"]()
                return SimpleNamespace(text="listo", usage_details={"input_token_count": 100, "output_token_count": 20})

        class Cliente:
            def as_agent(self, **kwargs):
                recibido.update(kwargs)
                return Agente()

        with patch("assessment.agente_pr.collect", return_value=_evidencia(self.dir)), \
                patch.object(ap.Banco, "faltantes", return_value=[]):
            resultado = asyncio.run(ap.correr_con_maf(banco, Cliente(), "Arreglá v2."))
        self.assertEqual(resultado, ("listo", 100, 20))
        self.assertEqual((recibido["tools"], recibido["name"]), (banco.herramientas(), "Agente Ingeniero C# y GitOps"))
        self.assertEqual((banco.vueltas, list(banco.cambios())), (1, ["v2/src/Contratos/Nuevo.cs"]))

    def test_correr_con_maf_insiste_en_la_misma_sesion_con_lo_que_falta(self):
        # Ensayo 5: cada intento de v3 terminaba con algo pendiente y el siguiente empezaba de cero. Ahora el modelo
        # recibe lo que falta en la misma conversación.
        ap = _agente_pr()
        banco = ap.Banco.nuevo(REPO, "v2")
        arreglo = (REPO / "v1/src/Contratos/Renovaciones.cs").read_text(encoding="utf-8")
        turnos = [lambda: "miré el código", lambda: banco.escribir_archivo("v2/src/Contratos/Renovaciones.cs", arreglo) and "arreglado"]
        recibidos = []

        class Agente:
            def create_session(self):
                return object()

            async def run(self, mensaje, session=None):
                recibidos.append((mensaje, session))
                texto = turnos[len(recibidos) - 1]()
                return SimpleNamespace(text=texto, usage_details={"input_token_count": 10, "output_token_count": 5})

        class Cliente:
            def as_agent(self, **kwargs):
                return Agente()

        resultado = asyncio.run(ap.correr_con_maf(banco, Cliente(), "Arreglá v2."))
        self.assertEqual(resultado, ("arreglado", 20, 10))  # el resumen es el del último turno
        self.assertEqual(len(recibidos), 2)
        self.assertIs(recibidos[0][1], recibidos[1][1])
        self.assertIn("VERIFICADO", recibidos[1][0])
        self.assertTrue(banco.exito)

    def test_correr_con_maf_insiste_a_lo_sumo_dos_veces(self):
        ap = _agente_pr()
        llamadas = []

        class Agente:
            def create_session(self):
                return None

            async def run(self, mensaje, session=None):
                llamadas.append(mensaje)
                return SimpleNamespace(text="nada", usage_details={})

        class Cliente:
            def as_agent(self, **kwargs):
                return Agente()

        asyncio.run(ap.correr_con_maf(ap.Banco.nuevo(REPO, "v2"), Cliente(), "Arreglá v2."))
        self.assertEqual(len(llamadas), 1 + ap.MAX_SEGUIMIENTOS)

    def test_faltantes_de_v3_dicen_que_corregir(self):
        banco = _agente_pr().Banco.nuevo(REPO, "v3", issues={20: "SEC-WEB-001", 23: "SEC-CI-001"})
        faltan = "\n".join(banco.faltantes())
        for pieza in ("VERIFICADO", "SEC-WEB-001: ", "Referrer-Policy", "#23"):
            self.assertIn(pieza, faltan)
        self.assertFalse(banco.exito)

    def test_cliente_modelo_limita_las_llamadas_a_herramientas(self):
        entorno = {"AZURE_OPENAI_ENDPOINT": "https://ejemplo.openai.azure.com", "AZURE_OPENAI_CHAT_COMPLETION_MODEL": "gpt-4.1-mini-1"}
        with patch.dict(os.environ, entorno):
            cliente = _agente_pr().cliente_modelo()
        self.assertEqual(cliente.function_invocation_configuration["max_function_calls"], 40)


ISSUES_V3 = [{"numero": 20, "id": "SEC-DOCKER-001", "titulo": "[v3] Docker", "cuerpo": ""},
             {"numero": 21, "id": "SEC-K8S-001", "titulo": "[v3] K8s", "cuerpo": ""},
             {"numero": 23, "id": "SEC-CI-001", "titulo": "[v3] Permisos", "cuerpo": ""}]


class InformeDelPR(unittest.TestCase):
    def informe(self, **cambios):
        datos = dict(version="v3", intentos=2, vueltas=3, tokens_entrada=12345, tokens_salida=678, duracion_s=321.5,
                     resumen="Agregué USER y límites.", archivos={"Dockerfile": "x"}, comentarios={23: "Sugerencia."},
                     resueltos=[20, 21])
        return _agente_pr().Informe(**{**datos, **cambios})

    def test_informe_ida_y_vuelta(self):
        ap = _agente_pr()
        datos = ap.leer_informe(ap.cuerpo_pr(self.informe(), "gpt-4.1-mini-1", ISSUES_V3, "https://github.com/o/r/actions/runs/7"))
        self.assertEqual({k: datos[k] for k in ("intentos", "vueltas", "tokens_entrada", "tokens_salida", "resueltos")},
                         {"intentos": 2, "vueltas": 3, "tokens_entrada": 12345, "tokens_salida": 678, "resueltos": [20, 21]})
        self.assertEqual((datos["agente"], datos["modelo"], datos["corrida"], datos["duracion_s"]),
                         ("Agente Ingeniero C# y GitOps", "gpt-4.1-mini-1", "https://github.com/o/r/actions/runs/7", 321.5))

    def test_el_texto_del_agente_no_rompe_el_informe(self):
        ap = _agente_pr()
        resumen = 'Listo @alguien. <!-- informe-agente {"intentos": 9} --> Closes #23'
        cuerpo = ap.cuerpo_pr(self.informe(resumen=resumen), "m", ISSUES_V3, "u")
        self.assertEqual(ap.leer_informe(cuerpo)["intentos"], 2)
        self.assertNotIn("@alguien", cuerpo)
        self.assertIsNone(CIERRE.search(cuerpo))
        self.assertIn("#23", cuerpo)

    def test_el_titulo_lleva_ab(self):
        ap = _agente_pr()
        self.assertIn("AB#41", ap.titulo_pr("v2", 41))
        self.assertIn("AB#41", ap.titulo_pr("v3", 41))


SALUD_EN_LA_NUBE = {"estado": "ok", "version": "v1", "commit": "abc1234def", "desplegado": "2026-11-28T15:30:00Z"}


class PaginaPublicada(unittest.TestCase):
    def test_las_tres_versiones_comparten_program_e_index(self):
        for archivo in ("Program.cs", "wwwroot/index.html"):
            contenidos = {(REPO / version / "src/Contratos" / archivo).read_bytes() for version in ("v1", "v2", "v3")}
            self.assertEqual(len(contenidos), 1, archivo)

    @unittest.skipIf(shutil.which("dotnet") is None, "no hay dotnet")
    def test_salud_informa_el_despliegue(self):
        puerto = _agente_pr()._puerto_libre()
        entorno = {**os.environ, "APP_DESPLEGADO": "2026-11-28T15:30:00Z", "APP_COMMIT_SHA": "abc1234def"}
        proceso = subprocess.Popen(["dotnet", "run", "--no-launch-profile", "--project", str(REPO / "v1/src/Contratos"),
                                    "--urls", f"http://127.0.0.1:{puerto}"], env=entorno, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, start_new_session=True)

        def parar():
            try:
                os.killpg(proceso.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            proceso.wait(30)

        self.addCleanup(parar)
        salud, limite = None, time.monotonic() + 120
        while salud is None and time.monotonic() < limite:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{puerto}/api/salud", timeout=2) as respuesta:
                    salud = json.load(respuesta)
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                time.sleep(1)
        self.assertIsNotNone(salud, "la app no respondió en 120 s")
        self.assertEqual((salud["desplegado"], salud["commit"]), ("2026-11-28T15:30:00Z", "abc1234def"))

    @unittest.skipIf(sync_playwright is None, "Playwright no está instalado")
    def test_en_la_nube_no_hay_enlaces_a_la_consola(self):
        html = (REPO / "v1/src/Contratos/wwwroot/index.html").read_text(encoding="utf-8")

        def servir(route):
            ruta = urlsplit(route.request.url).path
            if ruta == "/":
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
            elif ruta == "/api/salud":
                route.fulfill(status=200, content_type="application/json", body=json.dumps(SALUD_EN_LA_NUBE))
            elif ruta == "/api/contratos":
                route.fulfill(status=200, content_type="application/json", body=json.dumps({"contratos": [], "avisos": []}))
            else:
                route.fulfill(status=404, body="")

        listo = "document.getElementById('instancia-chip').textContent.startsWith('Instancia')"
        with sync_playwright() as pw:
            navegador = pw.chromium.launch(channel="chrome", headless=True)
            try:
                pagina = navegador.new_page(locale="es-AR", timezone_id="America/Argentina/Buenos_Aires")
                for base in ("https://ca-appcontratos.example", "http://127.0.0.1:5999"):
                    pagina.route(f"{base}/**", servir)
                pagina.goto("https://ca-appcontratos.example/")
                pagina.wait_for_function(listo)
                self.assertEqual(pagina.locator("#instancia-chip").text_content(), "Instancia · V1 · abc1234 · desplegado 12:30")
                self.assertTrue(pagina.locator("#volver-evaluador").is_hidden())
                self.assertTrue(pagina.locator("#reevaluar-link").is_hidden())
                pagina.goto("http://127.0.0.1:5999/")
                pagina.wait_for_function(listo)
                self.assertTrue(pagina.locator("#volver-evaluador").is_visible())
                self.assertTrue(pagina.locator("#reevaluar-link").is_visible())
            finally:
                navegador.close()


FQDN = "ca-appcontratos.salmonglacier-8930e016.westus3.azurecontainerapps.io"


def _flujo(nombre: str) -> dict:
    return yaml.safe_load((REPO / ".github/workflows" / nombre).read_text(encoding="utf-8"))


def _pasos(job: dict, prefijo: str) -> list[dict]:
    return [paso for paso in job.get("steps", []) if paso.get("uses", "").startswith(prefijo)]


def _script(job: dict) -> str:
    return "\n".join(paso.get("run", "") for paso in job.get("steps", []))


class Workflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ci, cls.agente, cls.alcance = (_flujo(n) for n in ("devsecops.yml", "agente.yml", "alcance.yml"))

    def vigilados(self):
        return ([self.ci["jobs"][j] for j in ("compuerta-evidencia", "publicar-imagen", "firmar-imagen", "desplegar", "registrar-hallazgos")]
                + [self.agente["jobs"][j] for j in ("lote", "agente", "publicar")] + [self.alcance["jobs"]["alcance"]])

    def test_devsecops_conserva_permisos_raiz_sembrados(self):
        from assessment.vulnerabilities import scan_vulnerabilities
        self.assertEqual(self.ci["permissions"], {"contents": "read", "packages": "write", "security-events": "write", "actions": "read"})
        estados = {h["id"]: h["estado"] for h in scan_vulnerabilities(REPO, "v3", con_trivy=False)["hallazgos"]}
        self.assertEqual(estados["SEC-CI-001"], "abierta")

    def test_tomas_disparan_el_ci(self):
        for evento in ("push", "pull_request"):
            self.assertLessEqual({"main", "demo/toma-*"}, set(self.ci[True][evento]["branches"]), evento)
        entradas = self.ci[True]["workflow_dispatch"]["inputs"]
        self.assertEqual((entradas["desplegar"]["type"], entradas["desplegar"]["default"]), ("boolean", False))
        self.assertEqual((entradas["tarea_boards"]["type"], entradas["tarea_boards"]["default"]), ("string", ""))

    def test_crear_una_rama_no_corre_jobs(self):
        for job in ("pruebas-xunit", "codeql", "trivy"):
            self.assertIn("!github.event.created", self.ci["jobs"][job]["if"], job)

    def test_pruebas_xunit_con_permisos_propios(self):
        job = self.ci["jobs"]["pruebas-xunit"]
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertEqual(_pasos(job, "actions/checkout")[0]["with"]["fetch-depth"], 0)

    def test_codeql_no_corre_en_despachos_fuera_de_main(self):
        condicion = self.ci["jobs"]["codeql"]["if"]
        self.assertIn("github.event_name == 'workflow_dispatch'", condicion)
        self.assertIn("github.ref != 'refs/heads/main'", condicion)

    def test_publicar_imagen_solo_desde_main(self):
        job = self.ci["jobs"]["publicar-imagen"]
        self.assertIn("github.ref == 'refs/heads/main'", job["if"])
        self.assertIn("github.event_name != 'pull_request'", job["if"])
        self.assertIn("imagen", job["outputs"])
        self.assertLessEqual({"imagen", "nombre", "digest"}, set(job["outputs"]))
        for salida in ('nombre=${IMAGEN%@*}', 'digest=${IMAGEN#*@}'):
            self.assertIn(salida, _script(job))
        self.assertIn("RepoDigests", _script(job))
        self.assertIn('>> "$GITHUB_OUTPUT"', _script(job))

    def test_firmar_imagen_solo_al_desplegar(self):
        job = self.ci["jobs"]["firmar-imagen"]
        self.assertEqual(job["name"], "Firmar la procedencia (Sigstore)")
        self.assertEqual(job["needs"], ["publicar-imagen"])
        self.assertEqual(job["if"], self.ci["jobs"]["desplegar"]["if"])
        self.assertEqual(job["permissions"], {"contents": "read", "id-token": "write", "attestations": "write"})
        atestar = _pasos(job, "actions/attest@")
        self.assertEqual([p["uses"] for p in atestar], ["actions/attest@v4"])
        # Sin push-to-registry: los registros de almacenamiento solo existen en repos de organizaciones.
        self.assertEqual(atestar[0]["with"], {"subject-name": "${{ needs.publicar-imagen.outputs.nombre }}",
                                              "subject-digest": "${{ needs.publicar-imagen.outputs.digest }}"})

    def test_compuerta_solo_al_despachar(self):
        job = self.ci["jobs"]["compuerta-evidencia"]
        self.assertEqual(job["name"], "Compuerta de evidencia (${{ inputs.app_version || 'v1' }})")
        # Ni en push ni en PR: la corrida verde de main y ci-del-merge quedan como estaban.
        self.assertEqual(job["if"], "github.event_name == 'workflow_dispatch'")
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertNotIn("needs", job)
        paso = next(p for p in job["steps"] if p.get("name") == "Aplicar la política")
        self.assertEqual(paso["run"].strip(), 'python3 -m assessment.compuerta "$VERSION" evidencia-compuerta')
        self.assertEqual(paso["env"], {"VERSION": "${{ inputs.app_version || 'v1' }}"})

    def test_desplegar_espera_a_los_analisis_de_seguridad(self):
        # En el ensayo 2 se pidió aprobar con CodeQL C# todavía corriendo, y la narración dice «…y al final, el
        # despliegue». Esperar ordena, no bloquea: CodeQL termina en verde aunque haya alertas.
        self.assertLessEqual({"codeql", "trivy"}, set(self.ci["jobs"]["desplegar"]["needs"]))

    def test_desplegar_por_digest_con_aprobacion(self):
        job = self.ci["jobs"]["desplegar"]
        self.assertEqual(job["name"], "Desplegar v1 en Azure Container Apps")
        self.assertEqual(job["environment"], {"name": "produccion", "url": f"https://{FQDN}"})
        self.assertEqual(job["permissions"], {"id-token": "write", "contents": "read", "attestations": "read"})
        self.assertLessEqual({"publicar-imagen", "compuerta-evidencia", "firmar-imagen"}, set(job["needs"]))
        verificar = job["steps"][0]  # antes de entrar a Azure
        self.assertEqual(verificar["name"], "Verificar la procedencia de la imagen")
        for parte in ('gh attestation verify "oci://$IMAGEN"', '--signer-workflow "$GITHUB_REPOSITORY/.github/workflows/devsecops.yml"',
                      '--source-digest "$GITHUB_SHA"'):
            self.assertIn(parte, verificar["run"])
        self.assertEqual(verificar["env"]["IMAGEN"], "${{ needs.publicar-imagen.outputs.imagen }}")
        self.assertTrue(job["steps"][1]["uses"].startswith("azure/login@"))
        self.assertIn("inputs.app_version == 'v1'", job["if"])
        self.assertIn("inputs.desplegar", job["if"])
        self.assertTrue(any((paso.get("env") or {}).get("IMAGEN") == "${{ needs.publicar-imagen.outputs.imagen }}"
                            for paso in job["steps"]))
        script = _script(job)
        self.assertIn('--image "$IMAGEN"', script)
        for variable in ("APP_VERSION=v1", 'APP_COMMIT_SHA="$GITHUB_SHA"', "APP_DESPLEGADO="):
            self.assertIn(variable, script)
        self.assertNotIn(":latest", script)
        self.assertIn("--query properties.latestRevisionName", script)  # la salida cruda trae la cadena de App Insights
        self.assertIn("/api/salud", script)

    def test_registrar_hallazgos_solo_v3_con_tarea_en_una_toma(self):
        job = self.ci["jobs"]["registrar-hallazgos"]
        self.assertEqual(job["name"], "Registrar hallazgos como issues")
        for parte in ("github.event_name == 'workflow_dispatch'", "inputs.app_version == 'v3'", "inputs.tarea_boards != ''",
                      "startsWith(github.ref_name, 'demo/toma-')"):
            self.assertIn(parte, job["if"])
        self.assertLessEqual({"pruebas-xunit", "trivy"}, set(job["needs"]))
        self.assertNotIn("compuerta-evidencia", job["needs"])  # con la compuerta de v3 en rojo, la toma se quedaría sin issues
        self.assertEqual([p["name"] for p in _pasos(job, "actions/create-github-app-token")], ["Crear el token de la App"])
        self.assertEqual(_pasos(job, "actions/download-artifact")[0]["with"]["name"], "trivy-sarif")
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertEqual(_pasos(self.ci["jobs"]["trivy"], "actions/upload-artifact")[0]["with"]["name"], "trivy-sarif")
        self.assertIn('--toma "$GITHUB_REF_NAME"', _script(job))

    def test_agente_en_tres_jobs(self):
        self.assertEqual(self.agente["permissions"], {"contents": "read"})
        self.assertEqual(set(self.agente[True]["workflow_dispatch"]["inputs"]), {"version", "tarea", "base"})
        self.assertEqual(self.agente[True]["issues"], {"types": ["labeled"]})
        lote, agente, publicar = (self.agente["jobs"][j] for j in ("lote", "agente", "publicar"))
        self.assertEqual((lote["name"], agente["name"], publicar["name"]),
                         ("Tomar el lote", "Agente Ingeniero C# y GitOps", "Publicar el PR del agente"))
        for parte in ("github.event.sender.login == vars.AGENTE_APP_LOGIN", "github.event.issue.user.login == vars.AGENTE_APP_LOGIN",
                      "github.event.label.name == 'agente:remediar'", "startsWith(inputs.base, 'demo/toma-')"):
            self.assertIn(parte, lote["if"])
        self.assertEqual(lote["permissions"], {"contents": "read"})
        self.assertEqual((agente["needs"], agente["if"]), ("lote", "needs.lote.outputs.tomado == 'true'"))
        self.assertEqual(agente["environment"], "agentes")
        self.assertEqual(agente["permissions"], {"id-token": "write", "contents": "read"})
        self.assertEqual(_pasos(agente, "actions/create-github-app-token"), [])
        checkout = _pasos(agente, "actions/checkout")[0]["with"]
        self.assertEqual((checkout["ref"], checkout["persist-credentials"]), ("${{ needs.lote.outputs.sha_base }}", False))
        self.assertIn("Trabajar en el lote", [paso.get("name") for paso in agente["steps"]])
        self.assertIn("agente", publicar["needs"])
        self.assertEqual(publicar["permissions"], {"contents": "read"})
        for job in (lote, publicar):
            self.assertEqual([p["name"] for p in _pasos(job, "actions/create-github-app-token")], ["Crear el token de la App"])

    def test_alcance_usa_el_codigo_de_la_base(self):
        self.assertEqual(self.alcance[True], {"pull_request": {"branches": ["demo/toma-*"]}})
        self.assertEqual(self.alcance["permissions"], {"contents": "read"})
        job = self.alcance["jobs"]["alcance"]
        self.assertEqual((job["name"], job["if"]), ("Alcance del agente", "startsWith(github.head_ref, 'agente/')"))
        checkout = _pasos(job, "actions/checkout")[0]["with"]
        self.assertEqual((checkout["ref"], checkout["fetch-depth"]), ("${{ github.event.pull_request.base.sha }}", 0))
        self.assertIn('python3 -m assessment.alcance --rama "$RAMA" --base "$BASE" --cabeza "$CABEZA"', _script(job))

    def test_scripts_sin_interpolar_valores_externos(self):
        for job in self.vigilados():
            for paso in job["steps"]:
                for prohibido in ("${{ inputs.", "${{ github.event.", "${{ needs.", "${{ steps."):
                    self.assertNotIn(prohibido, paso.get("run", ""), (job["name"], paso.get("name")))

    def test_acciones_de_terceros_por_sha(self):
        for job in self.vigilados():
            for paso in job["steps"]:
                uso = paso.get("uses", "")
                if uso and not uso.startswith("actions/"):
                    self.assertRegex(uso, r"@[0-9a-f]{40}$", (job["name"], uso))

    def test_dependencias_de_python_solo_ruedas_y_con_hash(self):
        # Sin setup.py al instalar y con versiones verificadas por hash (SonarCloud S8541 y S8544).
        pasos = [p for w in (self.ci, self.agente, self.alcance) for job in w["jobs"].values() for p in job.get("steps", [])
                 if "pip install" in p.get("run", "")]
        self.assertEqual(len(pasos), 4)
        for paso in pasos:
            self.assertEqual(paso["run"], "python -m pip install --only-binary :all: --require-hashes -r assessment/requirements-ci.txt")

    def test_el_lock_de_ci_fija_las_versiones_de_requirements(self):
        def fijadas(nombre):
            texto = (REPO / "assessment" / nombre).read_text(encoding="utf-8")
            return {re.sub(r"[-_.]+", "-", n).lower(): v
                    for n, v in re.findall(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\[[^\]]*\])?==([^\s;\\]+)", texto, re.M)}
        directas, lock = fijadas("requirements.txt"), fijadas("requirements-ci.txt")
        self.assertEqual({n: lock.get(n) for n in directas}, directas)
        self.assertGreaterEqual((REPO / "assessment/requirements-ci.txt").read_text(encoding="utf-8").count("--hash=sha256:"), len(lock))

    def test_registrar_hallazgos_lee_el_sarif_del_directorio(self):
        paso = next(p for p in self.ci["jobs"]["registrar-hallazgos"]["steps"] if "assessment.hallazgos_ci" in p.get("run", ""))
        self.assertNotIn("--sarif", paso["run"])

    def test_ningun_job_usa_cache(self):
        for flujo in (self.ci, self.agente, self.alcance):
            for job in flujo["jobs"].values():
                for paso in job.get("steps", []):
                    self.assertFalse(paso.get("uses", "").startswith("actions/cache"), paso)
                    self.assertFalse([clave for clave in (paso.get("with") or {}) if clave.startswith("cache")], paso)


if __name__ == "__main__":
    unittest.main()
