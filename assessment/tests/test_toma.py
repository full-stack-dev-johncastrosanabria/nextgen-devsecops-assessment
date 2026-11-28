import json
import os
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "demo" / "app"
URL_REPO = "https://github.com/full-stack-dev-johncastrosanabria/nextgen-devsecops-assessment"
LINEA_SECRETA = "CLAVE-DE-PRUEBA-QUE-NUNCA-SE-MUESTRA"
PEM = f"-----BEGIN RSA PRIVATE KEY-----\n{LINEA_SECRETA}\n-----END RSA PRIVATE KEY-----\n"
RESPUESTA = {"id": 123, "slug": "nextgen-devsecops-agent", "pem": PEM, "client_secret": "secreto-de-cliente", "webhook_secret": None}

# gh falso: anota los argumentos, responde la conversión y guarda lo que le llega por stdin al secreto.
GH_FALSO = """#!/bin/sh
printf '%s\\n' "$*" >> "$GH_LOG"
case "$1 $2" in
  "api -X")
    if [ -n "$GH_FALLA" ]; then echo '{"message":"Not Found"}'; echo "gh: Not Found (HTTP 404)" >&2; exit 1; fi
    cat "$GH_RESPUESTA" ;;
  "secret set") cat > "$GH_SECRETO" ;;
esac
"""


class _Formulario(HTMLParser):
    def __init__(self):
        super().__init__()
        self.formularios, self.manifiesto, self._dentro = [], "", False

    def handle_starttag(self, tag, attrs):
        datos = dict(attrs)
        if tag == "form":
            self.formularios.append((datos.get("action"), (datos.get("method") or "").lower()))
        self._dentro = tag == "textarea" and datos.get("name") == "manifest"

    def handle_endtag(self, tag):
        if tag == "textarea":
            self._dentro = False

    def handle_data(self, data):
        if self._dentro:
            self.manifiesto += data


class AppDelAgente(unittest.TestCase):
    def manifiesto(self) -> dict:
        return json.loads((APP / "manifiesto.json").read_text(encoding="utf-8"))

    def registrar(self, codigo="0123abcd", falla=False):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (base / "bin").mkdir()
        (base / "tmp").mkdir()
        gh = base / "bin" / "gh"
        gh.write_text(GH_FALSO, encoding="utf-8")
        gh.chmod(0o755)
        (base / "respuesta.json").write_text(json.dumps(RESPUESTA), encoding="utf-8")
        (base / "log").touch()
        entorno = {**os.environ, "PATH": f"{base / 'bin'}{os.pathsep}{os.environ['PATH']}", "TMPDIR": str(base / "tmp"),
                   "GH_LOG": str(base / "log"), "GH_RESPUESTA": str(base / "respuesta.json"), "GH_SECRETO": str(base / "secreto"),
                   "GH_FALLA": "1" if falla else ""}
        entorno.pop("AGENTE_REPO", None)
        corrida = subprocess.run([str(APP / "registrar.sh"), codigo], env=entorno, cwd=base, capture_output=True, text=True, timeout=30)
        return corrida, base

    def test_manifiesto_sin_workflows_ni_webhook(self):
        m = self.manifiesto()
        self.assertEqual(m["name"], "NextGen DevSecOps Agent")
        self.assertEqual((m["url"], m["redirect_url"], m["public"]), (URL_REPO, URL_REPO, False))
        self.assertEqual(m["default_permissions"], {"contents": "write", "pull_requests": "write", "issues": "write", "metadata": "read"})
        self.assertNotIn("workflows", m["default_permissions"])
        self.assertEqual(m["hook_attributes"], {"url": URL_REPO, "active": False})
        self.assertIs(m["hook_attributes"]["active"], False)

    def test_crear_envia_el_mismo_manifiesto(self):
        formulario = _Formulario()
        formulario.feed((APP / "crear.html").read_text(encoding="utf-8"))
        self.assertEqual(formulario.formularios, [("https://github.com/settings/apps/new", "post")])
        self.assertEqual(json.loads(formulario.manifiesto), self.manifiesto())

    def test_registrar_nunca_imprime_la_clave(self):
        corrida, base = self.registrar()
        self.assertEqual(corrida.returncode, 0, corrida.stderr)
        self.assertEqual(corrida.stdout, "✓ App registrada: nextgen-devsecops-agent\n")
        for secreto in (LINEA_SECRETA, "secreto-de-cliente"):
            self.assertNotIn(secreto, corrida.stdout + corrida.stderr)
        llamadas = (base / "log").read_text(encoding="utf-8")
        self.assertNotIn(LINEA_SECRETA, llamadas)  # la clave nunca va en los argumentos, que se ven en ps
        self.assertEqual((base / "secreto").read_text(encoding="utf-8"), PEM)
        repo = "--repo full-stack-dev-johncastrosanabria/nextgen-devsecops-assessment"
        self.assertIn(f"secret set AGENTE_APP_CLAVE {repo}", llamadas)
        self.assertIn(f"variable set AGENTE_APP_ID {repo} --body 123", llamadas)
        self.assertIn(f"variable set AGENTE_APP_LOGIN {repo} --body nextgen-devsecops-agent[bot]", llamadas)
        self.assertEqual(os.listdir(base / "tmp"), [])

    def test_registrar_sin_app_no_guarda_nada(self):
        for codigo, falla in (("0123abcd", True), ("../../user", False)):
            with self.subTest(codigo=codigo, falla=falla):
                corrida, base = self.registrar(codigo, falla)
                self.assertNotEqual(corrida.returncode, 0)
                self.assertNotIn("set", (base / "log").read_text(encoding="utf-8"))
                self.assertFalse((base / "secreto").exists())
                self.assertEqual(os.listdir(base / "tmp"), [])


if __name__ == "__main__":
    unittest.main()
