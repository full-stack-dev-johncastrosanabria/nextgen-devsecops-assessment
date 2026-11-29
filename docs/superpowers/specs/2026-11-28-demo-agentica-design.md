# Demo agéntica de punta a punta — Diseño

**Fecha:** 28 nov 2026 · **Estado:** aprobada, con los ajustes de la revisión independiente (Q27–Q30 y §9, puntos 14 a 19) · **Rama:** `feat/demo-agentica`, desde `main` en `0bd8054`.

**Base:** amplía `docs/superpowers/specs/2026-11-27-demo-automatizada-design.md`. Lo que este documento no cambia de esa spec sigue vigente: director, voz con caché, pausa y velocidad, revisión previa y restauración ante Ctrl+C o cierre de la terminal.

## 1. Intención

El usuario quiere grabar la mejor demo posible del ciclo DevSecOps real, de punta a punta, sobre AppContratos:

- Azure Boards a la vista.
- Un pipeline que despliega v1 y muestra la página publicada de verdad.
- En v2, un flujo de PR hecho por un agente no determinista.
- En v3, un pipeline que convierte los problemas detectados en issues de GitHub, que un agente corrige con su propio PR.

En sus palabras: «quiero ver los diff de lo que hicieron los agentes. Que quede muy completo y profesional».

La restauración completa deja de ser requisito («No importa si no se puede restaurar»). Aun así, cada toma tiene que poder repetirse desde el mismo punto de partida.

Lo que da valor a la demo es que nada está fingido: cada PR, issue, corrida, aprobación y despliegue que se ve en pantalla ocurrió de verdad durante la toma.

## 2. Objetivos, no objetivos y anti-objetivos

**Objetivos**

- **Una toma continua en cinco actos:** diagnóstico, v1, v2, v3 y cierre. Unos 15 min de video final, como referencia y no como compuerta.
- **Páginas reales en pestañas del navegador de la demo, con el director encima:**
  - la corrida de Actions;
  - el PR: conversación, «Files changed» y checks;
  - los issues;
  - Azure Boards;
  - la URL pública de v1.
- **Una aprobación humana real por acto,** que el director hace con la sesión del usuario: el despliegue en el entorno `produccion` y la revisión de cada PR de agente.
- **Agentes que trabajan de verdad:** leen, editan, corren pruebas, iteran y abren el PR con su propia identidad.
- **Repetible:** `main` no cambia y cada toma arranca igual.

**No objetivos**

- Borrar el rastro en GitHub. PR, issues, ramas de toma, corridas e imágenes quedan a la vista, cerrados.
- Llevar a `main` los arreglos de los agentes.
- Desplegar v2 o v3.

**Anti-objetivos (aunque funcione, sería un fracaso)**

- Fingir un resultado:
  - un PR preparado de antemano;
  - un diff pregrabado;
  - una plantilla determinista presentada como trabajo del agente;
  - un dato inventado en la tarjeta.
- Que un agente toque pruebas existentes, criterios de aceptación o el pipeline que lo vigila.
- Texto libre de un agente en la voz.
- Que Claude maneje credenciales, o que una clave termine en el repo o en un log.

## 3. Restricciones

- **El repo es público:** `full-stack-dev-johncastrosanabria/nextgen-devsecops-assessment`, rama principal `main`. Todo lo que se publica (PR, issues, comentarios, logs) es público, así que nunca lleva secretos.
- **Azure:**
  - Grupo `rg-jcastros-2718`.
  - Container App `ca-appcontratos`: entorno `cae-appcontratos`, westus3, puerto 8080, réplicas 0–1, FQDN `ca-appcontratos.salmonglacier-8930e016.westus3.azurecontainerapps.io`.
  - Foundry `jcastros-0808-resource`, despliegue `gpt-4.1-mini-1`.
- **Azure DevOps:**
  - Organización `jcastros0696`, proyecto `AppContratos`.
  - Historia AB#1: «REN-001 · Excluir contratos cancelados en avisos de renovación».
  - La app Azure Boards está instalada y conecta este repo (verificado el 28 nov 2026).
- **Imagen:** paquete de GHCR `nextgen-devsecops-assessment`. Se descarga sin credenciales (HTTP 200 anónimo, verificado), así que la Container App no necesita credenciales de registro.
- **Pila:** .NET 10 (`dotnet-version: "10.0.x"`), el Python de `assessment/.venv`, y MAF con `agent-framework-core==1.26.0` y `agent-framework-openai==1.18.2`.
- **Entra sin claves:** `OpenAIChatCompletionClient(azure_endpoint=…, model=…, credential=<función que devuelve un token>)` funciona contra `gpt-4.1-mini-1`.
  - Probado el 28 nov 2026 con el token de `az account get-access-token --resource https://cognitiveservices.azure.com`.
  - En CI, el token sale de `azure/login` por OIDC.
  - No hace falta `azure-identity`.
- **Credenciales:** Claude no ve ni imprime claves ni tokens. La clave privada de la GitHub App la guarda el usuario. Claude cambia Azure, la configuración de GitHub o Azure DevOps solo con OK explícito en el momento de hacerlo.
- **Hallazgos sembrados que `main` conserva:**

  | Hallazgo | Dónde |
  |---|---|
  | v2 sin `contrato.Cancelado \|\|` | `v2/src/Contratos/Renovaciones.cs:12` |
  | v3 sin la prueba `[Trait("Criterio","REN-001")]` | `v3/tests` |
  | SEC-CI-001: permisos de escritura a nivel raíz | `.github/workflows/devsecops.yml` (el detector solo mira ese archivo) |
  | SEC-DOCKER-001: sin `USER` | `Dockerfile` |
  | SEC-K8S-001: sin límite de `ephemeral-storage` | `deploy/aks` |
  | SEC-WEB-001: sin cabeceras de seguridad | `vN/src/Contratos/Program.cs` |

- **Grabación:** `screencapture -v -A` graba pantalla y audio del sistema en un solo `.mov`, y la voz suena en el navegador. Por eso acelerar un tramo con voz la deformaría.
- **Voz:**
  - ElevenLabs cobra cada línea nueva o cambiada; hay caché por `clave_clip`.
  - Los ensayos van con `--sin-voz` hasta cerrar el texto.
  - Tras cada ensayo se revisa el PDF del recorrido, capturado en pantalla completa.
