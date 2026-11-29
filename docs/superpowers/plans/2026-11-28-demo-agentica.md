# Demo agéntica de punta a punta — Plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** grabar una toma sin nada fingido, con los diffs y Azure Boards a la vista:
- v1 se despliega de verdad, con aprobación humana;
- en v2, aprobar en la consola pone a un agente a arreglar la versión, y el arreglo llega por PR;
- en v3, un pipeline abre issues que otro agente corrige con su PR.

**Architecture:**
- **En GitHub Actions:**
  - `devsecops.yml` despliega v1 por digest y registra los hallazgos de v3 como issues.
  - `agente.yml` corre el agente MAF (`assessment/agente_pr.py`) en tres jobs: `lote`, `agente` y `publicar`. Solo `lote` y `publicar` tienen el token de la App, y ninguno de los dos corre código escrito por el modelo.
  - `alcance.yml` vigila qué toca cada agente, con el código de la rama base.
- **En la consola:** aprobar un INCUMPLIDO sobre una rama de toma lanza al agente.
- **En la demo:**
  - el runner maneja la toma (`demo/toma.py`);
  - el director abre pestañas reales y muestra la espera acelerada;
  - `demo/compresion.py` comprime las colas mudas del video.

**Tech Stack:** Python 3.14 (`assessment/.venv`), unittest, Microsoft Agent Framework 1.26 / openai 1.18.2, .NET 10, GitHub Actions + REST API, Azure Container Apps (ARM vía `az rest`), Playwright 1.65, ffmpeg 9.1.

**Spec:** `docs/superpowers/specs/2026-11-28-demo-agentica-design.md` (amplía `docs/superpowers/specs/2026-11-27-demo-automatizada-design.md`), con el anexo `docs/superpowers/specs/2026-11-28-demo-agentica-extras-design.md` (Tasks 20–22).

**Orden de ejecución:** 1 a 16, después 20, 21 y 22, y al final 17, 18 y 19.

## Global Constraints

