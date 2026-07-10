#!/usr/bin/env bash
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
fail=0
check() { if eval "$2"; then echo "ok - $1"; else echo "FAIL - $1"; fail=1; fi; }

check "plugin.json is valid JSON" "jq -e . '$ROOT/plugin/.claude-plugin/plugin.json' >/dev/null"
check "plugin name is piihole" "[ \"\$(jq -r .name '$ROOT/plugin/.claude-plugin/plugin.json')\" = piihole ]"
check "plugin license is MIT" "[ \"\$(jq -r .license '$ROOT/plugin/.claude-plugin/plugin.json')\" = MIT ]"
check "marketplace.json is valid JSON" "jq -e . '$ROOT/.claude-plugin/marketplace.json' >/dev/null"
check "marketplace references ./plugin" "[ \"\$(jq -r '.plugins[0].source' '$ROOT/.claude-plugin/marketplace.json')\" = ./plugin ]"
check "marketplace plugin name is piihole" "[ \"\$(jq -r '.plugins[0].name' '$ROOT/.claude-plugin/marketplace.json')\" = piihole ]"

exit $fail
