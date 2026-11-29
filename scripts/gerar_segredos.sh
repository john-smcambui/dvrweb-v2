#!/usr/bin/env bash
# Gera os segredos do DVRweb v2 em arquivos (um por segredo), fora do repositório.
# Não sobrescreve o que já existe: rodar de novo só cria o que falta. Nunca imprime valores.
# Uso: scripts/gerar_segredos.sh [pasta]   (padrão: /srv/dvrweb/secrets)
set -euo pipefail
umask 077

DIR="${1:-/srv/dvrweb/secrets}"
mkdir -p "$DIR"
chmod 700 "$DIR"

senha()  { openssl rand -base64 48 | tr -d '\n/+=' | cut -c1-40; }
fernet() { openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n'; }

criar() {
  if [[ -s "$DIR/$1" ]]; then
    echo "mantido: $1"
  else
    printf '%s' "$2" > "$DIR/$1"
    # 644 dentro de pasta 700: no host só o usuario entra na pasta; dentro dos
    # containers os processos sem root (postgres, app) conseguem ler o arquivo montado.
    chmod 644 "$DIR/$1"
    echo "criado:  $1"
  fi
}

criar pg_superuser_password  "$(senha)"
criar pg_migrations_password "$(senha)"
criar pg_app_password        "$(senha)"
criar pg_readonly_password   "$(senha)"
# Chaveiro das senhas de DVR: uma chave por linha, "id:chave".
# A PRIMEIRA linha é a que grava; as demais só leem (rotação de chave).
criar fernet_keys            "1:$(fernet)"
# Chave HMAC com que o gateway assina usuário/nível (cabeçalho X-Inova-Auth).
criar gateway_hmac_key       "$(openssl rand -hex 32)"
# Token da API interna usada pelo TV'sWEB.
criar internal_api_token     "$(openssl rand -base64 48 | tr -d '\n/+=')"

ls -l "$DIR" | awk 'NR>1 {print $1, $NF}'
