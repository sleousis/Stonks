#!/usr/bin/env bash
# Type one person's IBKR login into the secret files of their own gateway
# (REQ-EXEC-CONN-10), or clear it when they give the gateway up.
#
#   bash deploy/scripts/ibkr-login.sh NUMBER paper|live
#   bash deploy/scripts/ibkr-login.sh NUMBER paper|live --clear
#
# NUMBER is the gateway's number in compose.yaml (2 for ib-gateway-2-paper).
# The person types at the terminal. Nothing is echoed, passed as an argument
# or printed, and Stonks never sees it: only the gateway container mounts
# the files.
set -euo pipefail

usage="usage: ibkr-login.sh NUMBER paper|live [--clear]"
number="${1:?$usage}"
mode="${2:?$usage}"
[[ "$number" =~ ^[0-9]+$ ]] || { echo "$usage" >&2; exit 2; }
[[ "$mode" == paper || "$mode" == live ]] || { echo "$usage" >&2; exit 2; }
[[ -z "${3:-}" || "$3" == --clear ]] || { echo "$usage" >&2; exit 2; }

dir="${STONKS_IBKR_SECRETS_DIR:-$(cd "$(dirname "$0")/.." && pwd)/ibkr/secrets}"
user_file="$dir/${number}_${mode}_username.txt"
pass_file="$dir/${number}_${mode}_password.txt"
service="ib-gateway-${number}-${mode}"
profile="ibkr-${number}-${mode}"
umask 077

if [[ "${3:-}" == --clear ]]; then
  : >"$user_file"
  : >"$pass_file"
  echo "Cleared the login of $service. Now remove its container, which still holds the session:"
  echo "  docker compose --profile $profile rm --stop --force $service"
  echo "Offer the gateway again under a new name in [brokers.ibkr.gateways]."
  exit 0
fi

read -r -p "IBKR $mode username: " username
read -r -s -p "IBKR $mode password: " password
echo
[[ -n "$username" && -n "$password" ]] || { echo "nothing written: both are needed" >&2; exit 1; }
printf '%s' "$username" >"$user_file"
printf '%s' "$password" >"$pass_file"
chmod 600 "$user_file" "$pass_file"
echo "Written. Start the gateway, then approve the login on your phone:"
echo "  docker compose --profile $profile up -d --force-recreate $service"
