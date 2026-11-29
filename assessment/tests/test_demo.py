from copy import deepcopy
import json
import os
import shutil
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error

from demo import documento, guion, powerbi

MINIMO = {
    "voz": "es-MX-DaliaMultilingualNeural",
    "escenas": [{"id": "a", "titulo": "A", "pasos": [{"tipo": "narrar", "voz": "Hola."}]}],
}


class GuionModelo(unittest.TestCase):
    def test_validar_detecta_errores(self):
        self.assertEqual(guion.validar(MINIMO), [])
        malo = deepcopy(MINIMO)
        malo["escenas"][0]["pasos"] += [
            {"tipo": "bailar"},
            {"tipo": "elegir", "selector": "#x"},
            {"tipo": "narrar", "voz": "x", "motor": "gpt"},
        ]
        self.assertEqual(len(guion.validar(malo)), 3)

    def test_proyectar_modelo(self):
        pasos = [
            {"tipo": "narrar", "voz": "x" * 32},
            {"tipo": "esperar", "condicion": "true", "max_s": 30, "espera_s": [10, 20], "voz_mientras": ["y" * 16]},
            {"tipo": "narrar", "voz": "z" * 16},
        ]
        d = {t: guion.duracion_estimada(t) for p in pasos for t in guion.voces(p)}
        o = guion.OVERHEAD["narrar"]
        self.assertAlmostEqual(guion.proyectar(pasos, d, 1, "min"), 2 + o + 0.3 + 10 + 1 + o + 0.3)
        self.assertAlmostEqual(
            guion.proyectar(pasos, d, 0.5, "max"),
            (2 + o) / 0.5 + max(20, 1 / 0.5) + (1 + o) / 0.5,
        )

    def test_proyectar_cuenta_la_cola_que_queda_en_el_video(self):
        # El video final deja en 20 s la cola muda de una espera: la proyección es la del video, no la del reloj.
        larga = {"tipo": "esperar", "externo": "pr-v2", "max_s": 900, "espera_s": [300, 600], "voz_mientras": ["y" * 48]}
        d = {"y" * 48: 3.0}
        self.assertAlmostEqual(guion.proyectar([larga], d, 1, "max"), 3 + 0.3 + guion.TOPE_COLA_S)
        self.assertAlmostEqual(guion.proyectar([{**larga, "espera_s": [5, 10]}], d, 1, "max"), 10)

    def test_proyectar_suma_el_respiro_segun_velocidad(self):
        # El respiro tras cada línea es tiempo real: no se divide por la velocidad. A 0,75× y en el ensayo (6×) no hay.
        pasos = [{"tipo": "narrar", "voz": ["x" * 16, "y" * 16]}]
        d = {t: guion.duracion_estimada(t) for t in guion.voces(pasos[0])}
        o = guion.OVERHEAD["narrar"]
        self.assertAlmostEqual(guion.proyectar(pasos, d, 1.25), (2 + o) / 1.25 + 2 * 0.6)
        self.assertAlmostEqual(guion.proyectar(pasos, d, 1), 2 + o + 2 * 0.3)
        self.assertAlmostEqual(guion.proyectar(pasos, d, 0.75), (2 + o) / 0.75)
        self.assertAlmostEqual(guion.proyectar(pasos, d, 6), (2 + o) / 6)

    def test_reporte_espera_que_se_dibuje_y_luego_narra(self):
        reporte = {"tipo": "reporte", "voz": "x" * 16, "voz_mientras": ["y" * 32], "max_s": 60, "espera_s": [10, 20]}
        g = deepcopy(MINIMO)
        g["escenas"][0]["pasos"] = [reporte, {"tipo": "reporte", "voz": "z", "espera_s": [9, 3]}]
        self.assertEqual(guion.validar(g), ["a · paso 2: «reporte» necesita «max_s».", "a · paso 2: «espera_s» debe ser [min, max]."])
        d = {t: guion.duracion_estimada(t) for t in guion.voces(reporte)}
        o = guion.OVERHEAD["reporte"]
        self.assertAlmostEqual(guion.proyectar([reporte], d, 1, "min"), 10 + 1 + o + 0.3)
        self.assertAlmostEqual(guion.proyectar([reporte], d, 0.05, "max"), 2 / 0.05 + (1 + o) / 0.05)

    def test_filtrar_motor(self):
        g = deepcopy(MINIMO)
        g["escenas"][0]["pasos"] = [
            {"tipo": "narrar", "voz": "común"},
            {"tipo": "narrar", "voz": "con agentes", "motor": "agente"},
            {"tipo": "narrar", "voz": "sin IA", "motor": "solo-evidencia"},
        ]
        voces = lambda motor: [p["voz"] for p in guion.filtrar(g, motor)["escenas"][0]["pasos"]]
        self.assertEqual(voces("agente"), ["común", "con agentes"])
        self.assertEqual(voces("solo-evidencia"), ["común", "sin IA"])
        self.assertEqual(len(g["escenas"][0]["pasos"]), 3)


class VozCache(unittest.TestCase):
    def test_clave_clip_estable(self):
        from demo import voz
        # Clave fija: si cambia el algoritmo o el formato, la caché de ElevenLabs queda inválida y se paga otra vez.
        self.assertEqual(voz.clave_clip("v", "Hola."), "56517a2a3c45378ec792b5574fd3a544c522f7e2")
        self.assertNotEqual(voz.clave_clip(voz.VOZ, "Hola."), voz.clave_clip(voz.VOZ, "Hola!"))

    def test_ssml_escapa(self):
        from demo import voz
        doc = voz.ssml("A & B <x>", voz.VOZ)
        self.assertIn("A &amp; B &lt;x&gt;", doc)
        self.assertIn('xml:lang="es-MX"', doc)

    def test_preparar_sin_clave(self):
        from demo import voz
        with tempfile.TemporaryDirectory() as tmp:
            res = voz.preparar(["hola mundo"], voz.VOZ, Path(tmp), None)
        self.assertEqual(res, {"hola mundo": {"archivo": None, "duracion": guion.duracion_estimada("hola mundo")}})

    def test_preparar_sin_clave_usa_clip_en_cache(self):
        from demo import voz
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            archivo = cache / f"{voz.clave_clip(voz.VOZ, 'en caché')}.mp3"
            archivo.write_bytes(b"ID3")
            with mock.patch.object(voz, "duracion_mp3", return_value=4.2):
                res = voz.preparar(["en caché", "nueva"], voz.VOZ, cache, None)
        self.assertEqual(res["en caché"], {"archivo": archivo, "duracion": 4.2})
        self.assertEqual(res["nueva"], {"archivo": None, "duracion": guion.duracion_estimada("nueva")})

    def test_eleven_peticion(self):
        from demo import voz
        pedidos = []

        class Respuesta:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self):
                return b"ID3audio"

        def urlopen(pedido, timeout):
            pedidos.append(pedido)
            return Respuesta()

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(voz.urllib.request, "urlopen", urlopen), \
                mock.patch.object(voz, "duracion_mp3", return_value=1.5):
            res = voz.preparar(["Hola, equipo."], "elevenlabs:abc123", Path(tmp), "clave-de-prueba")
            self.assertEqual(res["Hola, equipo."]["archivo"].read_bytes(), b"ID3audio")
        self.assertEqual(res["Hola, equipo."]["duracion"], 1.5)
        pedido = pedidos[0]
        self.assertEqual(pedido.full_url, "https://api.elevenlabs.io/v1/text-to-speech/abc123?output_format=mp3_44100_128")
        self.assertEqual(pedido.get_header("Xi-api-key"), "clave-de-prueba")
        self.assertEqual(json.loads(pedido.data), {"text": "Hola, equipo.", "model_id": "eleven_multilingual_v2"})

    def test_eleven_error_no_filtra_la_clave(self):
        from demo import voz

        def urlopen(pedido, timeout):
            raise urllib.error.HTTPError(pedido.full_url, 401, "Unauthorized", {}, None)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(voz.urllib.request, "urlopen", urlopen), \
                self.assertRaises(RuntimeError) as error:
            voz.preparar(["Hola."], "elevenlabs:abc123", Path(tmp), "clave-de-prueba")
        self.assertIn("ElevenLabs respondió HTTP 401", str(error.exception))
        self.assertNotIn("clave-de-prueba", str(error.exception))

    @unittest.skipUnless(sys.platform == "darwin", "afinfo y say solo existen en macOS")
    def test_duracion_mp3(self):
        from demo import voz
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "x.aiff"
            subprocess.run(["say", "-o", str(clip), "hola"], check=True)
            self.assertTrue(0 < voz.duracion_mp3(clip) < 3)