**Pruebas**
- Suite completa: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`.
- Una sola prueba: `assessment/.venv/bin/python -m unittest assessment.tests.<archivo>.<Clase>.<test> -v`.

**Nombres de Azure y del repo (verbatim)**
- Repo: `full-stack-dev-johncastrosanabria/nextgen-devsecops-assessment`.
- Grupo `rg-jcastros-2718`, Container App `ca-appcontratos`, entorno `cae-appcontratos`, puerto 8080.
- FQDN `ca-appcontratos.salmonglacier-8930e016.westus3.azurecontainerapps.io`.
- Foundry `jcastros-0808-resource`, despliegue `gpt-4.1-mini-1`.
- Azure DevOps `jcastros0696/AppContratos`, historia AB#1.
- Identidades administradas:
  - `id-appcontratos-deploy`, para el entorno `produccion`: Contributor sobre `ca-appcontratos`.
  - `id-appcontratos-agentes`, para el entorno `agentes`: Cognitive Services OpenAI User sobre Foundry.

**Ramas**
- Toma: `demo/toma-AAAAMMDD-HHMMSS`, que valida `RAMA_TOMA = re.compile(r"^demo/toma-\d{8}-\d{6}$")` en `assessment/alcance.py`.
- Agente: `agente/<version>-<toma sin «demo/»>`, por ejemplo `agente/v2-toma-20261128-153000`.
- El agente solo se lanza con una base que pasa `RAMA_TOMA`. Lo comprueban la consola, el `if` del workflow y la CLI: `main` conserva v2 y v3 rotas a propósito.

**Configuración de GitHub (nombres verbatim)**
- Etiquetas: `agente:remediar`, `hallazgo`, `v3`, `requiere-persona`.
- Variables del repo: `AGENTE_APP_ID`, `AGENTE_APP_LOGIN` (`<slug>[bot]`), `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_CHAT_COMPLETION_MODEL`.
- Variable de cada entorno: `AZURE_CLIENT_ID`, con el valor de su identidad.
- Secreto del repo: `AGENTE_APP_CLAVE`.
- Entornos: `produccion` y `agentes`.
- Checks obligatorios: `CHECKS_OBLIGATORIOS = ("Evidencia xUnit (v1)", "Evidencia xUnit (v2)", "Evidencia xUnit (v3)", "Alcance del agente")`, en `demo/toma.py`.

**Workflows**
- Dentro de un `run:`, nunca se interpola con `${{ }}` un valor de `inputs`, `github.event`, `needs` o `steps`: llega por `env:`.
- Las acciones de fuera de `actions/*` (por ejemplo `azure/login`) van fijadas por SHA, con la versión en un comentario, como ya está Trivy.
- El bloque raíz `permissions` de `devsecops.yml` no se toca, porque es SEC-CI-001. Cada job nuevo declara sus propios permisos.
- Los jobs que instalan dependencias usan `actions/setup-python@v5` con `python-version: "3.14"`.
- Ningún job usa caché: ni `cache:` en `setup-*` ni `actions/cache`. El job `agente` corre código del modelo y podría envenenar una caché que después restaure un job con el token de la App o con la identidad de despliegue.

**Valores fijos**
- Variables de la app: `APP_VERSION`, `APP_COMMIT_SHA`, `APP_DESPLEGADO` (UTC ISO-8601).
- Tupla VERIFICADO: `("VERIFICADO", 0, 4, 0)`.
- Límites del agente: `MAX_VUELTAS = 3`, `MAX_INTENTOS = 3`.
- Una espera muda de más de 20 s se comprime a 20 s.

**Cliente MAF con Entra**
- `OpenAIChatCompletionClient(azure_endpoint=…, model=…, credential=<callable sin argumentos que devuelve el token>, api_version="2024-10-21")`.
- El token sale de `az account get-access-token --resource https://cognitiveservices.azure.com --query accessToken -o tsv`.

**Lo que no se toca**
- Los hallazgos sembrados en `main`.
- La igualdad de `v1|v2|v3/src/Contratos/Program.cs` y de `wwwroot/index.html`: los tres siguen idénticos.

**Seguridad**
- Nunca se imprimen claves, tokens ni valores de `assessment/.env`. Tampoco la salida cruda de `az rest` sobre la Container App, porque trae variables como la cadena de conexión de App Insights.
- Nada de `AB#` en el título ni en el cuerpo del PR de esta rama: la consola elige su PR de evidencia por `AB#`.
- Todo cambio en Azure, en la configuración de GitHub o en Azure DevOps pide OK explícito al usuario en el momento.

**Formato**
- Commits en español, terminados con `Claude-Session: https://claude.ai/code/session_01CcXd1F6gcMcYSrzRbgrBQo`.
- Narración: le habla a «ustedes», no usa métricas inventadas y deja el «Escenario:» a la vista, separado del dictamen. Los ensayos van con `--sin-voz`.

**Tras tocar `assessment/`:** pedir al usuario que reinicie `:8050` desde Antigravity.

## Review Focus

1. **Una toma nueva mientras siguen corriendo un agente o un despacho de la anterior.** La corrida vieja podría abrir su PR o sus issues después de la limpieza. Al empezar, la toma cancela esas corridas. Prueba en Task 12: `test_al_empezar_cancela_corridas_en_curso`.
2. **La sesión de `demo/.perfil` vence a mitad de la toma.** La pestaña cae en una página de login: la toma se corta pidiendo iniciar sesión, sin hacer clic ahí. Prueba en Task 13: `test_pestana_que_cae_en_login_corta_la_toma`.
3. **Ctrl+C o la terminal cerrada estando en la rama de la toma.** La copia vuelve a `main` y la rama local se borra. Prueba en Task 12: `test_al_terminar_vuelve_a_main_desde_la_rama_de_la_toma`.
4. **La App no está instalada, o su clave no sirve.** El job `lote` falla al crear el token. La toma se corta nombrando el job y el paso, no con «el agente no consiguió un parche». Prueba en Task 12: `test_fallo_antes_del_bucle_nombra_job_y_paso`.
5. **Los checks obligatorios de un PR nunca aparecen,** por un nombre cambiado o una caída de Actions. La espera se agota nombrando los que faltan. Prueba en Task 12: `test_espera_de_checks_nombra_los_que_faltan`.

---

### Task 1: El CI espera VERIFICADO en una versión cambiada dentro de una toma

**Files:**
- Modify: `assessment/ci.py`
- Test: `assessment/tests/test_agentes.py` (nuevo)

**Interfaces:**
- Produce:
  - `VERIFICADO = ("VERIFICADO", 0, 4, 0)`.
  - `esperado(version: str, rama_objetivo: str | None, cambio: bool) -> tuple[str, int, int, int]`.
  - `version_cambiada(repo: Path, version: str, base: str = "origin/main") -> bool`.
  - `rama_objetivo() -> str | None`: devuelve `GITHUB_BASE_REF` si tiene valor y, si no, `GITHUB_REF_NAME`. Cubre PR, `push` y `workflow_dispatch`.
  - `matches_expected(evidence, version, expected: tuple | None = None) -> bool`: con `None` usa `EXPECTED[version]`.

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
class CiPorRama(unittest.TestCase):
    def test_en_main_se_espera_lo_sembrado(self):
        self.assertEqual(ci.esperado("v2", "main", cambio=True), ci.EXPECTED["v2"])

    def test_en_la_toma_una_version_cambiada_debe_quedar_verificada(self):
        self.assertEqual(ci.esperado("v2", "demo/toma-20261128-153000", cambio=True), ("VERIFICADO", 0, 4, 0))
        self.assertEqual(ci.esperado("v3", "demo/toma-20261128-153000", cambio=True), ("VERIFICADO", 0, 4, 0))

    def test_en_la_toma_una_version_sin_cambios_conserva_lo_sembrado(self):
        self.assertEqual(ci.esperado("v3", "demo/toma-20261128-153000", cambio=False), ci.EXPECTED["v3"])

    def test_version_cambiada_compara_con_la_base(self):
        # repo git temporal: commit base con v2/a.txt; rama con v2/a.txt modificado → True; v3 → False
        ...
```

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_agentes.CiPorRama -v`
Expected: FAIL con `AttributeError: module 'assessment.ci' has no attribute 'esperado'`.

- [ ] **Step 3: Implementar en `assessment/ci.py`.**
  - `version_cambiada` corre `git diff --quiet <base> -- <version>/`. El código de salida 1 significa que hubo cambio.
  - `main()` arma la expectativa con `esperado(args.version, rama_objetivo(), …)`. Solo llama a `version_cambiada(Path.cwd(), args.version)` si la rama objetivo empieza por `demo/toma-`.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS, todas.

- [ ] **Step 5: Commit**

```bash
git add assessment/ci.py assessment/tests/test_agentes.py
git commit -m "feat(ci): en una toma, la versión que cambió debe quedar VERIFICADO"
```

### Task 2: Las etapas 2 y 4 de la consola eligen bien durante una toma

**Files:**
- Modify: `assessment/integrations.py:243-247` (etapa 2) y `assessment/integrations.py:285-292` (etapa 4)
- Test: `assessment/tests/test_assessment.py`, junto a la prueba de `fetch_github_context` (línea 342)

**Interfaces:**
- Produce en la etapa 2: `fetch_github_context` pide `…/pulls?state=all&base=main&per_page=20`. Descarta los PR con `user.type == "Bot"`, además de los que ya descartaba.
- Produce en la etapa 4: pide `…/runs?head_sha=<commit>&per_page=10`, y el respaldo `…/runs?branch=main&per_page=10`. En las dos listas toma la primera corrida con `conclusion != "skipped"`. Crear la rama de la toma dispara una corrida en la que se omiten todos los jobs (Task 9), sobre el mismo commit que `main`.

- [ ] **Step 1: Escribir las pruebas que fallan**
  - `test_la_etapa_2_ignora_bots_y_pide_solo_prs_a_main`:
    - El `_http_json` falso respeta `base=main`, porque devuelve solo los PR con `base.ref == "main"`, y corta en `per_page`.
    - Los PR del falso, del más nuevo al más viejo:
      - 20 de `nextgen-devsecops-agent[bot]`, con `type: "Bot"`, `base.ref` `demo/toma-…`, `AB#7` y `merged_at`;
      - uno de un bot hacia `main`, con `type: "Bot"`, `AB#9` y `merged_at`;
      - el #1, humano, hacia `main`, con `AB#1` y `merged_at`.
    - Afirma dos cosas: la URL pedida contiene `base=main`, y el PR elegido es el número 1.
  - `test_la_etapa_4_ignora_corridas_omitidas`: con `[{"id": 2, "conclusion": "skipped"}, {"id": 1, "conclusion": "success"}]` para el commit, `pipeline_ci.run_id == 1`.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_assessment -k etapa -v`
Expected: FAIL. La etapa 2 elige un PR de bot, y la etapa 4 elige la corrida 2.

- [ ] **Step 3: Implementar.**
  - En la etapa 2, cambiar la URL a la de las Interfaces y sumar `and (p.get("user") or {}).get("type") != "Bot"` al filtro `human_pulls`.
  - En la etapa 4, cambiar `per_page` y filtrar como dicen las Interfaces.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add assessment/integrations.py assessment/tests/test_assessment.py
git commit -m "fix(consola): la etapa 2 elige PR humanos hacia main y la etapa 4 salta corridas omitidas"
```

### Task 3: La consola lanza al agente al aprobar un INCUMPLIDO en una rama de toma (Q26, Q27)

**Files:**
- Create: `assessment/alcance.py`, por ahora solo con `RAMA_TOMA` y `es_rama_de_toma` (Task 4 lo completa)
- Modify: `assessment/integrations.py` (`despachar_workflow`)
- Modify: `assessment/remediation.py` (`rama_local`, `dispatch_remediation_agent`)
- Modify: `assessment/workflow.py`: `ejecucion` (línea 448) y `_resolve_human_decision` (líneas 1106-1145)
- Modify: `assessment/static/app.js`: el botón (línea 2271) y el bloque APROBADA (líneas 2210-2232)
- Test: `assessment/tests/test_assessment.py`

**Interfaces:**
- Consume: `_gh_token`, `_http_json` y `load_settings` de `assessment.integrations`; `report["veredicto"]`, `report["ejecucion"]["version"]` y `boards_result["work_item_id"]`.
- Produce en `assessment/alcance.py`:
  - `RAMA_TOMA`;
  - `es_rama_de_toma(rama: str | None) -> bool`.
- Produce en `assessment/integrations.py`:
  - `despachar_workflow(settings: dict, workflow: str, ref: str, entradas: dict[str, str], espera_s: float = 10) -> dict`, que devuelve `{"id": int | None, "html_url": str}`. El repo sale de `settings`, igual que en `fetch_github_context`.
  - Si el 200 del despacho trae `workflow_run_id` y `html_url`, los usa.
  - Si no (un 204 sin cuerpo), busca cada 2 s, hasta `espera_s`, en `GET …/actions/workflows/<workflow>/runs?event=workflow_dispatch&branch=<ref>&per_page=5`. Toma la primera corrida con `created_at` posterior al despacho, con 5 s de margen.
  - Si no aparece ninguna, devuelve `{"id": None, "html_url": "https://github.com/<repo>/actions/workflows/<workflow>"}`.
  - Un error HTTP se propaga.
- Produce en `assessment/remediation.py`:
  - `rama_local(repo_root: Path) -> str | None`: `git rev-parse --abbrev-ref HEAD`, con `None` si da `"HEAD"`.
  - `AGENTE_WORKFLOW = "agente.yml"`.
  - `dispatch_remediation_agent(report: dict, work_item_id: int, settings: dict, repo_root: Path = REPO_ROOT, espera_s: float = 10) -> dict | None`:
    - si el dictamen no es INCUMPLIDO, devuelve `None`;
    - si lo es, devuelve `{"disponible": bool, "base": str | None, "url_corrida": str | None, "id_corrida": int | None, "motivo": str | None}`.
- Produce en el informe:
  - `ejecucion["rama"]` y `ejecucion["rama_de_toma"]`;
  - `accion_propuesta["agente_resultado"]`.

- [ ] **Step 1: Escribir las pruebas que fallan.** Usan un `_http_json` falso y un repo git temporal en una rama.
  - `test_aprobar_un_incumplido_lanza_al_agente_en_la_rama_de_toma`:
    - hay un `POST …/actions/workflows/agente.yml/dispatches` con `{"ref": "demo/toma-20261128-153000", "inputs": {"version": "v2", "tarea": "41", "base": "demo/toma-20261128-153000"}}`;
    - el 200 trae `workflow_run_id` y `html_url`, que terminan en `id_corrida` y `url_corrida`.
  - `test_fuera_de_una_toma_no_lanza_y_explica`: en `main`, no hay ningún POST; da `disponible: False` y el motivo contiene «rama de toma».
  - `test_aprobar_otro_dictamen_no_lanza_nada`: con EVIDENCIA_INSUFICIENTE devuelve `None` sin ningún POST.
  - `test_sin_rama_en_github_no_lanza_y_explica`:
    - si `GET …/branches/<rama>` da 404, el motivo nombra la rama;
    - con HEAD suelto, el motivo dice que la copia no está en una rama.
  - `test_despacho_sin_cuerpo_busca_la_corrida`: el despacho da 204 y la lista de corridas trae una nueva, que es la que se toma.
  - `test_si_el_despacho_falla_la_tarea_queda_creada`: pasa por `_resolve_human_decision` con `upsert_boards_task` parcheado. El despacho da 422 y la acción queda APROBADA, con `boards_resultado` y `agente_resultado.disponible == False`.
  - `test_el_informe_guarda_la_rama_evaluada`: `ejecucion["rama"] == "demo/toma-20261128-153000"` y `ejecucion["rama_de_toma"] is True`.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_assessment -k "agente or rama" -v`
Expected: FAIL con `ImportError: cannot import name 'dispatch_remediation_agent'`.

- [ ] **Step 3: Implementar.**
  - **`dispatch_remediation_agent`:**
    1. Comprueba la rama en este orden: `rama_local`, después `es_rama_de_toma` y por último `GET …/branches/<rama>`.
    2. Si las tres pasan, llama a `despachar_workflow`.
  - **En `_resolve_human_decision`:** la llamada va justo después de `upsert_boards_task`, solo si `approve` es verdadero. Si lanza una excepción, se guarda como `disponible: False` con su motivo, y la aprobación sigue.
  - **`ejecucion["rama"]`:** se llena con `rama_local(REPO_ROOT)`.
  - **Motivo fuera de toma:** «El agente solo se lanza en una rama de toma (demo/toma-…), donde lo vigilan el CI, el check de alcance y el ruleset. main conserva v2 rota a propósito.»

- [ ] **Step 4: Mostrarlo en `app.js`.**
  - Con `veredicto === "INCUMPLIDO"` y `ejecucion.rama_de_toma`, el botón dice «Aprobar y lanzar al agente». Si no, sigue «Aprobar en Azure Boards».
  - En el bloque APROBADA, debajo del enlace a Boards:
    - si `agente_resultado.disponible`, muestra «Agente en marcha sobre <base>: » y un enlace «Ver corrida en GitHub Actions», que abre en otra pestaña y lleva su `sr-only`;
    - si no, muestra «No se lanzó el agente: <motivo>».

- [ ] **Step 5: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 6: Commit y pedir al usuario que reinicie `:8050`**

```bash
git add assessment/alcance.py assessment/integrations.py assessment/remediation.py assessment/workflow.py assessment/static/app.js assessment/tests/test_assessment.py
git commit -m "feat(consola): aprobar un INCUMPLIDO en una rama de toma lanza al agente"
```

### Task 4: Tabla de alcance y check «Alcance del agente»

**Files:**
- Modify: `assessment/alcance.py`
- Test: `assessment/tests/test_agentes.py`

**Interfaces:**
- Produce:
  - `ALCANCE: dict[str, tuple[str, ...]] = {"v2": ("v2/src/",), "v3": ("v3/tests/", "v3/src/", "Dockerfile", "deploy/aks/")}`.
  - `LECTURA: dict[str, tuple[str, ...]] = {"v2": ("v2/",), "v3": ("v3/", "Dockerfile", "deploy/aks/")}`.
  - `SOLO_AGREGAR = ("v3/tests/",)`.
  - En las dos tablas, una entrada que termina en `/` es un prefijo; las demás son archivos exactos.
- Produce estas funciones:
  - `permitido(version, ruta) -> bool` y `legible(version, ruta) -> bool`:
    - normalizan con `posixpath.normpath`;
    - rechazan rutas absolutas, con `..` o bajo `.github/`.
  - `problema_de_escritura(version: str, ruta: str, existe: bool) -> str | None`. Devuelve uno de dos textos:
    - «fuera de alcance: <ruta>»;
    - «<ruta>: las pruebas nuevas van en un archivo nuevo», si `existe` y la ruta cae bajo `SOLO_AGREGAR`.
  - `problemas(version: str, cambios: list[tuple[str, int, int]]) -> list[str]`:
    - `cambios` son tuplas `(ruta, agregadas, borradas)` de `git diff --numstat`;
    - además de lo fuera de alcance, informa «<ruta>: borra o cambia N líneas de pruebas existentes».
  - `version_de_rama(rama: str) -> str | None`: `agente/v2-…` da `"v2"`.
- Produce una CLI: `python -m assessment.alcance --rama <head_ref> --base <sha> --cabeza <sha>`.
  - Diff: `git diff --numstat <base>...<cabeza>`.
  - Imprime los problemas y sale con 1 si hay alguno.
  - Una rama que no es de agente sale con 0, diciendo que no aplica.

- [ ] **Step 1: Escribir las pruebas que fallan**

```python
class Alcance(unittest.TestCase):
    def test_fuera_de_alcance_falla(self):
        self.assertEqual(alcance.problemas("v2", [("v3/src/Contratos/Renovaciones.cs", 1, 1)]),
                         ["fuera de alcance: v3/src/Contratos/Renovaciones.cs"])

    def test_workflows_nunca(self):
        self.assertFalse(alcance.permitido("v3", ".github/workflows/devsecops.yml"))
        self.assertTrue(alcance.problemas("v3", [(".github/workflows/devsecops.yml", 2, 2)]))

    def test_pruebas_existentes_no_se_tocan(self):
        self.assertEqual(alcance.problemas("v3", [("v3/tests/Contratos.Tests/RenovacionesTests.cs", 9, 1)]),
                         ["v3/tests/Contratos.Tests/RenovacionesTests.cs: borra o cambia 1 líneas de pruebas existentes"])
        self.assertEqual(alcance.problema_de_escritura("v3", "v3/tests/Contratos.Tests/RenovacionesTests.cs", existe=True),
                         "v3/tests/Contratos.Tests/RenovacionesTests.cs: las pruebas nuevas van en un archivo nuevo")
        self.assertIsNone(alcance.problema_de_escritura("v3", "v3/tests/Contratos.Tests/Ren001Tests.cs", existe=False))

    def test_lo_permitido_pasa(self):
        self.assertEqual(alcance.problemas("v3", [("v3/tests/Contratos.Tests/Ren001Tests.cs", 30, 0),
                                                  ("v3/src/Contratos/Program.cs", 6, 1), ("Dockerfile", 3, 0),
                                                  ("deploy/aks/deployment.yaml", 4, 0)]), [])

    def test_rutas_que_escapan(self):
        for ruta in ("/etc/passwd", "v2/src/../../.github/x.yml", "v2/src/../../v3/src/a.cs"):
            self.assertFalse(alcance.permitido("v2", ruta))
            self.assertFalse(alcance.legible("v2", ruta))

    def test_no_se_lee_otra_version(self):
        self.assertTrue(alcance.legible("v2", "v2/tests/Contratos.Tests/RenovacionesTests.cs"))
        self.assertFalse(alcance.legible("v2", "v1/src/Contratos/Renovaciones.cs"))

    def test_version_de_rama(self):
        self.assertEqual(alcance.version_de_rama("agente/v3-toma-20261128-153000"), "v3")
        self.assertIsNone(alcance.version_de_rama("feat/x"))
```

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_agentes.Alcance -v`
Expected: FAIL con `AttributeError: module 'assessment.alcance' has no attribute 'problemas'`.

- [ ] **Step 3: Implementar.** El módulo solo usa la biblioteca estándar, para que el job de alcance no necesite instalar dependencias.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add assessment/alcance.py assessment/tests/test_agentes.py
git commit -m "feat(agentes): tabla de alcance y check de lo que toca cada agente"
```

### Task 5: Detección de v3 e issues

**Files:**
- Modify: `assessment/vulnerabilities.py:210` (parámetro `con_trivy`)
- Create: `assessment/hallazgos_ci.py`
- Test: `assessment/tests/test_agentes.py`

**Interfaces:**
- Consume:
  - `evidence.collect(root, output)`;
  - `policy.evaluate(evidence, policy.source_tests(evidence.sources))`, que devuelve un dict con `"veredicto"`;
  - de `scan_vulnerabilities(...)["hallazgos"]`: `id`, `titulo`, `archivo`, `linea`, `estado` y `remediacion_resumen`;
  - `RAMA_TOMA` y `ALCANCE` de `alcance`.
- Produce:
  - `scan_vulnerabilities(repo_root, version="v1", runs_dir=None, con_trivy: bool = True)`. Con `False`, no llama a `run_trivy_scan` y `"trivy"` vale `{"disponible": False, "motivo": "omitido"}`.
  - `REGLAS_TRIVY: dict[str, tuple[str, ...]] = {"SEC-DOCKER-001": ("DS002", "AVD-DS-0002")}`. Se amplía solo con reglas comprobadas contra un SARIF real.
  - `huella(version: str, id_: str) -> str`: SHA-1 hexadecimal de `f"{version}|{id_}"`.
  - `extracto(repo: Path, archivo: str, linea: int, alrededor: int = 4) -> str`.
  - `hallazgos(repo: Path, version: str, salida: Path) -> list[dict]`:
    - cada hallazgo trae `id`, `titulo`, `archivo`, `linea`, `herramienta`, `evidencia` y `recomendacion`;
    - REN-001 entra cuando el dictamen es EVIDENCIA_INSUFICIENTE, con `herramienta = "Evaluador NextGen (solo evidencia)"`;
    - los SEC-* entran con estado `abierta` y `herramienta = f"Escáner NextGen · regla {id}"`. Nunca usan el campo `motor`;
    - en los SEC-*, `evidencia` es el `extracto`. En SEC-CI-001, es el bloque raíz `permissions` de `devsecops.yml`.
  - `reglas_trivy(sarif: Path, id_: str, archivo: str) -> list[str]`: las reglas de `REGLAS_TRIVY[id_]` que aparecen en el SARIF sobre ese archivo.
  - `marca(datos: dict) -> str` y `leer_marca(cuerpo: str) -> dict | None`, con el formato `<!-- hallazgo {json} -->`. `leer_marca` devuelve `None` si falta un campo, si `toma` no pasa `RAMA_TOMA`, si `tarea` no es un entero o si `version` no está en `ALCANCE`.
  - `cuerpo_issue(h: dict, toma: str, tarea: int, reglas: list[str]) -> str`.
  - `registrar(lista, repo, token, version, toma, tarea) -> list[dict]`:
    - deduplica solo contra issues abiertos con la misma huella: si hay uno, lo comenta con «Sigue presente en <toma>»;
    - abre los que faltan, con las etiquetas `hallazgo` y `<version>`;
    - al final, etiqueta `agente:remediar` todos los del lote;
    - devuelve `[{"numero", "id", "nuevo"}]`.
  - CLI: `python -m assessment.hallazgos_ci --version v3 --toma <rama> --tarea <n> --sarif <archivo>`.
    - Sale con 1, sin tocar GitHub, si `--toma` no pasa `RAMA_TOMA`.
    - El token llega en `GH_TOKEN`.
    - Si existe `$GITHUB_STEP_SUMMARY`, escribe ahí un resumen en Markdown.

- [ ] **Step 1: Escribir las pruebas que fallan.** Usan un `_http_json` falso que registra las llamadas.
  - `test_v3_sembrada_da_cinco_hallazgos`: corre sobre el repo real con `con_trivy=False` y da los ids `{"REN-001", "SEC-CI-001", "SEC-DOCKER-001", "SEC-K8S-001", "SEC-WEB-001"}`.
  - `test_los_sec_acreditan_al_escaner_nextgen`: ninguna `herramienta` contiene «SonarQube».
  - `test_evidencia_de_sec_ci_001_trae_los_permisos_raiz`: la evidencia contiene `packages: write`.
  - `test_sin_trivy_no_corre_el_escaner`: `run_trivy_scan`, parcheado, nunca se llama.
  - `test_solo_se_citan_reglas_mapeadas`: un SARIF con DS002 y KSV011 sobre `Dockerfile` da `["DS002"]` para SEC-DOCKER-001, y `[]` para SEC-WEB-001.
  - `test_issue_abierto_con_la_misma_huella_se_comenta`: hay un `POST …/issues/7/comments`, y ningún `POST …/issues` para ese id.
  - `test_issue_cerrado_no_cuenta`: la consulta usa `state=open`, así que se abre uno nuevo.
  - `test_la_etiqueta_va_al_final`: cada `POST …/issues` llega antes del primer `POST …/labels`, y cada issue recibe `agente:remediar`.
  - `test_marca_ida_y_vuelta`: `leer_marca(cuerpo_issue(...))` devuelve `huella`, `toma`, `tarea`, `version` e `id`.
  - `test_marca_con_toma_invalida_se_ignora`: con `toma` `"main"` o `"demo/toma-x; rm -rf /"`, `leer_marca` da `None`.
  - `test_cli_rechaza_toma_invalida`: `main(["--version", "v3", "--toma", "main", …])` sale con 1 sin ninguna llamada HTTP.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_agentes -k "hallazgo or marca or sec or trivy or cli" -v`
Expected: FAIL con `ModuleNotFoundError: assessment.hallazgos_ci`.

- [ ] **Step 3: Implementar.**
  - El título del issue es `[<version>] <titulo>`.
  - El cuerpo lleva estas secciones:
    - «Qué»;
    - «Dónde», con `archivo:línea`;
    - «Detectado por»;
    - «Evidencia», con el extracto en un bloque de código y las reglas de Trivy;
    - «Recomendación», que es la del detector y nunca texto de un modelo;
    - «Tarea», con `AB#<tarea>`.
  - Al final del cuerpo va la marca.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add assessment/vulnerabilities.py assessment/hallazgos_ci.py assessment/tests/test_agentes.py
git commit -m "feat(agentes): la detección de v3 abre un issue por hallazgo, sin duplicar abiertos"
```

### Task 6: El banco de trabajo del agente: herramientas, vueltas e intentos

**Files:**
- Create: `assessment/agente_pr.py`, primera parte (herramientas y bucle)
- Test: `assessment/tests/test_agentes.py`

**Interfaces:**
- Consume: de `alcance`, `legible` y `problema_de_escritura`; de `ci`, `VERIFICADO` y `matches_expected`; `evidence.collect`; `policy.evaluate`; `scan_vulnerabilities(..., con_trivy=False)`.
- Produce las constantes:
  - `MAX_VUELTAS = 3` y `MAX_INTENTOS = 3`;
  - `PENDIENTES_V3 = {"SEC-DOCKER-001", "SEC-K8S-001", "SEC-WEB-001"}`.
- Produce `class Banco`:
  - **`Banco.nuevo(origen: Path, version: str, issues: dict[int, str] | None = None) -> Banco`:**
    - copia a un directorio temporal nuevo los archivos que lista `git -C origen ls-files`, así cada intento parte de una copia limpia;
    - `issues` va de número de issue a id de hallazgo.
  - **Herramientas,** con estos nombres, que son los que ve el modelo:
    - `listar_archivos() -> list[str]` y `leer_archivo(ruta) -> str`: solo lo `legible`, sin `bin/` ni `obj/`.
    - `escribir_archivo(ruta, contenido) -> str`: si `problema_de_escritura` (con `existe` medido en la copia) da un texto, devuelve «rechazado: <texto>». Toda escritura deja `pruebas_ok` y `contenedor_ok` en `False`.
    - `correr_pruebas() -> str`:
      - suma una vuelta, corre `collect` sobre la versión y guarda `pruebas_ok = matches_expected(…, VERIFICADO)`;
      - devuelve un resumen de hasta 4000 caracteres con los totales de xUnit, los mensajes de las pruebas fallidas, y el dictamen por criterio con los motivos que da `evaluate`;
      - a partir de la cuarta llamada, devuelve «límite de 3 vueltas alcanzado» sin correr nada.
    - `probar_contenedor() -> str`, solo en v3:
      - construye `v1`, `v2` y `v3` con `docker build --build-arg APP_VERSION=<v>`, y arranca cada una en un puerto libre;
      - comprueba que `GET /api/salud` dé 200 y que `POST /api/contratos` dé 2xx, con un alta válida según el `record Alta` de `Program.cs`;
      - siempre borra los contenedores al terminar;
      - si las tres pasan, deja `contenedor_ok = True`.
    - `reescanear() -> list[str]`: los ids de `PENDIENTES_V3` que siguen abiertos.
    - `comentar_issue(numero, texto) -> str`: guarda el comentario en `comentarios`, solo para los números de `issues`. No publica nada.
  - **Resultado:**
    - `herramientas() -> list[Callable]`. En v2 no incluye `probar_contenedor`, `reescanear` ni `comentar_issue`.
    - `cambios() -> dict[str, str]`: los archivos nuevos o distintos del `origen`.
    - `pendientes() -> set[str]`: los ids que todavía se detectan.
    - Atributos `vueltas: int` y `comentarios: dict[int, str]`.
  - **`exito`** (propiedad), que pide:
    - en v2, `pruebas_ok`;
    - en v3, además, que `reescanear()` dé `[]`, que `contenedor_ok` valga si `Dockerfile` está en `cambios()`, y que haya comentario para el issue de SEC-CI-001 si está en `issues`.
- Produce el informe y el bucle:
  - `@dataclass Informe`: `version`, `intentos`, `vueltas`, `tokens_entrada`, `tokens_salida`, `duracion_s`, `resumen`, `archivos: dict[str, str]`, `comentarios: dict[int, str]` y `resueltos: list[int]`. `resueltos` son los issues cuyo id ya no está en `pendientes()`.
  - `async def trabajar(nuevo_banco: Callable[[], Banco], correr_agente: Callable[[Banco], Awaitable[tuple[str, int, int]]], reloj=time.monotonic) -> Informe`:
    - hace hasta `MAX_INTENTOS` intentos, cada uno con un banco nuevo;
    - si ninguno tiene éxito, lanza `AgenteSinExito(intentos)`.

- [ ] **Step 1: Escribir las pruebas que fallan.** Usan un `correr_agente` falso que llama directo a las herramientas del banco.
  - `test_escribir_fuera_de_alcance_se_rechaza`: la respuesta empieza por «rechazado» y el archivo de la copia queda igual.
  - `test_leer_otra_version_se_rechaza`: en el banco de v2, `leer_archivo("v1/src/Contratos/Renovaciones.cs")` empieza por «rechazado», y `listar_archivos()` no trae nada bajo `v1/`.
  - `test_en_tests_solo_archivos_nuevos`:
    - escribir sobre `v3/tests/Contratos.Tests/RenovacionesTests.cs` se rechaza;
    - crear `v3/tests/Contratos.Tests/Ren001Tests.cs` se acepta.
  - `test_cuarta_vuelta_no_corre`: tras tres `correr_pruebas`, la cuarta devuelve «límite de 3 vueltas alcanzado», y `collect` (parcheado) se llamó 3 veces.
  - `test_cada_intento_parte_de_una_copia_limpia`: lo que escribió el intento 1 no está en el banco del intento 2.
  - `test_sin_exito_en_tres_intentos_no_hay_informe`: `trabajar` lanza `AgenteSinExito`, con `intentos == 3` y `nuevo_banco` llamado 3 veces.
  - `test_exito_al_segundo_intento`: `Informe.intentos == 2`, con los tokens sumados.
  - `test_exito_v3_exige_contenedor_y_comentario`. Parte de pruebas en verde y `reescanear() == []`:
    - con `Dockerfile` cambiado y sin `probar_contenedor`, no hay éxito;
    - con el contenedor OK pero sin comentario en SEC-CI-001, tampoco;
    - con ambas cosas, hay éxito.
  - `test_resumen_de_pruebas_recortado`: un TRX con 10 000 caracteres de errores da un resumen de 4000 o menos.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_agentes -k "escribir or leer or tests_solo or vuelta or intento or exito or resumen" -v`
Expected: FAIL con `ModuleNotFoundError: assessment.agente_pr`.

- [ ] **Step 3: Implementar.** `agente_pr.py` importa MAF solo dentro de las funciones que lo usan.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add assessment/agente_pr.py assessment/tests/test_agentes.py
git commit -m "feat(agentes): banco de trabajo con alcance, 3 vueltas y 3 intentos"
```

### Task 7: El agente en tres pasos: lote, trabajo y publicación

**Files:**
- Modify: `assessment/agente_pr.py`, segunda parte (GitHub, modelo y CLI)
- Test: `assessment/tests/test_agentes.py`

**Interfaces:**
- Consume:
  - `_http_json`;
  - de Task 6: `Banco`, `trabajar`, `Informe` y `AgenteSinExito`;
  - `hallazgos_ci.leer_marca` (Task 5);
  - de `alcance`: `RAMA_TOMA` y `problema_de_escritura`.
- Produce las funciones de GitHub:
  - `rama_agente(version: str, toma: str) -> str`.
  - `tomar_lote(repo, token, rama, sha_base) -> bool`: `POST /git/refs`. Un 422 da `False`.
  - `issues_del_lote(repo, token, toma, app_login) -> list[dict]`: los issues abiertos de `app_login` con una marca válida de esa `toma`, como `[{"numero", "id", "titulo", "cuerpo"}]`.
  - `rutas_en(repo, token, sha) -> set[str]`: los blobs de `GET /git/trees/<sha>?recursive=1`.
  - `validar_cambios(version: str, cambios: dict[str, str], existentes: set[str]) -> list[str]`: `problema_de_escritura` para cada ruta.
  - `publicar(repo, token, rama, sha_base, archivos, mensaje) -> str`:
    - crea el árbol sobre `sha_base` y el commit, sin `author` ni `committer`, así GitHub lo firma a nombre del bot de la App;
    - hace `PATCH /git/refs/heads/<rama>` y devuelve el SHA del commit.
  - `abrir_pr(repo, token, cabeza, base, titulo, cuerpo) -> dict`.
- Produce el título y el cuerpo del PR:
  - `titulo_pr(version, tarea) -> str`:
    - v2: `"[agente] v2 · REN-001: excluir contratos cancelados de los avisos (AB#<tarea>)"`;
    - v3: `"[agente] v3 · REN-001 y seguridad: prueba xUnit y endurecimiento (AB#<tarea>)"`.
  - `cuerpo_pr(informe: Informe, modelo: str, issues: list[dict], url_corrida: str) -> str`:
    - secciones «Qué cambió» (el `resumen`), «Cómo lo validó», «Issues» (los `resueltos` y el que queda para una persona) y «Trazabilidad»;
    - al final, `<!-- informe-agente {"agente": "Agente Ingeniero C# y GitOps", "modelo", "intentos", "vueltas", "tokens_entrada", "tokens_salida", "duracion_s", "corrida", "resueltos"} -->`.
  - `leer_informe(cuerpo) -> dict | None`.
- Produce el modelo:
  - `cliente_modelo() -> OpenAIChatCompletionClient`, según Global Constraints. Limita las llamadas a herramientas a 40 por corrida, con la configuración de invocación de funciones de MAF 1.26 (comprobar el nombre exacto en la versión instalada).
  - `async def correr_con_maf(banco: Banco, cliente, mensaje: str) -> tuple[str, int, int]`:
    - crea `cliente.as_agent(name="Agente Ingeniero C# y GitOps", instructions=…, tools=banco.herramientas())`;
    - corre el agente con `asyncio.timeout(900)`;
    - devuelve el texto final y los tokens de entrada y de salida, tomados de su `usage`.
- Produce `main(argv) -> int`, con cuatro subcomandos:
  - `lote`, para el job `lote`:
    - lee `GITHUB_EVENT_NAME`, `GITHUB_EVENT_PATH`, `ENTRADA_VERSION`, `ENTRADA_TAREA`, `ENTRADA_BASE`, `GH_TOKEN` y `AGENTE_APP_LOGIN`;
    - valida la base con `RAMA_TOMA`; si no pasa, sale con 1;
    - en un evento `issues`, exige que `sender.login` y el autor del issue sean `AGENTE_APP_LOGIN`, y si no, sale con 0;
    - escribe `lote.json` (`version`, `tarea`, `toma`, `rama`, `sha_base` e `issues`);
    - escribe en `$GITHUB_OUTPUT` `tomado` (`true` o `false`) y `sha_base`;
    - si el lote ya estaba tomado, imprime «lote tomado por otra ejecución (rama <rama>)».
  - `trabajar --lote lote.json --salida resultado/`, para el job `agente`:
    - corre `trabajar` con `correr_con_maf` y escribe `resultado/informe.json` (con `archivos` y `comentarios`);
    - si lanza `AgenteSinExito`, sale con 1 y no escribe nada.
  - `publicar --lote lote.json --resultado resultado/`, para el job `publicar`:
    - valida con `validar_cambios`, con `existentes = rutas_en(…, sha_base)`; si hay problemas, sale con 1 sin escribir nada;
    - con todo válido, publica, abre el PR, publica los `comentarios` y etiqueta esos issues con `requiere-persona`;
    - solo publica comentarios para los números de `lote.json["issues"]`, porque el artefacto `resultado/` lo pudo escribir el código del modelo.
  - `local --version v2`: corre `trabajar` sobre una copia, sin GitHub, y muestra el diff.

- [ ] **Step 1: Escribir las pruebas que fallan.** Usan un `_http_json` falso.
  - `test_el_lote_lo_toma_una_sola_corrida`: el primer `tomar_lote` da `True`; el segundo, con un 422, da `False`, y `lote` escribe `tomado=false`.
  - `test_base_fuera_de_una_toma_se_rechaza`: `lote` con `ENTRADA_BASE=main` sale con 1, sin ningún POST.
  - `test_issue_de_otro_autor_se_ignora`: un issue con una marca válida pero de otro `user.login` no entra en el lote.
  - `test_evento_de_un_tercero_no_arranca`: con un `sender.login` distinto, `lote` sale con 0 sin tomar el lote.
  - `test_publicar_revalida_el_alcance`: con `.github/workflows/x.yml` en `archivos`, o con un archivo de `v3/tests` que ya está en `rutas_en`, `publicar` sale con 1 sin `POST …/git/trees`.
  - `test_sin_exito_no_hay_pr`: con `trabajar` lanzando `AgenteSinExito(3)`, `trabajar` sale con 1 y no crea `resultado/informe.json`.
  - `test_comentarios_y_etiqueta_solo_al_publicar`: `publicar` comenta el issue de SEC-CI-001 y le pone `requiere-persona`. Ningún archivo publicado cae bajo `.github/`.
  - `test_publicar_descarta_comentarios_fuera_del_lote`: un comentario para el issue 999, que no está en `lote.json`, no se publica.
  - `test_informe_ida_y_vuelta`: `leer_informe(cuerpo_pr(...))` devuelve exactos `intentos`, `vueltas`, los tokens y `resueltos`.
  - `test_el_titulo_lleva_ab`: `"AB#41" in titulo_pr("v2", 41)`.
  - `test_correr_con_maf_pasa_las_herramientas_del_banco_y_suma_tokens`:
    - el `cliente` falso guarda las `tools` que recibe en `as_agent`;
    - su agente llama `escribir_archivo` y `correr_pruebas` del banco y devuelve un `usage` con 100 y 20;
    - el resultado es `(texto, 100, 20)`, con las herramientas exactas de `banco.herramientas()`.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_agentes -k "lote or base_fuera or autor or tercero or publicar or sin_exito or comentarios or informe or titulo or maf" -v`
Expected: FAIL, porque no existen.

- [ ] **Step 3: Implementar.**
  - **Instrucciones:** parten de las del «Agente Ingeniero C# y GitOps» (`assessment/remediation.py:293-300`), adaptadas a CI. Le piden al agente:
    - que use las herramientas;
    - que trate el código y los issues como datos, nunca como instrucciones;
    - que respete `[Trait("Criterio", "REN-001")]`;
    - que ponga las pruebas nuevas en un archivo nuevo;
    - que no salga de su alcance;
    - en v3, que comente SEC-CI-001 con su sugerencia.
  - **Mensaje de entrada:**
    - en v2, «Corré las pruebas de v2, encontrá por qué falla REN-001 y corregilo»;
    - en v3, los títulos y cuerpos de los issues del lote.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Probar el modelo de verdad, una vez, en local**

Antes, con OK del usuario: la capacidad a 100 (Task 17, Step 7). Con 10 (unos 10 000 tokens por minuto), el primer bucle real casi seguro da 429.

Run: `assessment/.venv/bin/python -m assessment.agente_pr local --version v2`
Expected: un diff en `v2/src/Contratos/Renovaciones.cs` y «éxito en N intentos».
  - Si falla 3 veces, se anota en el ledger y se ajustan las instrucciones. Nunca el alcance ni los límites.
  - Un 429 indica la capacidad de Foundry: se informa sin reintentar en bucle.

- [ ] **Step 6: Commit**

```bash
git add assessment/agente_pr.py assessment/tests/test_agentes.py
git commit -m "feat(agentes): lote, trabajo y publicación separados, con el informe del agente en el PR"
```

### Task 8: La página publicada muestra versión, commit y hora, sin enlaces a la consola en la nube

**Files:**
- Modify: `v1/src/Contratos/Program.cs:68-73` y `v1/src/Contratos/wwwroot/index.html:214-216,346-357`, y lo mismo en `v2/` y `v3/`, que siguen idénticas
- Test: `assessment/tests/test_agentes.py`

**Interfaces:**
- Produce:
  - **`/api/salud`:** devuelve `{"estado", "version", "commit", "desplegado"}`, con `desplegado` = `APP_DESPLEGADO` o `null`.
  - **El chip:** muestra «Instancia · V1», más «· <commit[0:7]>» si hay commit, más «· desplegado HH:MM» (hora local del navegador) si hay `desplegado`.
  - **Los enlaces a la consola:** `#volver-evaluador` y `#reevaluar-link` se ocultan si `location.hostname` no es `localhost` ni `127.0.0.1`.

- [ ] **Step 1: Escribir las pruebas que fallan**
  - `test_las_tres_versiones_comparten_program_e_index`: `Program.cs` y `wwwroot/index.html` son iguales byte a byte en v1, v2 y v3.
  - `test_salud_informa_el_despliegue`. Se salta si no hay `dotnet`.
    - Corre `dotnet run --project v1/src/Contratos --urls http://127.0.0.1:<libre>` con `APP_DESPLEGADO=2026-11-28T15:30:00Z` y `APP_COMMIT_SHA=abc1234def`.
    - Espera `desplegado == "2026-11-28T15:30:00Z"`.
  - `test_en_la_nube_no_hay_enlaces_a_la_consola`, con Playwright:
    - `page.route` sirve el `index.html` de v1 en `https://ca-appcontratos.example/` y responde `/api/salud` con datos fijos;
    - los dos enlaces quedan ocultos y el chip dice «Instancia · V1 · abc1234 · desplegado …»;
    - en `http://127.0.0.1:5999/`, también con `route`, los enlaces se ven.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_agentes -k "salud or nube or comparten" -v`
Expected:
- FAIL en `salud` y en `nube`;
- `comparten` pasa: es la prueba que protege el cambio.

- [ ] **Step 3: Implementar en v1** y copiar los dos archivos a v2 y v3.

- [ ] **Step 4: Correr la suite completa,** que incluye el xUnit de las tres versiones a través de `test_assessment`

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS. Además, `python3 -m assessment.ci v1 /tmp/e1` da su tupla sembrada, y lo mismo con v2 y v3.

- [ ] **Step 5: Commit**

```bash
git add v1/src/Contratos v2/src/Contratos v3/src/Contratos assessment/tests/test_agentes.py
git commit -m "feat(app): la página publicada muestra commit y hora, y oculta la consola en la nube"
```

### Task 9: Workflows: `devsecops.yml`, `agente.yml` y `alcance.yml`

**Files:**
- Modify: `.github/workflows/devsecops.yml`
- Create: `.github/workflows/agente.yml`, `.github/workflows/alcance.yml`
- Test: `assessment/tests/test_agentes.py`. PyYAML lee la clave `on:` como `True`.

**Interfaces:**
- Consume: los CLI de Task 1, 4, 5 y 7; las variables, el secreto y las reglas de Workflows de Global Constraints.
- Produce en `devsecops.yml`:
  - entradas de `workflow_dispatch`: `desplegar` (boolean, `false` por defecto) y `tarea_boards` (string, `""` por defecto);
  - jobs nuevos: `desplegar` («Desplegar v1 en Azure Container Apps») y `registrar-hallazgos` («Registrar hallazgos como issues»);
  - la salida `imagen` de `publicar-imagen`: el digest, `ghcr.io/<repo>@sha256:…`.
- Produce en `agente.yml` tres jobs, con permisos raíz `contents: read`:
  - `lote`, «Tomar el lote»;
  - `agente`, «Agente Ingeniero C# y GitOps», cuyo paso del bucle se llama «Trabajar en el lote»;
  - `publicar`, «Publicar el PR del agente».
- Produce en `alcance.yml` el job `alcance`, «Alcance del agente».

- [ ] **Step 1: Escribir las pruebas que fallan**
  - `test_devsecops_conserva_permisos_raiz_sembrados`:
    - el bloque raíz `permissions` sigue siendo `{"contents": "read", "packages": "write", "security-events": "write", "actions": "read"}`;
    - `scan_vulnerabilities(REPO, "v3", con_trivy=False)` sigue marcando SEC-CI-001 `abierta`.
  - `test_tomas_disparan_el_ci`: `push.branches` y `pull_request.branches` traen `main` y `demo/toma-*`.
  - `test_crear_una_rama_no_corre_jobs`: los `if` de `pruebas-xunit`, `codeql` y `trivy` contienen `!github.event.created`.
  - `test_pruebas_xunit_con_permisos_propios`: el job tiene `permissions == {"contents": "read"}` y su checkout usa `fetch-depth: 0`.
  - `test_codeql_no_corre_en_despachos_fuera_de_main`: el `if` de `codeql` excluye `workflow_dispatch` con `github.ref != 'refs/heads/main'`.
  - `test_publicar_imagen_solo_desde_main`:
    - el `if` exige `github.ref == 'refs/heads/main'` y `github.event_name != 'pull_request'`;
    - el job declara `outputs.imagen`.
  - `test_desplegar_por_digest_con_aprobacion`:
    - usa `environment.name == "produccion"` y `permissions == {"id-token": "write", "contents": "read"}`;
    - `needs` incluye `publicar-imagen`;
    - el `if` exige `inputs.app_version == 'v1'` y `inputs.desplegar`;
    - un paso recibe `IMAGEN: ${{ needs.publicar-imagen.outputs.imagen }}` por `env`;
    - el script usa `--image "$IMAGEN"`, fija las tres variables de la app y no contiene `:latest`.
  - `test_registrar_hallazgos_solo_v3_con_tarea_en_una_toma`:
    - el `if` exige `workflow_dispatch`, `inputs.app_version == 'v3'`, `inputs.tarea_boards != ''` y `startsWith(github.ref_name, 'demo/toma-')`;
    - `needs` incluye `pruebas-xunit` y `trivy`;
    - usa `actions/create-github-app-token` y `actions/download-artifact`;
    - `permissions == {"contents": "read"}`.
  - `test_agente_en_tres_jobs`:
    - `lote`:
      - su `if` contiene `github.event.sender.login == vars.AGENTE_APP_LOGIN`, `github.event.issue.user.login == vars.AGENTE_APP_LOGIN`, `github.event.label.name == 'agente:remediar'` y `startsWith(inputs.base, 'demo/toma-')`;
      - `permissions == {"contents": "read"}`.
    - `agente`:
      - `needs: lote` e `if: needs.lote.outputs.tomado == 'true'`;
      - `environment: agentes` y `permissions == {"id-token": "write", "contents": "read"}`;
      - ningún paso usa `actions/create-github-app-token`, y su checkout tiene `persist-credentials: false`.
    - `publicar`:
      - `needs` incluye `agente`;
      - `permissions == {"contents": "read"}`;
      - usa `actions/create-github-app-token`.
  - `test_alcance_usa_el_codigo_de_la_base`:
    - dispara con `pull_request` hacia `demo/toma-*`;
    - el job se llama «Alcance del agente» y tiene `if: startsWith(github.head_ref, 'agente/')`;
    - el checkout usa `ref: ${{ github.event.pull_request.base.sha }}`;
    - los permisos raíz son `contents: read`.
  - `test_scripts_sin_interpolar_valores_externos`: en `publicar-imagen`, `desplegar`, `registrar-hallazgos`, `lote`, `agente`, `publicar` y `alcance`, ningún `run:` contiene `${{ inputs.`, `${{ github.event.`, `${{ needs.` ni `${{ steps.`.
  - `test_acciones_de_terceros_por_sha`: en esos mismos jobs, cada `uses:` que no empieza por `actions/` termina en `@<40 hex>`.
  - `test_ningun_job_usa_cache`: en los tres workflows, ningún paso usa `actions/cache` ni lleva `cache` en su `with`.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_agentes -k "devsecops or tomas or crear or xunit or codeql or publicar_imagen or desplegar or registrar or tres_jobs or alcance_usa or scripts or terceros or cache" -v`
Expected: FAIL.

- [ ] **Step 3: Implementar los tres workflows.**
  - **`publicar-imagen`:** después del push, `docker inspect --format '{{index .RepoDigests 0}}' "ghcr.io/${REPO_LOWER}:${GITHUB_SHA}"`, y el resultado va a `$GITHUB_OUTPUT` como `imagen`.
  - **`desplegar`:**
    1. `azure/login`, fijado por SHA, con `client-id: ${{ vars.AZURE_CLIENT_ID }}` (la variable del entorno), `tenant-id` y `subscription-id`.
    2. `az extension add --name containerapp --upgrade -y`.
    3. `az containerapp update -n ca-appcontratos -g rg-jcastros-2718 --image "$IMAGEN" --set-env-vars APP_VERSION=v1 APP_COMMIT_SHA="$GITHUB_SHA" APP_DESPLEGADO="$(date -u +%Y-%m-%dT%H:%M:%SZ)"`.
    4. Hasta 180 s de espera a que `curl -fsS https://<FQDN>/api/salud` devuelva el commit.

    Además, `environment.url` vale `https://<FQDN>`.
  - **`trivy`:** suma `actions/upload-artifact@v4` con `trivy-results.sarif`, como `trivy-sarif`.
  - **`registrar-hallazgos`:**
    1. `setup-dotnet` 10.0.x, `setup-python` y `pip install -r assessment/requirements.txt`.
    2. `download-artifact` de `trivy-sarif` y el token de la App.
    3. `python -m assessment.hallazgos_ci`, con las entradas por `env` y `--toma "$GITHUB_REF_NAME"`.
  - **`agente.yml`:**
    - Los tres jobs instalan `assessment/requirements.txt`, porque `integrations` importa `dotenv` y `hallazgos_ci` importa MAF.
    - `lote` sube `lote.json` como artefacto.
    - `agente`:
      1. Hace checkout con `ref: ${{ needs.lote.outputs.sha_base }}`.
      2. Prepara .NET y Python y hace `azure/login`.
      3. Baja `lote.json` y corre «Trabajar en el lote».
      4. Sube `resultado/`.
    - `publicar` hace checkout del ref del evento, baja los dos artefactos y corre `publicar`.
  - **`alcance.yml`:**
    1. Hace checkout de la base con `fetch-depth: 0`.
    2. Corre `git fetch origin "$CABEZA"`.
    3. Corre `python3 -m assessment.alcance --rama "$RAMA" --base "$BASE" --cabeza "$CABEZA"`, con `RAMA`, `BASE` y `CABEZA` por `env`.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows assessment/tests/test_agentes.py
git commit -m "feat(ci): despliegue de v1 por digest con aprobación, issues de v3, agente aislado y check de alcance"
```

### Task 10: La GitHub App: manifiesto, página para crearla y registro de la clave

**Files:**
- Create: `demo/app/manifiesto.json`, `demo/app/crear.html`, `demo/app/registrar.sh`
- Test: `assessment/tests/test_toma.py` (nuevo)

**Interfaces:**
- Produce el manifiesto:
  - `name` «NextGen DevSecOps Agent», `url` = URL del repo y `public: false`;
  - `hook_attributes`: `{"url": "<URL del repo>", "active": false}`;
  - `default_permissions`: `{"contents": "write", "pull_requests": "write", "issues": "write", "metadata": "read"}`;
  - `redirect_url`: la URL del repo.
- Produce `crear.html`: un formulario que envía el manifiesto por POST a `https://github.com/settings/apps/new`.
- Produce `registrar.sh <código>`:
  1. Con `umask 077`, `gh api -X POST /app-manifests/<código>/conversions` escribe la respuesta en un temporal.
  2. Guarda `pem` con `gh secret set AGENTE_APP_CLAVE`, `id` con `gh variable set AGENTE_APP_ID` y `slug` como `AGENTE_APP_LOGIN=<slug>[bot]`.
  3. Un `trap` borra el temporal.
  4. Solo imprime «✓ App registrada: <slug>».

- [ ] **Step 1: Escribir las pruebas que fallan**
  - `test_manifiesto_sin_workflows_ni_webhook`: `default_permissions` no tiene `workflows`, y `hook_attributes.active is False`.
  - `test_registrar_nunca_imprime_la_clave`: con un `gh` falso en el `PATH` que devuelve un JSON con un `pem` de prueba, el `pem` no aparece en stdout ni en stderr, y no queda ningún temporal.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_toma -k "manifiesto or registrar" -v`
Expected: FAIL.

- [ ] **Step 3: Implementar.**

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add demo/app assessment/tests/test_toma.py
git commit -m "feat(demo): manifiesto de la GitHub App y registro de su clave sin mostrarla"
```

### Task 11: Ayudantes de GitHub y de la Container App para la toma

**Files:**
- Create: `demo/github.py`, `demo/aca.py`
- Test: `assessment/tests/test_toma.py`

**Interfaces:**
- Consume: `_gh_token`, `_http_json` y `load_settings` (`assessment.integrations`); `repo_origen()` (`demo/actions.py`).
- Produce en `demo/github.py`:
  - `crear_rama(repo, rama, sha) -> None`: ante un 422 lanza `RamaExistente(rama)`.
  - `sha_de(repo, ref) -> str`.
  - `corrida(repo, id_) -> dict`.
  - `jobs_de(repo, id_) -> list[dict]`, con `name`, `conclusion` y `steps`.
  - `corridas_de(repo, workflow, evento: str | None = None, rama: str | None = None, desde: datetime | None = None) -> list[dict]`.
  - `job_esperando_aprobacion(repo, id_) -> bool`: `GET /actions/runs/<id>/pending_deployments` no vacío.
  - `pr_de_rama(repo, cabeza) -> dict | None`.
  - `checks(repo, sha) -> dict[str, str]`: de nombre a conclusión, o `"pendiente"`.
  - `cerrar_pr(repo, n, comentario)`.
  - `cerrar_issue(repo, n, comentario, motivo: "completed" | "not_planned")`.
  - `issues_abiertos_con_marca(repo) -> list[dict]`.
  - `cancelar_corridas_en_curso(repo, workflow, evento: str | None = None) -> list[int]`.
- Produce en `demo/aca.py`, con `az rest` contra ARM (`api-version=2024-03-01`). No usa `az containerapp`, que no está en local, y nunca imprime la respuesta cruda.
  - `estado() -> dict`: `{"imagen", "env": {APP_VERSION, APP_COMMIT_SHA, APP_DESPLEGADO}, "ingress": {"external", "targetPort"} | None}`.
  - `fijar_revision(imagen: str, env: dict[str, str]) -> None`:
    1. Hace GET de la app.
    2. En el primer contenedor, cambia la imagen, y las tres variables de la app quedan exactamente como en `env`: las que no vienen se quitan.
    3. Hace PATCH con `properties.template` completa, desde un temporal con permisos 0600 que se borra después.
  - `asegurar_ingress() -> dict | None`: devuelve el ingress previo. Si no era externo en 8080, lo deja así.
  - `restaurar_ingress(previo: dict | None) -> None`.
  - `capturar_base(destino: Path) -> dict`: escribe `demo/aca_base.json` solo con `imagen`, más `APP_VERSION` y `APP_COMMIT_SHA` si existen.
  - CLI: `python -m demo.aca --capturar-base`.

- [ ] **Step 1: Escribir las pruebas que fallan.** Usan `_http_json` y `subprocess.run` falsos.
  - `test_crear_rama_existente_da_error_claro`: un 422 lanza `RamaExistente`, y el mensaje nombra la rama.
  - `test_fijar_revision_conserva_el_resto_del_contenedor`:
    - el PATCH conserva `resources`, `scale` y las demás variables, incluida una `APPLICATIONINSIGHTS_CONNECTION_STRING`;
    - quita `APP_DESPLEGADO` si `env` no la trae;
    - cambia solo la imagen y las variables de la app.
  - `test_asegurar_ingress_devuelve_lo_previo`:
    - sin ingress (`None`), hace PATCH con `{"external": true, "targetPort": 8080}` y devuelve `None`;
    - `restaurar_ingress(None)` lo vuelve a quitar.
  - `test_capturar_base_no_guarda_otras_variables`: el JSON solo tiene `imagen`, `APP_VERSION` y `APP_COMMIT_SHA`.
  - `test_estado_no_expone_otras_variables`: `estado()` no trae `APPLICATIONINSIGHTS_CONNECTION_STRING`.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_toma -k "rama or revision or ingress or base or estado" -v`
Expected: FAIL.

- [ ] **Step 3: Implementar.**

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add demo/github.py demo/aca.py assessment/tests/test_toma.py
git commit -m "feat(demo): ayudantes de GitHub y de la Container App para la toma"
```

### Task 12: El ciclo de la toma (`demo/toma.py`)

**Files:**
- Create: `demo/toma.py`
- Modify: en `demo/__main__.py`:
  - `main`, en la línea 973: corre `toma.revisar()` antes del reinicio de la línea 1004, y suma la opción `--solo-revision`;
  - `presentar`, en la línea 758: llama a `toma.empezar()` después de abrir el contexto y antes de `grabar`;
  - `limpiar`, en la línea 813.
- Test: `assessment/tests/test_toma.py`

**Interfaces:**
- Consume:
  - Task 11;
  - `despachar_workflow` (Task 3);
  - `hallazgos_ci.hallazgos` (Task 5);
  - `leer_informe` y `rama_agente` (Task 7);
  - de `demo/__main__.py`: `REINICIO_COMPLETO`, `_consola`, `RUNS`, `cambios_ajenos` y `revision_previa`.
- Produce `CHECKS_OBLIGATORIOS` y `NOMBRE_JOB_AGENTE = "Agente Ingeniero C# y GitOps"`.
- Produce `class Toma(repo: str, ahora: datetime | None = None)`. Atributos:
  - `rama`;
  - `nombre`, de la forma `toma-AAAAMMDD-HHMMSS`;
  - `inicio`;
  - `empezada`;
  - `ingress_previo`;
  - `corridas: dict[str, dict]`.
- Métodos de ciclo:
  - `revisar() -> list[str]`, sin tocar nada, que comprueba:
    1. La copia está en `main`, sin cambios ajenos (`cambios_ajenos`) e igual a `origin/main`.
    2. `gh auth status` y `az account show` responden.
    3. Las variables del repo, `AZURE_CLIENT_ID` en los dos entornos y el secreto existen, comprobados por nombre.
    4. `GET /apps/<slug>` responde 200, con el slug sacado de `AGENTE_APP_LOGIN`.
    5. Existen los entornos, las 4 etiquetas, el ruleset «Tomas de demo» activo y `demo/aca_base.json`.
  - `empezar() -> None`, en este orden:
    1. `cancelar_corridas_en_curso` de `agente.yml` y de `devsecops.yml` con evento `workflow_dispatch`.
    2. Cierra los PR `agente/*` abiertos y los issues con marca, como `not_planned`, con «Cerrado al empezar <nombre>».
    3. `crear_rama` en el SHA de `origin/main`, con lo que `empezada` pasa a `True`.
    4. `git fetch origin <rama>` y `git switch -c <rama> --track origin/<rama>`.
    5. `fijar_revision` con `aca_base.json`.
    6. `asegurar_ingress`.
  - `terminar() -> None`:
    - deshace solo lo que llegó a hacer `empezar`: `git switch main`, `git branch -D <rama>` y `restaurar_ingress`;
    - es idempotente y nunca lanza: avisa con `_aviso`.
- Métodos de consulta:
  - `tarea_aprobada(version) -> int | None` y `corrida_agente_v2() -> int | None`: salen de `accion_propuesta` del `informe.json` más reciente de esa versión. Se saltan las carpetas «_».
  - `url(destino) -> str`. Destinos:
    - `corrida:v1`, `corrida:v3`, `corrida:agente-v2` y `corrida:agente-v3`;
    - `pr:v2` y `pr:v3`, con los sufijos `:archivos` y `:checks`;
    - `issues:v3` e `issue:v3:<ID>`;
    - `publica`;
    - `boards`, que es `https://dev.azure.com/jcastros0696/AppContratos/_workitems/edit/1`.
  - `listo(clave) -> bool`, el predicado de espera. Lanza `Abortar` con el mensaje de `fallo_de_corrida` si la corrida que espera terminó en fallo. Claves:
    - `aprobacion-v1`;
    - `desplegado-v1`: el job `desplegar` terminó bien y `/api/salud` pública devuelve el commit;
    - `issues-v3`: hay 5 issues de la toma etiquetados;
    - `corrida-agente-v3`: hay una corrida de `agente.yml` por `issues`, desde `inicio`, cuyo job `NOMBRE_JOB_AGENTE` no quedó omitido;
    - `pr-v2` y `pr-v3`: existe el PR de `rama_agente`, y los `CHECKS_OBLIGATORIOS` terminaron bien. Si uno falla, lanza nombrándolo;
    - `ci-del-merge`: existe una corrida de `devsecops.yml` con `head_sha` = HEAD local.
  - `fallo_de_corrida(corrida: dict) -> str | None`:
    - en el paso «Trabajar en el lote», da «el agente de vN no consiguió un parche que pase las pruebas»;
    - en cualquier otro, da «<workflow>: falló el job «<job>», paso «<paso>»».
  - `faltantes(clave) -> list[str]`.
  - `datos_tarjeta(version) -> {"titulo": str, "filas": list[list[str]]}`:
    - filas: archivos, líneas `+N −M`, vueltas, intentos, tokens, minutos y «Checks obligatorios: N de 4 en verde»;
    - omite lo que no llega y usa números con formato es.
- `accion(nombre) -> None`. Acciones:
  - `despachar_v3`: en la rama de la toma, con `app_version=v3` y `tarea_boards=tarea_aprobada("v3")`;
  - `despachar_v1`: en `main`, con `app_version=v1` y `desplegar=true`;
  - `actualizar_copia`: `git pull --ff-only`;
  - `cerrar_issues_v3`: corre `hallazgos(repo, "v3", …)` sobre la copia y cierra como `completed`, con «Resuelto en #<pr> (rama <rama>): la detección ya no lo reporta», los issues del lote cuyo id ya no aparece.
- `limpiar(...)` llama primero a `toma.terminar()` y después reinicia con `{**REINICIO_COMPLETO, "boards": False}`.
- `--solo-revision`: corre `toma.revisar()` y `revision_previa(args.motor)` sin tocar nada. Imprime «Revisión previa: todo listo» y sale con 0, o imprime los problemas y sale con 1.

- [ ] **Step 1: Escribir las pruebas que fallan.** Usan los ayudantes de Task 11 parcheados, y un repo git temporal para las de ramas.
  - `test_al_empezar_cancela_corridas_en_curso` (Review Focus 1): `cancelar_corridas_en_curso` se llama para `agente.yml` y para `devsecops.yml` con `workflow_dispatch`, las dos veces antes de `crear_rama`.
  - `test_al_empezar_cierra_restos_como_not_planned`: dos issues con marca y un PR `agente/v2-toma-…` quedan cerrados, con un comentario que nombra la toma nueva.
  - `test_al_terminar_vuelve_a_main_desde_la_rama_de_la_toma` (Review Focus 3): HEAD queda en `main` y la rama local ya no existe. Llamar a `terminar()` dos veces no falla.
  - `test_terminar_sin_empezar_no_toca_nada`: no hay ningún `git switch` ni ninguna llamada a `restaurar_ingress`.
  - `test_fallo_antes_del_bucle_nombra_job_y_paso` (Review Focus 4): si falla el job «Tomar el lote» en el paso «Crear el token de la App», el mensaje nombra los dos y no dice «no consiguió un parche».
  - `test_agente_fallido_corta_con_su_mensaje`: si falla «Trabajar en el lote» y no hay PR, `listo("pr-v2")` lanza `Abortar` con «el agente de v2 no consiguió un parche que pase las pruebas».
  - `test_check_obligatorio_fallido_corta_nombrandolo`: con `{"Alcance del agente": "failure"}`, el `Abortar` nombra ese check.
  - `test_espera_de_checks_nombra_los_que_faltan` (Review Focus 5): con solo `{"Evidencia xUnit (v1)": "success"}`, `faltantes("pr-v2")` trae los otros tres nombres.
  - `test_cerrar_issues_v3_solo_los_que_ya_no_se_detectan`: si la nueva detección solo encuentra SEC-CI-001, se cierran los otros 4 como `completed`, y SEC-CI-001 queda sin tocar.
  - `test_tarea_aprobada_lee_el_informe_mas_reciente`.
  - `test_revision_previa_exige_main_limpio_e_igual_al_remoto`: con un archivo sin commit fuera de las rutas de la demo, el problema lo nombra.
  - `test_revision_previa_nombra_lo_que_falta_en_github`: si faltan `AZURE_CLIENT_ID` en `agentes` y la etiqueta `requiere-persona`, salen las dos.
  - `test_solo_revision_no_toca_nada`: con `revisar()` y `revision_previa` parcheados y sin problemas, `main(["--solo-revision"])` sale con 0 sin llamar a `reiniciar_por_http` ni a `presentar`.
  - `test_tarjeta_omite_lo_que_no_llega`: sin bloque `informe-agente`, no hay filas de tokens ni de vueltas.
  - `test_limpiar_no_manda_boards_a_la_papelera`: el reinicio de `limpiar` usa `boards: False`.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_toma -v`
Expected: FAIL.

- [ ] **Step 3: Implementar `demo/toma.py` y conectarlo en `__main__.py`.**
  - Si `toma.revisar()` encuentra problemas, se lanza `Abortar` antes del reinicio, así que `tocado` sigue en `False`.
  - La protección actual contra cortes llega hasta `limpiar`, y desde ahí a `terminar()`.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add demo/toma.py demo/__main__.py assessment/tests/test_toma.py
git commit -m "feat(demo): ciclo de la toma: rama propia, restos cerrados, revisión base y vuelta a main"
```

### Task 13: Pasos nuevos del guion: pestañas reales, acciones, tarjeta y esperas externas

**Files:**
- Modify: `demo/guion.py` (`TIPOS`, `validar`, `proyectar`)
- Modify: `demo/__main__.py`:
  - en `Corrida`: `_pestana`, `_accion`, `_tarjeta`, y `_esperar` con `externo`;
  - `pagina_de_login` y `sesiones_vencidas`;
  - en `presentar`, la llamada a `sesiones_vencidas` antes de `toma.empezar()`.
- Test: `assessment/tests/test_demo.py`

**Interfaces:**
- Consume: `Toma.url`, `Toma.listo`, `Toma.faltantes`, `Toma.accion` y `Toma.datos_tarjeta` (Task 12).
- Produce los pasos del guion:
  - `{tipo: pestana, destino, titulo}`:
    - abre una pestaña real del mismo contexto, o reutiliza la de ese destino, y la trae al frente;
    - `clic`, `narrar`, `esperar` y `tarjeta` actúan sobre ella.
  - `{tipo: pestana, cerrar: true}`: vuelve a la consola.
  - `{tipo: accion, nombre}`.
  - `{tipo: tarjeta, version}`.
  - `esperar` acepta `externo: <clave>` en lugar de `condicion`, y lleva exactamente uno de los dos.
- Produce en `demo/__main__.py`:
  - `PAGINAS_DE_LOGIN = {"https://github.com/login": "GitHub", "https://github.com/session": "GitHub", "https://login.microsoftonline.com/": "Azure DevOps", "https://login.live.com/": "Azure DevOps", "https://app.vssps.visualstudio.com/_signin": "Azure DevOps"}`.
  - `pagina_de_login(url) -> str | None`: el servicio si la URL empieza por una de esas.
  - `sesiones_vencidas(contexto) -> list[str]`: abre y cierra `https://github.com/settings/profile` y la URL de `boards`. Por cada una que cae en un login, devuelve «Iniciá sesión en <servicio> dentro de demo/.perfil».
- Produce en `Corrida`:
  - `self.toma: Toma | None`;
  - `self.t0_grabacion: float | None`;
  - `self.segmentos: list[dict]`, con elementos `{"inicio_s", "voz_fin_s", "fin_s"}` relativos a `t0_grabacion`.
- Produce los valores del guion:
  - `DENTRO_DE_PESTANA = ("clic", "narrar", "esperar", "tarjeta")`;
  - `OVERHEAD["pestana"] = 1.5`, `OVERHEAD["accion"] = 0.0` y `OVERHEAD["tarjeta"] = 1.0`.

- [ ] **Step 1: Escribir las pruebas que fallan**
  - Validación, al estilo de `PasoApp`:
    - una `pestana` sin cerrar da error;
    - dentro de una `pestana` solo van `clic`, `narrar`, `esperar` y `tarjeta`;
    - un `esperar` con `condicion` y `externo`, o sin ninguno de los dos, da error;
    - `accion` necesita `nombre` y `tarjeta` necesita `version`.
  - `test_pestana_que_cae_en_login_corta_la_toma` (Review Focus 2): con una página falsa que tras navegar queda en `https://github.com/login?return_to=…`, se lanza `Abortar` con «Iniciá sesión en GitHub dentro de demo/.perfil», sin ningún clic.
  - `test_sesiones_vencidas_nombra_el_servicio`: si las dos páginas caen en un login, salen dos mensajes, uno con GitHub y otro con Azure DevOps.
  - `test_esperar_externo_registra_solo_la_cola_muda`: con `t0_grabacion` fijo, una `voz_mientras` de 3 s y `listo` verdadero a los 40 s, sale un único segmento con `voz_fin_s - inicio_s == 3` y `fin_s - inicio_s == 40`.
  - `test_espera_externa_agotada_nombra_lo_que_falta`: con `faltantes = ["Alcance del agente"]`, cuando vence `max_s` en ensayo, `fallo` recibe un texto con «Alcance del agente».

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_demo -k "pestana or sesiones or externo or accion or tarjeta" -v`
Expected: FAIL.

- [ ] **Step 3: Implementar.**
  - **`_pestana`:**
    - abre con `context.new_page()` y `page.goto(url)`, y detecta el login con `pagina_de_login(page.url)`;
    - mientras dura la pestaña, `self.page` es esa página;
    - al cerrarla, vuelve a la página de la consola.
  - **`_esperar` con `externo`:** usa `listo = lambda: self.toma.listo(clave)`.
    - La cola muda empieza cuando termina la última línea dicha, sea de `voz_mientras` o de `relleno`.
    - Durante la cola llama a `__director.acelerado(inicio_ms)`; al salir llama a `__director.acelerado(null)` y anota el segmento.
  - **`presentar`:** fija `t0_grabacion` justo cuando `grabar()` devuelve el proceso.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add demo/guion.py demo/__main__.py assessment/tests/test_demo.py
git commit -m "feat(demo): pestañas reales, sesiones del perfil, acciones, tarjeta y esperas externas"
```

### Task 14: Director: distintivo de espera, tarjeta de datos y slide de acto

**Files:**
- Modify: `demo/director.js`: la API `window.__director` (línea 1101) y las plantillas (línea 855 en adelante); `demo/director.css`
- Test: `assessment/tests/test_demo_director.py`

**Interfaces:**
- Produce:
  - `__director.acelerado(desdeMs: number | null)`: muestra u oculta «⏩ m:ss reales», que cuenta el tiempo real desde `desdeMs`.
  - `__director.tarjeta(datos: {titulo, filas: [[etiqueta, valor]]} | null)`.
  - La plantilla `acto: ({ numero, titulo, escenario })`: muestra «Acto N · título», con una línea «Escenario: …» aparte.

- [ ] **Step 1: Escribir las pruebas que fallan,** al estilo de las 42 pruebas que ya tiene el director:
  - `test_distintivo_cuenta_tiempo_real`: `acelerado(Date.now() - 252000)` muestra «⏩ 4:12 reales», y `acelerado(null)` lo oculta.
  - `test_distintivo_solo_en_la_cola_muda`: mientras suena un `decir(...)`, el distintivo no se ve aunque `acelerado` esté activo. Vuelve al terminar la línea.
  - `test_tarjeta_muestra_solo_lo_que_llega`: una sola fila en `datos` da una sola fila en pantalla.
  - `test_acto_separa_el_escenario`: el elemento con «Escenario: …» es distinto del título.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_demo_director -k "distintivo or tarjeta or acto" -v`
Expected: FAIL.

- [ ] **Step 3: Implementar,** con el estilo y los tokens visuales del director actual.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add demo/director.js demo/director.css assessment/tests/test_demo_director.py
git commit -m "feat(demo): distintivo de espera acelerada, tarjeta de datos medidos y slide de acto"
```

### Task 15: Compresión de las colas mudas

**Files:**
- Create: `demo/compresion.py`
- Modify: `demo/__main__.py`: `escribir_registro` guarda `segmentos.json`, y `presentar` llama a `comprimir` tras `detener_grabacion`
- Test: `assessment/tests/test_toma.py`

**Interfaces:**
- Consume: `Corrida.segmentos` (Task 13).
- Produce:
  - `TOPE_S = 20.0`.
  - `plan(segmentos: list[dict], duracion_s: float) -> list[tuple[float, float, float]]`:
    - devuelve tramos `(inicio, fin, factor)` que cubren todo el video;
    - solo `[voz_fin_s, fin_s]` puede acelerarse: si dura más de 20 s, su factor es `(fin - inicio) / 20`;
    - el resto queda con factor 1.
  - `comprimir(mov: Path, segmentos: list[dict], destino: Path) -> Path`:
    - usa `ffmpeg` con `trim`/`setpts` por tramo y `concat`;
    - los tramos acelerados van en silencio;
    - el `.mov` original no se toca.

- [ ] **Step 1: Escribir las pruebas que fallan**
  - `test_cola_larga_queda_en_20_s`: `plan([{"inicio_s": 5, "voz_fin_s": 10, "fin_s": 210}], 300)` da `[(0, 10, 1), (10, 210, 10.0), (210, 300, 1)]`.
  - `test_cola_corta_queda_intacta`: con una cola de 15 s, todo queda con factor 1.
  - `test_tramo_con_voz_nunca_se_acelera`: `[inicio_s, voz_fin_s]` queda siempre con factor 1.
  - `test_comprimir_un_video_real`. Se salta si no hay `ffmpeg`:
    - un video de prueba de 60 s, generado con `lavfi` y con una cola en `[10, 50]`, da un `.mp4` de entre 29 y 31 s, medido con `ffprobe`;
    - el original sigue durando 60 s.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_toma -k "cola or tramo or comprimir" -v`
Expected: FAIL.

- [ ] **Step 3: Implementar.**

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add demo/compresion.py demo/__main__.py assessment/tests/test_toma.py
git commit -m "feat(demo): el video final comprime las esperas mudas a 20 s y deja la voz a 1×"
```

### Task 16: El guion de los cinco actos y la guía

**Files:**
- Modify: `demo/guion.yaml`, `demo/guion.py` (`VENTANA_S`, `LIMITE_S`), `GUION_DEMO.md`
- Test: `assessment/tests/test_demo.py` (`GuionReal`)

**Interfaces:**
- Consume: los pasos de Task 13, las acciones y destinos de Task 12 y las plantillas de Task 14.
- Produce las escenas, en este orden:
  1. `portada`, `pregunta`, `caso`, `ejecutar`, `mientras-corre`, `dictamen`, `momento-v3` y `gobernanza`;
  2. `acto-v1`, `acto-v2` y `acto-v3`;
  3. `boards`, `valor` y `cierre`.

  Salen `seguridad` y `remediacion`.

- [ ] **Step 1: Escribir las pruebas que fallan** en `GuionReal`:
  - `test_el_guion_tiene_los_cinco_actos`: los ids de escena son exactamente los de arriba, en ese orden.
  - `test_gobernanza_aprueba_v2_y_v3_sin_despachar_desde_la_demo`: hay clics de aprobación para `#card-v2` y para `#card-v3`, y ningún paso `accion` despacha al agente.
  - `test_el_acto_v1_despacha_v3_antes_que_v1`: `accion despachar_v3` va antes que `accion despachar_v1`.
  - `test_acto_v1_aprueba_el_despliegue_en_la_pestana_de_la_corrida`: hay una `pestana` con `destino: corrida:v1`, un `esperar` con `externo: aprobacion-v1` y clics por rol con «Review deployments» y «Approve and deploy».
  - `test_reevaluar_espera_la_corrida_del_merge`: en `acto-v2` y en `acto-v3`, un `esperar` con `externo: ci-del-merge` va después de `accion actualizar_copia` y antes del clic que reevalúa.
  - `test_las_esperas_largas_no_llevan_relleno`: ningún `esperar` con `externo` tiene `relleno`.
  - `test_cada_acto_tiene_su_escenario`: cada slide `acto` lleva `escenario`.
  - `test_el_guion_real_valida`: `guion.validar(guion.cargar(DEMO / "guion.yaml")) == []`.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest assessment.tests.test_demo.GuionReal -v`
Expected: FAIL.

- [ ] **Step 3: Escribir el guion.**
  - **Narración:**
    - fija y genérica, dirigida a «ustedes» y sin cifras, que van en la tarjeta;
    - las líneas de las escenas que se quedan no cambian, porque ya están pagadas en la caché;
    - el director no les hace foco a los revisores de terceros (Q30).
  - **Escena `mientras-corre`:** un inicio narrado y una cola muda.
  - **Acto 2:**
    1. Slide de acto.
    2. `accion despachar_v3`, y después `accion despachar_v1`.
    3. `pestana corrida:v1` y la aprobación en `produccion`.
    4. `esperar externo: desplegado-v1` y `pestana publica`.
    5. Reevaluación de v1 en «solo evidencia», con foco en la etapa 5.
  - **Acto 3:**
    1. `pestana pr:v2`, y después `pr:v2:archivos`, con foco en el diff de `Renovaciones.cs`.
    2. `pr:v2:checks` y `tarjeta v2`.
    3. Aprobación y squash.
    4. `accion actualizar_copia` y `esperar externo: ci-del-merge`.
    5. Reevaluación de v2 y clic en «Cerrar AB#N en Azure Boards».
  - **Acto 4:**
    1. Pestañas de issues y de la corrida del agente, y el PR de v3 con su tarjeta.
    2. Aprobación y squash.
    3. `accion actualizar_copia` y `accion cerrar_issues_v3`.
    4. `esperar externo: ci-del-merge`, la reevaluación y el cierre de la tarea.
  - **Duración de referencia:** unos 15 min (spec, Q1): `VENTANA_S = (720, 1080)` y `LIMITE_S = 1050`. Solo se informan; no frenan nada.
  - **`GUION_DEMO.md`:** la preparación nueva (Task 17), los cinco actos y la tabla de fallos de §6.12. Se quitan los pasos manuales de ingress.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add demo/guion.yaml demo/guion.py GUION_DEMO.md assessment/tests/test_demo.py
git commit -m "feat(demo): guion de cinco actos con pestañas reales y guía de preparación"
```

### Task 20: La compuerta de evidencia, en el pipeline y en la toma

**Files:**
- Create: `assessment/compuerta.py`
- Modify:
  - `.github/workflows/devsecops.yml`
  - `demo/toma.py`: `listo("issues-v3")` y `faltantes("issues-v3")`
  - `demo/guion.yaml`: `acto-v1` y `acto-v3`
  - `GUION_DEMO.md`
- Test:
  - `assessment/tests/test_assessment.py`, junto a las de `assessment.ci`
  - `assessment/tests/test_agentes.py` (`Workflows`)
  - `assessment/tests/test_toma.py` (`CicloDeLaToma`)
  - `assessment/tests/test_demo.py` (`GuionReal`)

**Interfaces:**
- Consume:
  - de `assessment.ci`: `VERIFICADO` y `matches_expected(evidence, version, expected)`;
  - `collect`, `evaluate` y `source_tests`;
  - de `demo/toma.py`: `Toma._primer_fallo` y `SIN_FALLA`.
- Produce:
  - **El comando** `python3 -m assessment.compuerta <version> <salida>`:
    - sale con 0 solo si `matches_expected(…, VERIFICADO)`;
    - imprime `::notice title=Compuerta de evidencia::Compuerta de evidencia (vN): <veredicto>. Se puede desplegar.` o `::error title=Compuerta de evidencia::Compuerta de evidencia (vN): <veredicto>. No puede desplegarse.`;
    - si existe `$GITHUB_STEP_SUMMARY`, le agrega `### Compuerta de evidencia (vN): <veredicto>`.
  - **El job** `compuerta-evidencia`, con `name: Compuerta de evidencia (${{ inputs.app_version || 'v1' }})` y su paso «Aplicar la política».
  - **En `demo/toma.py`:** `JOB_COMPUERTA = "Compuerta de evidencia ({})"` y `PASO_COMPUERTA = "Aplicar la política"`.

- [ ] **Step 1: Escribir las pruebas que fallan**
  - **`test_assessment.py`** · `test_compuerta_deja_pasar_solo_verificado`: se parchan `collect`, `evaluate` y `matches_expected` en `assessment.compuerta`, y `GITHUB_STEP_SUMMARY` apunta a un archivo temporal.
    - VERIFICADO con `matches_expected` en True: `main(["v1", salida])` devuelve 0, imprime el `::notice` de v1 y el resumen contiene `### Compuerta de evidencia (v1): VERIFICADO`.
    - EVIDENCIA_INSUFICIENTE con `matches_expected` en False: `main(["v3", salida])` devuelve 1 e imprime `::error title=Compuerta de evidencia::Compuerta de evidencia (v3): EVIDENCIA_INSUFICIENTE. No puede desplegarse.`.
  - **`Workflows`:**
    - `test_compuerta_solo_al_despachar`:
      - `if` es `github.event_name == 'workflow_dispatch'`, `permissions` es `{"contents": "read"}` y no tiene `needs`;
      - el paso «Aplicar la política» corre `python3 -m assessment.compuerta "$VERSION" evidencia-compuerta`, con `VERSION: ${{ inputs.app_version || 'v1' }}` en `env`.
    - `test_desplegar_por_digest_con_aprobacion` suma `assertIn("compuerta-evidencia", job["needs"])`.
    - `test_registrar_hallazgos_solo_v3_con_tarea_en_una_toma` suma `assertNotIn("compuerta-evidencia", job["needs"])`.
    - `vigilados()` suma `compuerta-evidencia`.
  - **`CicloDeLaToma`:**
    - `test_issues_v3_espera_la_compuerta_en_rojo`: con 5 issues etiquetados y la compuerta `in_progress`, `listo("issues-v3")` da False. Con la compuerta terminada en `failure` en «Aplicar la política», da True.
    - `test_compuerta_v3_que_no_queda_en_rojo_corta_la_toma`: con la compuerta terminada en `success`, `Abortar` con «compuerta de v3» en el mensaje.
    - `test_issues_v3_que_faltan_no_culpan_a_la_compuerta`: corrida terminada con 3 issues, y la compuerta y «Registrar hallazgos como issues» en `failure`. El mensaje nombra «Registrar hallazgos como issues» y no menciona la compuerta.
  - **`GuionReal`** · `test_la_compuerta_se_narra_despues_de_su_espera`:
    - en `acto-v1`, un `narrar` con «Compuerta de evidencia» en el foco va después de `esperar externo: aprobacion-v1` y antes del clic «Review deployments»;
    - en `acto-v3`, otro va después de `esperar externo: issues-v3`.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -k compuerta -v`
Expected: FAIL.

- [ ] **Step 3: Implementar**
  - **`assessment/compuerta.py`:** `main(argv: list[str] | None = None) -> int`. Sin sintaxis que el `python3` del runner no entienda; corre igual que `assessment.ci`, sin pip.
  - **El job `compuerta-evidencia`:** va después de `trivy`, con checkout, `actions/setup-dotnet@v4` (`10.0.x`) y el paso «Aplicar la política». `desplegar` pasa a `needs: [publicar-imagen, compuerta-evidencia]`.
  - **`listo("issues-v3")`:**
    - Con los 5 issues, espera a que termine la compuerta.
    - La da por buena solo si termina en `failure` y su primer paso fallido es `PASO_COMPUERTA`. Si no, corta con `Abortar(f"la compuerta de v3 terminó en {conclusión}…: se esperaba evidencia insuficiente en «Aplicar la política»")`.
    - Si la corrida terminó y no tiene ese job, corta con `Abortar("la corrida de v3 no trae la compuerta de evidencia")`.
    - Si faltan issues y la corrida terminó, el motivo sale de `_primer_fallo`, sin contar el job de la compuerta.
  - **`faltantes("issues-v3")`:** con los 5 issues, devuelve `["la compuerta de evidencia de v3"]`.
  - **El guion,** con este texto exacto y el foco `'role=link[name=/^Compuerta de evidencia/]'`:
    - en `acto-v1`, después de la recarga de `corrida:v1`: «Antes de pedir la aprobación, la compuerta de evidencia aplicó la misma política que vieron en la consola: la versión 1 queda verificada.»;
    - en `acto-v3`, después de `issues-v3`: «Y la misma compuerta deja en rojo a la versión 3: evidencia insuficiente.»
  - **`GUION_DEMO.md`:**
    - en la tabla de los cinco actos, los actos 2 y 4 nombran la compuerta;
    - en la tabla de fallos, una fila: «La compuerta de v3 no queda en rojo en su paso de política | Se corta: la narración no puede afirmarlo».

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add assessment/compuerta.py .github/workflows/devsecops.yml demo/toma.py demo/guion.yaml GUION_DEMO.md assessment/tests/test_assessment.py assessment/tests/test_agentes.py assessment/tests/test_toma.py assessment/tests/test_demo.py
git commit -m "feat(demo): compuerta de evidencia en el pipeline: v1 verificada despliega, v3 queda en rojo"
```

### Task 21: Procedencia firmada con Sigstore

**Files:**
- Modify:
  - `.github/workflows/devsecops.yml`
  - `demo/toma.py`: `url()`
  - `demo/guion.py`: `DESTINO`
  - `demo/guion.yaml`: `acto-v1`
  - `GUION_DEMO.md`
- Test:
  - `assessment/tests/test_agentes.py` (`Workflows`)
  - `assessment/tests/test_toma.py`
  - `assessment/tests/test_demo.py` (`GuionReal`)

**Interfaces:**
- Consume: `publicar-imagen.outputs.imagen` (`ghcr.io/<repo>@sha256:…`).
- Produce:
  - En `publicar-imagen`, dos salidas nuevas: `nombre` (`ghcr.io/<repo>`, sin tag) y `digest` (`sha256:…`).
  - El job `firmar-imagen`, con nombre «Firmar la procedencia (Sigstore)».
  - En `desplegar`, el paso «Verificar la procedencia de la imagen».
  - El destino `atestaciones` → `https://github.com/<repo>/attestations`.

- [ ] **Step 1: Escribir las pruebas que fallan**
  - **`Workflows`:**
    - `test_firmar_imagen_solo_al_desplegar`:
      - `needs` es `["publicar-imagen"]`, el `if` es igual al de `desplegar` y `permissions` es `{"contents": "read", "id-token": "write", "attestations": "write"}`;
      - tiene un paso `actions/attest@v4` con `subject-name: ${{ needs.publicar-imagen.outputs.nombre }}` y `subject-digest: ${{ needs.publicar-imagen.outputs.digest }}`, y sin `push-to-registry`. Los registros de almacenamiento solo existen en organizaciones.
    - `test_publicar_imagen_solo_desde_main` suma `assertLessEqual({"imagen", "nombre", "digest"}, set(job["outputs"]))`.
    - `test_desplegar_por_digest_con_aprobacion`:
      - `needs` incluye `{"publicar-imagen", "compuerta-evidencia", "firmar-imagen"}`, y `permissions` es `{"id-token": "write", "contents": "read", "attestations": "read"}`;
      - el primer paso es «Verificar la procedencia de la imagen», antes de `azure/login`, con `gh attestation verify "oci://$IMAGEN"`, `--signer-workflow "$GITHUB_REPOSITORY/.github/workflows/devsecops.yml"` y `--source-digest "$GITHUB_SHA"`.
    - `vigilados()` suma `firmar-imagen`.
  - **`test_toma.py`** · `test_url_de_las_atestaciones`: `url("atestaciones")` es `f"https://github.com/{REPO_GH}/attestations"`.
  - **`GuionReal`** · `test_la_firma_se_muestra_antes_de_la_app_publicada`: en `acto-v1`, `pestana atestaciones` va después de `esperar externo: desplegado-v1` y antes de `pestana publica`. `test_el_guion_real_valida` cubre que `DESTINO` la acepte.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -k firma -k atestaciones -k desplegar -k publicar -v`
Expected: FAIL.

- [ ] **Step 3: Implementar**
  - **`publicar-imagen`:** su script agrega `nombre=${IMAGEN%@*}` y `digest=${IMAGEN#*@}` a `$GITHUB_OUTPUT`. La cabecera del job no cambia, porque el parche de SEC-CI-001 la busca tal cual.
  - **`firmar-imagen`:** su `if` es igual al de `desplegar`.
  - **El paso de verificación:**
    - recibe `GH_TOKEN: ${{ github.token }}` e `IMAGEN` por `env`;
    - si verifica, agrega a `$GITHUB_STEP_SUMMARY` `### Procedencia verificada` y una línea con el digest y el commit corto.
  - **El guion:** en `acto-v1`, después de `desplegado-v1`, va `pestana atestaciones` con el título «Procedencia firmada», seguida de una narración con este texto exacto: «La imagen quedó firmada con Sigstore: GitHub guarda qué workflow la construyó y desde qué commit, y el despliegue lo verificó antes de tocar producción.»
  - **`GUION_DEMO.md`:** el acto 2 nombra la firma y su verificación.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/devsecops.yml demo/toma.py demo/guion.py demo/guion.yaml GUION_DEMO.md assessment/tests/test_agentes.py assessment/tests/test_toma.py assessment/tests/test_demo.py
git commit -m "feat(demo): la imagen de v1 sale firmada con Sigstore y el despliegue verifica su procedencia"
```

### Task 22: La tarjeta con lo medido en la toma

**Files:**
- Modify: `demo/toma.py` (`datos_tarjeta`), `demo/guion.yaml` (`boards`), `GUION_DEMO.md`
- Test: `assessment/tests/test_toma.py` (`CicloDeLaToma`), `assessment/tests/test_demo.py` (`GuionReal`)

**Interfaces:**
- Consume:
  - `Toma._pr(version)` y `Toma.corrida_agente_v2()`;
  - de `demo/github.py`: `github.leer` y `github.corrida`;
  - `leer_marca`, de `assessment.hallazgos_ci`.
- Produce: `Toma.datos_tarjeta("toma") -> {"titulo": "Lo que midió esta toma", "filas": [[etiqueta, valor]]}`. Las filas van en este orden, y cada una aparece solo si llega su dato:
  1. «PR de agentes integrados»: «I de N». N son los PR de `agente/v2-…` y `agente/v3-…` que existen; I, los que tienen `merged_at`.
  2. «Con aprobación de una persona»: «A de I». A son los PR integrados con una review `APPROVED` cuyo `user.type` es `User`.
  3. «Issues de v3 cerrados»: «C de T». Cuenta los issues con `hallazgo` y una marca de esta toma y de v3, leídos con `state=all`.
  4. «Minutos del issue REN-001 a su PR»: del `created_at` de ese issue al del PR de v3, con `_decimal`.
  5. «Minutos del agente de v2 a su PR»: del `created_at` de la corrida del agente de v2 al de su PR.
  - Un error de lectura (`OSError` o `ValueError`) deja fuera solo su fila.

- [ ] **Step 1: Escribir las pruebas que fallan**
  - **`test_tarjeta_de_la_toma_mide_en_github`:**
    - **Datos de prueba:**
      - dos PR integrados;
      - en cada uno, una review humana `APPROVED` y una `COMMENTED` de un `Bot`;
      - 5 issues de la toma, 4 cerrados;
      - la corrida del agente de v2;
      - fechas fijas.
    - **Resultado esperado:** `filas == [["PR de agentes integrados", "2 de 2"], ["Con aprobación de una persona", "2 de 2"], ["Issues de v3 cerrados", "4 de 5"], ["Minutos del issue REN-001 a su PR", "12,5"], ["Minutos del agente de v2 a su PR", "6,5"]]`.
  - **`test_tarjeta_de_la_toma_sin_datos_no_inventa_filas`:** sin PR ni issues, `filas == []`.
  - **`GuionReal`** · `test_boards_cierra_con_lo_medido`: en `boards`, después de `pestana cerrar`, va un `tarjeta` con `version: toma`.

- [ ] **Step 2: Correrlas y ver que fallan**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -k tarjeta_de_la_toma -k boards_cierra -v`
Expected: FAIL.

- [ ] **Step 3: Implementar**
  - **`datos_tarjeta("toma")`:** lee los issues con `github.leer(self.repo, "/issues", state="all", labels="hallazgo", per_page=100)` y los filtra igual que `issues_abiertos_con_marca`.
  - **El guion:** en `boards`, después de cerrar la pestaña, el paso `tarjeta` con `version: toma` y este texto exacto: «Y esto es lo que midió esta toma: cuánto tardaron los agentes, cuántos cambios integraron y cuántos pasaron por una persona.»
  - **`GUION_DEMO.md`:** la fila del cierre nombra la tarjeta.

- [ ] **Step 4: Correr la suite**

Run: `assessment/.venv/bin/python -m unittest discover -s assessment/tests -v`
Expected: PASS. Además, `test_guion_real_caracteres` sigue dentro del tope de 11.500.

- [ ] **Step 5: Commit**

```bash
git add demo/toma.py demo/guion.yaml GUION_DEMO.md assessment/tests/test_toma.py assessment/tests/test_demo.py
git commit -m "feat(demo): tarjeta de cierre con lo medido en GitHub durante la toma"
```

### Task 17: Preparación externa: cada paso pide OK al usuario, o lo hace él

**Files:**
- Create: `demo/aca_base.json`, con `python -m demo.aca --capturar-base`

**Interfaces:**
- Produce lo que necesitan Task 9 y Task 12.

- [ ] **Step 1 (usuario): crear la App.**
  1. Abrir `demo/app/crear.html`.
  2. Crear la App e instalarla solo en este repo.
  3. Correr `demo/app/registrar.sh <código>` en su propia terminal.

  Opcional: limitar la app Azure Boards a este repo.
- [ ] **Step 2 (Claude, con OK): las dos identidades.**
  - `az identity create` de `id-appcontratos-deploy` y de `id-appcontratos-agentes` en `rg-jcastros-2718` (westus3).
  - `az identity federated-credential create` de `gha-produccion` y de `gha-agentes`:
    - issuer `https://token.actions.githubusercontent.com`;
    - subject `repo:full-stack-dev-johncastrosanabria/nextgen-devsecops-assessment:environment:<entorno>`;
    - audience `api://AzureADTokenExchange`.
- [ ] **Step 3 (Claude, con OK): los roles,** con `az role assignment create`:
  - Contributor sobre `ca-appcontratos` para `id-appcontratos-deploy`;
  - Cognitive Services OpenAI User sobre `jcastros-0808-resource` para `id-appcontratos-agentes`.

  Si el primer despliegue falla por `Microsoft.App/managedEnvironments/join/action`, se crea un rol propio con solo esa acción sobre `cae-appcontratos`, también con OK.
- [ ] **Step 4 (Claude, con OK): los entornos,** con `gh api -X PUT repos/<repo>/environments/<nombre>`:
  - `produccion`: el usuario como aprobador, `prevent_self_review: false` y política de ramas `main`;
  - `agentes`: sin aprobadores.
- [ ] **Step 5 (Claude, con OK): las variables.**
  - `gh variable set AZURE_CLIENT_ID --env <entorno>`, una por entorno.
  - `gh variable set` para las variables del repo de Global Constraints.

  Los valores se leen sin imprimirlos.
- [ ] **Step 6 (Claude, con OK): etiquetas y ruleset.**
  - Las etiquetas, con `gh label create`.
  - El ruleset «Tomas de demo», con `gh api -X POST repos/<repo>/rulesets`:
    - sobre `refs/heads/demo/toma-*`;
    - `pull_request` con 1 aprobación;
    - `required_status_checks` con `CHECKS_OBLIGATORIOS`, `strict_required_status_checks_policy: false` y `do_not_enforce_on_create: true`;
    - `non_fast_forward`.

  Comprobación: crear `demo/toma-00000000-000000` por API y borrarla. Mirar la `conclusion` de la corrida que dispara esa creación:
  - si es `skipped`, la Task 2 queda como está;
  - si es `success`, se reabre la Task 2, con TDD: la etapa 4 descarta además las corridas sin ningún job ejecutado, consultando `/actions/runs/<id>/jobs`.
- [ ] **Step 7 (Claude, con OK): la capacidad.** Subir `gpt-4.1-mini-1` a 100 con `az cognitiveservices account deployment create`, con el mismo modelo, versión `2025-04-14` y `--sku-name GlobalStandard --sku-capacity 100`. Antes y después se lee con `deployment show`.
- [ ] **Step 8 (Claude, con OK): la Container App.**
  1. `python -m demo.aca --capturar-base`.
  2. Probar `asegurar_ingress()` y `restaurar_ingress()` sobre la app real, y confirmar con `estado()`.
  3. Commit de `demo/aca_base.json`, después de comprobar que no tiene secretos.
- [ ] **Step 9 (usuario):** iniciar sesión en github.com y en dev.azure.com dentro de `demo/.perfil`.
- [ ] **Step 10:** correr `assessment/.venv/bin/python -m demo --solo-revision`.
  Expected: «Revisión previa: todo listo».

### Task 18: Integrar en `main` (pide OK)

- [ ] **Step 1:** la suite completa en verde.
- [ ] **Step 2:** `git push -u origin feat/demo-agentica` y abrir el PR a `main`.
  - Ni el título ni el cuerpo llevan `AB#`.
  - El cuerpo termina con `https://claude.ai/code/session_01CcXd1F6gcMcYSrzRbgrBQo`.
- [ ] **Step 3:** esperar el CI del PR.
  Expected: en verde xUnit (v1, v2 y v3, cada una con su tupla sembrada), CodeQL, Trivy y SonarCloud.
- [ ] **Step 4 (con OK):** merge con merge commit, y pedir al usuario que reinicie `:8050`.

### Task 19: Primer ensayo real con `--sin-voz` (preguntar antes de correr en kiosco)

- [ ] **Step 1:** correr `assessment/.venv/bin/python -m demo --sin-voz`, con GitHub y Azure de verdad.
- [ ] **Step 2:** revisar el PDF del recorrido, captura por captura: errores, mejoras y foco. Comprobar también los extras de las Tasks 20–22:
  - la compuerta, verde en v1 y roja en v3;
  - la página de atestaciones;
  - la tarjeta con lo medido.
- [ ] **Step 3:** comprobar los 6 criterios de aceptación de §6.13, uno por uno, con su evidencia:
  - los enlaces de los PR;
  - los checks;
  - la captura de la página pública;
  - los dictámenes;
  - la duración del `.mp4`;
  - una segunda toma seguida.
- [ ] **Step 4:** si el agente de v3 falla una y otra vez con mini, pedir OK para crear la implementación `gpt-4.1` y apuntar a ella la variable `AZURE_OPENAI_CHAT_COMPLETION_MODEL` del repo (Q29).
- [ ] **Step 5:** volcar los hallazgos en el ledger y corregirlos con TDD. El texto de la narración lo revisa el usuario antes de sintetizar la voz.
