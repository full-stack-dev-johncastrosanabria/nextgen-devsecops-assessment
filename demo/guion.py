"""Esquema del guion de la demo y modelo de tiempo (narración que escala con la velocidad, esperas reales que no)."""
from pathlib import Path

import yaml

DEMO = Path(__file__).resolve().parent

TIPOS: dict[str, tuple[str, ...]] = {
    "slide": ("plantilla", "voz"),
    "narrar": ("voz",),
    "clic": ("selector",),
    "elegir": ("selector", "valor"),
    "escribir": ("selector", "texto"),
    "esperar": ("condicion", "max_s", "espera_s"),
    "reporte": ("voz", "max_s", "espera_s"),  # Power BI insertado: espera a que se dibuje y narra encima
    "app": (),  # portal del sandbox :5080: {titulo, limpiar?} lo abre y {cerrar: true} lo cierra
}
DENTRO_DE_APP = ("clic", "narrar", "esperar")
MOTORES = ("agente", "solo-evidencia")
VENTANA_S = (480, 720)
LIMITE_S = 690
CARACTERES_POR_S = 16  # ritmo medido de la voz de ElevenLabs a 1× (27 nov 2026)
# Silencio real tras cada línea, sin escalar: a más velocidad la voz corre más y la sala necesita respirar.
# Sostiene los 8 min a 1,25× aunque los agentes terminen antes; a 0,75× no hace falta. Fuera del menú (ensayo a 6×) no hay.
RESPIRO_S = {0.75: 0.0, 1: 0.3, 1.25: 0.6}
OVERHEAD = {"slide": 1.5, "narrar": 0.6, "clic": 1.2, "elegir": 1.0, "escribir": 0.0, "esperar": 0.0, "reporte": 1.0, "app": 1.5}
TECLEO_S = 0.06
ESPERAS = ("esperar", "reporte")  # pasos con una espera real que «voz_mientras» puede cubrir


def cargar(ruta: Path) -> dict:
    ruta = Path(ruta).resolve()
    if not ruta.is_relative_to(DEMO):  # --guion llega por la línea de comandos: solo se leen guiones de demo/
        raise ValueError(f"el guion tiene que estar dentro de {DEMO}")
    return yaml.safe_load(ruta.read_text(encoding="utf-8"))


def validar(guion: dict) -> list[str]:
    errores: list[str] = []
    if not isinstance(guion, dict) or not guion.get("voz"):
        errores.append("El guion necesita «voz» (nombre de la voz neural).")
    escenas = (guion or {}).get("escenas") or []
    if not escenas:
        errores.append("El guion necesita al menos una escena.")
    for e_idx, escena in enumerate(escenas, 1):
        nombre = escena.get("id") or f"escena {e_idx}"
        if not escena.get("id") or not escena.get("titulo"):
            errores.append(f"{nombre}: falta «id» o «titulo».")
        en_app = False
        for p_idx, paso in enumerate(escena.get("pasos") or [], 1):
            donde = f"{nombre} · paso {p_idx}"
            tipo = paso.get("tipo")
            if tipo not in TIPOS:
                errores.append(f"{donde}: tipo desconocido «{tipo}».")
                continue
            cierra = tipo == "app" and bool(paso.get("cerrar"))
            if en_app and tipo not in DENTRO_DE_APP and not cierra:
                errores.append(f"{donde}: dentro de «app» solo van clic, narrar y esperar.")
            if cierra and not en_app:
                errores.append(f"{donde}: «app» cierra sin haberse abierto.")
            if tipo == "app" and not cierra and not paso.get("titulo"):
                errores.append(f"{donde}: «app» necesita «titulo».")
            if tipo == "app":
                en_app = not cierra
            for campo in TIPOS[tipo]:
                if paso.get(campo) in (None, "", []):
                    errores.append(f"{donde}: «{tipo}» necesita «{campo}».")
            if paso.get("motor") not in (None, *MOTORES):
                errores.append(f"{donde}: «motor» debe ser agente o solo-evidencia.")
            if paso.get("opcional") and tipo != "narrar":
                errores.append(f"{donde}: «opcional» solo vale en «narrar».")
            focos = paso.get("focos")
            if focos is not None and (tipo != "slide" or paso.get("plantilla") != "captura"
                                      or len(lista(focos)) != len(lista(paso.get("voz")))):
                errores.append(f"{donde}: «focos» va en la slide «captura», con una entrada por frase de «voz».")
            espera = paso.get("espera_s")
            if tipo in ESPERAS and espera and not (isinstance(espera, list) and len(espera) == 2 and espera[0] <= espera[1]):
                errores.append(f"{donde}: «espera_s» debe ser [min, max].")
        if en_app:
            errores.append(f"{nombre}: «app» sin cerrar.")
    return errores


def filtrar(guion: dict, motor: str) -> dict:
    """El guion sin los pasos marcados para el otro motor; no modifica el original."""
    return {**guion, "escenas": [
        {**escena, "pasos": [p for p in escena.get("pasos") or [] if p.get("motor") in (None, motor)]}
        for escena in guion.get("escenas") or []
    ]}


def lista(valor) -> list[str]:
    if not valor:
        return []
    return [valor] if isinstance(valor, str) else list(valor)


def voces(paso: dict) -> list[str]:
    return lista(paso.get("voz")) + lista(paso.get("voz_mientras")) + lista(paso.get("relleno"))


def lineas(guion: dict) -> list[str]:
    vistas: dict[str, None] = {}
    for escena in guion.get("escenas") or []:
        for paso in escena.get("pasos") or []:
            for texto in voces(paso):
                vistas.setdefault(texto, None)
    return list(vistas)


def duracion_estimada(texto: str) -> float:
    return len(texto) / CARACTERES_POR_S


def proyectar(pasos: list[dict], duraciones: dict[str, float], velocidad: float,
              esperas: str = "nominal", opcionales: bool = True) -> float:
    total = 0.0
    respiro = RESPIRO_S.get(velocidad, 0.0)
    for paso in pasos:
        tipo = paso["tipo"]
        if paso.get("opcional") and not opcionales:
            continue
        if tipo in ESPERAS:
            minimo, maximo = paso["espera_s"]
            espera = {"min": minimo, "max": maximo}.get(esperas, (minimo + maximo) / 2)
            mientras = lista(paso.get("voz_mientras"))
            total += max(espera, sum(duraciones[t] for t in mientras) / velocidad + respiro * len(mientras))
            if tipo == "esperar":
                continue
        voz = lista(paso.get("voz"))
        accion = OVERHEAD[tipo] + (TECLEO_S * len(paso.get("texto", "")) if tipo == "escribir" else 0.0)
        total += (sum(duraciones[t] for t in voz) + accion) / velocidad + respiro * len(voz)
    return total


def sonar_opcional(transcurrido_s: float, restante_s: float, linea_s: float, limite_s: float = LIMITE_S) -> bool:
    return transcurrido_s + restante_s + linea_s <= limite_s
