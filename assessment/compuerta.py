"""Compuerta de evidencia: la versión que el pipeline va a desplegar tiene que salir VERIFICADO."""
import argparse
import os
from pathlib import Path

from .ci import EXPECTED, VERIFICADO, matches_expected
from .evidence import collect
from .policy import evaluate, source_tests


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", choices=EXPECTED)
    parser.add_argument("salida", type=Path)
    args = parser.parse_args(argv)
    evidence = collect(Path(args.version), args.salida)
    veredicto = evaluate(evidence, source_tests(evidence.sources))["veredicto"]
    pasa = matches_expected(evidence, args.version, VERIFICADO)  # el control del CI, sin el veredicto sembrado
    linea = f"Compuerta de evidencia ({args.version}): {veredicto}"
    desenlace = "Se puede desplegar." if pasa else "No puede desplegarse."
    print(f"::{'notice' if pasa else 'error'} title=Compuerta de evidencia::{linea}. {desenlace}")
    if resumen := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(resumen, "a", encoding="utf-8") as archivo:
            archivo.write(f"### {linea}\n\n{desenlace}\n")
    return 0 if pasa else 1


if __name__ == "__main__":
    raise SystemExit(main())
