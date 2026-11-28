"""Pruebas de la demo agéntica: CI por rama, alcance, hallazgos, agente y workflows."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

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
            args = ["--base", "HEAD~1", "--cabeza", "HEAD", "--repo", tmp]
            self.assertEqual(alcance.main(["--rama", "agente/v2-toma-20261128-153000", *args]), 1)
            self.assertEqual(alcance.main(["--rama", "feat/otra", *args]), 0)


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


if __name__ == "__main__":
    unittest.main()
