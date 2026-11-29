"""La Container App de la demo por ARM (`az rest`): revisión base, ingress y estado.

La respuesta de ARM trae todas las variables del contenedor, incluida la cadena de conexión de App Insights:
nunca se imprime ni se guarda, solo se leen de ella la imagen y las variables de la app.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parent.parent
BASE = REPO / "demo" / "aca_base.json"
URL = ("https://management.azure.com/subscriptions/{subscriptionId}/resourceGroups/rg-jcastros-2718"
       "/providers/Microsoft.App/containerApps/ca-appcontratos?api-version=2024-03-01")
VARIABLES_APP = ("APP_VERSION", "APP_COMMIT_SHA", "APP_DESPLEGADO")
INGRESS_DEMO = {"external": True, "targetPort": 8080}


def _az(metodo: str, *extra: str) -> str:
    proc = subprocess.run(["az", "rest", "--method", metodo, "--url", URL, *extra], capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        # Nunca el stderr entero: un error de ARM puede citar valores del contenedor.
        codigo = re.search(r'"code"\s*:\s*"([^"]+)"', proc.stderr)
        detalle = codigo.group(1) if codigo else ("corré az login" if "az login" in proc.stderr else f"código {proc.returncode}")
        raise RuntimeError(f"az rest {metodo} sobre ca-appcontratos falló: {detalle}")
    return proc.stdout


def _app() -> dict:
    return json.loads(_az("get"))


def _esperar_aprovisionada(espera_s: float = 300, pausa_s: float = 5) -> None:
    # Cada cambio espera a que ARM termine de aplicarlo, así el siguiente no se superpone con uno en curso.
    limite = time.monotonic() + espera_s
    while (estado_arm := _az("get", "--query", "properties.provisioningState", "-o", "tsv").strip()) != "Succeeded":
        if estado_arm in ("Failed", "Canceled"):
            raise RuntimeError(f"la Container App quedó en {estado_arm}")
        if time.monotonic() > limite:
            raise RuntimeError(f"la Container App sigue en {estado_arm} después de {espera_s:.0f} s")
        time.sleep(pausa_s)


def _parchear(cuerpo: dict) -> None:
    descriptor, ruta = tempfile.mkstemp(prefix="aca-", suffix=".json")  # mkstemp crea el archivo con 0600
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
            json.dump(cuerpo, archivo)
        _az("patch", "--body", f"@{ruta}")
    finally:
        Path(ruta).unlink(missing_ok=True)
    _esperar_aprovisionada()


def _ingress(app: dict) -> dict | None:
    ingress = app["properties"]["configuration"].get("ingress")
    return {"external": ingress["external"], "targetPort": ingress["targetPort"]} if ingress else None


def estado() -> dict:
    app = _app()
    contenedor = app["properties"]["template"]["containers"][0]
    env = {e["name"]: e.get("value") for e in contenedor.get("env") or [] if e["name"] in VARIABLES_APP}
    return {"imagen": contenedor["image"], "env": env, "ingress": _ingress(app)}


def fijar_revision(imagen: str, env: dict[str, str]) -> None:
    """Nueva revisión con esta imagen; de las variables de la app quedan exactamente las de `env`, el resto no cambia."""
    if set(env) - set(VARIABLES_APP):
        raise ValueError(f"fijar_revision solo cambia {', '.join(VARIABLES_APP)}")
    plantilla = _app()["properties"]["template"]
    contenedor = plantilla["containers"][0]
    contenedor["image"] = imagen
    contenedor["env"] = ([e for e in contenedor.get("env") or [] if e["name"] not in VARIABLES_APP]
                         + [{"name": nombre, "value": valor} for nombre, valor in env.items()])
    _parchear({"properties": {"template": plantilla}})  # la plantilla completa: ARM reemplaza la lista de contenedores


def asegurar_ingress() -> dict | None:
    """Deja la app pública en 8080 y devuelve el ingress que tenía antes (None si no tenía)."""
    previo = _ingress(_app())
    if previo != INGRESS_DEMO:
        _parchear({"properties": {"configuration": {"ingress": INGRESS_DEMO}}})
    return previo


def restaurar_ingress(previo: dict | None) -> None:
    if previo != INGRESS_DEMO:  # con None, el merge patch de ARM quita el ingress
        _parchear({"properties": {"configuration": {"ingress": previo}}})


def capturar_base(destino: Path) -> dict:
    actual = estado()
    base = {"imagen": actual["imagen"], **{k: actual["env"][k] for k in ("APP_VERSION", "APP_COMMIT_SHA") if k in actual["env"]}}
    destino.write_text(json.dumps(base, indent=2) + "\n", encoding="utf-8")
    return base


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m demo.aca", description="La Container App de la demo.")
    parser.add_argument("--capturar-base", action="store_true",
                        help="guarda en demo/aca_base.json la imagen y la versión de la revisión activa")
    args = parser.parse_args(argv)
    if not args.capturar_base:
        parser.print_help()
        return 2
    base = capturar_base(BASE)
    print(f"✓ Base guardada en {os.path.relpath(BASE, REPO)}: {base['imagen']}"
          + (f" ({base['APP_VERSION']})" if "APP_VERSION" in base else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