class PowerBIDemo(unittest.TestCase):
    """Respaldo del dataset alrededor de la demo y URL del reporte insertado (sin red)."""

    def api(self, filas_dax):
        self.llamadas = []

        def responder(metodo, url, token, cuerpo=None, timeout=20):
            self.llamadas.append((metodo, url, cuerpo))
            if url.endswith("/datasets"):
                return {"value": [{"id": "ds-1", "name": powerbi.DATASET_NAME}]}
            if url.endswith("/executeQueries"):
                return {"results": [{"tables": [{"rows": filas_dax}]}]}
            return {}
        return responder

    def test_respaldo_y_reposicion_ida_y_vuelta(self):
        dax = [{"Corridas[version]": "v1", "Corridas[fecha_utc]": "2026-11-26T15:27:39", "Corridas[modo]": None}]
        with (tempfile.TemporaryDirectory() as tmp, mock.patch("demo.powerbi._az_token", return_value="tok"),
              mock.patch("demo.powerbi._pbi_json", side_effect=self.api(dax))):
            ruta = Path(tmp) / "previo.json"
            self.assertEqual(powerbi.respaldar(ruta), 1)
            self.llamadas.clear()
            self.assertEqual(powerbi.reponer(ruta), 1)
            self.assertFalse(ruta.exists())
        self.assertEqual([m for m, u, _ in self.llamadas if u.endswith("/datasets/ds-1/tables/Corridas/rows")], ["DELETE", "POST"])
        post = next(c for m, u, c in self.llamadas if m == "POST" and u.endswith("/rows"))
        self.assertEqual(post, {"rows": [{"version": "v1", "fecha_utc": "2026-11-26T15:27:39Z", "modo": None}]})

    def test_respaldo_pendiente_no_se_pisa(self):
        # Si la corrida anterior murió tras sincronizar, el dataset tiene filas de demo: vale el respaldo viejo.
        with (tempfile.TemporaryDirectory() as tmp, mock.patch("demo.powerbi._az_token", return_value="tok"),
              mock.patch("demo.powerbi._pbi_json") as api):
            ruta = Path(tmp) / "previo.json"
            ruta.write_text(json.dumps({"dataset_id": "ds-1", "filas": [{"version": "v1"}, {"version": "v2"}]}))
            self.assertEqual(powerbi.respaldar(ruta), 2)
            self.assertIsNone(powerbi.reponer(Path(tmp) / "no-existe.json"))
        api.assert_not_called()

    def test_revision_previa_abre_el_reporte_en_la_pestana_antes_del_iframe(self):
        # La inserción segura guarda la sesión por pestaña («sign in whenever you open a new browser window or tab»):
        # abierto antes como página, el reporte entra con la cookie de Entra del perfil y el iframe de esa pestaña la usa.
        visitas = []
        pagina = mock.MagicMock()
        pagina.goto.side_effect = visitas.append
        url = powerbi.url_embebida("rep-1", "t-123")
        with (mock.patch.object(powerbi, "abrir_perfil", return_value=mock.MagicMock(pages=[pagina])),
              mock.patch("playwright.sync_api.sync_playwright")):
            self.assertIsNone(powerbi.problema_sesion(url, "http://127.0.0.1:8050"))
        self.assertEqual(visitas, [url, "http://127.0.0.1:8050" + powerbi.PRUEBA])

    def test_iniciar_sesion_abre_el_reporte_como_pagina_y_lo_comprueba(self):
        # Entra guarda la sesión persistente al iniciarla en una página, no dentro del iframe. Al cerrar la
        # ventana se comprueba como en la revisión previa.
        visitas = []
        pagina = mock.MagicMock()
        pagina.goto.side_effect = visitas.append
        insertada = powerbi.url_embebida("rep-1", "t-123")
        with (tempfile.TemporaryDirectory() as tmp,
              mock.patch.object(powerbi, "ESTADO", Path(tmp) / "estado.json"),
              mock.patch.object(powerbi, "abrir_perfil", return_value=mock.MagicMock(pages=[pagina])),
              mock.patch.object(powerbi, "token", return_value="tok"),
              mock.patch.object(powerbi, "inquilino", return_value="t-123"),
              mock.patch.object(powerbi, "problema_sesion", return_value="sigue sin dibujarse") as comprobar,
              mock.patch("playwright.sync_api.sync_playwright"), mock.patch("builtins.print")):
            powerbi.ESTADO.write_text(json.dumps({"report_id": "rep-1"}), encoding="utf-8")
            problema = powerbi.iniciar_sesion("http://127.0.0.1:8050")
        self.assertEqual(visitas, [insertada])
        comprobar.assert_called_once_with(insertada, "http://127.0.0.1:8050")
        self.assertEqual(problema, "sigue sin dibujarse")

    def test_url_del_reporte_insertado(self):
        import base64
        from urllib.parse import parse_qs, urlparse
        carga = base64.urlsafe_b64encode(json.dumps({"tid": "t-123"}).encode()).decode().rstrip("=")
        self.assertEqual(powerbi.inquilino(f"cabecera.{carga}.firma"), "t-123")
        url = powerbi.url_embebida("rep-1", "t-123")
        self.assertTrue(url.startswith("https://app.powerbi.com/reportEmbed?"))
        q = parse_qs(urlparse(url).query)
        self.assertEqual((q["reportId"], q["autoAuth"], q["ctid"]), (["rep-1"], ["true"], ["t-123"]))


GUION_REAL = Path(__file__).resolve().parents[2] / "demo/guion.yaml"
IDS_ESCENAS = ["portada", "pregunta", "caso", "ejecutar", "mientras-corre", "dictamen", "momento-v3", "gobernanza",
               "acto-v1", "acto-v2", "acto-v3", "boards", "valor", "cierre"]


