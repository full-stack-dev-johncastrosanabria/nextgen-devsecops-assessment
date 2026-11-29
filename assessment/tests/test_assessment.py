import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch
import urllib.error
from urllib.parse import parse_qs, urlsplit
import zipfile

import httpx2
from anthropic import AsyncAnthropic
from openai import AsyncAzureOpenAI

from assessment.analytics import analyze_observability_agent, build_powerbi_metrics, render_powerbi_csv
from assessment.ci import matches_expected
from assessment.demo_reset import execute_demo_reset, restore_latest_archive
from assessment.evidence import APP, CRITERION, PROJECT, collect, read_cobertura
from assessment.integrations import audit_repo_governance, fetch_github_context, fetch_sonarqube_context, parse_boards_criteria
from assessment.policy import evaluate, evaluate_criteria_matrix, source_tests
from assessment.powerbi_cloud import _build_executive_pbix, sync_powerbi_cloud
from assessment.vulnerabilities import (
    apply_vuln_remediation,
    audit_post_mitigation_agent,
    generate_vuln_remediation,
    revert_vuln_remediation,
    scan_vulnerabilities,
    triage_vulnerabilities,
)
from assessment.remediation import (
    apply_local_remediation,
    close_github_remediation_prs,
    create_github_remediation_pr,
    dispatch_remediation_agent,
    generate_remediation,
    revert_local_remediation,
)
from assessment.workflow import (
    _resolve_human_decision,
    AZURE_KEYS,
    AnthropicClient,
    DecisionAlreadyResolved,
    OpenAIChatCompletionClient,
    Request,
    build_eight_stages,
    reopen_governance_decision,
    resolve_boards_closure,
    resolve_human_decision,
    run,
)

ROOT = Path(__file__).resolve().parents[2]


def copy_version(source: Path, root: Path) -> None:
    for path in (APP, PROJECT.parent):
        shutil.copytree(source / path, root / path, ignore=shutil.ignore_patterns("bin", "obj", "TestResults"))


class CollectionErrors(unittest.TestCase):
    def test_version_del_entorno_no_llega_a_msbuild(self):
        # MSBuild toma cada variable de entorno como propiedad: VERSION=v1, la del paso de la compuerta, rompía la restauración.
        entornos = []

        def fake_dotnet(cmd, **kwargs):
            entornos.append(kwargs["env"])
            return subprocess.CompletedProcess(cmd, 1)

        real_run = subprocess.run
        with (tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"VERSION": "v1", "Version": "v1"}),
              patch("assessment.evidence.subprocess.run",
                    side_effect=lambda cmd, **kw: fake_dotnet(cmd, **kw) if cmd[0] == "dotnet" else real_run(cmd, **kw))):
            collect(ROOT / "v1", Path(tmp))
        self.assertEqual(len(entornos), 1)
        self.assertEqual([clave for clave in entornos[0] if clave.upper() == "VERSION"], [])

    def test_absent_or_invalid_trx_and_old_report(self):
        for report, diagnostic in [(None, "TRX_AUSENTE"), ("<rota", "TRX_INVALIDO"),
                                   ("<TestRun/>", "TRX_INVALIDO")]:
            with self.subTest(report=report), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp)
                (output / "resultados.trx").write_text("TRX de otra ejecución", encoding="utf-8")

                def fake_dotnet(cmd, **kwargs):
                    directory = Path(cmd[cmd.index("--results-directory") + 1])
                    self.assertIn("-p:ContinuousIntegrationBuild=false", cmd)
                    self.assertEqual(kwargs["env"].get("DOTNET_CLI_UI_LANGUAGE"), "en")
                    self.assertEqual(kwargs["env"].get("VSLANG"), "1033")
                    self.assertEqual(kwargs["env"].get("LC_MESSAGES"), "C")
                    self.assertNotIn("ANTHROPIC_API_KEY", kwargs["env"])
                    self.assertNotEqual(directory, output)
                    self.assertFalse((directory / "resultados.trx").exists())
                    if report:
                        (directory / "resultados.trx").write_text(report, encoding="utf-8")
                    else:
                        kwargs["stdout"].write(b"Program.cs(1,1): error CS1002: ; expected\n")
                    return subprocess.CompletedProcess(cmd, 1)

                real_run = subprocess.run
                with (patch.dict(os.environ, {"ANTHROPIC_API_KEY": "secret-should-not-leak"}),
                      patch("assessment.evidence.subprocess.run",
                            side_effect=lambda cmd, **kw: fake_dotnet(cmd, **kw) if cmd[0] == "dotnet" else real_run(cmd, **kw))):
                    evidence = collect(ROOT / "v1", output)
                codes = {item["codigo"] for item in evidence.diagnostics}
                self.assertIn(diagnostic, codes)
                if report is None:
                    self.assertIn("ERROR_COMPILACION_O_RESTAURACION", codes)
                self.assertEqual(evidence.results, [])
                self.assertEqual(evaluate(evidence, source_tests(evidence.sources))["veredicto"], "EVIDENCIA_INSUFICIENTE")