- **Narración:**
  - Se dirige a «ustedes».
  - El «Escenario:» de cada versión queda a la vista y separado del dictamen.
  - Ni métricas, ni clientes, ni casos inventados.
- **Consola:** la lanza el usuario desde Antigravity en `:8050`. Tras cambiar `assessment/`, hay que pedirle que la reinicie.
- **Power BI:** solo `_upload_executive_pbix`. Si el iframe falla, el plan B es abrirlo en una pestaña.
- **Chrome:** nunca se cierra con AppleScript. Antes de cada corrida en kiosco, se pregunta.

## 4. Enfoques considerados

| Decisión | Elegido | Descartado, y por qué |
|---|---|---|
| Grabación | Una toma continua; el runner comprime las esperas después | Varias tomas editadas: se pierde la continuidad que prueba que nada está armado |
| Sistemas externos | Páginas reales en pestañas, con el director encima | Reproducirlos en slides: no muestra el producto real |
| Motor de los agentes | MAF sobre Foundry (`gpt-4.1-mini-1`) en GitHub Actions | Agente de código de Copilot: no se puede asignar en este repo. Claude Code en Actions: pide otra clave y otro proveedor |
| Identidad de los PR | GitHub App propia, «NextGen DevSecOps Agent» | `github-actions[bot]`: sus PR no disparan el CI y pide activar «Allow GitHub Actions to create pull requests» |
| Acceso a Azure | Identidad administrada con credencial federada (OIDC) | Claves guardadas como secretos de GitHub |
| Dónde se mergea | Una rama por toma, `demo/toma-…` | PR a `main` sin merge: no se ve el merge. Merge a `main` y revert: ensucia el historial y arriesga la toma siguiente |
| Si el agente falla | 2 reintentos ocultos en la espera acelerada; si no alcanzan, la toma se corta | Una plantilla de respaldo: sería fingir (anti-objetivo) |

## 5. Decisiones del usuario (rondas 1 a 5)

- **Q1:** una toma continua, con las esperas comprimidas después. Unos 15 min, como referencia.
- **Q2:** cada toma parte del mismo punto:
  - `main` con v2 y v3 rotas;
  - sin el despliegue de esta toma;
  - lo que quede de tomas anteriores se ve, pero no estorba.
- **Q3:** páginas reales en pestañas, con el director encima. El usuario inicia sesión una vez en GitHub y en Azure DevOps dentro de `demo/.perfil`. Claude nunca escribe credenciales.
- **Q4:**
  - El diagnóstico actual, condensado, es el acto 1.
  - Le siguen v1, v2 y v3.
  - El cierre muestra Boards, Power BI y la slide final.
  - Los actos de v2 y v3 reemplazan la remediación local.
- **Q5:** una aprobación humana real por acto, que hace el director con la sesión del usuario. Los PR los abre otra identidad, porque GitHub no deja aprobar el PR propio.
- **Q6:** los cuatro arreglos de SonarCloud del PR #7. Ya están hechos.
- **Q7:** voz fija y genérica, que se puede cachear. Lo medido en cada toma va en una tarjeta en pantalla.
- **Q8:** hasta 2 reintentos automáticos. Si no alcanzan, la toma se corta con un mensaje claro. Nunca se finge.
- **Q9:** el alcance de cada agente:

  | Agente | Puede tocar |
  |---|---|
  | v2 | `v2/src` |
  | v3 | pruebas nuevas en `v3/tests` (sin modificar ni borrar las existentes), `v3/src`, `Dockerfile` y `deploy/aks` |

  Ningún agente toca `.github/workflows`, y un check falla si alguno se sale de su alcance.
- **Q10:** lo lento arranca antes: el agente de v2 en el acto 1 y el pipeline de v3 al empezar el acto 2.
- **Q11:** MAF sobre Foundry, corriendo en Actions.
  - Se reutiliza el agente «Ingeniero C# y GitOps».
  - Su parche va tal cual y nunca se cambia por el archivo de referencia.
  - El PR registra agente, modelo, intentos y tokens.
- **Q12:** una GitHub App propia, que crea el usuario con un manifiesto.
- **Q13:** identidad administrada con OIDC y permisos solo sobre `ca-appcontratos` y Foundry. La crea Claude con OK.
- **Q14:** el pipeline de v1:
  1. Publica la imagen.
  2. Espera la aprobación en `produccion`.
  3. Actualiza `ca-appcontratos`.

  La página muestra versión, commit y hora, y la etapa 5 pasa a verde. En la nube, el portal oculta los enlaces a `127.0.0.1:8050`.
- **Q15:**
  - Una tarea de Boards por acto (v2 y v3), creada por la aprobación en la consola.
  - Los PR y los issues la mencionan con `AB#`.
  - Al cierre, una pestaña real de Boards.
- **Q16:** en v3, un job abre un issue por hallazgo real: REN-001 y los cuatro de seguridad.
  - Cada issue lleva la herramienta que lo detectó, la etiqueta `agente:remediar`, una huella y el `AB#`.
  - El agente los toma en un solo PR.
- **Q17:** los PR van a `demo/toma-<fecha>`, y se aprueban y mergean ahí. `main` no cambia y la consola cierra las tareas.
- **Q18:**
  - El PR #7 se mergeó: `0bd8054`.
  - Lo nuevo se construye en otra rama y se integra antes de la primera toma.
- **Q19:** el agente de v2 arranca con la aprobación de v2 en la escena de gobernanza.
- **Q20:** la cadena de v3 corre sin clics:
  1. La demo lanza el pipeline.
  2. Su job abre los issues con la App.
  3. El agente reacciona a la etiqueta.
- **Q21:**
  - El agente itera con herramientas, hasta 3 vueltas, y el PR cuenta cuántas usó.
  - Agotar las 3 cuenta como un intento fallido.
