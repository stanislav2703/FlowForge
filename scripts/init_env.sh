#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
umask 077
set -C
secret() { openssl rand -base64 "$1" | tr '/+' '_-'; }
while IFS= read -r line; do
  case "$line" in
    POSTGRES_PASSWORD=|RABBITMQ_PASSWORD=|DEMO_PASSWORD=|DEMO_WEBHOOK_TOKEN=)
      printf '%s%s\n' "$line" "$(secret 24)" ;;
    FLOWFORGE_KEY=)
      printf '%s%s\n' "$line" "$(secret 32)" ;;
    *)
      printf '%s\n' "$line" ;;
  esac
done < .env.example > .env
printf '%s\n' "Created .env. The local login and webhook credentials are stored there."

