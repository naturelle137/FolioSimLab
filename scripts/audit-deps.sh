#!/usr/bin/env bash
# Audit runtime dependencies for known vulnerabilities (needs network).
#  - backend:  pip-audit on `uv export --frozen --no-dev` (any advisory fails)
#  - frontend: `pnpm audit --prod` (high/critical fail)
# Advisories without a fix are listed in scripts/audit-exceptions.txt.
set -euo pipefail
cd "$(dirname "$0")/.."
exc=scripts/audit-exceptions.txt
ids=$(sed -e 's/#.*//' "$exc" | awk 'NF {print $1}')

echo "== backend (pip-audit)"
req=$(mktemp); trap 'rm -f "$req"' EXIT
(cd backend && uv export --frozen --no-dev --no-emit-project --no-hashes -o "$req" >/dev/null)
args=(); for i in $ids; do args+=(--ignore-vuln "$i"); done
uvx pip-audit -r "$req" --no-deps --disable-pip "${args[@]}"

echo "== frontend (pnpm audit)"
if command -v pnpm >/dev/null; then pnpm=(pnpm); else pnpm=(corepack pnpm); fi
out=$(cd frontend && "${pnpm[@]}" audit --prod --json || true)
AUDIT_JSON=$out EXC_IDS=$ids python3 - <<'PY'
import json, os, sys
data = json.loads(os.environ["AUDIT_JSON"] or "{}")
skip = set(os.environ["EXC_IDS"].split())
bad = []
for a in (data.get("advisories") or {}).values():
    ids = {a.get("github_advisory_id"), *(a.get("cves") or [])}
    if a.get("severity") in ("high", "critical") and not ids & skip:
        bad.append(f'{a["severity"]} {a.get("github_advisory_id")} {a.get("module_name")}')
print("\n".join(bad) or "no high/critical advisories")
sys.exit(1 if bad else 0)
PY
echo "audit ok"