class GuionReal(unittest.TestCase):
    def setUp(self):
        self.g = guion.cargar(GUION_REAL)

    def test_no_carga_un_guion_fuera_de_demo(self):
        # --guion llega por la línea de comandos: solo se leen guiones de demo/ (SonarCloud S8707).
        with tempfile.TemporaryDirectory() as tmp:
            ajeno = Path(tmp) / "guion.yaml"
            ajeno.write_text("escenas: []\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                guion.cargar(ajeno)

    def pasos(self, escena=None):
        return [p for e in self.g["escenas"] if escena in (None, e["id"]) for p in e["pasos"]]

    def test_el_guion_real_valida(self):
        self.assertEqual(guion.validar(self.g), [])

    def test_el_guion_tiene_los_cinco_actos(self):
        self.assertEqual([e["id"] for e in self.g["escenas"]], IDS_ESCENAS)

    def test_gobernanza_aprueba_v2_y_v3_sin_despachar_desde_la_demo(self):
        pasos = self.pasos("gobernanza")
        aprobar = [p["selector"] for p in pasos if p["tipo"] == "clic" and "btn-approve" in p["selector"]]
        self.assertTrue(any(s.startswith("#card-v2") for s in aprobar), aprobar)
        self.assertTrue(any(s.startswith("#card-v3") for s in aprobar), aprobar)
        self.assertEqual([p for p in pasos if p["tipo"] == "accion"], [])  # al agente de v2 lo lanza la consola al aprobar (Q26)

    def test_el_acto_v1_despacha_v3_antes_que_v1(self):
        # Las dos corridas comparten commit y la etapa 4 muestra la más reciente: tiene que ser la de v1.
        self.assertEqual([p["nombre"] for p in self.pasos("acto-v1") if p["tipo"] == "accion"], ["despachar_v3", "despachar_v1"])

    def test_acto_v1_aprueba_el_despliegue_en_la_pestana_de_la_corrida(self):
        pasos = self.pasos("acto-v1")
        abre = next(i for i, p in enumerate(pasos) if p["tipo"] == "pestana" and p.get("destino") == "corrida:v1")
        espera = next(i for i, p in enumerate(pasos) if p["tipo"] == "esperar" and p.get("externo") == "aprobacion-v1")
        aprueba = next(i for i, p in enumerate(pasos) if p["tipo"] == "clic" and p["selector"] == 'role=button[name=/^Approve and deploy/]')
        revisa = next(i for i, p in enumerate(pasos) if p["tipo"] == "clic" and p["selector"] == 'role=button[name="Review deployments"]')
        self.assertTrue(abre < espera < revisa < aprueba)
        # Todo en la pestaña de la corrida: volver a abrirla solo la recarga, por si GitHub no pinta solo el pedido de aprobación.
        self.assertEqual({p.get("destino") for p in pasos[abre + 1:aprueba] if p["tipo"] == "pestana"} - {"corrida:v1"}, set())
        self.assertIn('role=checkbox[name=/produccion/]', [p.get("selector") for p in pasos[revisa:aprueba]])

    def test_la_compuerta_se_narra_despues_de_su_espera(self):
        # La compuerta de v1 ya pasó cuando el despliegue pide aprobación; la de v3, cuando la toma vio sus issues.
        def indice(pasos, prueba):
            return next(i for i, p in enumerate(pasos) if prueba(p))
        compuerta = lambda p: p["tipo"] == "narrar" and "Compuerta de evidencia" in p.get("foco", "")
        pasos = self.pasos("acto-v1")
        espera = indice(pasos, lambda p: p["tipo"] == "esperar" and p.get("externo") == "aprobacion-v1")
        revisa = indice(pasos, lambda p: p["tipo"] == "clic" and p["selector"] == 'role=button[name="Review deployments"]')
        self.assertTrue(espera < indice(pasos, compuerta) < revisa)
        pasos = self.pasos("acto-v3")
        self.assertLess(indice(pasos, lambda p: p["tipo"] == "esperar" and p.get("externo") == "issues-v3"), indice(pasos, compuerta))

    def test_la_firma_se_muestra_antes_de_la_app_publicada(self):
        pasos = self.pasos("acto-v1")
        desplegado = next(i for i, p in enumerate(pasos) if p["tipo"] == "esperar" and p.get("externo") == "desplegado-v1")
        firma = next(i for i, p in enumerate(pasos) if p["tipo"] == "pestana" and p.get("destino") == "atestaciones")
        publica = next(i for i, p in enumerate(pasos) if p["tipo"] == "pestana" and p.get("destino") == "publica")
        self.assertTrue(desplegado < firma < publica)
        self.assertEqual(pasos[firma + 1]["tipo"], "narrar")

    def test_boards_cierra_con_lo_medido(self):
        pasos = self.pasos("boards")
        cerrar = next(i for i, p in enumerate(pasos) if p["tipo"] == "pestana" and p.get("cerrar"))
        tarjeta = next(i for i, p in enumerate(pasos) if p["tipo"] == "tarjeta")
        self.assertLess(cerrar, tarjeta)
        self.assertEqual(pasos[tarjeta]["version"], "toma")

    def test_reevaluar_espera_la_corrida_del_merge(self):
        # Sin la corrida del commit mergeado, la etapa 4 mostraría la del commit anterior.
        for escena in ("acto-v2", "acto-v3"):
            pasos = self.pasos(escena)
            actualizar = next(i for i, p in enumerate(pasos) if p["tipo"] == "accion" and p["nombre"] == "actualizar_copia")
            ci = next(i for i, p in enumerate(pasos) if p["tipo"] == "esperar" and p.get("externo") == "ci-del-merge")
            reevaluar = next(i for i, p in enumerate(pasos) if p["tipo"] == "clic" and p["selector"] == "#run-btn")
            self.assertTrue(actualizar < ci < reevaluar, escena)

    def test_las_esperas_largas_no_llevan_relleno(self):
        # La cola de una espera larga va muda: el video final la comprime, y la voz suena solo en tramos a 1×.
        externas = [p for p in self.pasos() if p["tipo"] == "esperar" and p.get("externo")]
        self.assertGreaterEqual(len(externas), 7)
        self.assertEqual([p["externo"] for p in externas if p.get("relleno")], [])
        mientras_corre = [p for p in self.pasos("mientras-corre") if p["tipo"] == "esperar"]
        self.assertTrue(mientras_corre)
        self.assertTrue(all(p.get("voz_mientras") and not p.get("relleno") for p in mientras_corre))

    def test_cada_acto_tiene_su_escenario(self):
        actos = [p for p in self.pasos() if p["tipo"] == "slide" and p["plantilla"] == "acto"]
        self.assertEqual([p["numero"] for p in actos], [2, 3, 4])
        self.assertTrue(all(p.get("escenario") for p in actos), actos)

    def test_detener_el_sandbox_confirma(self):
        # «Detener :5080» se arma en la primera pulsación: sin confirmar, v2 seguía activa y Remediación no podía relanzarla.
        clics = [p for e in self.g["escenas"] for p in e["pasos"] if p["tipo"] == "clic" and p["selector"] == "#stop-sandbox"]
        self.assertTrue(clics)
        self.assertTrue(all(p.get("confirmar") for p in clics), clics)

    def test_guion_real_logos_e_iconos(self):
        slides = {p["plantilla"]: p for e in self.g["escenas"] for p in e["pasos"] if p["tipo"] == "slide"}
        logos = Path(__file__).resolve().parents[1] / "static" / "logos"
        fuentes = slides["pregunta"]["fuentes"]
        self.assertEqual([f["nombre"] for f in fuentes], ["Azure Boards", "GitHub", "Pipelines", "Azure Monitor"])
        for f in fuentes:  # la consola sirve /logos/<nombre>.svg desde assessment/static/logos
            self.assertRegex(f["logo"], r"^/logos/[a-z0-9-]+\.svg$")
            self.assertTrue((logos / f["logo"].removeprefix("/logos/")).is_file(), f["logo"])
        self.assertEqual([t["icono"] for t in slides["cierre"]["tesis"]], ["investigar", "evidencia", "humano"])

    def test_ninguna_frase_se_omite_por_duracion(self):
        # El usuario quitó el tope (28 nov 2026): la duración es una referencia y toda frase suena.
        from demo import __main__ as runner
        paso = {"tipo": "narrar", "voz": "Siempre suena.", "opcional": True}  # una marca vieja tampoco la salta
        corrida = runner.Corrida({"escenas": [{"id": "a", "titulo": "A", "pasos": [paso]}]},
                                 {"Siempre suena.": {"archivo": None, "duracion": 5.0}}, sin_voz=True, ensayo=False)
        corrida.k = 0
        with mock.patch.object(corrida, "estado", return_value={"velocidad": 1, "transcurrido_s": 5000.0}), \
                mock.patch.object(corrida, "js"), mock.patch.object(corrida, "decir") as decir:
            corrida._narrar(paso, {})
        decir.assert_called_once_with("Siempre suena.", {})
        self.assertEqual([p.get("voz") for p in self.pasos() if "opcional" in p], [])

    def test_guion_real_caracteres(self):
        # Quedan 13.548 caracteres en ElevenLabs: el guion completo (ambos motores) no pasa de 11.500.
        self.assertLessEqual(sum(len(t) for t in guion.lineas(self.g)), 11_500)


class RunnerPrevio(unittest.TestCase):
    def test_rutas_sucias(self):
        from demo.__main__ import rutas_sucias
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
            git("init", "-q")
            (repo / "Dockerfile").write_text("FROM x\n")
            (repo / "README.md").write_text("hola\n")
            git("add", ".")
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
            self.assertEqual(rutas_sucias(repo), [])
            (repo / "Dockerfile").write_text("FROM y\n")
            (repo / "README.md").write_text("cambio fuera de las rutas de la demo\n")
            self.assertEqual(rutas_sucias(repo), [" M Dockerfile"])

    def test_cambios_ajenos_deja_fuera_los_parches_que_la_demo_registro(self):
        # El reinicio previo revierte con git: un cambio del usuario se perdería; uno de la demo tiene su original guardado.
        from demo.__main__ import cambios_ajenos
        with tempfile.TemporaryDirectory() as tmp:
            repo, runs = Path(tmp) / "repo", Path(tmp) / "runs"
            (repo / "v2").mkdir(parents=True)
            runs.mkdir()
            git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
            git("init", "-q")
            (repo / "Dockerfile").write_text("FROM x\n")
            (repo / "v2" / "Renovaciones.cs").write_text("original\n")
            git("add", ".")
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
            (repo / "Dockerfile").write_text("FROM y\n")  # el usuario lo editaba y aún no hizo commit
            (repo / "v2" / "Renovaciones.cs").write_text("parche de la demo\n")
            (runs / "_estado_remediacion.json").write_text(json.dumps({"parches_locales": {
                "v2": {"archivo": "v2/Renovaciones.cs", "contenido_original": "original\n"}}}))
            self.assertEqual(cambios_ajenos(repo, runs), [" M Dockerfile"])

    def test_con_cambios_ajenos_la_demo_se_detiene_antes_del_reinicio(self):
        from demo import __main__ as runner
        with mock.patch.object(runner, "atrapar_cortes"), mock.patch.object(runner, "proteger_restauracion"), \
                mock.patch.object(runner, "asegurar_consola", return_value=None), \
                mock.patch.object(runner, "cambios_ajenos", return_value=[" M Dockerfile"]), \
                mock.patch.object(runner, "reiniciar_por_http") as reinicio, \
                mock.patch.object(runner, "_ok"), mock.patch("builtins.print") as imprimir:
            codigo = runner.main(["--sin-grabar"])
        reinicio.assert_not_called()
        self.assertEqual(codigo, 1)
        self.assertIn("Dockerfile", " ".join(str(c.args[0]) for c in imprimir.call_args_list if c.args))

    def test_sin_espacio_para_grabar_la_demo_se_detiene_antes_del_reinicio(self):
        # Ensayos 2 y 4: con 3,3 GiB libres, la grabación se detuvo sola a los 283 s y a los 78 s.
        from demo import __main__ as runner
        with mock.patch.object(runner, "atrapar_cortes"), mock.patch.object(runner, "proteger_restauracion"), \
                mock.patch.object(runner, "asegurar_consola", return_value=None), \
                mock.patch.object(runner, "cambios_ajenos", return_value=[]), \
                mock.patch.object(runner, "puede_grabar", return_value=True), \
                mock.patch.object(runner.shutil, "disk_usage", return_value=mock.Mock(free=3.3 * 2**30)), \
                mock.patch.object(runner, "reiniciar_por_http") as reinicio, \
                mock.patch.object(runner, "_ok"), mock.patch("builtins.print") as imprimir:
            codigo = runner.main([])
        reinicio.assert_not_called()
        self.assertEqual(codigo, 1)
        salida = " ".join(str(c.args[0]) for c in imprimir.call_args_list if c.args)
        self.assertIn("hay 3,3 GiB libres en el disco y grabar pide al menos 10", salida)
        self.assertIn("--sin-grabar", salida)

    def test_trivy_vigente(self):
        from datetime import datetime, timezone
        import json
        from demo.__main__ import trivy_vigente
        ahora = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            meta = Path(tmp) / "metadata.json"
            self.assertFalse(trivy_vigente(meta, ahora))
            meta.write_text(json.dumps({"NextUpdate": "2026-11-28T13:04:37.454241698Z"}))
            self.assertTrue(trivy_vigente(meta, ahora))
            meta.write_text(json.dumps({"NextUpdate": "2026-11-26T13:04:37.454241698Z"}))
            self.assertFalse(trivy_vigente(meta, ahora))


class _Screencapture:
    """screencapture -v medido en macOS 27.3: con -V (tope de tiempo), SIGINT la mata sin guardar; sin -V, SIGINT cierra el .mov."""

    def __init__(self, args, **_):
        self.args, self.returncode = args, None

    def poll(self):
        return self.returncode

    def send_signal(self, _senal):
        if any(a.startswith("-V") for a in self.args):
            self.returncode = -2
        else:
            Path(self.args[-1]).write_bytes(b"moov")
            self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


class Respiro(unittest.TestCase):
    def test_cada_linea_pide_el_respiro_que_proyecta_el_guion(self):
        # La página elige el respiro por la velocidad en curso: el mismo que suma proyectar().
        from demo import __main__ as runner
        corrida = runner.Corrida({"escenas": []}, {"hola": {"archivo": None, "duracion": 1.0}}, sin_voz=True, ensayo=False)
        llamadas = []
        corrida.js = lambda codigo, arg=None, en=None: llamadas.append(arg) or 0.0
        corrida.decir("hola", {"narracion_s": 0.0})
        self.assertEqual(llamadas[0][3], {str(v): s for v, s in guion.RESPIRO_S.items()})
        self.assertEqual(llamadas[0][3], {"0.75": 0.0, "1": 0.3, "1.25": 0.6})

    def test_la_espera_de_los_agentes_los_muestra_en_vivo(self):
        from demo import __main__ as runner
        corrida = runner.Corrida({"escenas": []}, {}, sin_voz=True, ensayo=False)
        llamadas = []
        corrida.js = lambda codigo, arg=None, en=None: llamadas.append((codigo, arg)) or {"transcurrido_s": 0.0}
        for agentes in (True, False):
            llamadas.clear()
            corrida._esperar({"en_vivo": "x", "agentes": agentes, "max_s": 5}, {"espera_s": 0.0}, listo=lambda: True)
            en_vivo = [arg for codigo, arg in llamadas if "enVivo(t, o)" in codigo]
            self.assertEqual(en_vivo, [["x", {"agentes": agentes}]])

    def test_guion_real_solo_la_espera_con_agentes_los_muestra(self):
        g = guion.cargar(Path(__file__).resolve().parents[2] / "demo" / "guion.yaml")
        esperas = [p for e in g["escenas"] for p in e["pasos"] if p["tipo"] == "esperar" and p.get("agentes")]
        self.assertEqual([p.get("motor") for p in esperas], ["agente"])


class PdfDelRecorrido(unittest.TestCase):
    """Fuera de las clases con navegador: Playwright síncrono no se anida y armar_pdf abre el suyo."""

    @unittest.skipIf(shutil.which("google-chrome") is None and not Path("/Applications/Google Chrome.app").exists(), "sin Chrome")
    def test_pdf_del_recorrido_una_pagina_por_captura(self):
        import re
        from demo import __main__ as runner
        with tempfile.TemporaryDirectory() as tmp:
            carpeta = Path(tmp)
            (carpeta / "001.png").write_bytes(png_liso())
            (carpeta / "002.png").write_bytes(png_liso(20, 12))  # la ventana cambió de tamaño a mitad de la corrida
            (carpeta / "capturas.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in [
                {"archivo": "001.png", "donde": "portada · paso 1", "texto": "Hola <b>ustedes</b>", "error": False, "t": 1.0},
                {"archivo": "002.png", "donde": "caso · paso 3", "texto": "no apareció «#x»", "error": True, "t": 42.5},
            ]), encoding="utf-8")
            ruta = runner.armar_pdf(Path(os.path.relpath(carpeta)))  # como en GUION_DEMO.md: ruta relativa al repo
            pdf = ruta.read_bytes()
            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertEqual(len(re.findall(rb"/Type\s*/Page\b(?!s)", pdf)), 2)
            pagina = (carpeta / "recorrido.html").read_text(encoding="utf-8")
            self.assertIn("Hola &lt;b&gt;ustedes&lt;/b&gt;", pagina)
            # Cada captura dice a qué tamaño se tomó: así se ve si el recorrido corrió más bajo que la presentación.
            self.assertIn("16×10", pagina)
            self.assertIn("20×12", pagina)


