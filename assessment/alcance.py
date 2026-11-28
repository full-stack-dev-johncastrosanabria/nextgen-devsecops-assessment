"""Qué puede tocar cada agente y en qué ramas trabaja. Solo biblioteca estándar: el check de alcance no instala nada."""
import re

RAMA_TOMA = re.compile(r"^demo/toma-\d{8}-\d{6}$")


def es_rama_de_toma(rama: str | None) -> bool:
    return bool(rama and RAMA_TOMA.match(rama))