- **Q22:** SEC-CI-001 queda abierto, con la sugerencia del agente. La narración lo presenta como una decisión deliberada.
- **Q23:** un distintivo «⏩ m:ss reales». Ninguna espera dura más de unos 20 s en el video final.
- **Q24:** el reparto de la preparación está en §6.11.
- **Q25:** cada acto se cierra con la consola reevaluando en modo «solo evidencia», sobre la rama de la toma.
- **Q26 (28 nov, tras aprobar la spec):** la propia consola lanza al agente al aprobar. Así pasa también en el producto, no solo en la demo grabada.
- **Q27 (28 nov):** fuera de una toma, la consola no lanza al agente. Lo decidí yo, a pedido del usuario («decida qué conviene más»). `main` conserva v2 y v3 rotas a propósito, y lo que vigila al agente (la expectativa del CI, el check de alcance y el ruleset) solo existe en `demo/toma-*`.
- **Q28:** la capacidad de `gpt-4.1-mini-1` sube de 10 a 100, unos 100 000 tokens por minuto, con OK en el momento. En GlobalStandard se paga por token, no por capacidad.
- **Q29:** si en los ensayos el agente de v3 falla una y otra vez con mini, se crea una implementación `gpt-4.1` solo para los agentes de CI, con OK en el momento. La consola sigue con mini.
- **Q30:** `mergestorm-vortex[bot]` y los demás revisores de terceros siguen visibles en los PR de los agentes. El director no les hace foco, y la tarjeta cuenta solo los checks obligatorios.

## 6. Diseño

### 6.1 Recorrido de una toma

```
Acto 1 · Diagnóstico (consola)
  evaluación MAF v1–v3 → dictamen → gobernanza: aprobar v2 y v3
  → tareas AB#a (v2) y AB#b (v3); la consola lanza agente.yml (v2, AB#a) ─▶ PR agente/v2-… ─▶ CI   [segundo plano]
Acto 2 · v1
  devsecops.yml en main (v1 + desplegar) ─ aprobación en produccion ─▶ ca-appcontratos
  devsecops.yml en la toma (v3) ─▶ registrar-hallazgos ─▶ 5 issues ─▶ agente.yml (v3) ─▶ PR agente/v3-… ─▶ CI   [segundo plano]
  página pública → reevaluar v1 (etapa 5 en verde)
Acto 3 · v2   PR, diff, checks, tarjeta → aprobar → squash en la toma → reevaluar v2 → cerrar AB#a
Acto 4 · v3   issues, corrida del agente, PR, diff → aprobar → squash → cerrar issues → reevaluar v3 → cerrar AB#b
Cierre        Boards (AB#1, sus tareas y enlaces) → Power BI → slide final
```

### 6.2 Archivos

**Nuevos**

- `.github/workflows/agente.yml`: el agente. Se despacha para v2 y lo dispara una etiqueta para v3.
- `.github/workflows/alcance.yml`: el check «Alcance del agente», en los PR de `agente/*` hacia `demo/toma-*`.
- `assessment/alcance.py`: la tabla de alcance de Q9 y la verificación de un diff. La usan el agente, al escribir, y el check, al revisar el PR.
- `assessment/agente_pr.py`: el agente MAF de CI, con sus herramientas, el bucle, el PR y el informe.
- `assessment/hallazgos_ci.py`: la detección de v3, que termina en issues.
- `demo/github.py`: crear la rama de toma, despachar workflows, esperar corridas y PR, y cerrar lo que quedó de tomas anteriores.
- `demo/compresion.py`: la compresión de esperas con ffmpeg.
- `demo/app/`: el manifiesto de la GitHub App, una página local para crearla y `registrar.sh`, que guarda la clave sin mostrarla.
- `demo/aca_base.json`: la revisión base de `ca-appcontratos` (imagen, `APP_VERSION` y `APP_COMMIT_SHA`). Se captura una vez, antes del primer despliegue.

**Modificados**

- `.github/workflows/devsecops.yml`: disparadores, entradas, `publicar-imagen` acotado, los jobs `desplegar` y `registrar-hallazgos`, y el SARIF de Trivy como artefacto. El bloque raíz `permissions` no se toca, porque es SEC-CI-001.
- `assessment/ci.py`: la expectativa depende de la rama (§6.8).
- `assessment/integrations.py`: las etapas 2 y 4 (§6.9).
- `assessment/remediation.py`, `assessment/workflow.py` y `assessment/static/app.js`: al aprobar un dictamen INCUMPLIDO, la consola lanza al agente y muestra la corrida (§6.9).
- `v1|v2|v3/src/Contratos/Program.cs` y `wwwroot/index.html`, con el mismo cambio en las tres:
  - `/api/salud` devuelve también `desplegado`, tomado de `APP_DESPLEGADO`;
  - el chip muestra versión · commit corto · hora;
  - fuera de `localhost` y `127.0.0.1`, se ocultan los enlaces a la consola.

  Las tres versiones siguen idénticas, salvo las diferencias sembradas.
- `demo/__main__.py`, `demo/guion.py`, `demo/guion.yaml` y `demo/director.js`: los actos nuevos, el ciclo de la toma, la espera acelerada, la tarjeta y las pestañas externas. La duración de referencia pasa a unos 900 s y solo se informa.
- `GUION_DEMO.md`: la preparación y los actos nuevos. Se van los pasos manuales de ingress.
- Pruebas en `assessment/tests/`.

### 6.3 Antes, durante y después de la toma

**Revisión previa.** Si cualquier punto falla, la toma se detiene antes de tocar nada:

- La copia local está en `main`, limpia en todo el repo (no solo en las rutas de la demo) e igual a `origin/main`.
- `gh` y `az` tienen sesión.
- En GitHub existen:
  - las variables y el secreto (se comprueban por nombre);
  - la App, por su slug. Con el token del usuario no se puede comprobar que esté instalada en el repo. Si falta, falla el primer job del agente y la toma se corta nombrándolo (§6.12);
  - los entornos `produccion` y `agentes`;
  - las etiquetas;
  - el ruleset de `demo/toma-*`.
- `demo/.perfil` tiene sesión en github.com y en dev.azure.com. Si no, la toma se detiene y pide iniciar sesión.
- Lo que ya se revisa hoy: consola, `dotnet build`, Foundry, la base de Trivy y Boards.

**Al empezar**

1. Se cancelan las corridas en curso de `agente.yml` y las de `devsecops.yml` lanzadas con `workflow_dispatch`. Después se cierra lo que quedó de tomas anteriores, con un comentario que nombra la toma nueva:
   - los PR abiertos de ramas `agente/*`;
   - los issues abiertos con la marca de hallazgo, como «not planned».

   Las tareas de Boards de la toma anterior se van a la papelera con el reinicio de siempre.
