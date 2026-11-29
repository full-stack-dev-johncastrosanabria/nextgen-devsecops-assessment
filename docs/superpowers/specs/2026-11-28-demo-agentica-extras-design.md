# Demo agéntica: compuerta de evidencia, procedencia firmada y resultado medido

Anexo de `2026-11-28-demo-agentica-design.md`. Diseño corto (cambio chico), pendiente de aprobación.

## Intención
El 28 nov 2026 el usuario pidió un efecto «lo necesito ya» para un jefe de desarrollo y eligió tres extras: compuerta de evidencia, procedencia firmada y resultado medido. Cada uno contesta una pregunta de ese público:
- ¿Quién decide qué llega a producción?
- ¿Puedo confiar en lo que despliego?
- ¿Cuánto me ahorra?

## Metas
1. La política determinista de la consola corre también como job del pipeline y decide si se puede desplegar.
2. La imagen que se despliega lleva su procedencia firmada con Sigstore, y el despliegue la verifica antes de tocar producción.
3. Al final de la demo, una tarjeta muestra lo que midió esa toma.

## No metas y anti-metas
- **Nada fingido.** Todo lo que se ve sale de GitHub en esa toma, y un dato que no llega no se muestra.
- **Las corridas de `push` y `pull_request` no cambian.** La captura de la corrida verde de `main` y la espera `ci-del-merge` quedan igual, y no se renombra ningún job.
- **`registrar-hallazgos` no depende de la compuerta.** Si dependiera y la compuerta de v3 quedara en rojo, la toma no abriría issues.
- Sin recursos ni permisos nuevos en Azure, y sin GitHub Enterprise ni organización.

## Restricciones
- **Voz:** quedan unos 580 caracteres bajo el tope de 11.500 (`test_guion_real_caracteres`), y los extras usan unos 480.
- **Video:** dura unos 18,1 min a 1× con agentes, y los extras suman unos 40 s.
- **Repo y registro:** el repo es público y está en una cuenta personal. El paquete de GHCR también es público: se comprobó que la imagen se baja sin credenciales.
- **Parche de la consola:** el parche de SEC-CI-001 inserta un `permissions:` en la cabecera de `publicar-imagen`. Si ese job tuviera un bloque propio, quedaría duplicado.

## Enfoques considerados
- **Compuerta.**
  - Una regla de protección nativa del entorno: descartada. Está en preview y pide otra App y un webhook.
  - Un job del pipeline con la misma política: **elegido**. Se probó en un clon limpio y dio v1 VERIFICADO, v2 INCUMPLIDO y v3 EVIDENCIA_INSUFICIENTE, en 8,9 s.
- **Firma.**
  - Un paso dentro de `publicar-imagen`: descartado, porque choca con el parche de SEC-CI-001.
  - Un job propio: **elegido**. No toca ese parche y aparece como su propia caja en el grafo.
- **Resultado.** Se reutilizan el paso `tarjeta` y su render, en lugar de un componente nuevo.

## Diseño

### 1. Compuerta de evidencia
- **Comando.** `python -m assessment.compuerta --version vN` corre `collect` y `evaluate` sobre `vN/`.
  - Escribe el dictamen en el resumen del job.
  - Deja una anotación: `notice` si es VERIFICADO, `error` si no.
  - Sale con 0 solo si es VERIFICADO.
- **Job.** `compuerta-evidencia`, con nombre «Compuerta de evidencia (vN)», en `devsecops.yml`.
  - Corre solo en `workflow_dispatch`, con permisos `contents: read` y en paralelo con las pruebas.
  - `desplegar` lo suma a sus `needs`.
- **Toma.**
  - `aprobacion-v1` ya corta la toma si la compuerta de v1 falla, porque usa `_sin_fallo`.
  - `issues-v3` espera además a que termine la compuerta de v3. Si no quedó en rojo en su paso de política, la toma se corta, porque la narración afirmaría algo que no pasó.
- **Guion.**
  - Acto 2: después de recargar la corrida y antes de «Review deployments», una línea con foco en la caja de la compuerta (v1 VERIFICADO).
  - Acto 4: en la corrida de v3, una línea sobre su compuerta en rojo (EVIDENCIA_INSUFICIENTE).

### 2. Procedencia firmada
- **Salidas.** `publicar-imagen` expone también el nombre y el digest de la imagen.
- **Job de firma.** `firmar-imagen`, con nombre «Firmar la procedencia (Sigstore)», corre con las mismas condiciones que `desplegar`.
  - Atesta la procedencia del build sobre ese digest y la guarda en GitHub.
  - Permisos: `contents: read`, `id-token: write` y `attestations: write`.
- **Verificación en el despliegue.** `desplegar` también necesita `firmar-imagen`.
  - Antes de `az containerapp update` corre `gh attestation verify oci://<imagen> --signer-workflow <repo>/.github/workflows/devsecops.yml --source-digest <sha>`. Si falla, no despliega.
  - Suma el permiso `attestations: read`.
- **Guion.** En el acto 2, después de `desplegado-v1`, se abre la pestaña `atestaciones` (`github.com/<repo>/attestations`) con una línea.

### 3. Resultado medido
- **Datos.** `Toma.datos_tarjeta("toma")` devuelve lo que GitHub midió en esa toma:
  - los PR de agentes integrados en la rama de la toma, y cuántos tuvieron la aprobación de una persona;
  - los issues de v3 cerrados y los que quedan abiertos;
  - los minutos del issue REN-001 al PR del agente de v3;
  - los minutos del despacho del agente de v2 a su PR.
- **Guion.** En la escena `boards`, al volver a la consola, el paso `tarjeta toma` con una línea.

## Lo que queda al constructor
- La versión exacta de la acción de atestación, comprobada en la documentación.
- Los selectores de GitHub. Se validan en el ensayo; un foco que no aparece en una pestaña no corta la toma.
- El texto de cada línea, dentro del presupuesto de voz.
