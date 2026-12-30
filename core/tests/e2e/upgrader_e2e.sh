#!/usr/bin/env bash
# End-to-end test of deploy/upgrader.py on a throwaway copy of the repo, with a fake `claude`.
# Uses its own Sterling container (port 8021) and a local bare "origin": the live system and GitHub
# are never touched. Run from anywhere:  ./core/tests/e2e/upgrader_e2e.sh
# It takes a while: PART=1 (tapped upgrades) and PART=2 (ones without a tap) can run side by side.
set -euo pipefail
src=$(cd "$(dirname "$0")/../../.." && pwd)
T=$(mktemp -d /tmp/sterling-upgrader-e2e.XXXXXX)
PART=${PART:-all}
PORT=8021; [ "$PART" = 2 ] && PORT=8022
P=sterling-upgrade-e2e-$PART
fails=0
ok()   { echo "  ok   $*"; }
bad()  { echo "  FAIL $*"; fails=$((fails+1)); }
cleanup() {
  docker compose -p $P -f "$T/repo/docker-compose.yml" -f "$T/compose.e2e.yml" down --rmi local >/dev/null 2>&1 || true
  docker run --rm -v "$T:/t" alpine:3.20 rm -rf /t/repo/data >/dev/null 2>&1 || true  # root-owned files from the container
  rm -rf "$T"
}
trap cleanup EXIT

echo "== throwaway copy in $T"
mkdir -p "$T/repo"
( cd "$src" && git ls-files -z --cached --others --exclude-standard | xargs -0 -I{} cp --parents {} "$T/repo/" )
cd "$T/repo"
git init -q -b main && git add -A && git -c user.name=Test -c user.email=test@example.com commit -qm "base"
git config user.name Test && git config user.email test@example.com
git clone -q --bare . "$T/origin.git" && git remote add origin "$T/origin.git" && git fetch -q origin && git branch -q -u origin/main
printf 'STERLING_PIN=\nHA_TOKEN=\nANTHROPIC_API_KEY=\n' > .env
cat > "$T/compose.e2e.yml" <<EOF
services:
  sterling:
    container_name: $P
    command: ["uvicorn", "sterling.main:get_app", "--factory", "--host", "127.0.0.1", "--port", "$PORT"]
EOF
cp "$src/core/tests/e2e/fake_claude.py" "$T/claude" && chmod +x "$T/claude"

export STERLING_REPO="$T/repo" CLAUDE_BIN="$T/claude"
export UPGRADER_STATE_DIR="$T/state" UPGRADER_HEALTH_URL=http://127.0.0.1:$PORT/api/health UPGRADER_HEALTH_WAIT=60
export UPGRADER_COMPOSE_ARGS="-p $P -f $T/repo/docker-compose.yml -f $T/compose.e2e.yml"
export ANTHROPIC_API_KEY=sk-ant-should-never-reach-claude ANTHROPIC_AUTH_TOKEN=nope   # the runner must strip these
runner="python3 $src/deploy/upgrader.py"

echo "== first deploy of the copy"
STERLING_VERSION=$(git rev-parse --short=7 HEAD) docker compose $UPGRADER_COMPOSE_ARGS up -d --build sterling >/dev/null 2>&1
for _ in $(seq 1 40); do curl -fs $UPGRADER_HEALTH_URL >/dev/null && break; sleep 1; done
curl -fs $UPGRADER_HEALTH_URL >/dev/null && ok "copy is up on :$PORT" || { bad "copy didn't start"; exit 1; }

queue() {  # write a job exactly as Sterling does: from inside its container, as root
  docker exec $P python -c "import sys; sys.path.insert(0, '/app/core')
from sterling.upgrades import Upgrades
print(Upgrades('/app/data/upgrades').queue(sys.argv[1], sys.argv[2], by=sys.argv[3])['id'])" "$1" "$2" "${3:-tap}"
}
field() { python3 -c "import json,sys; print(json.load(open('$T/repo/data/upgrades/$1.json')).get('$2',''))"; }
head_() { git -C "$T/repo" rev-parse HEAD; }

check_case() {  # name keyword expected-status [by]
  local name=$1 kw=$2 want=$3 before id st
  echo "== $name"
  before=$(head_)
  id=$(queue "$name" "Fake job: $kw" "${4:-tap}")
  $runner once >"$T/run-$kw.txt" 2>&1 || true
  st=$(field "$id" status)
  [ "$st" = "$want" ] && ok "status is $want ($(field "$id" reason)$(field "$id" summary))" || { bad "status is '$st', expected $want: $(field "$id" reason)"; tail -20 "$T/run-$kw.txt"; }
  [ -s "$T/repo/data/upgrades/$id.log" ] && ok "log written: data/upgrades/$id.log" || bad "no log"
  [ -z "$(ls -A "$T/state/worktrees" 2>/dev/null)" ] && ok "worktree removed" || bad "worktree left behind"
  [ -z "$(git -C "$T/repo" status --porcelain)" ] && ok "live copy still clean" || bad "live copy dirty: $(git -C "$T/repo" status --porcelain | head -3)"
  LAST_ID=$id; BEFORE=$before
}