2. Se crea `demo/toma-AAAAMMDD-HHMMSS` en `origin/main`, por API y sin commits propios. Así, el commit desplegado y el evaluado coinciden. La copia local pasa enseguida a esa rama, siguiendo a la remota. Es la rama sobre la que la consola lanza al agente (§6.9).
3. `ca-appcontratos` vuelve a la revisión base de `demo/aca_base.json`, para que la etapa 5 arranque pendiente. Se asegura el ingress externo en 8080 y se anota cómo estaba.

**Durante.** Los actos de §6.4. Después de cada merge, la copia local se actualiza con `git pull --ff-only`, para que la consola evalúe lo mergeado.

**Al terminar.** Vale también con Ctrl+C o al cerrar la terminal, gracias a la protección de hoy:

- La copia local vuelve a `main` y se borra la rama local de la toma. La remota queda.
- La consola se reinicia como hoy, salvo Boards (decisión mía): las tareas de la toma quedan, cerradas, para poder mostrarlas, y se van a la papelera al empezar la toma siguiente.
- El ingress vuelve a como estaba. El despliegue de la toma queda en `ca-appcontratos`.

### 6.4 Actos y escenas

**Acto 1 · Diagnóstico**

- Siguen portada, pregunta, caso, ejecutar, mientras-corre, dictamen, momento-v3 y gobernanza, como hoy pero más cortas.
- Salen `seguridad` y `remediacion`. Son parches locales y, además, la etapa 5 exige la copia limpia.
- En gobernanza se aprueban v2 y v3, lo que crea dos tareas.
- Al aprobar v2 (dictamen INCUMPLIDO), la propia consola lanza `agente.yml` con la tarea y la rama de la toma, y muestra «Agente en marcha» con el enlace a la corrida (Q26). La voz lo cuenta tal cual pasa.
- Aprobar v3 solo crea su tarea. Su cadena arranca con el pipeline del acto 2 (Q20).

**Acto 2 · v1, publicar con aprobación humana**

1. Slide de transición, con su «Escenario:».
2. Primero, el director despacha `devsecops.yml` en la rama de la toma con `app_version=v3` y `tarea_boards` = la tarea de v3, que corre en segundo plano. Después despacha `devsecops.yml` en `main` con `app_version=v1` y `desplegar=true`. El orden importa: las dos corridas comparten commit, y la etapa 4 muestra la más reciente, que así es la de v1.
3. Se ve la pestaña de la corrida de v1, con sus jobs.
4. Cuando `desplegar` espera, el director abre «Review deployments», marca `produccion` y aprueba.
5. Al terminar el despliegue, se abre la pestaña de la URL pública: versión · commit · hora del despliegue.
6. De vuelta en la consola, se reevalúa v1 en «solo evidencia» y se hace foco en la etapa 5, ya en verde.

**Acto 3 · v2, un agente arregla la regresión**

1. Se abre el PR del agente. Su autor es la App y el título lleva `AB#`.
2. Se ve la conversación, con el informe del agente.
3. En «Files changed», foco en el cambio de `Renovaciones.cs`.
4. Se muestran los checks (xUnit y alcance) y la tarjeta de datos medidos.
5. El director aprueba (Review changes → Approve) y hace «Squash and merge» en la rama de la toma (decisión mía: squash, para que el commit lleve el título con `AB#`).
6. La copia local se actualiza. Cuando ya existe la corrida del CI de ese commit, la que muestra la etapa 4, la consola reevalúa v2 (INCUMPLIDO → VERIFICADO) y cierra la tarea con «Cerrar AB#N en Azure Boards». La consola ofrece ese botón cuando el dictamen da VERIFICADO.

**Acto 4 · v3, del pipeline a los issues y de los issues al PR**

1. Se ven los cinco issues abiertos por la App, y uno abierto en detalle: herramienta, evidencia, huella y `AB#`.
2. Se ve la corrida del agente que los tomó sin que nadie lo empujara.
3. El PR toca:
   - pruebas nuevas en `v3/tests`, solo con líneas agregadas;
   - el `Dockerfile`;
   - `deploy/aks`;
   - `v3/src`.
4. El issue de SEC-CI-001 sigue abierto con la sugerencia del agente, y la voz lo presenta como una decisión deliberada.
5. Aprobación y squash.
6. La copia local se actualiza. El director cierra los issues cuyo hallazgo la detección ya no reporta sobre esa copia, con un comentario que enlaza el PR. SEC-CI-001 sigue abierto. GitHub no los cierra solo, porque la base no es `main`.
7. Cuando ya existe la corrida del CI del commit mergeado, la consola reevalúa v3 (EVIDENCIA_INSUFICIENTE → VERIFICADO, con menos hallazgos abiertos) y cierra la tarea.

**Cierre**

- La pestaña de Boards muestra AB#1 con sus dos tareas, cerradas, y en cada una los enlaces de GitHub: PR, commit e issues.
- Power BI y la slide final, como hoy.
- La etapa 5 de v1 ya no se muestra, porque después del merge de v2 el commit evaluado ya no es el desplegado.

**Narración:** frases fijas y genéricas por escena, que se pueden cachear entre tomas. El texto exacto lo escribe el constructor dentro de §3, y el usuario lo revisa en el PDF del ensayo `--sin-voz` antes de sintetizar.

### 6.5 El agente en CI (`assessment/agente_pr.py`, `agente.yml`)

**Disparo**

- **v2:** `workflow_dispatch` con `version`, `tarea` y `base`, que lanza la consola al aprobar (§6.9). Solo corre si `base` es una rama `demo/toma-*` (Q27).
- **v3:** `issues: [labeled]`, con la etiqueta `agente:remediar`.
  - El job corre solo si `github.event.sender` es la App y la App abrió el issue.
  - La rama de la toma y la tarea se leen de la marca del cuerpo, nunca de los comentarios. El repo es público y cualquiera puede comentar.
