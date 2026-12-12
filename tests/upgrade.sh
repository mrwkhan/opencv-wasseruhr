#!/usr/bin/env bash
# Upgrade without data loss: runs the previous and the new image on the same
# data and compares every file byte for byte (sha256), the meter reading, the
# templates and the HTTPS certificate. Used by the CI and before every release.
#
#   tests/upgrade.sh OLD_IMAGE NEW_IMAGE [extra docker run arguments for NEW ...]
#
# Scenarios:
#   1. previous version -> new version -> previous version (downgrade)
#   2. data of version 1.x (German folder names, owned by root) -> new version
#   3. data folder owned by a host user (Docker Compose) -> new version keeps the owner
set -euo pipefail

OLD=$1
NEW=$2
shift 2
NEW_ARGS=("$@")
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=$(mktemp -d)
PORT=18199
TLS_PORT=18543
SERVICE_UID=10001
RUN=wucv-upgrade-$$
VOLUMES=()

cleanup() {
  docker rm -f "$RUN" >/dev/null 2>&1 || true
  for v in ${VOLUMES[@]+"${VOLUMES[@]}"}; do docker volume rm -f "$v" >/dev/null 2>&1 || true; done
  rm -rf "$WORK"
}
trap cleanup EXIT

fail() { echo "FAILED: $*" >&2; docker logs "$RUN" 2>&1 | tail -40 >&2 || true; exit 1; }
step() { echo; echo "== $*"; }

volume() {  # volume NAME: creates a volume for this run, sets V and removes it at the end
  V="wucv-upgrade-$1-$$"
  docker volume create "$V" >/dev/null
  VOLUMES+=("$V")
}

# start IMAGE VOLUME [docker run arguments ...]: HTTPS on, waits for /health
start() {
  local image=$1 vol=$2
  shift 2
  docker rm -f "$RUN" >/dev/null 2>&1 || true
  docker run -d --name "$RUN" -e HTTPS=true -e INTERVAL_MINUTES=0 \
    -p "127.0.0.1:$PORT:8099" -p "127.0.0.1:$TLS_PORT:8443" -v "$vol:/data" "$@" "$image" >/dev/null
  for _ in $(seq 1 90); do
    curl -sf "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 && return 0
    [ "$(docker inspect -f '{{.State.Running}}' "$RUN")" = true ] || fail "$image did not start"
    sleep 1
  done
  fail "$image not healthy"
}

stop() { docker stop -t 20 "$RUN" >/dev/null; docker rm "$RUN" >/dev/null; }

api() { curl -sf -X "$1" "http://127.0.0.1:$PORT$2" "${@:3}"; }

learn() {
  api POST "/learn?value=$2" -H "Content-Type: image/jpeg" --data-binary "@$HERE/$1" >/dev/null || fail "learn $1"
}

fingerprint() {
  openssl s_client -connect "127.0.0.1:$TLS_PORT" </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
}

# inventory VOLUME FILE: every file and folder below /data with sha256, owner and mode, read as root
inventory() {
  docker run --rm --entrypoint python -v "$1:/data:ro" "$NEW" -c '
import hashlib, json, os, stat
result = {}
for root, folders, files in os.walk("/data"):
    for name in folders + files:
        path = os.path.join(root, name)
        st = os.lstat(path)
        entry = {"uid": st.st_uid, "gid": st.st_gid, "mode": oct(stat.S_IMODE(st.st_mode))}
        if stat.S_ISREG(st.st_mode):
            entry["sha256"] = hashlib.sha256(open(path, "rb").read()).hexdigest()
        result[os.path.relpath(path, "/data")] = entry
print(json.dumps(result, indent=1, sort_keys=True))' >"$2"
}

# compare BEFORE AFTER EXPECTED_UID [renames as old=new ...]: no file lost or changed
compare() {
  python3 - "$@" <<'PY'
import json, sys
before, after = (json.load(open(f)) for f in sys.argv[1:3])
uid = int(sys.argv[3])
renames = dict(a.split("=", 1) for a in sys.argv[4:])
problems = []
for path, entry in before.items():
    if path.startswith("templates/") or path.startswith("vorlagen/") or path in ("templates", "vorlagen"):
        continue  # rebuilt from the training images on every start, compared via /status
    target = path
    for old, new in renames.items():
        if path == old or path.startswith(old + "/"):
            target = new + path[len(old):]
    if target not in after:
        if path.endswith(".json") and path.startswith("zaehlerstand"):
            continue  # converted into meter_reading.json, checked via /status
        problems.append(f"missing: {path} -> {target}")
    elif "sha256" in entry and after[target].get("sha256") != entry["sha256"]:
        problems.append(f"changed: {path}")
for path, entry in after.items():
    if path == "options.json":  # the Supervisor's file keeps its owner
        if path in before and entry["uid"] != before[path]["uid"]:
            problems.append(f"owner of options.json changed to {entry['uid']}")
    elif entry["uid"] != uid:
        problems.append(f"owner {entry['uid']} instead of {uid}: {path}")
print(f"{len(before)} entries before, {len(after)} after, {len(problems)} problems")
for p in problems:
    print("  " + p)
sys.exit(1 if problems else 0)
PY
}

same_status() {  # same_status A B: training images, templates and meter reading equal
  python3 - "$1" "$2" <<'PY'
import json, sys
a, b = (json.load(open(f)) for f in sys.argv[1:3])
keys = ("training_images", "templates_per_digit", "meter_reading", "missing_templates")
diff = {k: (a.get(k), b.get(k)) for k in keys if a.get(k) != b.get(k)}
print("status equal" if not diff else f"status differs: {diff}")
sys.exit(1 if diff else 0)
PY
}