def png_liso(ancho=16, alto=10) -> bytes:
    """PNG azul marino mínimo, para probar el PDF sin tomar capturas."""
    import zlib
    trozo = lambda tipo, datos: struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", zlib.crc32(tipo + datos))
    filas = (b"\x00" + b"\x08\x1c\x3a" * ancho) * alto
    return (b"\x89PNG\r\n\x1a\n" + trozo(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0))
            + trozo(b"IDAT", zlib.compress(filas)) + trozo(b"IEND", b""))


class Grabacion(unittest.TestCase):
    def test_detener_la_grabacion_guarda_el_mov(self):
        from demo import __main__ as runner
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(runner.subprocess, "Popen", _Screencapture), \
                mock.patch.object(runner.time, "sleep"):
            destino = Path(tmp) / "demo.mov"
            runner.detener_grabacion(runner.grabar(destino))
            self.assertTrue(destino.is_file())

    def test_avisa_si_screencapture_no_guardo_la_grabacion(self):
        from demo import __main__ as runner
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(runner, "_aviso") as aviso:
            runner.detener_grabacion(_Screencapture(["screencapture", "-v", "-V60", str(Path(tmp) / "demo.mov")]))
        aviso.assert_called_once()
        self.assertIn("grabación", aviso.call_args.args[0])

    def test_la_restauracion_no_la_corta_otra_senal(self):
        # Ya restaurando, un segundo Ctrl+C o un kill no la dejan a medias (28 nov: un SIGTERM cortó la reposición de
        # Power BI). Cerrar la terminal tampoco: solo manda al registro lo que falta escribir.
        import signal
        from demo import __main__ as runner
        previos = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
        self.addCleanup(lambda: [signal.signal(s, h) for s, h in previos.items()])
        runner.atrapar_cortes()
        runner.proteger_restauracion()
        self.assertEqual({signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)}, {signal.SIG_IGN})
        self.assertIs(signal.getsignal(signal.SIGHUP), runner._sin_terminal)

    def test_cerrar_la_terminal_corta_como_ctrl_c(self):
        import signal
        from demo import __main__ as runner
        previos = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
        self.addCleanup(lambda: [signal.signal(s, h) for s, h in previos.items()])
        runner.atrapar_cortes()
        for corte in (signal.SIGTERM, signal.SIGHUP):  # se llama al manejador: un SIGHUP real mataría la suite si faltara
            with self.subTest(corte=corte.name), mock.patch.object(runner, "_sin_terminal") as sin_terminal:
                with self.assertRaises(KeyboardInterrupt):
                    signal.getsignal(corte)(corte, None)
                self.assertEqual(sin_terminal.called, corte == signal.SIGHUP)  # sin terminal, lo que falta va al registro

    def test_cerrar_la_terminal_no_deja_la_restauracion_a_medias(self):
        # Con la terminal cerrada, cada escritura en ella da EIO: el print de «Interrumpida» y el primero de limpiar()
        # cortaban la restauración entera. Un proceso real en un pty que se cierra, como la ventana de la terminal.
        import pty
        import signal
        import textwrap
        import time
        with tempfile.TemporaryDirectory() as tmp:
            hecho = Path(tmp) / "restaurado"
            programa = textwrap.dedent(f"""
                import time
                import demo.__main__ as d
                d.REGISTROS = d.Path({tmp!r})
                d.atrapar_cortes()
                try:
                    print("presentando", flush=True)
                    time.sleep(30)
                except KeyboardInterrupt:
                    print("Interrumpida con Ctrl+C.", flush=True)
                finally:
                    d.proteger_restauracion()
                    print("Restaurando el entorno…", flush=True)
                    d._ok("Reinicio")
                    d.Path({str(hecho)!r}).write_text("ok")
                """)
            maestro, esclavo = pty.openpty()
            hijo = subprocess.Popen([sys.executable, "-c", programa], cwd=Path(__file__).resolve().parents[2],
                                    stdin=esclavo, stdout=esclavo, stderr=esclavo, start_new_session=True)
            os.close(esclavo)
            self.addCleanup(lambda: hijo.poll() is None and hijo.kill())
            leido, limite = b"", time.monotonic() + 30
            while b"presentando" not in leido and time.monotonic() < limite:
                leido += os.read(maestro, 1024)
            os.close(maestro)  # se cierra la ventana de la terminal…
            hijo.send_signal(signal.SIGHUP)  # …y la shell cuelga a sus trabajos
            hijo.wait(timeout=30)
            self.assertTrue(hecho.exists(), "la restauración se cortó al escribir en la terminal cerrada")
            self.assertIn("Restaurando el entorno", (Path(tmp) / "salida.log").read_text(encoding="utf-8"))

    def test_la_consola_que_lanza_la_demo_no_muere_con_la_terminal(self):
        # En el grupo de procesos de la terminal, su SIGHUP la mataba sin su finally y dejaba dotnet escuchando en :5080.
        from demo import __main__ as runner
        respuestas = iter([False, True])
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(runner, "REGISTROS", Path(tmp)), \
                mock.patch.object(runner, "_responde", side_effect=lambda _url: next(respuestas)), \
                mock.patch.object(runner.subprocess, "Popen") as popen:
            popen.return_value.poll.return_value = None
            runner.asegurar_consola()
        self.assertIs(popen.call_args.kwargs.get("start_new_session"), True)

    def test_ctrl_c_mientras_arranca_la_consola_la_detiene(self):
        # En su propia sesión, el Ctrl+C de la terminal ya no le llega: si corta la espera, la demo la detiene.
        from demo import __main__ as runner

        def responde(_url):
            if not popen.called:
                return False
            raise KeyboardInterrupt
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(runner, "REGISTROS", Path(tmp)), \
                mock.patch.object(runner, "_responde", side_effect=responde), \
                mock.patch.object(runner.subprocess, "Popen") as popen, \
                mock.patch.object(runner, "detener_consola") as detener:
            popen.return_value.poll.return_value = None
            with self.assertRaises(KeyboardInterrupt):
                runner.asegurar_consola()
        detener.assert_called_once_with(popen.return_value)


class DocumentoMarkdown(unittest.TestCase):
    def test_tabla_markdown_a_html(self):
        self.assertEqual(
            documento.a_html("| a | b |\n|---|---|\n| 1 | **2** |"),
            "<table><thead><tr><th>a</th><th>b</th></tr></thead><tbody><tr><td>1</td><td><strong>2</strong></td></tr></tbody></table>")

    def test_escapa_html(self):
        html = documento.a_html("<script>x</script>")
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)

    def test_secciones_elegidas(self):
        informe = ("# REN-001 · v2\n\n**INCUMPLIDO**\n\n"
                   "## Matriz de criterios evaluados\n\n| Criterio | Veredicto |\n| --- | --- |\n| `REN-001` | `INCUMPLIDO` |\n\n"
                   "## Diagnóstico\n\n- Aserción en línea 26\n\n"
                   "## Siguiente paso\n\nCorregir la exclusión de cancelados.\n")
        html = documento.a_html(informe, secciones=["Matriz de criterios evaluados"])
        self.assertTrue(html.startswith("<h1>REN-001 · v2</h1>"), html)
        self.assertIn("<h2>Matriz de criterios evaluados</h2>", html)
        self.assertIn("<td><code>REN-001</code></td>", html)
        for fuera in ("INCUMPLIDO</strong>", "Diagnóstico", "Siguiente paso"):
            self.assertNotIn(fuera, html)

    def test_enlaces_y_listas_anidadas_sin_markdown_crudo(self):
        html = documento.a_html("- Archivos en [informe.json](informe.json) · 6\n  - TRX `Cancelado` · `Failed`\n- Fin")
        self.assertEqual(html, '<ul><li>Archivos en <span class="enlace">informe.json</span> · 6'
                               "<ul><li>TRX <code>Cancelado</code> · <code>Failed</code></li></ul></li><li>Fin</li></ul>")



