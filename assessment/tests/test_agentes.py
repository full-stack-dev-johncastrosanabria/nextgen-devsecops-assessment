"""Pruebas de la demo agéntica: CI por rama, alcance, hallazgos, agente y workflows."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from assessment import ci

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


if __name__ == "__main__":
    unittest.main()