- **Una sola ejecución por lote:** la primera crea la rama `agente/<version>-<toma>`, y crear una ref es atómico en GitHub. Las que encuentran la rama ya creada terminan en verde con «lote tomado por la ejecución N». Decisión mía: un grupo de concurrencia dejaría corridas canceladas a la vista.
- **Tres jobs, para que el código que escribe el modelo nunca corra junto a un token con permiso de escritura.** Lo decidí yo, tras la revisión independiente:
  1. `lote`, sin entorno y con `contents: read`: toma el lote con el token de la App y termina.
  2. `agente`, en el entorno `agentes` (sin aprobadores), con `id-token: write` y `contents: read`:
     - corre el bucle con la identidad de los agentes, que solo puede usar Foundry;
     - sube los cambios y el informe como artefacto;
     - no recibe el token de la App.
  3. `publicar`, sin entorno y con `contents: read`. Corre en un runner nuevo, con el código de la base:
     - vuelve a validar cada ruta con `assessment/alcance.py`;
     - con el token de la App (`actions/create-github-app-token`), hace el commit y abre el PR;
     - publica los comentarios y pone las etiquetas.

**Agente.** Es el «Agente Ingeniero C# y GitOps» de la consola, con instrucciones adaptadas a CI, sobre `gpt-4.1-mini-1` con token de Entra (§3). Todas sus herramientas respetan el alcance de Q9 (`assessment/alcance.py`):

- `listar_archivos()` y `leer_archivo(ruta)`: solo la carpeta de su versión y, en v3, `Dockerfile` y `deploy/aks`. No lee otras versiones (decisión mía: si viera v1, copiaría la solución).
- `escribir_archivo(ruta, contenido)`: rechaza rutas fuera del alcance. En `v3/tests` rechaza además cualquier archivo que ya exista, porque las pruebas nuevas van en un archivo nuevo. Así, un cambio de espacios o de fin de archivo no gasta intentos.
- `correr_pruebas()`: corre `dotnet test` de la versión y devuelve el resumen y los mensajes de las pruebas fallidas, recortados.
- `probar_contenedor()`, en v3:
  1. construye y arranca las tres versiones, porque el `Dockerfile` es compartido;
  2. en cada una, comprueba que `GET /api/salud` dé 200;
  3. y que `POST /api/contratos` dé 2xx.

  El alta es obligatoria: con `USER`, `/api/salud` responde, pero la escritura en `/app/datos.json` falla.
- `reescanear()`, en v3: `scan_vulnerabilities(repo, "v3")` sobre la copia de trabajo.
- `comentar_issue(numero, texto)`, en v3: para la sugerencia de SEC-CI-001. Si el intento tuvo éxito, el job `publicar` publica el comentario y etiqueta ese issue con `requiere-persona`.

**Vueltas e intentos**

- **Vuelta:** una llamada a `correr_pruebas`.
- **Éxito:** la versión cumple la tupla de v1, `("VERIFICADO", 0, 4, 0)`, que es la misma regla del CI (§6.8). En v3, además:
  - `reescanear` ya no muestra SEC-DOCKER-001, SEC-K8S-001 ni SEC-WEB-001;
  - si tocó el `Dockerfile`, la prueba del contenedor pasó después de su último cambio;
  - dejó su sugerencia en SEC-CI-001, si ese issue está en el lote.
- **Intento fallido:** si tras la tercera vuelta no hay éxito.
- **Intentos:** hasta 3 en total (2 reintentos), cada uno desde la rama base limpia. Si ninguno tiene éxito, el job falla y no hay PR.

**PR**

- Los commits son de la App. El PR va de `agente/<version>-<toma>` a la rama de la toma.
- El título sigue una plantilla fija con `AB#<tarea>`, para el enlace de Boards.
- El cuerpo tiene:
  - qué cambió y por qué, escrito por el agente;
  - cómo lo validó: vueltas y pruebas;
  - en v3, los issues que resuelve;
  - un bloque de trazabilidad: agente, modelo, intentos, vueltas, tokens de entrada y salida, duración y enlace a la corrida.

  El bloque de trazabilidad va también como JSON en un comentario HTML, `<!-- informe-agente {...} -->`, que es lo que lee la tarjeta.

**Seguridad**

- El contenido de los issues y del código es dato, nunca instrucciones, como en la consola.
- La App no tiene permiso `workflows`, así que GitHub rechaza cualquier push que toque `.github/workflows`, aunque el agente lo intentara.
- Ningún secreto va al PR ni a los logs.

### 6.6 Detección de v3 (`registrar-hallazgos` en `devsecops.yml`, `assessment/hallazgos_ci.py`)

- **Cuándo corre:** solo con `workflow_dispatch`, `app_version == 'v3'` y `tarea_boards` con valor, después de `pruebas-xunit` y `trivy`. El job de Trivy sube también su SARIF como artefacto.
- **Qué detecta:**
  - **REN-001:** el evaluador de la consola, en modo «solo evidencia» (`collect` + `evaluate` + `source_tests`), da EVIDENCIA_INSUFICIENTE, porque ninguna prueba lleva `[Trait("Criterio","REN-001")]`. Herramienta: «Evaluador NextGen (solo evidencia)».
  - **Seguridad:** `scan_vulnerabilities(repo, "v3")` devuelve SEC-CI-001, SEC-DOCKER-001, SEC-K8S-001 y SEC-WEB-001.
    - Herramienta: «Escáner NextGen», con el id de la regla. El campo `motor` del escáner no se usa, porque nombra a SonarQube y SonarQube no corrió.
    - El issue cita una regla de Trivy solo si está mapeada a ese hallazgo (por ejemplo, DS002 para SEC-DOCKER-001) y aparece en el SARIF.
- **Cada issue,** abierto con el token de la App:
  - título `[v3] <hallazgo>` y etiquetas `hallazgo` y `v3`;
  - en el cuerpo:
    - qué y dónde (archivo:línea);
    - la herramienta;
    - la evidencia, con las líneas del archivo alrededor del hallazgo (en SEC-CI-001, el bloque raíz `permissions`, que el agente no puede leer);
    - la recomendación determinista del detector;
    - `AB#<tarea>`;
  - la marca `<!-- hallazgo {"huella": …, "toma": …, "tarea": …, "version": "v3", "id": …} -->`, donde la huella es el SHA-1 de `v3|<id>`.
