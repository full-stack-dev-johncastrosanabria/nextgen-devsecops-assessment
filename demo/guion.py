"""Esquema del guion de la demo y modelo de tiempo (narración que escala con la velocidad, esperas reales que no)."""
from pathlib import Path
import re

import yaml

DEMO = Path(__file__).resolve().parent

TIPOS: dict[str, tuple[str, ...]] = {
    "slide": ("plantilla", "voz"),
    "narrar": ("voz",),
    "clic": ("selector",),
    "elegir": ("selector", "valor"),
    "escribir": ("selector", "texto"),
    "esperar": ("max_s", "espera_s"),  # y uno de «condicion» (JS de la página) o «externo» (una espera de la toma)
    "reporte": ("voz", "max_s", "espera_s"),  # Power BI insertado: espera a que se dibuje y narra encima
    "app": (),  # portal del sandbox :5080: {titulo, limpiar?} lo abre y {cerrar: true} lo cierra
    "pestana": (),  # página real (GitHub, Boards, la app publicada): {destino, titulo} la trae al frente y {cerrar: true} vuelve
    "accion": ("nombre",),  # algo que hace la toma (despachar, actualizar la copia, cerrar issues), sin nada en pantalla
    "tarjeta": ("version", "voz"),  # lo medido del PR del agente, en pantalla mientras suena su voz
}
DENTRO_DE_APP = ("clic", "narrar", "esperar")
DENTRO_DE_PESTANA = ("clic", "narrar", "esperar", "tarjeta")  # y otra «pestana», que pasa a ella sin volver a la consola
# Lo que entiende demo/toma.py (Toma.listo, Toma.accion y Toma.url): una errata cortaría la toma a mitad de la grabación.
EXTERNAS = ("aprobacion-v1", "desplegado-v1", "issues-v3", "corrida-agente-v3", "pr-v2", "pr-v3", "ci-del-merge")
ACCIONES = ("despachar_v3", "despachar_v1", "actualizar_copia", "cerrar_issues_v3")
DESTINO = re.compile(r"corrida:(v1|v3|agente-v2|agente-v3)|pr:v[23](:archivos|:checks)?|issues:v3|issue:v3:[A-Z0-9-]+|publica|boards|atestaciones")
MOTORES = ("agente", "solo-evidencia")
VENTANA_S = (720, 1080)  # duración de referencia del video final, ya comprimidas las colas mudas; no frena nada
LIMITE_S = 1050  # las opcionales suenan mientras el video previsto no pase de esto
CARACTERES_POR_S = 16  # ritmo medido de la voz de ElevenLabs a 1× (27 nov 2026)
# Silencio real tras cada línea, sin escalar: a más velocidad la voz corre más y la sala necesita respirar.
# Sostiene la duración a 1,25× aunque los agentes terminen antes; a 0,75× no hace falta. Fuera del menú (ensayo a 6×) no hay.
RESPIRO_S = {0.75: 0.0, 1: 0.3, 1.25: 0.6}
OVERHEAD = {"slide": 1.5, "narrar": 0.6, "clic": 1.2, "elegir": 1.0, "escribir": 0.0, "esperar": 0.0, "reporte": 1.0, "app": 1.5,
            "pestana": 1.5, "accion": 0.0, "tarjeta": 1.0}
TECLEO_S = 0.06
ESPERAS = ("esperar", "reporte")  # pasos con una espera real que «voz_mientras» puede cubrir
TOPE_COLA_S = 20.0  # en el video final, una cola muda más larga se comprime a esto; una más corta queda a 1×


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
        en_app = en_pestana = False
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
            cierra_pestana = tipo == "pestana" and bool(paso.get("cerrar"))
            if en_pestana and tipo not in (*DENTRO_DE_PESTANA, "pestana"):
                errores.append(f"{donde}: dentro de «pestana» solo van clic, narrar, esperar y tarjeta.")
            if cierra_pestana and not en_pestana:
                errores.append(f"{donde}: «pestana» cierra sin haberse abierto.")
            if tipo == "pestana" and not cierra_pestana:
                errores += [f"{donde}: «pestana» necesita «{campo}»." for campo in ("destino", "titulo") if paso.get(campo) in (None, "")]
                if paso.get("destino") and not DESTINO.fullmatch(str(paso["destino"])):
                    errores.append(f"{donde}: destino desconocido «{paso['destino']}».")
            if tipo == "pestana":
                en_pestana = not cierra_pestana
            if tipo == "esperar" and (paso.get("condicion") in (None, "")) == (paso.get("externo") in (None, "")):
                errores.append(f"{donde}: «esperar» lleva «condicion» o «externo», uno de los dos.")
            if tipo == "esperar" and paso.get("externo") not in (None, "", *EXTERNAS):
                errores.append(f"{donde}: espera externa desconocida «{paso['externo']}».")
            if tipo == "accion" and paso.get("nombre") not in (None, "", *ACCIONES):
                errores.append(f"{donde}: acción desconocida «{paso['nombre']}».")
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
        if en_pestana:
            errores.append(f"{nombre}: «pestana» sin cerrar.")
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
            voz_mientras = sum(duraciones[t] for t in mientras) / velocidad + respiro * len(mientras)
            total += max(voz_mientras, min(espera, voz_mientras + TOPE_COLA_S))  # el video deja la cola muda en TOPE_COLA_S
            if tipo == "esperar":
                continue
        voz = lista(paso.get("voz"))
        accion = OVERHEAD[tipo] + (TECLEO_S * len(paso.get("texto", "")) if tipo == "escribir" else 0.0)
        total += (sum(duraciones[t] for t in voz) + accion) / velocidad + respiro * len(voz)
    return total


def sonar_opcional(transcurrido_s: float, restante_s: float, linea_s: float, limite_s: float = LIMITE_S) -> bool:
    return transcurrido_s + restante_s + linea_s <= limite_s
