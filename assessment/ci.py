"""Valida la evidencia esperada de cada versión de la demo en CI."""
import argparse
from collections import Counter
import os
from pathlib import Path
import subprocess

from .evidence import Evidence, collect
from .policy import evaluate, source_tests

EXPECTED = {
    "v1": ("VERIFICADO", 0, 4, 0),
    "v2": ("INCUMPLIDO", 1, 3, 1),
    "v3": ("EVIDENCIA_INSUFICIENTE", 0, 3, 0),
}
VERIFICADO = ("VERIFICADO", 0, 4, 0)


def esperado(version: str, rama_objetivo: str | None, cambio: bool) -> tuple[str, int, int, int]:
    """En una toma, la versión que cambió un agente debe quedar arreglada; lo demás conserva lo sembrado."""
    if cambio and (rama_objetivo or "").startswith("demo/toma-"):
        return VERIFICADO
    return EXPECTED[version]


def version_cambiada(repo: Path, version: str, base: str = "origin/main") -> bool:
    carpetas = {v: f"{v}/" for v in EXPECTED}  # la carpeta sale de una constante: lo que llega por argv no pasa a git
    if version not in carpetas:
        raise ValueError(f"versión desconocida: {version}")
    resultado = subprocess.run(["git", "-C", str(repo), "diff", "--quiet", base, "--", carpetas[version]],
                               capture_output=True, text=True)
    if resultado.returncode not in (0, 1):  # 128: la base no existe (checkout sin historia, por ejemplo)
        raise RuntimeError(f"git diff contra {base} falló: {resultado.stderr.strip()}")
    return resultado.returncode == 1


def rama_objetivo() -> str | None:
    """La rama base de un PR o, en push y workflow_dispatch, la rama de la corrida."""
    return os.environ.get("GITHUB_BASE_REF") or os.environ.get("GITHUB_REF_NAME") or None


def matches_expected(evidence: Evidence, version: str, expected: tuple | None = None) -> bool:
    verdict, exit_code, min_passed, failed = expected or EXPECTED[version]
    actual = evaluate(evidence, source_tests(evidence.sources))
    outcomes = Counter(row.outcome for row in evidence.results)
    print(f"{version} · {actual['veredicto']} · {dict(outcomes)} · {evidence.directory}")
    for diagnostic in evidence.diagnostics:
        print(f"{diagnostic['codigo']} · {diagnostic['detalle']}")
    return (
        not evidence.diagnostics
        and actual["veredicto"] == verdict
        and evidence.identity["codigo_dotnet"] == exit_code
        and outcomes["Passed"] >= min_passed
        and outcomes["Failed"] == failed
        and sum(outcomes.values()) == outcomes["Passed"] + outcomes["Failed"]
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", choices=EXPECTED)
    parser.add_argument("salida", type=Path)
    args = parser.parse_args()
    rama = rama_objetivo()
    cambio = (rama or "").startswith("demo/toma-") and version_cambiada(Path.cwd(), args.version)
    expected = esperado(args.version, rama, cambio)
    evidence = collect(Path(args.version), args.salida)
    if not matches_expected(evidence, args.version, expected):
        parser.exit(1, f"{args.version}: la evidencia xUnit difiere de la esperada ({expected[0]}) para la demo.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
