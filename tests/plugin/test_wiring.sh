#!/usr/bin/env bash
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
P="$ROOT/plugin"
fail=0
check() { if eval "$2"; then echo "ok - $1"; else echo "FAIL - $1"; fail=1; fi; }

check "hooks.json is valid JSON" "jq -e . '$P/hooks/hooks.json' >/dev/null"
check "registers UserPromptSubmit" "jq -e '.hooks.UserPromptSubmit' '$P/hooks/hooks.json' >/dev/null"
check "registers SessionStart" "jq -e '.hooks.SessionStart' '$P/hooks/hooks.json' >/dev/null"
check "UserPromptSubmit points at dlp-guard.sh" "jq -e '.hooks.UserPromptSubmit[0].hooks[0].command | test(\"dlp-guard.sh\")' '$P/hooks/hooks.json' >/dev/null"
check "SessionStart points at session-start.sh" "jq -e '.hooks.SessionStart[0].hooks[0].command | test(\"session-start.sh\")' '$P/hooks/hooks.json' >/dev/null"
check "dlp-guard.sh is executable" "[ -x '$P/scripts/dlp-guard.sh' ]"
check "session-start.sh is executable" "[ -x '$P/scripts/session-start.sh' ]"
check "start skill has name frontmatter" "grep -q '^name: start' '$P/skills/start/SKILL.md'"
check "status skill has name frontmatter" "grep -q '^name: status' '$P/skills/status/SKILL.md'"
check "log skill has name frontmatter" "grep -q '^name: log' '$P/skills/log/SKILL.md'"
check "log skill shows values as masked by pii-hole" "grep -q 'masks every value' '$P/skills/log/SKILL.md'"
check "README documents the plugin" "grep -qi 'piihole:start' '$ROOT/README.md'"
check "README documents the log command" "grep -qi 'piihole:log' '$ROOT/README.md'"

exit $fail