uid_of_service() {
  docker top "$RUN" -o pid,uid,args | awk '/start.py/ && !/docker-init/ {print $2}'
}

# ---------------------------------------------------------------------------
step "1. $OLD -> $NEW -> $OLD (add-on: options.json of the Supervisor, root only)"
volume previous
docker run --rm --entrypoint sh -v "$V:/data" "$NEW" -c '
echo "{\"learning\": true, \"https\": true, \"interval_minutes\": 0, \"language\": \"auto\"}" >/data/options.json
chmod 600 /data/options.json'
start "$OLD" "$V"
learn example.jpg 506.388
learn other.jpg 506.614
api POST "/admin/auto-reading/meter-reading?value=506.700" >/dev/null || fail "set meter reading"
api GET /status >"$WORK/status-old.json"
fingerprint >"$WORK/tls-old.txt"
stop
inventory "$V" "$WORK/inventory-old.json"
grep -q '"tls/self-signed.key"' "$WORK/inventory-old.json" || fail "previous version created no certificate"

start "$NEW" "$V" ${NEW_ARGS[@]+"${NEW_ARGS[@]}"}
api GET /status >"$WORK/status-new.json"
same_status "$WORK/status-old.json" "$WORK/status-new.json" || fail "status after upgrade"
fingerprint >"$WORK/tls-new.txt"
cmp -s "$WORK/tls-old.txt" "$WORK/tls-new.txt" || fail "HTTPS certificate changed"
[ "$(uid_of_service)" = "$SERVICE_UID" ] || fail "service does not run as UID $SERVICE_UID: $(uid_of_service)"
learn example.jpg 506.388  # write access after the hand-over
api POST /read -H "Content-Type: image/jpeg" --data-binary "@$HERE/example.jpg" >"$WORK/read.json"
python3 -c "import json,sys; d=json.load(open(sys.argv[1])); assert d['certain'] and d['value'] == 506.388, d" "$WORK/read.json" \
  || fail "reading after upgrade"
api GET /status >"$WORK/status-new2.json"
stop
inventory "$V" "$WORK/inventory-new.json"
compare "$WORK/inventory-old.json" "$WORK/inventory-new.json" "$SERVICE_UID" || fail "data after upgrade"

start "$OLD" "$V"  # downgrade: the previous version still reads everything
api GET /status >"$WORK/status-down.json"
same_status "$WORK/status-new2.json" "$WORK/status-down.json" || fail "status after downgrade"
stop
echo "ok: upgrade and downgrade without data loss"

# ---------------------------------------------------------------------------
step "2. data of version 1.x -> $NEW"
volume legacy
docker run --rm --entrypoint sh -v "$V:/data" -v "$HERE:/tests:ro" "$NEW" -c '
set -e
mkdir -p /data/lernbilder /data/vorlagen /data/tls
cp /tests/example.jpg /data/lernbilder/20261109T172251000000Z_506.388.jpg
cp /tests/other.jpg /data/lernbilder/20261110T081500000000Z_506.614.jpg
echo "{\"wert\": 506.65, \"zeit\": \"2026-11-20T10:00:00+00:00\"}" >/data/zaehlerstand.json
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 30 -subj /CN=legacy \
  -keyout /data/tls/selbstsigniert.key -out /data/tls/selbstsigniert.crt 2>/dev/null
chmod 600 /data/tls/selbstsigniert.key'
inventory "$V" "$WORK/inventory-legacy.json"
start "$NEW" "$V" ${NEW_ARGS[@]+"${NEW_ARGS[@]}"}
api GET /status >"$WORK/status-legacy.json"
python3 -c "
import json, sys
d = json.load(open(sys.argv[1]))
assert d['training_images'] == 2 and d['meter_reading'] == 506.65, d" "$WORK/status-legacy.json" || fail "status after 1.x"
fingerprint >"$WORK/tls-legacy.txt"
grep -q . "$WORK/tls-legacy.txt" || fail "no HTTPS"
learn example.jpg 506.388
stop
inventory "$V" "$WORK/inventory-legacy-new.json"
compare "$WORK/inventory-legacy.json" "$WORK/inventory-legacy-new.json" "$SERVICE_UID" \
  lernbilder=images tls/selbstsigniert.key=tls/self-signed.key tls/selbstsigniert.crt=tls/self-signed.crt \
  || fail "data of version 1.x"
echo "ok: data of version 1.x taken over without loss"

# ---------------------------------------------------------------------------
step "3. data folder of a host user (UID 1234) -> $NEW"
volume host
docker run --rm --entrypoint sh -v "$V:/data" -v "$HERE:/tests:ro" "$NEW" -c '
set -e
mkdir -p /data/images
cp /tests/example.jpg /data/images/20261109T172251000000Z_506.388.jpg
chown -R 1234:1234 /data'
inventory "$V" "$WORK/inventory-host.json"
start "$NEW" "$V" ${NEW_ARGS[@]+"${NEW_ARGS[@]}"}
[ "$(uid_of_service)" = 1234 ] || fail "service does not run as the owner of the data folder: $(uid_of_service)"
learn other.jpg 506.614
stop
inventory "$V" "$WORK/inventory-host-new.json"
compare "$WORK/inventory-host.json" "$WORK/inventory-host-new.json" 1234 || fail "host user data"
echo "ok: owner of the data folder kept"

echo
echo "All upgrade checks passed."