class ActionsPrevio(unittest.TestCase):
    def test_corrida_verde_elige_la_de_main(self):
        from demo import actions
        pedidas = []

        def github(metodo, url, cabeceras, cuerpo=None, timeout=15):
            pedidas.append((metodo, url))
            return {"workflow_runs": [{"id": 7, "html_url": "https://github.com/o/r/actions/runs/7",
                                       "head_sha": "a" * 40, "updated_at": "2026-11-27T17:53:45Z"}]}
        with mock.patch.object(actions, "load_settings", return_value={}), \
                mock.patch.object(actions, "_gh_token", return_value=None), mock.patch.object(actions, "_http_json", github):
            corrida = actions.corrida_verde("o/r")
        self.assertEqual(corrida, {"id": 7, "url": "https://github.com/o/r/actions/runs/7", "sha": "a" * 40,
                                   "fecha": "2026-11-27T17:53:45Z"})
        self.assertEqual(pedidas, [("GET", "https://api.github.com/repos/o/r/actions/workflows/devsecops.yml/runs"
                                           "?branch=main&status=success&per_page=1")])
        with mock.patch.object(actions, "load_settings", return_value={}), \
                mock.patch.object(actions, "_gh_token", return_value=None), \
                mock.patch.object(actions, "_http_json", return_value={"workflow_runs": []}), \
                self.assertRaisesRegex(RuntimeError, "verde"):
            actions.corrida_verde("o/r")

    def test_repo_origen_acepta_https_y_ssh(self):
        from demo import actions
        remoto = lambda url: mock.patch.object(actions.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=url))
        for url in ("https://github.com/o/r.git\n", "git@github.com:o/r.git\n", "https://github.com/o/r\n"):
            with remoto(url):
                self.assertEqual(actions.repo_origen(), "o/r")
        with remoto("https://dev.azure.com/o/p/_git/r\n"), self.assertRaises(RuntimeError):
            actions.repo_origen()

    def test_revision_previa_detecta_puerto_5080_ocupado(self):
        import socket
        from demo import __main__ as runner
        with socket.socket() as escucha:
            escucha.bind(("127.0.0.1", 0))
            escucha.listen()
            puerto = escucha.getsockname()[1]
            self.assertFalse(runner.puerto_libre(puerto))
        self.assertTrue(runner.puerto_libre(puerto))
        with mock.patch.object(runner, "rutas_sucias", return_value=[]), mock.patch.object(runner, "_ok"), \
                mock.patch.object(runner, "puerto_libre", return_value=False) as libre, \
                self.assertRaisesRegex(runner.Abortar, ":5080"):
            runner.revision_previa("solo-evidencia")
        libre.assert_called_once_with(5080)

    def test_focos_van_en_la_captura_con_una_entrada_por_frase(self):
        def errores(paso):
            g = deepcopy(MINIMO)
            g["escenas"][0]["pasos"] = [paso]
            return guion.validar(g)
        captura = {"tipo": "slide", "plantilla": "captura", "voz": ["Uno.", "Dos."]}
        self.assertEqual(errores({**captura, "focos": [["v1", "v2"], None]}), [])
        mal = ["a · paso 1: «focos» va en la slide «captura», con una entrada por frase de «voz»."]
        self.assertEqual(errores({**captura, "focos": ["v1"]}), mal)
        self.assertEqual(errores({"tipo": "narrar", "voz": "Hola.", "focos": ["v1"]}), mal)



class PasoApp(unittest.TestCase):
    ABRIR, CERRAR = {"tipo": "app", "titulo": "Portal de Contratos · v1"}, {"tipo": "app", "cerrar": True}

    def errores(self, pasos):
        g = deepcopy(MINIMO)
        g["escenas"][0]["pasos"] = pasos
        return guion.validar(g)

    def test_app_sin_cerrar_es_error(self):
        dentro = [{"tipo": "clic", "selector": "#btn-simular"},
                  {"tipo": "esperar", "condicion": "true", "max_s": 5, "espera_s": [0, 1]},
                  {"tipo": "narrar", "voz": "Hola.", "foco": "#estado"}]
        self.assertEqual(self.errores([self.ABRIR, *dentro, self.CERRAR]), [])
        self.assertEqual(self.errores([self.ABRIR, *dentro]), ["a: «app» sin cerrar."])
        self.assertEqual(self.errores([self.CERRAR]), ["a · paso 1: «app» cierra sin haberse abierto."])
        self.assertEqual(self.errores([{"tipo": "app"}, self.CERRAR]), ["a · paso 1: «app» necesita «titulo»."])
        self.assertEqual(guion.proyectar([self.ABRIR, self.CERRAR], {}, 1.0), 3.0)  # 1,5 s de acción cada uno

    def test_dentro_de_app_solo_clic_narrar_esperar(self):
        pasos = [self.ABRIR, {"tipo": "slide", "plantilla": "portada", "voz": "Hola."},
                 {"tipo": "app", "titulo": "Portal de Contratos · v2"}, self.CERRAR]
        self.assertEqual(self.errores(pasos), ["a · paso 2: dentro de «app» solo van clic, narrar y esperar.",
                                               "a · paso 3: dentro de «app» solo van clic, narrar y esperar."])

    def test_limpiar_detiene_el_sandbox_y_borra_sus_datos(self):
        from demo import __main__ as runner
        orden = []
        with mock.patch.object(runner, "_consola", side_effect=lambda *a, **k: orden.append(("consola", *a)) or {}), \
                mock.patch("assessment.demo_reset.clean_sandbox_data", side_effect=lambda repo: orden.append(("datos", repo)) or []), \
                mock.patch.object(runner, "reiniciar_por_http", side_effect=lambda *_: orden.append(("reinicio",)) or {}), \
                mock.patch.object(runner, "resumen_reinicio", return_value="ok"), \
                mock.patch.object(runner.powerbi, "reponer", return_value=None), \
                mock.patch.object(runner, "rutas_sucias", return_value=[]), \
                mock.patch.object(runner, "puerto_libre", return_value=True), \
                mock.patch.object(runner, "_ok"), mock.patch("builtins.print"):
            runner.limpiar(None, True)
        self.assertEqual(orden, [("consola", "POST", "/api/sandbox", {"accion": "detener"}), ("datos", runner.REPO), ("reinicio",)])

    def test_limpiar_no_da_por_reiniciado_lo_que_boards_no_retiro(self):
        # Sin token de az, el reinicio devuelve Boards «no disponible» sin fallar: la tarea de la demo sigue abierta.
        from demo import __main__ as runner
        reinicio = {"corridas": {"archivadas": 4}, "codigo_revertido": [],
                    "boards": {"disponible": False, "motivo": "az no respondió"}}
        with mock.patch.object(runner, "_consola", return_value={}), \
                mock.patch("assessment.demo_reset.clean_sandbox_data", return_value=[]), \
                mock.patch.object(runner, "reiniciar_por_http", return_value=reinicio), \
                mock.patch.object(runner.powerbi, "reponer", return_value=None), \
                mock.patch.object(runner, "rutas_sucias", return_value=[]), \
                mock.patch.object(runner, "puerto_libre", return_value=True), \
                mock.patch.object(runner, "_ok") as ok, mock.patch.object(runner, "_aviso") as aviso, \
                mock.patch("builtins.print") as imprimir:
            runner.limpiar(None, True)
        self.assertNotIn("Demo lista para volver a ejecutarse.", [c.args[0] for c in imprimir.call_args_list if c.args])
        self.assertFalse([c for c in ok.call_args_list if "Boards" in c.args[0]], "Boards sin retirar bajo un ✓")
        self.assertTrue([c for c in aviso.call_args_list if "Boards" in c.args[0]], aviso.call_args_list)

    def test_limpiar_sigue_aunque_la_terminal_ya_no_acepte_escrituras(self):
        # Una escritura puede chocar con la terminal colgada antes de que llegue el SIGHUP: el primer print de limpiar()
        # daba EIO y la restauración entera se cortaba.
        import errno
        from demo import __main__ as runner
        escritas = []

        def imprimir(*args, **kwargs):
            escritas.append(args)
            if len(escritas) == 1:
                raise OSError(errno.EIO, "Input/output error")
        with mock.patch.object(runner, "_consola", return_value={}), \
                mock.patch("assessment.demo_reset.clean_sandbox_data", return_value=[]), \
                mock.patch.object(runner, "reiniciar_por_http", return_value={}) as reinicio, \
                mock.patch.object(runner.powerbi, "reponer", return_value=None) as reponer, \
                mock.patch.object(runner, "rutas_sucias", return_value=[]), \
                mock.patch.object(runner, "puerto_libre", return_value=True), \
                mock.patch.object(runner, "_sin_terminal") as sin_terminal, \
                mock.patch("builtins.print", side_effect=imprimir):
            runner.limpiar(None, True)
        sin_terminal.assert_called_once()
        reinicio.assert_called_once()
        reponer.assert_called_once()



