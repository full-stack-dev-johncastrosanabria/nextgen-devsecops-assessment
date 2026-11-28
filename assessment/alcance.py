"""Qué puede tocar cada agente y en qué ramas trabaja. Solo biblioteca estándar: el check de alcance no instala nada."""
import argparse
from pathlib import Path
import posixpath
import re
import subprocess

RAMA_TOMA = re.compile(r"^demo/toma-\d{8}-\d{6}$")
# Una entrada que termina en «/» es un prefijo; las demás son archivos exactos.
ALCANCE: dict[str, tuple[str, ...]] = {"v2": ("v2/src/",), "v3": ("v3/tests/", "v3/src/", "Dockerfile", "deploy/aks/")}
LECTURA: dict[str, tuple[str, ...]] = {"v2": ("v2/",), "v3": ("v3/", "Dockerfile", "deploy/aks/")}
SOLO_AGREGAR = ("v3/tests/",)


def es_rama_de_toma(rama: str | None) -> bool:
    return bool(rama and RAMA_TOMA.match(rama))


def _normal(ruta: str) -> str | None:
    """La ruta relativa normalizada, o None si escapa del repo o cae bajo .github/."""
    if not ruta or ruta.startswith("/") or ".." in ruta.split("/"):
        return None
    normal = posixpath.normpath(ruta)
    return None if normal == ".github" or normal.startswith(".github/") else normal


def _dentro(ruta: str, entradas: tuple[str, ...]) -> bool:
    normal = _normal(ruta)
    return normal is not None and any(normal.startswith(e) if e.endswith("/") else normal == e for e in entradas)


def permitido(version: str, ruta: str) -> bool:
    return _dentro(ruta, ALCANCE.get(version, ()))


def legible(version: str, ruta: str) -> bool:
    return _dentro(ruta, LECTURA.get(version, ()))


def problema_de_escritura(version: str, ruta: str, existe: bool) -> str | None:
    if not permitido(version, ruta):
        return f"fuera de alcance: {ruta}"
    if existe and _dentro(ruta, SOLO_AGREGAR):
        return f"{ruta}: las pruebas nuevas van en un archivo nuevo"
    return None


def problemas(version: str, cambios: list[tuple[str, int, int]]) -> list[str]:
    """Cambios de `git diff --numstat`: (ruta, agregadas, borradas)."""
    lista = []
    for ruta, _agregadas, borradas in cambios:
        if not permitido(version, ruta):
            lista.append(f"fuera de alcance: {ruta}")
        elif borradas and _dentro(ruta, SOLO_AGREGAR):
            lista.append(f"{ruta}: borra o cambia {borradas} líneas de pruebas existentes")
    return lista


def version_de_rama(rama: str) -> str | None:
    encontrada = re.match(r"^agente/(v\d+)-", rama or "")
    return encontrada.group(1) if encontrada and encontrada.group(1) in ALCANCE else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check «Alcance del agente»: qué toca el PR de un agente.")
    parser.add_argument("--rama", required=True, help="rama de cabeza del PR")
    parser.add_argument("--base", required=True, help="SHA de la base del PR")
    parser.add_argument("--cabeza", required=True, help="SHA de la cabeza del PR")
    parser.add_argument("--repo", type=Path, default=Path("."))
    args = parser.parse_args(argv)
    version = version_de_rama(args.rama)
    if version is None:
        print(f"{args.rama} no es una rama de agente: el check no aplica.")
        return 0
    numstat = subprocess.run(["git", "-C", str(args.repo), "diff", "--numstat", "--no-renames",
                              f"{args.base}...{args.cabeza}"], capture_output=True, text=True, check=True).stdout
    cambios = []
    for linea in numstat.splitlines():
        agregadas, borradas, ruta = linea.split("\t", 2)  # «-» en binarios
        cambios.append((ruta, int(agregadas) if agregadas.isdigit() else 0, int(borradas) if borradas.isdigit() else 0))
    lista = problemas(version, cambios)
    for problema in lista:
        print(f"::error::{problema}")
    if not lista:
        print(f"Alcance de {version} respetado: {len(cambios)} archivo(s) dentro de {', '.join(ALCANCE[version])}.")
    return 1 if lista else 0


if __name__ == "__main__":
    raise SystemExit(main())