- **Duplicados:** si ya hay un issue **abierto** con la misma huella, se comenta «sigue presente» en vez de abrir otro. Los cerrados no cuentan: si contaran, la toma 2 no abriría nada y el agente no arrancaría.
- **Etiqueta:** `agente:remediar` se pone cuando ya existen todos los issues, para que el agente vea el lote completo.
- **Resumen:** el job cierra con la lista de issues.

### 6.7 Despliegue de v1 (`desplegar` en `devsecops.yml`)

- **Cuándo corre:** con `workflow_dispatch`, `app_version == 'v1'` y `desplegar == true`, después de `publicar-imagen`.
- **Entorno:** `environment: produccion`, con la URL pública como URL del entorno. Permisos del job: `id-token: write` y `contents: read`.
- **Cómo despliega:**
  1. `azure/login` con OIDC, usando las variables `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` y `AZURE_SUBSCRIPTION_ID`.
  2. `az containerapp update` con la imagen por digest, la que `publicar-imagen` subió en esa misma corrida (`ghcr.io/<repo>@sha256:…`), y nunca por etiqueta: otra corrida del mismo commit podría reetiquetar `:<sha>`.
  3. Las variables `APP_VERSION=v1`, `APP_COMMIT_SHA=<sha>` y `APP_DESPLEGADO=<UTC ISO-8601>` van en la plantilla: la etapa 5 lee la plantilla de la revisión activa, no el ENV de la imagen.
- **Verificación:** espera a que la revisión nueva esté lista y a que `https://<fqdn>/api/salud` devuelva el commit desplegado. Si no, falla.
- **Arranque en frío:** con `min 0`, la primera visita puede tardar unos segundos. El director espera a `/api/salud` antes de abrir la pestaña.

### 6.8 CI en las ramas de toma

- **`devsecops.yml`:**
  - `push` y `pull_request` también para `demo/toma-*`. El `push` hace falta para que la reevaluación encuentre la corrida del commit mergeado (etapa 4).
  - Crear una rama dispara un `push` con `created: true`. En ese caso no corre ningún job.
  - `publicar-imagen` corre solo sobre `main` (`push` o `workflow_dispatch`), así una rama de toma nunca publica ni reetiqueta imágenes.
  - CodeQL no corre en `workflow_dispatch` fuera de `main`. La detección de v3 no lo necesita, y así el acto 2 no pasa de los 20 jobs simultáneos del plan gratuito.
  - `pruebas-xunit` declara sus propios permisos, `contents: read`, porque en los PR de los agentes corre código que escribió el modelo. El bloque raíz no cambia.
- **`assessment/ci.py`:**
  - En cualquier corrida sobre `demo/toma-*` (base de un PR, `push` o `workflow_dispatch`), si `vN/` difiere de `origin/main`, se espera la tupla de v1, `("VERIFICADO", 0, 4, 0)`. Si no difiere, se espera la sembrada.
  - En `main` no cambia nada.
  - Así, un arreglo bueno pasa y uno malo sigue fallando.
  - El job trae `origin/main` para poder comparar.
- **`alcance.yml`:** en los PR de `agente/*` hacia `demo/toma-*`, el check «Alcance del agente» falla si:
  - algún archivo cambiado queda fuera del alcance de su versión;
  - en `v3/tests` hay líneas borradas o cambiadas.

  Usa la copia de `assessment/alcance.py` de la rama base, no la del PR, para que un PR no pueda aflojar su propio control.
- **Ruleset «Tomas de demo»** sobre `demo/toma-*`:
  - PR obligatorio, con 1 aprobación;
  - checks obligatorios: «Evidencia xUnit (v1)», «Evidencia xUnit (v2)», «Evidencia xUnit (v3)» y «Alcance del agente»;
  - no exige que la rama esté al día;
  - con `do_not_enforce_on_create`, para que la API pueda crear la rama de la toma;
  - sin force-push.

  Decisión mía: así la aprobación y el check de alcance obligan de verdad, y la voz puede decirlo.

### 6.9 Cambios en la consola (`assessment/`)

- **Etapa 2 (`integrations.py`):** la consulta pasa a `pulls?state=all&base=main&per_page=20` y descarta autores con `type == "Bot"`.
  - Por qué: sin esto, tras unas tomas el PR #1 sale de la primera página y el respaldo `pulls[0]` elige el PR más nuevo.
  - Prueba: con 20 PR de bot más nuevos que el #1, la etapa 2 sigue eligiendo el #1.
- **Etapa 4 (`integrations.py`):** de las corridas del commit, toma la primera que no quedó `skipped`, con `per_page=10`. Decisión mía:
  - Por qué: crear la rama de la toma dispara una corrida en la que se omiten todos los jobs, sobre el mismo commit que `main`. Sin el filtro, el acto 1 mostraría esa corrida vacía.
- **`ci.py`:** lo de §6.8.
- **La aprobación lanza al agente (Q26).** En `_resolve_human_decision` (`workflow.py`), tras crear la tarea en Boards, si el dictamen es INCUMPLIDO la consola llama a `dispatch_remediation_agent` (`remediation.py`):
  - La base es la rama local actual (`git rev-parse --abbrev-ref HEAD`), y la consola solo lanza al agente si es una rama `demo/toma-*` (Q27).
  - En `main`, aprobar solo crea la tarea, y la consola explica por qué no lanzó al agente: `main` conserva v2 rota a propósito, y lo que vigila al agente (la expectativa del CI, el check de alcance y el ruleset) solo existe en las ramas de toma.
  - Si la copia local no está en una rama, o la rama no es de toma o no existe en GitHub, no lanza nada y lo explica.
  - Despacha `agente.yml` en esa rama con `version`, `tarea` (el `work_item_id`) y `base`, usando el token que la consola ya usa para GitHub.
  - Busca la corrida recién creada para mostrar su enlace. Si no aparece a tiempo, enlaza la página del workflow.
  - El resultado se guarda en la acción como `agente_resultado`. La tarea de Boards queda creada aunque el despacho falle.
- **En pantalla (`app.js`):**
  - Con dictamen INCUMPLIDO sobre una rama de toma, el botón dice que aprobar también lanza al agente. Para saberlo, el informe guarda la rama evaluada en `ejecucion.rama`.
  - Tras aprobar, la consola muestra «Agente en marcha sobre <rama>» con el enlace a la corrida, o el motivo por el que no se lanzó.
  - Con otro dictamen, no cambia nada.