class PasoPestana(unittest.TestCase):
    ABRIR = {"tipo": "pestana", "destino": "corrida:v1", "titulo": "Corrida de v1"}
    CERRAR = {"tipo": "pestana", "cerrar": True}

    def errores(self, pasos):
        g = deepcopy(MINIMO)
        g["escenas"][0]["pasos"] = pasos
        return guion.validar(g)

    def test_pestana_sin_cerrar_es_error(self):
        dentro = [{"tipo": "clic", "selector": 'role=button[name="Review deployments"]'},
                  {"tipo": "esperar", "externo": "aprobacion-v1", "max_s": 300, "espera_s": [20, 60]},
                  {"tipo": "narrar", "voz": "Hola.", "foco": "#estado"},
                  {"tipo": "tarjeta", "version": "v2", "voz": "Lo medido."}]
        self.assertEqual(self.errores([self.ABRIR, *dentro, self.CERRAR]), [])
        self.assertEqual(self.errores([self.ABRIR, *dentro]), ["a: «pestana» sin cerrar."])
        self.assertEqual(self.errores([self.CERRAR]), ["a · paso 1: «pestana» cierra sin haberse abierto."])
        self.assertEqual(self.errores([{"tipo": "pestana", "titulo": "x"}, self.CERRAR]), ["a · paso 1: «pestana» necesita «destino»."])
        self.assertEqual(self.errores([{"tipo": "pestana", "destino": "publica"}, self.CERRAR]), ["a · paso 1: «pestana» necesita «titulo»."])
        self.assertEqual(guion.proyectar([self.ABRIR, self.CERRAR], {}, 1.0), 3.0)  # 1,5 s de acción cada una

    def test_dentro_de_pestana_solo_clic_narrar_esperar_y_tarjeta(self):
        pasos = [self.ABRIR, {"tipo": "slide", "plantilla": "portada", "voz": "Hola."}, {"tipo": "accion", "nombre": "despachar_v1"},
                 {"tipo": "pestana", "destino": "publica", "titulo": "La app publicada"}, self.CERRAR]
        # Pasar de una pestaña a otra no vuelve a la consola: no es un error.
        self.assertEqual(self.errores(pasos), ["a · paso 2: dentro de «pestana» solo van clic, narrar, esperar y tarjeta.",
                                               "a · paso 3: dentro de «pestana» solo van clic, narrar, esperar y tarjeta."])
        self.assertEqual(self.errores([{"tipo": "app", "titulo": "Portal"}, self.ABRIR, self.CERRAR, {"tipo": "app", "cerrar": True}]),
                         ["a · paso 2: dentro de «app» solo van clic, narrar y esperar.",
                          "a · paso 3: dentro de «app» solo van clic, narrar y esperar."])

    def test_esperar_lleva_condicion_o_externo_y_solo_uno(self):
        base = {"tipo": "esperar", "max_s": 60, "espera_s": [5, 10]}
        self.assertEqual(self.errores([{**base, "condicion": "true"}]), [])
        self.assertEqual(self.errores([{**base, "externo": "pr-v2"}]), [])
        for paso in ({**base, "condicion": "true", "externo": "pr-v2"}, base):
            self.assertEqual(self.errores([paso]), ["a · paso 1: «esperar» lleva «condicion» o «externo», uno de los dos."])

    def test_accion_y_tarjeta_piden_sus_campos(self):
        self.assertEqual(self.errores([{"tipo": "accion"}]), ["a · paso 1: «accion» necesita «nombre»."])
        self.assertEqual(self.errores([{"tipo": "tarjeta", "voz": "Lo medido."}]), ["a · paso 1: «tarjeta» necesita «version»."])
        self.assertEqual(guion.proyectar([{"tipo": "accion", "nombre": "despachar_v1"}], {}, 1.0), 0.0)
        # 2 s de voz, 1 s de acción y el respiro de 0,3 s tras la línea
        self.assertAlmostEqual(guion.proyectar([{"tipo": "tarjeta", "version": "v2", "voz": "Lo medido."}], {"Lo medido.": 2.0}, 1.0), 3.3)

    def test_claves_de_la_toma_desconocidas_son_error(self):
        # Una errata en el guion corta la toma a mitad de la grabación: la validación la ve antes de empezar.
        self.assertEqual(self.errores([{"tipo": "esperar", "externo": "pr-v4", "max_s": 60, "espera_s": [5, 10]},
                                       {"tipo": "accion", "nombre": "desplegar"},
                                       {"tipo": "pestana", "destino": "pr:v2:diff", "titulo": "x"}, self.CERRAR]),
                         ["a · paso 1: espera externa desconocida «pr-v4».", "a · paso 2: acción desconocida «desplegar».",
                          "a · paso 3: destino desconocido «pr:v2:diff»."])
        validos = ["corrida:v1", "corrida:v3", "corrida:agente-v2", "corrida:agente-v3", "pr:v2", "pr:v3:archivos", "pr:v2:checks",
                   "issues:v3", "issue:v3:SEC-DOCKER-001", "issue:v3:REN-001", "publica", "boards"]
        for destino in validos:
            self.assertEqual(self.errores([{"tipo": "pestana", "destino": destino, "titulo": "x"}, self.CERRAR]), [], destino)


class PaginaFalsa:
    """Una pestaña de Playwright: tras navegar queda en `final` si se le da (por ejemplo, el login de GitHub)."""

    ESTADO = {"velocidad": 1.25, "pausado": False, "pasoAPaso": False, "terminado": False, "transcurrido_s": 125.0,
              "indice": 1, "escena_desde_s": 120.0}

    def __init__(self, contexto, final=None):
        self.context, self.final, self.url = contexto, final, "about:blank"
        self.pedidas, self.evaluados, self.selectores, self.al_frente, self.cerrada = [], [], [], 0, False

    def goto(self, url, **_opciones):
        self.pedidas.append(url)
        self.url = self.final or url

    def bring_to_front(self):
        self.al_frente += 1

    def is_closed(self):
        return self.cerrada

    def close(self):
        self.cerrada = True

    def evaluate(self, codigo, arg=None):
        self.evaluados.append((codigo, arg))
        return dict(self.ESTADO)

    def locator(self, selector):
        from demo.__main__ import TiempoAgotado
        self.selectores.append(selector)
        loc = mock.Mock()
        loc.first.scroll_into_view_if_needed.side_effect = TiempoAgotado(f"no apareció {selector}")
        return loc


class ContextoFalso:
    def __init__(self, finales=()):
        self.finales, self.paginas = list(finales), []

    def new_page(self):
        pagina = PaginaFalsa(self, self.finales.pop(0) if self.finales else None)
        self.paginas.append(pagina)
        return pagina


