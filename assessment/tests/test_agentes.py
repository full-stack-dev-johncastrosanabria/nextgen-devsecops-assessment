"""Pruebas de la demo agéntica: CI por rama, alcance, hallazgos, agente y workflows."""
from pathlib import Path
import subprocess
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
