#!/usr/bin/env bash
# Convierte el código del manifiesto en la App del agente y guarda su clave sin mostrarla.
# Uso: demo/app/registrar.sh <código>   (GitHub lo deja en ?code=… al crear la App; vence en una hora)
set -euo pipefail
umask 077

codigo="${1:-}"
if [[ ! "$codigo" =~ ^[A-Za-z0-9_-]+$ ]]; then
  echo "uso: demo/app/registrar.sh <código que GitHub dejó en ?code=…>" >&2
  exit 2
fi
repo="${AGENTE_REPO:-full-stack-dev-johncastrosanabria/nextgen-devsecops-assessment}"

# La respuesta trae la clave privada y el secreto de cliente: vive solo en este temporal.
respuesta="$(mktemp "${TMPDIR:-/tmp}/registrar-app.XXXXXX")"
trap 'rm -f "$respuesta"' EXIT

gh api -X POST "/app-manifests/${codigo}/conversions" > "$respuesta"
if ! jq -e '(.id | type == "number") and (.slug | type == "string") and (.pem | type == "string")' "$respuesta" > /dev/null; then
  echo "GitHub no devolvió la App: ¿el código ya se usó o venció?" >&2
  exit 1
fi
slug="$(jq -r .slug "$respuesta")"

# La clave entra por stdin, nunca como argumento (los argumentos se ven en ps).
jq -j .pem "$respuesta" | gh secret set AGENTE_APP_CLAVE --repo "$repo" > /dev/null
gh variable set AGENTE_APP_ID --repo "$repo" --body "$(jq -r .id "$respuesta")" > /dev/null
gh variable set AGENTE_APP_LOGIN --repo "$repo" --body "${slug}[bot]" > /dev/null
echo "✓ App registrada: ${slug}"