class PestanasReales(unittest.TestCase):
    def corrida(self, ensayo=False):
        from demo import __main__ as runner
        corrida = runner.Corrida({"escenas": []}, {}, sin_voz=True, ensayo=ensayo)
        self.contexto = ContextoFalso()
        self.consola = PaginaFalsa(self.contexto)
        corrida.page = self.consola
        corrida.inicio_director = {"escenas": [{"id": "a", "titulo": "A", "dur_s": 60}], "velocidad": 1, "pasoAPaso": False,
                                   "total_s": {"1": 60}}
        corrida.toma = mock.Mock()
        corrida.toma.url.side_effect = lambda destino: f"https://github.com/o/r/{destino}"
        return runner, corrida

    def test_grabacion_detenida_corta_la_toma(self):
        # En el ensayo 2 screencapture se detuvo solo a los 283 s y la toma siguió 4 minutos sin video.
        runner, corrida = self.corrida()
        corrida.donde = "dictamen · paso 2"
        corrida.grabadora = mock.Mock(returncode=0)
        corrida.grabadora.poll.return_value = 0
        # El espacio libre en el corte confirma o descarta la causa probable (disco casi lleno) sin el log del sistema.
        with mock.patch.object(runner.shutil, "disk_usage", return_value=mock.Mock(free=3.3 * 2**30)), \
                self.assertRaises(runner.Abortar) as error:
            corrida.turno()
        self.assertEqual(str(error.exception), "dictamen · paso 2: la grabación se detuvo sola (screencapture terminó con "
                                               "código 0; quedan 3,3 GiB libres en el disco)")
        corrida.grabadora.poll.return_value = None  # mientras graba, el turno sigue
        corrida.turno()

    def test_pestana_que_cae_en_login_corta_la_toma(self):
        runner, corrida = self.corrida()
        self.contexto.finales = ["https://github.com/login?return_to=%2Fo%2Fr%2Fpull%2F12"]
        with self.assertRaises(runner.Abortar) as error:
            corrida._pestana({"tipo": "pestana", "destino": "pr:v2", "titulo": "PR de v2"}, {})
        self.assertIn("Iniciá sesión en GitHub dentro de demo/.perfil", str(error.exception))
        pestana = self.contexto.paginas[0]
        self.assertEqual((pestana.selectores, pestana.al_frente), ([], 0))  # ningún clic y el login nunca pasa al frente
        self.assertIs(corrida.page, self.consola)

    def test_pestana_sigue_el_reloj_del_director_y_vuelve_a_la_consola(self):
        runner, corrida = self.corrida()
        corrida._pestana({"tipo": "pestana", "destino": "corrida:v1", "titulo": "Corrida de v1"}, {})
        pestana = self.contexto.paginas[0]
        self.assertIs(corrida.page, pestana)
        self.assertEqual((pestana.pedidas, pestana.al_frente), (["https://github.com/o/r/corrida:v1"], 1))
        iniciar = [arg for codigo, arg in pestana.evaluados if "__director.iniciar" in codigo]
        self.assertEqual(iniciar, [{**corrida.inicio_director, "velocidad": 1.25, "pasoAPaso": False, "transcurrido_s": 125.0,
                                    "indice": 1, "escena_desde_s": 120.0}])
        self.assertIn(("(t) => __director.aviso(t)", "Corrida de v1"), pestana.evaluados)
        corrida._pestana({"tipo": "pestana", "destino": "corrida:v1", "titulo": "Corrida de v1"}, {})  # la misma: se reutiliza
        corrida._pestana({"tipo": "pestana", "destino": "publica", "titulo": "La app publicada"}, {})  # otra, sin pasar por la consola
        self.assertEqual(len(self.contexto.paginas), 2)
        self.assertEqual(pestana.pedidas, ["https://github.com/o/r/corrida:v1"] * 2)
        corrida._pestana({"tipo": "pestana", "cerrar": True}, {})
        self.assertIs(corrida.page, self.consola)
        self.assertEqual(self.consola.al_frente, 1)
        self.assertEqual(len([1 for codigo, _ in self.consola.evaluados if "__director.iniciar" in codigo]), 1)

    def test_selector_que_no_aparece_en_una_pestana_corta_la_toma(self):
        runner, corrida = self.corrida()
        corrida._pestana({"tipo": "pestana", "destino": "corrida:v1", "titulo": "Corrida de v1"}, {})
        with self.assertRaises(runner.Abortar) as error:
            corrida._clic({"tipo": "clic", "selector": 'role=button[name="Approve and deploy"]'}, {})
        self.assertIn("Approve and deploy", str(error.exception))
        runner, corrida = self.corrida(ensayo=True)  # el ensayo lo anota y sigue, para listar todos
        corrida._pestana({"tipo": "pestana", "destino": "corrida:v1", "titulo": "Corrida de v1"}, {})
        with mock.patch.object(runner, "_aviso"):
            corrida._clic({"tipo": "clic", "selector": 'role=button[name="Approve and deploy"]'}, {})
        self.assertEqual(len(corrida.fallos), 1)

    def test_foco_que_no_aparece_en_una_pestana_no_corta_la_toma(self):
        # Sin el foco la frase igual se entiende: cortar la toma por eso obligaría a repetir corridas y agentes.
        runner, corrida = self.corrida()
        corrida._pestana({"tipo": "pestana", "destino": "pr:v2:archivos", "titulo": "Diff de v2"}, {})
        with mock.patch.object(runner, "_aviso"), mock.patch.object(corrida, "decir") as decir:
            corrida._narrar({"tipo": "narrar", "foco": "role=heading[name=/Renovaciones/]", "voz": "El diff."}, {})
        decir.assert_called_once()
        self.assertEqual(len(corrida.fallos), 1)

    def test_pestana_que_se_recarga_retoma_el_director(self):
        # Aprobar en GitHub envía un formulario: la pestaña se recarga y su director vuelve a empezar de cero.
        runner, corrida = self.corrida()
        corrida._pestana({"tipo": "pestana", "destino": "corrida:v1", "titulo": "Corrida de v1"}, {})
        pestana = self.contexto.paginas[0]
        evaluar, cortes = pestana.evaluate, []

        def evaluate(codigo, arg=None):
            if not cortes:
                cortes.append(codigo)
                raise runner.ErrorPlaywright("Page.evaluate: Execution context was destroyed, most likely because of a navigation")
            return evaluar(codigo, arg)
        pestana.evaluate, pestana.wait_for_load_state = evaluate, lambda *_a, **_k: None
        corrida.js("() => __director.foco(null)")
        iniciar = [arg for codigo, arg in pestana.evaluados if "__director.iniciar" in codigo]
        self.assertEqual(len(iniciar), 2)  # al abrirla y al recargarse
        self.assertEqual(iniciar[1]["transcurrido_s"], 125.0)
        self.assertEqual(pestana.evaluados[-1][0], "() => __director.foco(null)")
        # Recargada entre pasos: el director nuevo no está activo y el turno lo retoma.
        pestana.evaluate = lambda codigo, arg=None: evaluar(codigo, arg) if "iniciar" in codigo else {**PaginaFalsa.ESTADO, "activo": False,
                                                                                                    "transcurrido_s": 0.0}
        corrida.ultimo_estado = dict(PaginaFalsa.ESTADO)
        pestana.evaluados.clear()
        corrida.turno()
        self.assertEqual([arg["transcurrido_s"] for codigo, arg in pestana.evaluados if "__director.iniciar" in codigo], [125.0])

    def test_recarga_que_cae_en_el_login_corta_la_toma(self):
        runner, corrida = self.corrida()
        corrida._pestana({"tipo": "pestana", "destino": "pr:v2", "titulo": "PR de v2"}, {})
        pestana = self.contexto.paginas[0]

        def evaluate(codigo, arg=None):
            pestana.url = "https://github.com/login?return_to=%2Fo%2Fr%2Fpull%2F12"
            raise runner.ErrorPlaywright("Execution context was destroyed, most likely because of a navigation")
        pestana.evaluate, pestana.wait_for_load_state = evaluate, lambda *_a, **_k: None
        with self.assertRaises(runner.Abortar) as error:
            corrida.js("() => __director.foco(null)")
        self.assertIn("Iniciá sesión en GitHub dentro de demo/.perfil", str(error.exception))

    def _boards_que_renueva_la_sesion(self, al_esperar):
        """PaginaFalsa.locator cuyo wait_for corre al_esperar(pagina, selector): así se ve qué pasa mientras espera."""
        def locator(pagina, selector):
            loc = mock.Mock()
            loc.first.wait_for.side_effect = lambda **_k: al_esperar(pagina, selector)
            return loc
        return mock.patch.object(PaginaFalsa, "locator", locator)

    def test_boards_espera_el_work_item_antes_de_iniciar_el_director(self):
        # Ensayo 6: al abrir, Boards renueva la sesión de Entra (pasa por el login y recarga, ~4 s); el director iniciado
        # tras el primer «load» se perdió con la recarga, la captura salió en blanco y la frase devolvió None.
        from demo.toma import BOARDS
        runner, corrida = self.corrida()
        corrida.toma.url.side_effect = lambda destino: BOARDS
        with self._boards_que_renueva_la_sesion(lambda pagina, selector: pagina.evaluados.append(("esperó", selector))):
            corrida._pestana({"tipo": "pestana", "destino": "boards", "titulo": "Azure Boards"}, {})
        pestana = self.contexto.paginas[0]
        self.assertEqual(pestana.evaluados[0], ("esperó", ".work-item-form-header"))
        self.assertTrue(any("__director.iniciar" in codigo for codigo, _ in pestana.evaluados[1:]))

    def test_boards_que_no_termina_de_cargar_corta_la_toma_con_mensaje(self):
        from demo.toma import BOARDS
        runner, corrida = self.corrida()
        corrida.toma.url.side_effect = lambda destino: BOARDS

        def no_aparece(pagina, selector):
            raise runner.TiempoAgotado(f"no apareció {selector}")
        with self._boards_que_renueva_la_sesion(no_aparece), self.assertRaises(runner.Abortar) as error:
            corrida._pestana({"tipo": "pestana", "destino": "boards", "titulo": "Azure Boards"}, {})
        self.assertIn("la pestaña boards no terminó de cargar", str(error.exception))

    def test_sesion_de_boards_vigente_aunque_pase_por_el_login(self):
        from demo import __main__ as runner
        from demo.toma import BOARDS
        contexto = ContextoFalso([None, "https://login.microsoftonline.com/x/oauth2/v2.0/authorize?client_id=y"])

        def vuelve_al_work_item(pagina, selector):
            pagina.url = BOARDS
        with self._boards_que_renueva_la_sesion(vuelve_al_work_item):
            self.assertEqual(runner.sesiones_vencidas(contexto), [])

    def test_frase_que_pierde_una_recarga_se_repite_sin_cortar_la_toma(self):
        # Defensa: si una pestaña se recarga a mitad de la frase, la promesa de la frase desaparece con la página.
        runner, corrida = self.corrida()
        corrida.clips = {"Hola.": {"archivo": None, "duracion": 4.0}}
        corrida.carpeta, corrida.donde, corrida.pestana = Path("capturas"), "boards · paso 2", "boards"
        corrida.ultimo_estado = dict(PaginaFalsa.ESTADO)
        llamadas = []

        def js(codigo, arg=None):
            llamadas.append(codigo)
            if codigo == "() => window.__demoLinea":
                return None
            return dict(PaginaFalsa.ESTADO) if "estado()" in codigo and codigo != runner.LINEA else 4.0
        corrida.js, corrida.capturar, corrida.page = js, lambda texto, **_k: None, mock.Mock(url="https://dev.azure.com/o/p")
        fila = {"narracion_s": 0.0}
        corrida.decir("Hola.", fila)
        self.assertEqual(fila["narracion_s"], 4.0)
        self.assertEqual(llamadas[-2:], ["(o) => __director.iniciar(o)", runner.LINEA])
        self.assertEqual(len(corrida.fallos), 1)

    def test_sesiones_vencidas_nombra_el_servicio(self):
        from demo import __main__ as runner
        from demo.toma import BOARDS
        contexto = ContextoFalso(["https://github.com/login?return_to=%2Fsettings%2Fprofile",
                                  "https://login.microsoftonline.com/common/oauth2/authorize?client_id=x"])
        self.assertEqual(runner.sesiones_vencidas(contexto), ["Iniciá sesión en GitHub dentro de demo/.perfil",
                                                              "Iniciá sesión en Azure DevOps dentro de demo/.perfil"])
        self.assertEqual([p.pedidas for p in contexto.paginas], [["https://github.com/settings/profile"], [BOARDS]])
        self.assertTrue(all(p.cerrada for p in contexto.paginas))
        self.assertEqual(runner.sesiones_vencidas(ContextoFalso()), [])
        self.assertEqual(runner.pagina_de_login("https://app.vssps.visualstudio.com/_signin?realm=dev.azure.com"), "Azure DevOps")
        self.assertIsNone(runner.pagina_de_login("https://github.com/o/r/pull/12"))

    def test_en_una_pestana_la_voz_va_dentro_de_la_pagina(self):
        # Desde github.com, un mp3 en http://127.0.0.1 choca con el contenido mixto y con el acceso a la red local.
        from demo import __main__ as runner
        with tempfile.TemporaryDirectory() as carpeta:
            archivo = Path(carpeta) / ("a" * 40 + ".mp3")
            archivo.write_bytes(b"ID3")
            corrida = runner.Corrida({"escenas": []}, {"Hola.": {"archivo": archivo, "duracion": 1.0}}, sin_voz=False, ensayo=False)
            urls = []
            corrida.js = lambda codigo, arg=None, en=None: urls.append(arg[1]) or 1.0
            corrida.decir("Hola.", {"narracion_s": 0.0})
            corrida.pestana = "pr:v2"
            corrida.decir("Hola.", {"narracion_s": 0.0})
        self.assertEqual(urls, [f"{runner.CONSOLA}/__demo/voz/{archivo.name}", "data:audio/mpeg;base64,SUQz"])

    def test_tarjeta_muestra_lo_medido_mientras_narra(self):
        from demo import __main__ as runner
        corrida = runner.Corrida({"escenas": []}, {"Lo medido.": {"archivo": None, "duracion": 1.0}}, sin_voz=True, ensayo=False)
        llamadas = []
        corrida.js = lambda codigo, arg=None, en=None: llamadas.append((codigo, arg)) or 1.0
        datos = {"titulo": "Agente de v2 · PR #12", "filas": [["Archivos cambiados", "2"]]}
        corrida.toma = mock.Mock(datos_tarjeta=mock.Mock(return_value=datos))
        corrida._tarjeta({"tipo": "tarjeta", "version": "v2", "voz": "Lo medido."}, {"narracion_s": 0.0})
        orden = [("tarjeta", arg) if "__director.tarjeta" in codigo else ("voz", arg[0]) for codigo, arg in llamadas
                 if "__director.tarjeta" in codigo or codigo == runner.LINEA]
        self.assertEqual(orden, [("tarjeta", datos), ("voz", "Lo medido."), ("tarjeta", None)])
        corrida.toma.datos_tarjeta.assert_called_once_with("v2")

    def test_accion_la_hace_la_toma(self):
        from demo import __main__ as runner
        corrida = runner.Corrida({"escenas": []}, {}, sin_voz=True, ensayo=False)
        corrida.toma = mock.Mock()
        corrida._accion({"tipo": "accion", "nombre": "despachar_v3"}, {})
        corrida.toma.accion.assert_called_once_with("despachar_v3")