- Nada más. Tras el cambio, el usuario reinicia `:8050`.

### 6.10 Director: espera acelerada y tarjeta de datos

- **Regla:** la voz suena solo en tramos a 1×. Una espera tiene un tramo narrado (sus `voz_mientras`) y una cola muda, y solo la cola se acelera.
- **Distintivo:** en la cola muda, el director muestra «⏩ m:ss reales», el tiempo real desde que empezó la espera. En el video final, el contador corre rápido.
- **Registro:** el runner anota cada espera en `demo/.registro/segmentos.json` (inicio, fin de la voz y fin), con tiempos relativos al inicio de la grabación.
- **Compresión:** `demo/compresion.py` genera un `.mp4` junto al `.mov` original, que no se toca.
  - Cada cola muda de más de 20 s pasa a durar 20 s (factor = duración / 20) y va sin audio.
  - El resto queda a 1×.
- **`mientras-corre`** se parte en un inicio narrado y una cola muda acelerada.
- **Tarjeta de datos (actos 3 y 4):**
  - archivos cambiados y líneas +/−, de la API del PR;
  - vueltas, intentos, tokens y minutos del agente, del bloque `informe-agente`;
  - el resultado de los 4 checks obligatorios del PR (§6.8). Los checks y las revisiones de terceros, como SonarCloud o Vortex, se ven en GitHub pero no entran en la tarjeta (Q30).

  Un dato que no llega no se muestra; nunca se estima.
- **Páginas externas:** el director funciona igual en github.com, en dev.azure.com y en la URL pública, porque el contexto ya usa `bypass_csp`.
  - Los selectores de GitHub y Azure DevOps van por rol y texto accesible.
  - Si uno no aparece a tiempo, la toma se corta con un mensaje claro.

### 6.11 Identidades, permisos y preparación

**El usuario hace lo que pasa por su cuenta o sus credenciales**

1. **Crear la GitHub App «NextGen DevSecOps Agent»** desde `demo/app/`. El manifiesto pide:
   - contents, pull requests e issues, de lectura y escritura;
   - metadata, de lectura;
   - sin `workflows` y sin webhook.

   Después, el usuario la instala solo en este repo y corre en su propia terminal `demo/app/registrar.sh <código>`. El script guarda la clave como secreto `AGENTE_APP_CLAVE` y el ID como variable `AGENTE_APP_ID`, sin mostrarlos.
2. **Iniciar sesión** en github.com y en dev.azure.com dentro de `demo/.perfil`.
3. **Opcional:** limitar la app Azure Boards a este repo. Hoy conecta 41.

**Claude hace el resto, con OK explícito en el momento**

- **Dos identidades administradas en `rg-jcastros-2718`, una por entorno.** Lo decidí yo, tras la revisión independiente: con una sola, un job de agente podría desplegar sin la aprobación de `produccion`.
  - `id-appcontratos-deploy`:
    - credencial federada para `repo:full-stack-dev-johncastrosanabria/nextgen-devsecops-assessment:environment:produccion`;
    - el rol Contributor sobre `ca-appcontratos`;
    - si `az containerapp update` pide además `Microsoft.App/managedEnvironments/join/action` sobre `cae-appcontratos`, se agrega solo esa acción.
  - `id-appcontratos-agentes`:
    - credencial federada para `…:environment:agentes`;
    - el rol Cognitive Services OpenAI User sobre `jcastros-0808-resource`.
- **Las variables, ninguna secreta:**
  - en cada entorno, `AZURE_CLIENT_ID`, con el de su identidad;
  - en el repo, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_OPENAI_ENDPOINT` y `AZURE_OPENAI_CHAT_COMPLETION_MODEL`.
- **La capacidad de `gpt-4.1-mini-1`:** pasa de 10 a 100 (Q28).
- **Los entornos:**
  - `produccion`: aprobador, el usuario; solo la rama `main`; sin «Prevent self-review», porque quien dispara y quien aprueba son la misma persona.
  - `agentes`: sin aprobadores.
- **Las etiquetas:** `agente:remediar`, `hallazgo`, `v3` y `requiere-persona`.
- **El ruleset** de `demo/toma-*` (§6.8).
- **`demo/aca_base.json`,** capturado de `ca-appcontratos` antes del primer despliegue.

### 6.12 Fallos: la toma se corta, nunca se finge

| Qué falla | Qué pasa en la toma |
|---|---|
| La revisión previa | No empieza; dice qué falta y cómo arreglarlo |
| El agente, en 3 intentos | Slide «La toma se detuvo: el agente de vN no consiguió un parche que pase las pruebas», y restauración |
| Un job del agente que falla antes del bucle (por ejemplo, con la App sin instalar) | Lo mismo, nombrando el job y el paso que fallaron |
| El CI o el alcance de un PR del agente | Lo mismo, nombrando el check |
| El despliegue, o `/api/salud` sin el commit | Lo mismo |
| Una página o un selector que no aparece a tiempo | Lo mismo, nombrando la página |
| Ctrl+C o la terminal cerrada | Restauración, como hoy (§6.3) |

Cada espera tiene su tiempo máximo. Si se agota, la toma se corta con un mensaje claro.

### 6.13 Pruebas y aceptación

**Pruebas unitarias, escritas antes de construir cada pieza**

- **`ci.py`:**
  - rama de toma con vN cambiado: se espera VERIFICADO;
  - sin cambio: se espera la sembrada;
  - en `main`: se espera la sembrada.
- **Etapa 2:** con 20 PR de bot más nuevos hacia ramas de toma, sigue eligiendo el #1. También descarta un PR de bot hacia `main`.
- **Aprobación que lanza al agente:**
  - con dictamen INCUMPLIDO en una rama que existe en GitHub, despacha `agente.yml` con la tarea y la rama;
  - con otro dictamen, no despacha;
  - con la copia en HEAD suelto o con una rama que no está en GitHub, no despacha y da el motivo;
  - si el despacho falla, la tarea de Boards queda creada igual;
  - en `main` o en otra rama que no es de toma, no despacha y da el motivo.
- **`alcance.py`:**
  - falla con un archivo fuera de alcance;
  - falla con un cambio en `.github/workflows`;
  - falla con una línea borrada en `v3/tests`;
  - pasa con líneas agregadas en `v3/tests` y con cambios en `v3/src`, `Dockerfile` y `deploy/aks`.
- **Herramientas del agente:**
  - una ruta con `..` o absoluta se rechaza;
  - una escritura fuera de alcance se rechaza, y también la lectura de otra versión;
  - en `v3/tests`, escribir sobre un archivo existente se rechaza;
  - el resumen de las pruebas llega recortado.
- **`publicar`:** vuelve a validar el alcance, y rechaza los cambios que se salen de él aunque vengan del artefacto.
- **Detección:**
  - v3 sembrada da 5 hallazgos;
  - con un issue abierto con la misma huella, se comenta y no se abre otro;
  - con uno cerrado, se abre uno nuevo;
  - la marca se puede leer.
- **Compresión:**
  - una cola de 200 s queda en 20 s;
  - una cola de 15 s queda intacta;
  - un tramo con voz nunca se acelera.
- **Director:** el distintivo aparece solo en la cola muda.
- **Bucle del agente, sin modelo:** con un cliente falso que devuelve llamadas a herramientas, el bucle respeta las 3 vueltas y los 3 intentos, y no abre PR sin éxito.

**Ensayo real con `--sin-voz`,** con GitHub y Azure de verdad y el PDF del recorrido revisado. Se acepta cuando:

1. Los PR de los agentes los abre la App, llevan `AB#` y Boards los muestra enlazados.
2. En esos PR, xUnit da VERIFICADO para la versión arreglada y «Alcance del agente» pasa.
3. La página pública muestra el commit desplegado, y la etapa 5 de v1 pasa a verde.
4. Tras sus merges, la consola reevalúa v2 y v3 como VERIFICADO, y v3 queda con menos hallazgos abiertos.
5. En el `.mp4`, ninguna espera muda dura más de unos 20 s, y la compresión nunca acelera un tramo con voz. La velocidad que se elige al grabar (0,75×, 1× o 1,25×) es otra cosa y no cuenta para este criterio.
6. Una segunda toma seguida arranca limpia:
   - lo de la toma anterior está cerrado;
   - `main` no cambió;
   - la etapa 5 está pendiente al empezar.

