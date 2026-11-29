"""Video final de la toma: cada cola muda de más de TOPE_S pasa a durar TOPE_S y va sin audio; la voz queda a 1×.

El .mov de screencapture no se toca: el resultado es un .mp4 aparte.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from .guion import TOPE_COLA_S

TOPE_S = TOPE_COLA_S  # el mismo umbral con el que el director muestra «⏩ m:ss reales»
# t0_grabacion se toma al volver grabar(), 1,2 s después de lanzar screencapture, que empieza a grabar en algún momento
# de ese lapso: los tiempos del registro y los del video difieren hasta ~1,2 s. Los bordes de cada cola quedan a 1×, así
# la última palabra antes de la espera y la primera después nunca caen en el tramo acelerado.
MARGEN_S = 1.5
# El codificador marca el tiempo (~80 cuadros/s a resolución Retina): 30 por segundo, lo usual en una grabación de
# pantalla, es la mitad de espera que los 60 nominales de screencapture.
FPS = 30


def plan(segmentos: list[dict], duracion_s: float) -> list[tuple[float, float, float]]:
    """Tramos (inicio, fin, factor) contiguos de 0 a duracion_s. Solo una cola [voz_fin_s, fin_s] de más de TOPE_S se
    acelera, sin sus bordes, con el factor que la deja en TOPE_S en total; todo lo demás queda con factor 1."""
    tramos, cursor = [], 0.0
    for seg in sorted(segmentos, key=lambda s: s["voz_fin_s"]):
        inicio, fin = max(seg["voz_fin_s"], cursor), min(seg["fin_s"], duracion_s)
        if fin - inicio <= TOPE_S:
            continue
        a, b = round(inicio + MARGEN_S, 3), round(fin - MARGEN_S, 3)
        if a > cursor:
            tramos.append((cursor, a, 1))
        tramos.append((a, b, (b - a) / (TOPE_S - 2 * MARGEN_S)))
        cursor = b
    if cursor < duracion_s:
        tramos.append((cursor, duracion_s, 1))
    return tramos


def _probar(mov: Path) -> dict:
    salida = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
                             "-of", "json", str(mov)], capture_output=True, text=True, timeout=60, check=True).stdout
    datos = json.loads(salida)
    return {"duracion_s": float(datos["format"]["duration"]),
            "audio": any(s["codec_type"] == "audio" for s in datos["streams"])}


def _grafo(tramos: list[tuple[float, float, float]], audio: bool, fps: int = FPS) -> str:
    # screencapture graba con cuadros variables (solo cuando la pantalla cambia): pasar a cuadros constantes antes de
    # cortar hace exacto cada corte, y la voz no se desfasa de la imagen al concatenar.
    n = len(tramos)
    lineas = [f"[0:v]fps={fps},split={n}" + "".join(f"[v{i}]" for i in range(n))]
    if audio:
        lineas.append(f"[0:a]asplit={n}" + "".join(f"[a{i}]" for i in range(n)))
    pares = ""
    for i, (inicio, fin, factor) in enumerate(tramos):
        corte = f"start={inicio:.3f}:end={fin:.3f}"
        if factor == 1:
            lineas.append(f"[v{i}]trim={corte},setpts=PTS-STARTPTS[V{i}]")
            if audio:
                lineas.append(f"[a{i}]atrim={corte},asetpts=PTS-STARTPTS[A{i}]")
        else:
            lineas.append(f"[v{i}]trim={corte},setpts=(PTS-STARTPTS)/{factor:.6f},fps={fps}[V{i}]")
            if audio:  # en silencio, lo que dura el tramo ya acelerado
                lineas.append(f"[a{i}]atrim=start={inicio:.3f}:duration={(fin - inicio) / factor:.6f},"
                              f"asetpts=PTS-STARTPTS,volume=0[A{i}]")
        pares += f"[V{i}]" + (f"[A{i}]" if audio else "")
    lineas.append(f"{pares}concat=n={n}:v=1:a={int(audio)}[v]" + ("[a]" if audio else ""))
    return ";".join(lineas)


def comprimir(mov: Path, segmentos: list[dict], destino: Path) -> Path:
    if Path(destino).resolve() == Path(mov).resolve():
        raise ValueError("el video comprimido va en un archivo aparte: el .mov original no se toca")
    info = _probar(mov)
    # VideoToolbox en macOS: minutos en vez de decenas para una toma de 15 min a resolución Retina.
    codec = (["-c:v", "h264_videotoolbox", "-q:v", "65"] if sys.platform == "darwin"
             else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"])
    orden = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(mov),
             "-filter_complex", _grafo(plan(segmentos, info["duracion_s"]), info["audio"]), "-map", "[v]",
             *(["-map", "[a]", "-c:a", "aac", "-b:a", "192k"] if info["audio"] else []),
             *codec, "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(destino)]
    proc = subprocess.run(orden, capture_output=True, text=True)
    if proc.returncode != 0:
        Path(destino).unlink(missing_ok=True)
        raise RuntimeError("ffmpeg falló: " + (proc.stderr.strip().splitlines() or ["sin detalle"])[-1])
    return Path(destino)