@unittest.skipUnless(shutil.which("dotnet"), "requiere dotnet")
class DotnetIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.directory = Path(tmp.name)
        cls.renamed = cls.directory / "carpeta-sin-numero"
        copy_version(ROOT / "v2", cls.renamed)
        cls.failed = collect(cls.renamed, cls.directory / "runs")

    def test_renamed_project_keeps_functional_failure(self):
        evidence = self.failed
        verdict = evaluate(evidence, source_tests(evidence.sources))
        self.assertEqual(evidence.identity["version"], "carpeta-sin-numero")
        self.assertEqual(evidence.identity["codigo_dotnet"], 1)
        self.assertTrue(evidence.identity["sha256_archivos"])
        self.assertEqual(verdict["veredicto"], "INCUMPLIDO")
        theories = [row for row in evidence.results if row.method.endswith(".ActivoGeneraUnSoloAviso")]
        self.assertEqual(len({row.execution_id for row in theories}), 3)
        self.assertEqual(len({row.name for row in theories}), 3)

    def test_unrelated_exception_and_ambiguous_or_skipped_result(self):
        target = next(row for row in self.failed.results if row.outcome == "Failed")
        for rows in ([replace(target, error="System.InvalidOperationException: otro problema")],
                     [replace(target, stack=target.stack.replace(":line 26", ":line 24"))],
                     [target, replace(target, execution_id="duplicado")],
                     [replace(target, outcome="NotExecuted")]):
            with self.subTest(rows=rows):
                evidence = replace(self.failed, results=rows, diagnostics=[])
                verdict = evaluate(evidence, source_tests(evidence.sources))
                self.assertEqual(verdict["veredicto"], "EVIDENCIA_INSUFICIENTE")
                if len(rows) == 1 and rows[0].outcome == "Failed":
                    self.assertEqual(evidence.diagnostics[0]["codigo"], "RESULTADO_DEL_CASO_NO_CONCLUYENTE")

    def test_explicit_link_alone_does_not_cover_cancellation(self):
        evidence = replace(self.failed, results=[replace(row, outcome="Passed") for row in self.failed.results])
        sources = {path: code.replace("Caso(true, 7)", "Caso(false, 7)") for path, code in evidence.sources.items()}
        verdict = evaluate(evidence, source_tests(sources))
        self.assertTrue(verdict["referencias"][0]["vinculada"])
        self.assertEqual(verdict["veredicto"], "EVIDENCIA_INSUFICIENTE")

    def test_ci_only_accepts_the_known_v2_failure(self):
        self.assertTrue(matches_expected(self.failed, "v2"))
        for rows in (
            [replace(row, error="Error ajeno a REN-001") for row in self.failed.results],
            [replace(row, outcome="Failed") for row in self.failed.results],
        ):
            with self.subTest(rows=rows):
                self.assertFalse(matches_expected(replace(self.failed, results=rows, diagnostics=[]), "v2"))

    def test_real_maf_tool_dispatch_with_stubbed_azure_http(self):
        evidence = self.failed
        test = next(test for test in source_tests(evidence.sources) if test.linked)
        result = next(row for row in evidence.results if row.method == test.method)
        pending = iter([
            ("buscar_pruebas_vinculadas", {}),
            ("inspeccionar_prueba", {"prueba": test.ref}),
            ("listar_resultados", {}),
        ])
        observed = []

        def reply(request):
            body = json.loads(request.content)
            observed.append(body)
            message = {"role": "assistant"}
            if tool := next(pending, None):
                name, args = tool
                message["tool_calls"] = [{"id": f"call_{len(observed)}", "type": "function",
                                          "function": {"name": name, "arguments": json.dumps(args)}}]
                reason = "tool_calls"
            else:
                message["content"] = json.dumps({
                    "explicacion": "Comparé la aserción con el fallo del TRX.",
                    "referencias": [{"prueba": test.ref, "ejecuciones": [result.execution_id]},
                                    {"prueba": "../otro.cs:1", "ejecuciones": [result.execution_id]}],
                })
                reason = "stop"
            return httpx2.Response(200, json={"id": "chatcmpl-local", "object": "chat.completion",
                                             "created": 0, "model": "stub",
                                             "choices": [{"index": 0, "message": message, "finish_reason": reason}]})

        async def execute():
            async with httpx2.AsyncClient(transport=httpx2.MockTransport(reply)) as http:
                async with AsyncAzureOpenAI(
                    azure_endpoint="https://mock.openai.azure.com", api_version="2024-10-21",
                    api_key="test", http_client=http,
                ) as azure:
                    with (patch.dict(os.environ, {"ASSESSMENT_PROVIDER": "azure", **dict(zip(AZURE_KEYS, ("https://mock.openai.azure.com", "stub", "test")))}),
                          patch("assessment.workflow.collect", return_value=evidence),
                          patch("assessment.workflow.OpenAIChatCompletionClient",
                                return_value=OpenAIChatCompletionClient(model="stub", async_client=azure))):
                        return await run(Request(evidence.root, evidence.directory.parent, True))

        report = asyncio.run(execute())
        qa = report["investigacion"]
        self.assertEqual(qa["estado"], "COMPLETADA", qa)
        self.assertEqual([call["herramienta"] for call in qa["llamadas"]],
                         ["buscar_pruebas_vinculadas", "inspeccionar_prueba", "listar_resultados"])
        self.assertEqual(len(observed), 4)
        self.assertTrue(qa["referencias"][0]["correlacion_valida"])
        self.assertTrue(qa["referencias"][0]["cubre_criterio"])
        self.assertFalse(qa["referencias"][1]["correlacion_valida"])
        self.assertEqual(report["veredicto"], "INCUMPLIDO")

    def test_anthropic_tool_dispatch_with_structured_output(self):
        evidence = self.failed
        model = "claude-sonnet-4-6"
        test = next(test for test in source_tests(evidence.sources) if test.linked)
        result = next(row for row in evidence.results if row.method == test.method)
        requests = []

        def reply(request):
            body = json.loads(request.content)
            requests.append(body)
            if len(requests) == 1:
                content = [{"type": "tool_use", "id": "toolu_fake", "name": "listar_resultados", "input": {}}]
                reason = "tool_use"
            else:
                content = [{"type": "text", "text": json.dumps({
                    "explicacion": "El TRX contiene el fallo de la prueba vinculada.",
                    "referencias": [{"prueba": test.ref, "ejecuciones": [result.execution_id]}],
                })}]
                reason = "end_turn"
            return httpx2.Response(200, json={"id": "msg_fake", "type": "message", "role": "assistant",
                                             "model": model, "content": content, "stop_reason": reason,
                                             "usage": {"input_tokens": 20, "output_tokens": 10}})

        async def execute():
            async with httpx2.AsyncClient(transport=httpx2.MockTransport(reply)) as http:
                async with AsyncAnthropic(api_key="test", http_client=http) as anthropic:
                    with (patch.dict(os.environ, {"ASSESSMENT_PROVIDER": "anthropic",
                                                  "ANTHROPIC_API_KEY": "test", "ANTHROPIC_CHAT_MODEL": model}),
                          patch("assessment.workflow.collect", return_value=evidence),
                          patch("assessment.workflow.AnthropicClient",
                                return_value=AnthropicClient(model=model, anthropic_client=anthropic))):
                        return await run(Request(evidence.root, evidence.directory.parent, True))

        report = asyncio.run(execute())
        qa = report["investigacion"]
        self.assertEqual(qa["estado"], "COMPLETADA", qa)
        self.assertEqual(qa["proveedor"], "anthropic")
        self.assertEqual([call["herramienta"] for call in qa["llamadas"]], ["listar_resultados"])
        self.assertEqual(len(requests), 2)
        output_format = requests[0]["output_config"]["format"]
        self.assertEqual(output_format["type"], "json_schema")
        prompt_text = json.dumps(requests[0]["messages"], ensure_ascii=False)
        self.assertNotIn(evidence.identity["id"], prompt_text)
        self.assertIn("listar_resultados", json.dumps(requests[0].get("system", ""), ensure_ascii=False))
        schema = output_format["schema"]
        self.assertIs(schema["additionalProperties"], False)
        self.assertIs(schema["$defs"]["Reference"]["additionalProperties"], False)
        self.assertEqual(requests[1]["messages"][-1]["content"][0]["type"], "tool_result")
        self.assertTrue(qa["referencias"][0]["correlacion_valida"])
        self.assertEqual(report["veredicto"], "INCUMPLIDO")

    def test_devsecops_parallel_branches_and_human_approval_checkpoint(self):
        fake_cloud = {
            "habilitado": True,
            "politica_version": "REN-001.v2",
            "boards": {"disponible": True, "id": 1, "referencia": "AB#1", "titulo": "Excluir cancelados", "url": "https://dev.azure.com/org/proj/_workitems/edit/1"},
            "github": {
                "disponible": True, "repositorio": "org/repo", "url_repositorio": "https://github.com/org/repo",
                "pull_request": {"numero": 1, "estado": "merged", "referencias_boards": ["AB#1"], "url": "https://github.com/org/repo/pull/1"},
                "pipeline_ci": {"run_id": 10, "url": "https://github.com/org/repo/actions/runs/10"},
                "seguridad_origen": {"dependabot_configurado": True, "code_scanning": {"estado": "activo", "alertas_abiertas": 0, "hallazgos": []}},
            },
            "azure": {
                "disponible": True,
                "despliegue": {"recurso": "ca-appcontratos", "estado": "Succeeded", "revision_activa": "ca--rev1", "version_app": "v2", "url": "https://ca.azurecontainerapps.io", "https_exclusivo": True, "identidad_administrada": "None"},
                "defender": {"https_exclusivo_verificado": True, "hallazgos": [{"codigo": "AZ-POSTURE-MI-001", "alcance": "recurso", "severidad": "Baja", "detalle": "Sin Managed Identity"}]},
                "telemetria": {"disponible": True, "total_solicitudes": 12, "fallos_5xx": 0, "tasa_error_pct": 0.0, "latencia_promedio_ms": 18.4},
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            local_ev = replace(self.failed, directory=out_dir / "demo_run", identity={**self.failed.identity, "id": "demo_run"})
            local_ev.directory.mkdir(parents=True)
            with (patch("assessment.workflow.collect", return_value=local_ev),
                  patch("assessment.workflow.collect_devsecops_context", return_value=fake_cloud)):
                report = asyncio.run(run(Request(local_ev.root, out_dir, agent=False, devsecops=True)))
            (local_ev.directory / "informe.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")

            self.assertEqual(len(report["etapas_devsecops"]), 8)
            self.assertIn("pregunta", report["etapas_devsecops"][0])
            self.assertIn("datos", report["etapas_devsecops"][0])
            self.assertEqual(report["etapas_devsecops"][0]["bloque"], "DevSec")
            self.assertEqual(report["etapas_devsecops"][4]["bloque"], "CloudOps")
            self.assertEqual(report["investigacion_secops"]["estado"], "SOLO_EVIDENCIA")
            self.assertEqual(report["investigacion_secops"]["hallazgos"][0]["alcance"], "recurso")
            self.assertEqual(report["investigacion_gobernanza"]["estado"], "SOLO_EVIDENCIA")
            self.assertEqual(report["investigacion_gobernanza"]["decision_sugerida"], "BLOQUEAR_REGRESION")
            self.assertEqual(report["accion_propuesta"]["estado"], "PENDIENTE_APROBACION")
            self.assertTrue((local_ev.directory / "checkpoint_aprobacion.json").is_file())

            with (patch("assessment.workflow.APPROVAL_LOCK", out_dir / "approvals.sqlite3"),
                  patch("assessment.workflow.upsert_boards_task", return_value={
                "operacion": "creada", "work_item_id": 7, "referencia": "AB#7",
                "fingerprint": report["accion_propuesta"]["fingerprint"], "url": "https://dev.azure.com/org/proj/_workitems/edit/7",
            }) as upsert):
                approved = resolve_human_decision(local_ev.directory, approve=True, note="Aprobado en comité")
                self.assertEqual(resolve_human_decision(local_ev.directory, approve=True), approved)
                with self.assertRaises(DecisionAlreadyResolved):
                    resolve_human_decision(local_ev.directory, approve=False)
                upsert.assert_called_once()
            self.assertEqual(approved["accion_propuesta"]["estado"], "APROBADA")
            self.assertEqual(approved["accion_propuesta"]["boards_resultado"]["referencia"], "AB#7")


    def test_el_informe_guarda_la_rama_evaluada(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            local_ev = replace(self.failed, directory=out_dir / "rama_run", identity={**self.failed.identity, "id": "rama_run"})
            local_ev.directory.mkdir(parents=True)
            with (patch("assessment.workflow.collect", return_value=local_ev),
                  patch("assessment.workflow.rama_local", return_value="demo/toma-20261128-153000")):
                report = asyncio.run(run(Request(local_ev.root, out_dir, agent=False, devsecops=False)))
        self.assertEqual(report["ejecucion"]["rama"], "demo/toma-20261128-153000")
        self.assertIs(report["ejecucion"]["rama_de_toma"], True)


class CompuertaDeEvidencia(unittest.TestCase):
    def correr(self, version, veredicto, pasa):
        from assessment import compuerta
        with tempfile.TemporaryDirectory() as tmp:
            resumen = Path(tmp) / "resumen.md"
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(resumen)}), \
                    patch.object(compuerta, "collect", return_value=Mock()) as recolectar, \
                    patch.object(compuerta, "source_tests", return_value=[]), \
                    patch.object(compuerta, "evaluate", return_value={"veredicto": veredicto}), \
                    patch.object(compuerta, "matches_expected", return_value=pasa) as cumple, \
                    redirect_stdout(io.StringIO()) as salida:
                codigo = compuerta.main([version, str(Path(tmp) / "evidencia")])
            texto = resumen.read_text(encoding="utf-8")
        self.assertEqual(recolectar.call_args.args[0], Path(version))
        self.assertEqual(cumple.call_args.args[1:], (version, compuerta.VERIFICADO))  # exige VERIFICADO, no lo sembrado
        return codigo, salida.getvalue(), texto

    def test_compuerta_deja_pasar_solo_verificado(self):
        codigo, salida, resumen = self.correr("v1", "VERIFICADO", True)
        self.assertEqual(codigo, 0)
        self.assertIn("::notice title=Compuerta de evidencia::Compuerta de evidencia (v1): VERIFICADO. Se puede desplegar.", salida)
        self.assertIn("### Compuerta de evidencia (v1): VERIFICADO", resumen)
        codigo, salida, resumen = self.correr("v3", "EVIDENCIA_INSUFICIENTE", False)
        self.assertEqual(codigo, 1)
        self.assertIn("::error title=Compuerta de evidencia::Compuerta de evidencia (v3): EVIDENCIA_INSUFICIENTE. No puede desplegarse.", salida)
        self.assertIn("### Compuerta de evidencia (v3): EVIDENCIA_INSUFICIENTE", resumen)


class AgenteAlAprobar(unittest.TestCase):
    TOMA = "demo/toma-20261128-153000"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("commit", "-q", "--allow-empty", "-m", "base")
        self.git("switch", "-q", "-c", self.TOMA)
        self.llamadas: list[tuple[str, str, object]] = []

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

    def informe(self, veredicto="INCUMPLIDO", rama=TOMA):
        return {"veredicto": veredicto, "ejecucion": {"id": "corrida", "version": "v2", "rama": rama, "rama_de_toma": True}}

    def api(self, respuestas):
        def falso(method, url, headers, body=None, timeout=15):
            self.llamadas.append((method, url, body))
            for (metodo, fragmento), respuesta in respuestas.items():
                if metodo == method and fragmento in url:
                    if isinstance(respuesta, Exception):
                        raise respuesta
                    return respuesta(url) if callable(respuesta) else respuesta
            return {}
        return falso

    def despachar(self, respuestas, informe=None):
        with (patch("assessment.integrations._gh_token", return_value="t"),
              patch("assessment.integrations._http_json", side_effect=self.api(respuestas))):
            return dispatch_remediation_agent(informe or self.informe(), 41, {"GITHUB_REPO": "o/r"},
                                              repo_root=self.repo, espera_s=0)

    def posts(self):
        return [(url, body) for metodo, url, body in self.llamadas if metodo == "POST"]

    def error_http(self, codigo):
        error = urllib.error.HTTPError("https://api.github.com", codigo, "error", {}, None)
        self.addCleanup(error.close)
        return error

    def test_aprobar_un_incumplido_lanza_al_agente_en_la_rama_de_toma(self):
        resultado = self.despachar({("POST", "/dispatches"): {
            "workflow_run_id": 9, "html_url": "https://github.com/o/r/actions/runs/9"}})
        self.assertEqual(self.posts(), [("https://api.github.com/repos/o/r/actions/workflows/agente.yml/dispatches",
                                         {"ref": self.TOMA, "inputs": {"version": "v2", "tarea": "41", "base": self.TOMA}})])
        self.assertEqual(resultado, {"disponible": True, "base": self.TOMA, "id_corrida": 9,
                                     "url_corrida": "https://github.com/o/r/actions/runs/9", "motivo": None})

    def test_fuera_de_una_toma_no_lanza_y_explica(self):
        self.git("switch", "-q", "main")
        resultado = self.despachar({}, informe=self.informe(rama="main"))
        self.assertEqual(self.llamadas, [])
        self.assertFalse(resultado["disponible"])
        self.assertIn("rama de toma", resultado["motivo"])

    def test_aprobar_otro_dictamen_no_lanza_nada(self):
        self.assertIsNone(self.despachar({}, informe=self.informe("EVIDENCIA_INSUFICIENTE")))
        self.assertEqual(self.llamadas, [])

    def test_sin_rama_en_github_no_lanza_y_explica(self):
        resultado = self.despachar({("GET", "/branches/"): self.error_http(404)})
        self.assertFalse(resultado["disponible"])
        self.assertIn(self.TOMA, resultado["motivo"])
        self.assertEqual(self.posts(), [])
        self.git("switch", "-q", "--detach")
        self.assertIn("no está en una rama", self.despachar({})["motivo"])

    def test_rama_distinta_de_la_evaluada_no_lanza(self):
        resultado = self.despachar({}, informe=self.informe(rama="demo/toma-20261127-090000"))
        self.assertEqual(self.llamadas, [])
        self.assertIn("reevaluá", resultado["motivo"])

    def test_despacho_sin_cuerpo_busca_la_corrida(self):
        def corridas(url):
            return {"workflow_runs": [
                {"id": 11, "html_url": "https://github.com/o/r/actions/runs/11", "created_at": "2026-01-01T00:00:00Z"},
                {"id": 12, "html_url": "https://github.com/o/r/actions/runs/12",
                 "created_at": datetime.now(timezone.utc).isoformat()},
            ]}
        resultado = self.despachar({("POST", "/dispatches"): {}, ("GET", "/runs?"): corridas})
        self.assertEqual((resultado["id_corrida"], resultado["url_corrida"]), (12, "https://github.com/o/r/actions/runs/12"))
        self.assertTrue(any("event=workflow_dispatch" in url and "branch=" in url for _, url, _ in self.llamadas))

    def test_si_el_despacho_falla_la_tarea_queda_creada(self):
        directorio = self.repo / "corrida"
        directorio.mkdir()
        informe = {**self.informe(), "criterio": {"id": "REN-001"}, "accion_propuesta": {
            "estado": "PENDIENTE_APROBACION", "fingerprint": "abc", "tag_idempotencia": "devsecops-fp-abc",
            "titulo": "Corregir", "descripcion": "REN-001", "criterio_reevaluacion": "Reevaluar"}}
        (directorio / "informe.json").write_text(json.dumps(informe), encoding="utf-8")
        tarea = {"operacion": "creada", "work_item_id": 41, "referencia": "AB#41", "fingerprint": "abc",
                 "url": "https://dev.azure.com/o/p/_workitems/edit/41"}
        rechazo = self.error_http(422)
        with (patch("assessment.workflow.upsert_boards_task", return_value=tarea),
              patch("assessment.workflow.load_settings", return_value={"GITHUB_REPO": "o/r"}),
              patch("assessment.remediation.rama_local", return_value=self.TOMA),
              patch("assessment.integrations._gh_token", return_value="t"),
              patch("assessment.integrations._http_json", side_effect=self.api({("POST", "/dispatches"): rechazo}))):
            accion = _resolve_human_decision(directorio, approve=True, note="")["accion_propuesta"]
        self.assertEqual(accion["estado"], "APROBADA")
        self.assertEqual(accion["boards_resultado"]["referencia"], "AB#41")
        self.assertFalse(accion["agente_resultado"]["disponible"])
        self.assertIn("422", accion["agente_resultado"]["motivo"])


class DevSecOpsRegression(unittest.TestCase):
    def test_deployment_requires_a_matching_revision(self):
        deployed = dict(recurso="ca-appcontratos", estado="Succeeded", revision_activa="ca--rev1",
                        version_app="v1", commit_desplegado="a" * 40)
        cloud = {"habilitado": True, "azure": {"despliegue": deployed}}
        execution = dict(version="v1", commit="a" * 40, cambios_locales=False)
        report = dict(criterio=CRITERION, veredicto="VERIFICADO", resultados_trx=[],
                      justificacion="", referencias=[], ejecucion=execution)
        self.assertEqual(build_eight_stages(report, cloud)[4]["estado"], "verificado")
        for changes in ({"version": "v2"}, {"commit": "b" * 40}, {"commit": None}, {"cambios_locales": True}):
            with self.subTest(changes=changes):
                report["ejecucion"] = {**execution, **changes}
                self.assertEqual(build_eight_stages(report, cloud)[4]["estado"], "pendiente")
        report["ejecucion"] = execution
        deployed["revision_activa"] = None
        self.assertEqual(build_eight_stages(report, cloud)[4]["estado"], "pendiente")

    def test_ci_toma_la_corrida_del_pipeline_y_no_la_de_dependabot(self):
        pedidas: list[str] = []
        pipeline = {"id": 7, "name": "DevSecOps", "status": "completed", "conclusion": "success",
                    "head_sha": "def456", "html_url": "https://github.com/o/r/actions/runs/7"}

        def api(method, url, headers, body=None, timeout=15):
            pedidas.append(url)
            if "/actions/workflows/devsecops.yml/runs?head_sha=" in url:
                return {"workflow_runs": []}
            if "/actions/workflows/devsecops.yml/runs?branch=main" in url:
                return {"workflow_runs": [pipeline]}
            if "/actions/runs?per_page=10" in url:  # todos los workflows: Dependabot corrió sobre el mismo commit
                return {"workflow_runs": [{"id": 99, "name": "Dependabot Updates", "head_sha": "abc123"}, pipeline]}
            if url.endswith("/artifacts"):
                return {"artifacts": []}
            return []

        with (patch("assessment.integrations._gh_token", return_value=None),
              patch("assessment.integrations._http_json", side_effect=api)):
            ctx = fetch_github_context({"GITHUB_REPO": "o/r"}, "abc123")
        self.assertEqual(ctx["pipeline_ci"]["run_id"], 7)
        self.assertTrue(any("/actions/workflows/devsecops.yml/runs?head_sha=abc123" in u for u in pedidas))
        self.assertFalse(any(u.endswith("/actions/runs?per_page=10") for u in pedidas))

    def test_la_etapa_2_ignora_bots_y_pide_solo_prs_a_main(self):
        pedidas: list[str] = []
        bot = {"login": "nextgen-devsecops-agent[bot]", "type": "Bot"}
        prs = [
            *({"number": 100 + i, "title": "[agente] v2 (AB#7)", "body": "", "state": "closed",
               "merged_at": "2026-11-28T15:00:00Z", "user": bot, "html_url": f"https://github.com/o/r/pull/{100 + i}",
               "head": {"ref": f"agente/v2-toma-2026112{i % 10}-1530{i:02d}"}, "base": {"ref": "demo/toma-20261128-153000"}}
              for i in range(20)),
            {"number": 50, "title": "Bot hacia main (AB#9)", "body": "", "state": "closed", "merged_at": "2026-11-27T10:00:00Z",
             "user": bot, "html_url": "https://github.com/o/r/pull/50", "head": {"ref": "bot/x"}, "base": {"ref": "main"}},
            {"number": 1, "title": "Renovaciones", "body": "AB#1", "state": "closed", "merged_at": "2026-11-20T10:00:00Z",
             "user": {"login": "persona", "type": "User"}, "html_url": "https://github.com/o/r/pull/1",
             "head": {"ref": "feat/renovaciones"}, "base": {"ref": "main"}},
        ]

        def api(method, url, headers, body=None, timeout=15):
            pedidas.append(url)
            if "/pulls?" in url:  # como la API: respeta base= y corta en per_page
                consulta = parse_qs(urlsplit(url).query)
                lista = [p for p in prs if "base" not in consulta or p["base"]["ref"] == consulta["base"][0]]
                return lista[: int(consulta.get("per_page", ["30"])[0])]
            if "/runs?" in url:
                return {"workflow_runs": []}
            return []

        with (patch("assessment.integrations._gh_token", return_value=None),
              patch("assessment.integrations._http_json", side_effect=api)):
            ctx = fetch_github_context({"GITHUB_REPO": "o/r"}, "abc123")
        self.assertTrue(any("/pulls?" in u and "base=main" in u for u in pedidas))
        self.assertEqual(ctx["pull_request"]["numero"], 1)

    def test_la_etapa_4_ignora_corridas_omitidas(self):
        def api(method, url, headers, body=None, timeout=15):
            if "/actions/workflows/devsecops.yml/runs?head_sha=" in url:  # la más nueva: crear la rama de la toma
                return {"workflow_runs": [{"id": 2, "status": "completed", "conclusion": "skipped", "head_sha": "abc123"},
                                          {"id": 1, "status": "completed", "conclusion": "success", "head_sha": "abc123"}]}
            if url.endswith("/artifacts"):
                return {"artifacts": []}
            return []

        with (patch("assessment.integrations._gh_token", return_value=None),
              patch("assessment.integrations._http_json", side_effect=api)):
            ctx = fetch_github_context({"GITHUB_REPO": "o/r"}, "abc123")
        self.assertEqual(ctx["pipeline_ci"]["run_id"], 1)

    def test_concurrent_approvals_create_one_boards_task(self):
        first_query = Event()
        release_query = Event()
        second_started = Event()
        second_query = Event()
        created = []

        def api(method, url, headers, body):
            if "/wiql?" in url:
                if not first_query.is_set():
                    first_query.set()
                    self.assertTrue(release_query.wait(5))
                else:
                    second_query.set()
                return {"workItems": [{"id": 7}] if created else []}
            if method == "POST":
                created.append(body)
            return {"id": 7}

        def approve_second(directory):
            second_started.set()
            return resolve_human_decision(directory, approve=True)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dirs = [root / "one" / "first", root / "two" / "second"]
            for directory in dirs:
                directory.mkdir(parents=True)
                (directory / "informe.json").write_text(json.dumps({
                    "ejecucion": {"id": directory.name, "version": "v2"},
                    "criterio": {"id": "REN-001"}, "veredicto": "INCUMPLIDO",
                    "accion_propuesta": {
                        "estado": "PENDIENTE_APROBACION", "fingerprint": "abc", "tag_idempotencia": "devsecops-fp-abc",
                        "titulo": "Corregir", "descripcion": "REN-001", "criterio_reevaluacion": "Reevaluar",
                    },
                }), encoding="utf-8")
            with (patch("assessment.workflow.APPROVAL_LOCK", root / "lock" / "approvals.sqlite3"),
                  patch("assessment.integrations.load_settings", return_value={
                      "AZURE_DEVOPS_ORG_URL": "https://dev.azure.com/org",
                      "AZURE_DEVOPS_PROJECT": "proj", "AZURE_DEVOPS_PAT": "test-token",
                  }),
                  patch("assessment.integrations._http_json", side_effect=api),
                  ThreadPoolExecutor(max_workers=2) as pool):
                first = pool.submit(resolve_human_decision, dirs[0], True)
                try:
                    self.assertTrue(first_query.wait(5))
                    second = pool.submit(approve_second, dirs[1])
                    self.assertTrue(second_started.wait(5))
                    self.assertFalse(second_query.wait(0.2))
                finally:
                    release_query.set()
                results = [job.result(5)["accion_propuesta"]["boards_resultado"] for job in (first, second)]
        self.assertEqual(len(created), 1)
        self.assertEqual([(r["operacion"], r["work_item_id"]) for r in results], [("creada", 7), ("actualizada", 7)])

    def test_multi_criteria_cobertura_remediation_and_reversible_demo_cycle(self):
        parsed_criteria = parse_boards_criteria(
            "• REN-001: Al evaluar renovaciones, un contrato cancelado no debe generar un aviso.\n"
            "• REN-002: Evaluaciones repetidas en activos generan un solo aviso.\n"
            "• REN-003: Contratos vencidos no generan aviso."
        )
        self.assertEqual([c["id"] for c in parsed_criteria], ["REN-001", "REN-002", "REN-003"])

        gov = audit_repo_governance(ROOT)
        self.assertTrue(gov["copilot"]["configurado"])
        self.assertTrue(gov["pipelines"]["azure_pipelines_definido"])
        self.assertTrue(gov["aks"]["endurecido"])
        self.assertEqual(gov["aks"]["controles_verificados"], 6)
        self.assertTrue(gov["security_copilot"]["disponible"])

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cov_xml = base / "coverage.cobertura.xml"
            cov_xml.write_text(
                '<coverage line-rate="0.925" branch-rate="0.85" lines-covered="37" lines-valid="40" '
                'branches-covered="17" branches-valid="20"></coverage>',
                encoding="utf-8",
            )
            cov = read_cobertura(base)
            self.assertIsNotNone(cov)
            self.assertEqual(cov["lineas_pct"], 92.5)

            runs_dir = base / "runs"
            run_id = "b" * 32
            run_dir = runs_dir / run_id
            run_dir.mkdir(parents=True)
            sample_report = {
                "politica_version": "REN-001.v2",
                "criterio": CRITERION,
                "veredicto": "INCUMPLIDO",
                "justificacion": "Falló Assert.Empty.",
                "siguiente_paso": "Corregir filtro.",
                "referencias": [{"id": "tests/RenovacionesTests.cs:20", "metodo": "RenovacionesTests.CanceladoNoGeneraAviso"}],
                "resultados_trx": [{"outcome": "Passed"}, {"outcome": "Failed"}],
                "criterios_evaluados": [
                    {"id": "REN-001", "rol": "primario", "veredicto": "INCUMPLIDO", "texto": CRITERION["texto"]},
                    {"id": "REN-002", "rol": "secundario", "veredicto": "VERIFICADO", "texto": "Activos sin duplicados"},
                ],
                "cobertura": {
                    "criterios_verificados": 1,
                    "criterios_totales": 2,
                    "criterios_pct": 50.0,
                    "escenarios_dominio_verificados": 3,
                    "escenarios_dominio_totales": 4,
                    "escenarios_dominio_pct": 75.0,
                },
                "ejecucion": {"id": run_id, "version": "v2", "commit": "1234567890abcdef", "cambios_locales": False},
                "accion_propuesta": {
                    "estado": "APROBADA",
                    "fingerprint": "demo123",
                    "tag_idempotencia": "devsecops-fp-demo123",
                    "titulo": "Corregir v2",
                    "descripcion": "Excluir cancelados",
                    "criterio_reevaluacion": "Reevaluar v2",
                    "boards_resultado": {"operacion": "creada", "work_item_id": 12, "referencia": "AB#12", "url": "https://dev.azure.com/demo/12"},
                },
                "etapas_devsecops": [{"numero": 8, "estado": "verificado", "resumen": "Aprobada", "datos": {"Estado gobernanza": "APROBADA"}}],
            }
            (run_dir / "informe.json").write_text(json.dumps(sample_report, ensure_ascii=False), encoding="utf-8")

            # Draft remediation (0 tokens deterministic)
            draft = asyncio.run(generate_remediation(run_dir, use_ai=False))
            self.assertTrue(draft["disponible"])
            self.assertEqual(draft["origen"], "plantilla_determinista")
            self.assertIn("contrato.Cancelado", draft["codigo_sugerido"])

            # Reopen approved decision for next demo
            with (patch("assessment.workflow.APPROVAL_LOCK", base / "approvals.sqlite3"),
                  patch("assessment.demo_reset.revert_single_boards_task", return_value={"sincronizado": True}) as rev_task):
                reopened = reopen_governance_decision(run_dir, sync_boards=True)
                self.assertEqual(reopened["accion_propuesta"]["estado"], "PENDIENTE_APROBACION")
                self.assertNotIn("boards_resultado", reopened["accion_propuesta"])
                self.assertEqual(reopened["etapas_devsecops"][0]["estado"], "atencion")
                rev_task.assert_called_once_with(12, target_state="Removed")

            # Closed-loop resolution when VERIFICADO + reopen closure
            close_id = "c" * 32
            close_dir = runs_dir / close_id
            close_dir.mkdir(parents=True)
            (close_dir / "informe.json").write_text(json.dumps({
                "politica_version": "REN-001.v2",
                "criterio": CRITERION,
                "veredicto": "VERIFICADO",
                "resultados_trx": [{"outcome": "Passed"}],
                "referencias": [{"id": "t.cs:1"}],
                "ejecucion": {"id": close_id, "version": "v1", "commit": "abcdef123456"},
                "cierre_ciclo_boards": {
                    "estado": "LISTA_PARA_CERRAR",
                    "work_item_id": 15,
                    "referencia": "AB#15",
                    "fingerprint": "fp15",
                    "tag_idempotencia": "devsecops-fp-fp15",
                    "url": "https://dev.azure.com/demo/15",
                    "titulo": "Cerrar AB#15",
                },
                "etapas_devsecops": [{"numero": 8, "estado": "atencion", "resumen": "Pendiente cierre", "datos": {}}],
            }), encoding="utf-8")
            with (patch("assessment.workflow.APPROVAL_LOCK", base / "approvals.sqlite3"),
                  patch("assessment.workflow.close_boards_task", return_value={
                      "operacion": "cerrada", "work_item_id": 15, "referencia": "AB#15",
                      "fingerprint": "fp15", "url": "https://dev.azure.com/demo/15",
                  })):
                closed = resolve_boards_closure(close_dir, note="Certificado")
                self.assertEqual(closed["cierre_ciclo_boards"]["estado"], "CERRADA_VERIFICADA")

            # Power BI metrics before reset
            metrics = build_powerbi_metrics(runs_dir)
            self.assertEqual(metrics["kpis"]["corridas_totales"], 2)
            csv_text = render_powerbi_csv(runs_dir)
            self.assertIn("ejecucion_id,fecha_utc,version", csv_text)
            self.assertIn(run_id, csv_text)

            # Auto-generated Live-Connection PBIX & Power BI Service sync
            pbix_raw = _build_executive_pbix("ds-1234")
            with zipfile.ZipFile(Path(base / "check.pbix").write_bytes(pbix_raw) and (base / "check.pbix")) as zf:
                self.assertIn("Report/Layout", zf.namelist())
                layout_data = json.loads(zf.read("Report/Layout").decode("utf-16-le"))
                self.assertEqual(len(layout_data["sections"][0]["visualContainers"]), 7)

            with (patch("assessment.powerbi_cloud._az_token", return_value="pbi_tok"),
                  patch("assessment.powerbi_cloud._pbi_json", side_effect=lambda method, url, tok, body=None, timeout=20: (
                      {"value": [{"id": "ds-1", "name": "NextGen DevSecOps Assessment"}]} if url.endswith("/datasets")
                      else {"id": "ds-1", "webUrl": "https://app.powerbi.com/groups/me/datasets/ds-1"} if "/datasets/ds-1" in url and method == "GET"
                      else {"value": []} if url.endswith("/reports")
                      else {}
                  )),
                  patch("assessment.powerbi_cloud._upload_executive_pbix", return_value={
                      "id": "rep-1", "webUrl": "https://app.powerbi.com/groups/me/reports/rep-1"
                  })):
                pbi_res = sync_powerbi_cloud(runs_dir, ensure_report=True)
                self.assertEqual(pbi_res["report_url"], "https://app.powerbi.com/groups/me/reports/rep-1")
                self.assertEqual(pbi_res["filas_sincronizadas"], 2)

            # Reversible multi-demo reset & restore
            fake_repo = base / "repo"
            (fake_repo / "v1" / "src" / "Contratos").mkdir(parents=True)
            (fake_repo / "v1" / "src" / "Contratos" / "datos.json").write_text("{}", encoding="utf-8")
            # La sincronización de arriba dejó _estado_powerbi.json: sin red, restaurar no debe tocar el Power BI real.
            with (patch("urllib.request.urlopen") as red_real,
                  patch("assessment.powerbi_cloud.sync_powerbi_cloud", return_value={"sincronizado": True}) as pbi_sync):
                reset_res = execute_demo_reset(fake_repo, runs_dir, reset_runs=True, reset_sandbox=True, reset_boards=False)
                self.assertEqual(reset_res["corridas"]["archivadas"], 2)
                self.assertIn("v1/src/Contratos/datos.json", reset_res["sandbox_archivos_limpiados"])
                self.assertEqual(build_powerbi_metrics(runs_dir)["kpis"]["corridas_totales"], 0)

                restored_res = restore_latest_archive(runs_dir)
            red_real.assert_not_called()
            pbi_sync.assert_called_once_with(runs_dir, ensure_report=False)
            self.assertEqual(restored_res["powerbi"], {"sincronizado": True})
            self.assertEqual(restored_res["corridas_restauradas"], 2)
            self.assertEqual(build_powerbi_metrics(runs_dir)["kpis"]["corridas_totales"], 2)

            # Live local C# apply + real dotnet test verification + byte-exact revert on v2 & v3
            sandbox_repo = base / "live_repo"
            for ver, initial_verdict in (("v2", "INCUMPLIDO"), ("v3", "EVIDENCIA_INSUFICIENTE")):
                copy_version(ROOT / ver, sandbox_repo / ver)
                rel_cs = "src/Contratos/Renovaciones.cs" if ver == "v2" else "tests/Contratos.Tests/RenovacionesTests.cs"
                orig_bytes = (sandbox_repo / ver / rel_cs).read_bytes()
                rid = (ver * 16)[:32]
                rdir = runs_dir / rid
                rdir.mkdir(parents=True, exist_ok=True)
                (rdir / "informe.json").write_text(json.dumps({
                    "criterio": CRITERION,
                    "veredicto": initial_verdict,
                    "justificacion": "Brecha detectada",
                    "ejecucion": {"id": rid, "version": ver},
                }), encoding="utf-8")

                applied = asyncio.run(apply_local_remediation(sandbox_repo, runs_dir, rid, use_ai=False))
                self.assertTrue(applied["aplicado"])
                ev_after = collect(sandbox_repo / ver, base / f"after_{ver}")
                tests_after = source_tests(ev_after.sources)
                verd_after = evaluate(ev_after, tests_after)
                self.assertEqual(verd_after["veredicto"], "VERIFICADO", f"{ver} no pasó tras remediación")
                mat_after = evaluate_criteria_matrix(ev_after, tests_after, verd_after)
                self.assertEqual(mat_after["cobertura"]["criterios_verificados"], 2)

                # Ephemeral GitOps PR create & reversible close
                gh_calls = []

                def fake_gh_json(method, url, headers, body=None, timeout=15):
                    gh_calls.append((method, url))
                    if url.endswith("/git/ref/heads/main"):
                        return {"object": {"sha": "1" * 40}}
                    if "/git/commits/" in url:
                        return {"tree": {"sha": "2" * 40}}
                    if url.endswith("/git/trees"):
                        return {"sha": "3" * 40}
                    if url.endswith("/git/commits"):
                        return {"sha": "4" * 40}
                    if url.endswith("/git/refs"):
                        return {"ref": body["ref"]}
                    if url.endswith("/pulls"):
                        return {"number": 42, "html_url": "https://github.com/org/repo/pull/42"}
                    return {"state": "closed"}

                with (patch("assessment.remediation._gh_token", return_value="gho_fake"),
                      patch("assessment.remediation._http_json", side_effect=fake_gh_json),
                      patch("assessment.remediation._http_no_body", return_value=204)):
                    pr_created = asyncio.run(
                        create_github_remediation_pr(
                            sandbox_repo, runs_dir, rid, settings={"GITHUB_REPO": "org/repo"}
                        )
                    )
                    self.assertEqual(pr_created["operacion"], "creado")
                    self.assertEqual(pr_created["pr"]["numero"], 42)
                    closed_prs = close_github_remediation_prs(
                        runs_dir, version=ver, settings={"GITHUB_REPO": "org/repo"}
                    )
                    self.assertEqual(len(closed_prs), 1)

                reverted_list = revert_local_remediation(sandbox_repo, runs_dir, version=ver)
                self.assertEqual(len(reverted_list), 1)
                self.assertEqual((sandbox_repo / ver / rel_cs).read_bytes(), orig_bytes)

            # Stage 3 Vulnerability Report -> Stage 8 SecOps Agent Mitigation -> Byte-exact Revert
            vuln_repo = base / "vuln_repo"
            (vuln_repo / ".github" / "workflows").mkdir(parents=True)
            (vuln_repo / "deploy" / "aks").mkdir(parents=True)
            shutil.copy2(ROOT / ".github" / "workflows" / "devsecops.yml", vuln_repo / ".github" / "workflows" / "devsecops.yml")
            shutil.copy2(ROOT / "Dockerfile", vuln_repo / "Dockerfile")
            shutil.copy2(ROOT / "deploy" / "aks" / "deployment.yaml", vuln_repo / "deploy" / "aks" / "deployment.yaml")
            copy_version(ROOT / "v1", vuln_repo / "v1")

            tracked_files = [
                ".github/workflows/devsecops.yml",
                "Dockerfile",
                "deploy/aks/deployment.yaml",
                "v1/src/Contratos/Program.cs",
            ]
            orig_snapshots = {rel: (vuln_repo / rel).read_bytes() for rel in tracked_files}

            initial_scan = scan_vulnerabilities(vuln_repo, version="v1", runs_dir=runs_dir)
            self.assertEqual(initial_scan["abiertas"], 4)
            self.assertEqual(initial_scan["mitigadas"], 0)
            self.assertIn("trivy", initial_scan)
            self.assertTrue(any(h["id"] == "SEC-DOCKER-001" and "Trivy" in h["motor"] for h in initial_scan["hallazgos"]))
            if initial_scan["trivy"]["disponible"]:
                self.assertGreaterEqual(initial_scan["trivy"]["misconfiguraciones_altas"], 1)

            with patch("assessment.integrations._http_json", side_effect=lambda method, url, headers, body=None, timeout=15: (
                {"projectStatus": {"status": "ERROR"}} if "qualitygates/project_status" in url
                else {"component": {"measures": [
                    {"metric": "vulnerabilities", "value": "10"},
                    {"metric": "bugs", "value": "16"},
                    {"metric": "code_smells", "value": "145"},
                    {"metric": "duplicated_lines_density", "value": "10.1"},
                    {"metric": "ncloc", "value": "13929"},
                    {"metric": "security_rating", "value": "5.0"},
                    {"metric": "reliability_rating", "value": "4.0"},
                    {"metric": "sqale_rating", "value": "1.0"},
                ]}} if "measures/component" in url
                else {"issues": [{"rule": "docker:S6471", "type": "VULNERABILITY", "severity": "HIGH", "component": "proj:Dockerfile", "line": 11, "message": "Run as non-root"}]}
            )):
                sonar_ctx = fetch_sonarqube_context({"SONAR_PROJECT_KEY": "org_proj"})
                self.assertTrue(sonar_ctx["disponible"])
                self.assertEqual(sonar_ctx["quality_gate"], "FALLIDO")
                self.assertEqual(sonar_ctx["vulnerabilidades"], 10)
                self.assertEqual(sonar_ctx["rating_seguridad"], "E")
                self.assertEqual(sonar_ctx["rating_confiabilidad"], "D")
                self.assertEqual(sonar_ctx["rating_mantenibilidad"], "A")
                self.assertEqual(sonar_ctx["hallazgos"][0]["archivo"], "Dockerfile")

            draft_sec = asyncio.run(generate_vuln_remediation(vuln_repo, runs_dir, "SEC-DOCKER-001", version="v1", use_ai=False))
            self.assertIn("USER $APP_UID", draft_sec["codigo_sugerido"])

            with patch("assessment.vulnerabilities.fetch_sonarqube_context", return_value={"disponible": True, "quality_gate": "FALLIDO"}):
                triage_res = asyncio.run(triage_vulnerabilities(vuln_repo, runs_dir, version="v1", use_ai=False))
                self.assertTrue(triage_res["disponible"])
                self.assertGreaterEqual(len(triage_res["orden_prioridad"]), 4)

            with patch("assessment.integrations.fetch_azure_runtime", return_value={"disponible": True, "telemetria": {"disponible": True, "total_solicitudes": 10, "fallos_5xx": 0, "tasa_error_pct": 0.0, "latencia_promedio_ms": 12.0}}):
                bi_brief = asyncio.run(analyze_observability_agent(runs_dir, use_ai=False))
                self.assertTrue(bi_brief["disponible"])
                self.assertIn("corridas auditadas", bi_brief["titular_ejecutivo"])

            mitigated = apply_vuln_remediation(vuln_repo, runs_dir, "TODAS", version="v1")
            self.assertEqual(mitigated["reporte_vulnerabilidades"]["abiertas"], 0)
            self.assertEqual(mitigated["reporte_vulnerabilidades"]["mitigadas"], 4)
            if mitigated["reporte_vulnerabilidades"]["trivy"]["disponible"]:
                self.assertEqual(mitigated["reporte_vulnerabilidades"]["trivy"]["misconfiguraciones_altas"], 0)
            post_audit = asyncio.run(audit_post_mitigation_agent(mitigated["aplicados"], initial_scan, mitigated["reporte_vulnerabilidades"], use_ai=False))
            self.assertIn("4 a 0", post_audit["dictamen_post_mitigacion"])

            rev_sec = revert_vuln_remediation(vuln_repo, runs_dir, vuln_id="TODAS", version="v1")
            self.assertEqual(rev_sec["reporte_vulnerabilidades"]["abiertas"], 4)
            for rel, raw_bytes in orig_snapshots.items():
                self.assertEqual((vuln_repo / rel).read_bytes(), raw_bytes)


class BoardsPapelera(unittest.TestCase):
    def test_reset_boards_papelera_y_fallback(self):
        import urllib.error
        from assessment.demo_reset import reset_boards_demo_state

        calls = []

        def api(method, url, headers, body=None, timeout=15):
            calls.append((method, url, body))
            if "/wiql" in url:
                return {"workItems": [{"id": 11}, {"id": 12}]}
            if method == "DELETE" and "/workitems/12" in url:
                raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
            return {}

        settings = {"AZURE_DEVOPS_ORG_URL": "https://dev.azure.com/o", "AZURE_DEVOPS_PROJECT": "P", "AZURE_DEVOPS_WORK_ITEM_ID": "1"}
        with patch("assessment.demo_reset._ado_headers", return_value={"Authorization": "x"}), \
             patch("assessment.demo_reset._http_json", side_effect=api):
            res = reset_boards_demo_state(settings)

        self.assertEqual(res["metodo_por_tarea"], {"AB#11": "papelera", "AB#12": "removed"})
        self.assertEqual(res["tareas_retiradas"], ["AB#11", "AB#12"])
        self.assertTrue(any(m == "DELETE" and "/workitems/11?" in u for m, u, _ in calls))
        self.assertFalse(any(m == "PATCH" and "/workitems/11?" in u for m, u, _ in calls))
        removed_patch = [b for m, u, b in calls if m == "PATCH" and "/workitems/12?" in u]
        self.assertEqual(len(removed_patch), 1)
        self.assertIn({"op": "add", "path": "/fields/System.State", "value": "Removed"}, removed_patch[0])



class ReporteEjecutivo(unittest.TestCase):
    def test_cada_visual_renombra_sus_campos(self):
        # Power BI muestra el nombre crudo del campo (veredicto_ren001) salvo que el visual lo renombre en
        # columnProperties; NativeReferenceName no se ve en pantalla.
        import io
        with zipfile.ZipFile(io.BytesIO(_build_executive_pbix("ds-1234"))) as zf:
            layout = json.loads(zf.read("Report/Layout").decode("utf-16-le"))
        nombres = {}
        for vc in layout["sections"][0]["visualContainers"]:
            visual = json.loads(vc["config"])["singleVisual"]
            props = visual.get("columnProperties") or {}
            for campo in visual["prototypeQuery"]["Select"]:
                nombres.setdefault(campo["Name"], set()).add((props.get(campo["Name"]) or {}).get("displayName"))
        self.assertEqual(nombres["Corridas.veredicto_ren001"], {"Dictamen REN-001", "Dictamen"})
        self.assertEqual(nombres["Corridas.fecha_utc"], {"Fecha UTC"})
        self.assertEqual(nombres["Corridas.version"], {"Entrega"})
        self.assertEqual(nombres["Corridas.Total Corridas"], {"Corridas Auditadas", "Corridas"})


if __name__ == "__main__":
    unittest.main()