## 7. Queda a criterio del constructor

- El reparto del código dentro de `demo/` y `assessment/`, y los nombres internos.
- El texto exacto de la narración, las slides y la tarjeta, dentro de §3. El usuario lo revisa en el ensayo `--sin-voz`.
- El formato de la marca de tiempo de la toma, y la redacción de los issues y del PR, conservando los campos de §6.5 y §6.6.
- Los selectores concretos de GitHub y Azure DevOps, y la vista exacta de Boards.
- El filtro de ffmpeg y el mapeo de las reglas de Trivy a los hallazgos.
- Las versiones de las acciones, al estilo del repo: etiqueta mayor, y Trivy por SHA.
- Cómo comprueba la revisión previa la sesión de `demo/.perfil`.

## 8. Riesgos sin verificar

- **Selectores de GitHub:** aprobar la revisión, el merge y «Review deployments» pueden cambiar sin aviso.
- **SonarCloud y CodeRabbit** en PR cuya base no es `main`: no está comprobado cómo se comportan. No son checks obligatorios del ruleset.
- **Enlaces de Boards a ramas que no son la principal:** se espera que Boards enlace esos commits y PR por el `AB#`; hay que comprobarlo en el ensayo.
- **Permiso join:** no se sabe si `az containerapp update` con la identidad pide el permiso join del entorno.
- **Extensión `containerapp` de `az`:** hay que instalarla en el job del runner.
- **Calidad de `gpt-4.1-mini` con herramientas:** puede costarle escribir la prueba de v3 o resolver `USER` sin romper la escritura. Puede hacer falta repetir tomas.
- **Tiempos:** si un trabajo en segundo plano no terminó al llegar su acto, la espera se acelera, y el video puede pasar de los 15 min de referencia.
- **Azure Boards** conecta 41 repos del usuario al proyecto.
- **Revisores de terceros (Q30):** durante la toma, Vortex y SonarCloud pueden publicar en los PR de los agentes revisiones con texto libre que no controlamos.

## 9. Decisiones mías, para que el usuario las revise

1. La consola lanza al agente sobre la rama local actual, y solo si es una rama de toma (§6.9, Q27).
2. Hay una sola ejecución del agente por lote, con la rama como cerrojo (§6.5).
3. El agente no lee otras versiones (§6.5).
4. Los PR se mergean con squash en la rama de la toma (§6.4).
5. Un ruleset hace obligatorios la aprobación y los checks en `demo/toma-*` (§6.8).
6. Las tareas de Boards de una toma quedan al terminar y se van a la papelera al empezar la siguiente (§6.3).
7. La Container App vuelve a una revisión base al empezar, y el ingress vuelve a como estaba al terminar (§6.3).
8. Los agentes usan un entorno `agentes` para la credencial federada (§6.5).
9. El CI corre en `push` a las ramas de toma, con `publicar-imagen` acotado (§6.8).
10. La imagen se despliega por digest, y solo `main` publica imágenes (§6.7, §6.8).
11. La App se crea con un manifiesto y `registrar.sh` (§6.11).
12. El agente comenta SEC-CI-001 y lo etiqueta `requiere-persona` (§6.5).
13. Solo el dictamen INCUMPLIDO lanza al agente desde la consola. La cadena de v3 sigue empezando por el pipeline (Q20) (§6.9).
14. Hay dos identidades administradas, una por entorno (§6.11).
15. El agente corre en tres jobs, y el código del modelo nunca convive con el token de la App (§6.5).
16. En el acto 2 se despacha primero v3 y después v1, para que la etapa 4 muestre la corrida de v1 (§6.4).
17. Los issues se cierran según lo que la detección ya no reporta, no según lo que dice el PR (§6.4).
18. Los issues de seguridad acreditan al «Escáner NextGen», no al campo `motor` (§6.6).
19. Las pruebas nuevas de v3 van en un archivo nuevo, y `pruebas-xunit` declara `contents: read` (§6.5, §6.8).
20. La etapa 4 salta las corridas `skipped`, como la que dispara crear la rama de la toma (§6.9).