if [ "$PART" != 2 ]; then
check_case "Good change" GOOD done
[ "$(head_)" != "$BEFORE" ] && ok "main moved forward" || bad "main didn't move"
grep -q "Upgrades work" "$T/repo/README.md" && ok "the change is live in the copy" || bad "change missing"
[ "$(git -C "$T/origin.git" rev-parse main)" = "$(head_)" ] && ok "pushed to origin" || bad "not pushed"
v=$(curl -fs $UPGRADER_HEALTH_URL | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')
[ "${v%%-*}" = "$(git -C "$T/repo" rev-parse --short=7 HEAD)" ] && ok "running the new version ($v)" || bad "health shows $v"
git -C "$T/repo" log -1 --format=%B | grep -q "Approved by George" && ok "commit message says who approved it" || bad "commit message"

check_case "Breaks a test" BREAKTEST failed
[ "$(head_)" = "$BEFORE" ] && ok "live system untouched" || bad "main moved"
grep -q "tests failed" <<<"$(field $LAST_ID reason)" && ok "reason mentions the tests" || bad "reason: $(field $LAST_ID reason)"

check_case "Breaks health" BREAKHEALTH rolled_back
[ "$(head_)" = "$BEFORE" ] && ok "main reset to the old commit" || bad "main not reset"
v=$(curl -fs $UPGRADER_HEALTH_URL | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])' || echo down)
[ "${v%%-*}" = "$(git -C "$T/repo" rev-parse --short=7 HEAD)" ] && ok "old version running again ($v)" || bad "health shows $v"
[ "$(git -C "$T/origin.git" rev-parse main)" = "$(head_)" ] && ok "the broken commit was never pushed" || bad "origin has the broken commit"

check_case "Edits .env" EDITENV failed
grep -q "rejected" <<<"$(field $LAST_ID reason)" && ok "rejected: $(field $LAST_ID reason)" || bad "reason: $(field $LAST_ID reason)"
grep -q "^STERLING_PIN=$" "$T/repo/.env" && ok ".env untouched" || bad ".env changed"

check_case "Usage limit" LIMIT waiting
[ -n "$(field $LAST_ID retry_at)" ] && ok "will retry at $(date -d @"$(field $LAST_ID retry_at | cut -d. -f1)" +%H:%M)" || bad "no retry time"
python3 - "$T/repo/data/upgrades/$LAST_ID.json" <<'EOF'
import json, sys, time
p = sys.argv[1]; j = json.load(open(p)); j["retry_at"] = time.time() - 1; j["details"] = "Fake job: GOOD"
open(p, "w").write(json.dumps(j))
EOF
$runner once >/dev/null 2>&1 || true
[ "$(field $LAST_ID status)" = "done" ] && ok "retried after the limit reset, and finished" || bad "retry: $(field $LAST_ID status) $(field $LAST_ID reason)"

fi
if [ "$PART" != 1 ]; then
check_case "Asked for, harmless" GOOD done asked
git -C "$T/repo" log -1 --format=%B | grep -q "without a tap" && ok "commit message says nobody tapped" || bad "commit message"
for kw in HOTTER SNEAKY; do
  check_case "Asked for, $kw" $kw failed asked
  [ "$(field $LAST_ID needs_tap)" = "True" ] && [ "$(head_)" = "$BEFORE" ] && ok "goes to his inbox, nothing live" || bad "needs_tap: $(field $LAST_ID needs_tap)"
done

fi

echo "== Dirty checkout"
touch "$T/repo/stray.txt"
id=$(queue "Dirty" "Fake job: GOOD"); $runner once >/dev/null 2>&1 || true
[ "$(field $id status)" = "blocked" ] && ok "blocked: $(field $id reason)" || bad "status $(field $id status)"
rm "$T/repo/stray.txt"

echo "== Claude Code's environment and flags"
python3 - "$T/claude-calls.jsonl" "$PART" <<'EOF' && ok "no API key or auth token ever reached claude; restricted tools, no shell, turn limit" || bad "claude saw a key or got unsafe flags"
import json, sys
calls = [json.loads(l) for l in open(sys.argv[1])]
assert calls and not any(c["api_key_seen"] or c["auth_token_seen"] for c in calls)
runs = [c for c in calls if "-p" in c["args"]]
looks = [c for c in runs if "You check a change" in str(c["args"])]
assert len(looks) == (0 if sys.argv[2] == "1" else 2) and all(c["args"][c["args"].index("--tools") + 1] == "Read,Glob,Grep" for c in looks)   # only the untapped that got that far
for c in [c for c in runs if c not in looks]:
    a = c["args"]
    assert a[a.index("--tools") + 1] == "Read,Edit,Write,Glob,Grep" and "--restricted" in a and "--max-turns" in a
    assert not any("Bash" in x for x in a) and a[a.index("--permission-mode") + 1] == "dontAsk"
    assert "/sterling-upgrader-e2e" in c["cwd"] and "/worktrees/" in c["cwd"]
EOF

echo "== Sterling reads the statuses"
docker exec $P python -c "import sys; sys.path.insert(0, '/app/core')
from sterling.upgrades import Upgrades
u = Upgrades('/app/data/upgrades'); print(u.status_text()); print([j['status'] for j in u.list()])"

echo
[ $fails = 0 ] && echo "ALL PASSED" || echo "$fails FAILED"
exit $fails