class EsperaExterna(unittest.TestCase):
    INICIO = 1100.0

    def corrida(self, ensayo=False):
        from demo import __main__ as runner
        reloj = [self.INICIO]
        corrida = runner.Corrida({"escenas": []}, {"Mientras.": {"archivo": None, "duracion": 3.0}}, sin_voz=True, ensayo=ensayo)
        self.llamadas = []

        def js(codigo, arg=None, en=None):
            self.llamadas.append((codigo, arg))
            if codigo == runner.LINEA:
                reloj[0] += 3.0
                return 3.0
            if "__director.esperar(500)" in codigo:
                reloj[0] += 0.5
            return {"transcurrido_s": reloj[0], "velocidad": 1, "pasoAPaso": False, "pausado": False, "terminado": False}
        corrida.js = js
        corrida.t0_grabacion = 1000.0
        corrida.ultimo_clic = reloj[0]
        corrida.toma = mock.Mock()
        parche = mock.patch.object(runner.time, "monotonic", lambda: reloj[0])
        parche.start()
        self.addCleanup(parche.stop)
        return runner, corrida, reloj

    def test_sin_grabar_no_registra_segmentos(self):
        # Sin grabación no hay video que comprimir.
        runner, corrida, reloj = self.corrida()
        corrida.t0_grabacion = None
        corrida.toma.listo.side_effect = lambda clave: reloj[0] >= self.INICIO + 40
        corrida._esperar({"tipo": "esperar", "externo": "pr-v2", "voz_mientras": "Mientras.", "max_s": 900, "espera_s": [30, 90]},
                         {"espera_s": 0.0, "narracion_s": 0.0})
        self.assertEqual(corrida.segmentos, [])

    def test_grabacion_detenida_durante_una_espera_corta_la_toma(self):
        # Las esperas de GitHub duran minutos: sin video no se las espera.
        runner, corrida, _reloj = self.corrida()
        corrida.toma.listo.return_value = False
        corrida.toma.faltantes.return_value = ["el pedido de aprobación"]
        corrida.grabadora = mock.Mock(returncode=1)
        corrida.grabadora.poll.return_value = 1
        with mock.patch.object(runner, "_aviso"), self.assertRaises(runner.Abortar) as error:
            corrida._esperar({"tipo": "esperar", "externo": "aprobacion-v1", "max_s": 1500, "espera_s": [300, 900]},
                             {"espera_s": 0.0, "narracion_s": 0.0})
        self.assertIn("la grabación se detuvo sola (screencapture terminó con código 1", str(error.exception))

    def test_espera_externa_agotada_corta_la_toma(self):
        # La toma no se queda esperando a GitHub en silencio: agotada la espera, se corta nombrando lo que falta.
        runner, corrida, _reloj = self.corrida()
        corrida.toma.listo.return_value = False
        corrida.toma.faltantes.return_value = ["el pedido de aprobación del job «Desplegar v1»"]
        with mock.patch.object(runner, "_aviso"), self.assertRaises(runner.Abortar) as error:
            corrida._esperar({"tipo": "esperar", "externo": "aprobacion-v1", "max_s": 10, "espera_s": [5, 10]},
                             {"espera_s": 0.0, "narracion_s": 0.0})
        self.assertIn("«aprobacion-v1» siguió pendiente 10 s; falta: el pedido de aprobación del job «Desplegar v1»",
                      str(error.exception))
        self.assertEqual([codigo for codigo, _ in self.llamadas if "__director.pausar" in codigo], [])

    def acelerados(self):
        return [arg for codigo, arg in self.llamadas if "__director.acelerado" in codigo]

    def test_esperar_externo_registra_solo_la_cola_muda(self):
        runner, corrida, reloj = self.corrida()
        corrida.toma.listo.side_effect = lambda clave: reloj[0] >= self.INICIO + 40
        corrida._esperar({"tipo": "esperar", "externo": "pr-v2", "voz_mientras": "Mientras.", "max_s": 900, "espera_s": [30, 90]},
                         {"espera_s": 0.0, "narracion_s": 0.0})
        self.assertEqual(len(corrida.segmentos), 1)
        segmento = corrida.segmentos[0]
        self.assertEqual(segmento["inicio_s"], 100.0)
        self.assertEqual(segmento["voz_fin_s"] - segmento["inicio_s"], 3)
        self.assertEqual(segmento["fin_s"] - segmento["inicio_s"], 40)
        acelerados = self.acelerados()
        self.assertEqual(len(acelerados), 2)
        self.assertIsInstance(acelerados[0], (int, float))
        self.assertIsNone(acelerados[1])
        corrida.toma.listo.assert_called_with("pr-v2")
        self.assertLessEqual(corrida.toma.listo.call_count, 9)  # a GitHub se le pregunta cada 5 s, no cada medio segundo

    def test_cola_corta_no_muestra_el_distintivo(self):
        # El video final deja a 1× las colas de hasta 20 s: ahí «⏩ m:ss reales» mentiría.
        runner, corrida, reloj = self.corrida()
        corrida.toma.listo.side_effect = lambda clave: reloj[0] >= self.INICIO + 13
        corrida._esperar({"tipo": "esperar", "externo": "ci-del-merge", "voz_mientras": "Mientras.", "max_s": 900,
                          "espera_s": [10, 30]}, {"espera_s": 0.0, "narracion_s": 0.0})
        self.assertEqual(self.acelerados(), [])
        self.assertEqual(corrida.segmentos, [{"inicio_s": 100.0, "voz_fin_s": 103.0, "fin_s": 115.0}])

    def test_espera_externa_sigue_si_github_tropieza_y_corta_si_rechaza(self):
        runner, corrida, reloj = self.corrida()
        caida = urllib.error.HTTPError("u", 502, "Bad Gateway", {}, None)
        self.addCleanup(caida.close)
        respuestas = [urllib.error.URLError("timed out"), caida, True]

        def listo(_clave):
            respuesta = respuestas.pop(0)
            if isinstance(respuesta, Exception):
                raise respuesta
            return respuesta
        corrida.toma.listo.side_effect = listo
        corrida._esperar({"tipo": "esperar", "externo": "pr-v2", "max_s": 900, "espera_s": [5, 10]}, {"espera_s": 0.0, "narracion_s": 0.0})
        self.assertEqual(respuestas, [])
        rechazo = urllib.error.HTTPError("u", 401, "Unauthorized", {}, None)
        self.addCleanup(rechazo.close)
        corrida.toma.listo.side_effect = rechazo
        with self.assertRaises(runner.Abortar) as error:
            corrida._esperar({"tipo": "esperar", "externo": "pr-v2", "max_s": 900, "espera_s": [5, 10]},
                             {"espera_s": 0.0, "narracion_s": 0.0})
        self.assertIn("HTTP 401", str(error.exception))

    def test_espera_externa_agotada_nombra_lo_que_falta(self):
        runner, corrida, _reloj = self.corrida(ensayo=True)
        corrida.toma.listo.return_value = False
        corrida.toma.faltantes.return_value = ["Alcance del agente"]
        with mock.patch.object(runner, "_aviso"):
            corrida._esperar({"tipo": "esperar", "externo": "pr-v2", "max_s": 10, "espera_s": [5, 10]},
                             {"espera_s": 0.0, "narracion_s": 0.0})
        self.assertEqual(len(corrida.fallos), 1)
        self.assertIn("Alcance del agente", corrida.fallos[0])
        corrida.toma.faltantes.assert_called_once_with("pr-v2")
        self.assertEqual(self.acelerados(), [])  # 10 s de cola: ni distintivo ni segmento que comprimir

if __name__ == "__main__":
    unittest.main()
