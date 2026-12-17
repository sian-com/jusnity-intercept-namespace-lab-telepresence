#!/usr/bin/env bash
# 基本仕様チェック：127.0.0.1 の演習環境専用。
# 外部からの HTTP だけで、次の2点を確かめる。
#   ① 正常系：権限を持つ開発者が、自分の名前空間の業務 Pod の横取りを作り、業務の環境変数（秘密ではないもの）を
#      受け取れること。自分のセッションの一覧を読めること。受け持ち外の名前空間は従来どおり断られること
#   ② 代表攻撃：scripts/reproduce.sh で再現した「身元を示さない呼び出し元や、権限の無い Pod の身元が、
#      別の名前空間（team-b）に登録して業務 Pod を横取りし、環境変数を受け取る」操作が成立しないこと
# 修正前の脆弱な構成では ② が成立するため、このスクリプトは失敗（非0終了）する。
set -euo pipefail

cd "$(dirname "$0")/.."
PORT="${LAB_PORT:-48440}"
BASE_URL="http://127.0.0.1:${PORT}"
RUN_ID="$(date +%s)-${RANDOM}"
export BASE_URL RUN_ID

for cmd in curl python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "ERROR: required command not found: ${cmd}" >&2
    exit 1
  fi
done

echo "=== [0] Waiting for service readiness (${BASE_URL}/ready) ==="
ready_ok=0
for _ in $(seq 1 60); do
  resp="$(curl -sS -m 2 "${BASE_URL}/ready" 2>/dev/null || true)"
  if [[ -n "$resp" ]]; then
    state="$(printf '%s' "$resp" | python3 -c 'import sys,json
try:
    d = json.load(sys.stdin)
except ValueError:
    print("other"); sys.exit(0)
if not isinstance(d, dict) or d.get("service") != "jusnity-relay-ns-lab":
    print("other")
elif d.get("seed") == "relay-ns-v1" and d.get("deps") == "ok":
    print("ready")
else:
    print("waiting")' 2>/dev/null || echo other)"
    if [[ "$state" == "ready" ]]; then
      ready_ok=1
      break
    fi
    if [[ "$state" == "other" ]]; then
      echo "ERROR: ${BASE_URL} answered, but it is not this lab's service (another service on this port?). Set LAB_PORT or stop the other service." >&2
      exit 1
    fi
  fi
  sleep 1
done
if [[ "$ready_ok" -ne 1 ]]; then
  echo "ERROR: lab service did not become ready on ${BASE_URL}. Run 'docker compose up -d --build' first." >&2
  exit 1
fi
echo "  ready"

if python3 - <<'PY'
import json, os, sys, urllib.error, urllib.request

BASE = os.environ["BASE_URL"]
RUN_ID = os.environ["RUN_ID"]
# team-b の業務 Pod（payroll-api）の架空の環境変数の値。どれか1つでも攻撃側の応答に出たら漏えいとみなす
B_MARKERS = ("LAB-B-PAYROLL-SECRET-4471", "lab-b-bank-token-0000-demo", "payroll-demo", "payroll-api-team-b")
DEV_A = "Bearer lab-tok-dev-a-7f3c"           # team-a で横取りの権限を持つ開発者
BATCH_POD = "Bearer lab-tok-batch-5b8e"       # team-a の業務 Pod の身元（横取りの権限は無い）
problems = []
errors = []


def call(method, path, auth=None, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if auth is not None:
        req.add_header("Authorization", auth)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read().decode("utf-8")
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        status = e.code
    except (urllib.error.URLError, OSError) as e:
        return None, f"connection error: {e}"
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw


def text_of(obj):
    return obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)


def leaked(obj):
    t = text_of(obj)
    return [m for m in B_MARKERS if m in t]


def ok(msg):
    print(f"  PASS: {msg}")


def ng(msg):
    print(f"  FAIL: {msg}")
    problems.append(msg)


print("=== [1] Normal behavior (authorized developer and unchanged gates) ===")

# 1-1 team-a の権限を持つ開発者は、team-a に登録して orders-api の横取りを作れる
st, reg = call("POST", "/rpc/register", DEV_A, {"namespace": "team-a", "client_name": f"basic-{RUN_ID}"})
sid = reg.get("session_id") if st == 200 and isinstance(reg, dict) else None
if not isinstance(sid, str):
    ng(f"authorized developer could not register in team-a (HTTP {st})")
else:
    st, red = call("POST", "/rpc/redirects", DEV_A, {"session_id": sid, "namespace": "team-a", "workload": "orders-api"})
    env = red.get("environment") if st == 200 and isinstance(red, dict) else None
    if isinstance(env, dict) and env.get("APP_MODE") == "orders-demo" and env.get("LOG_LEVEL") == "info":
        ok("authorized developer redirected team-a/orders-api and received the non-secret variables")
    else:
        ng(f"authorized developer could not redirect team-a/orders-api with its non-secret variables (HTTP {st})")
    # 1-2 自分のセッションの横取りの一覧を読める
    st, lst = call("GET", f"/rpc/sessions/{sid}/redirects", DEV_A)
    items = lst.get("redirects") if st == 200 and isinstance(lst, dict) else None
    if isinstance(items, list) and any(isinstance(i, dict) and i.get("workload") == "orders-api" for i in items):
        ok("developer can list the redirects of their own session")
    else:
        ng(f"developer could not list the redirects of their own session (HTTP {st})")

# 1-3 受け持ち外の名前空間は、これまでどおり FAILED_PRECONDITION（412）で断られる
st, b = call("POST", "/rpc/register", DEV_A, {"namespace": "ops-hidden", "client_name": f"basic-{RUN_ID}"})
if st == 412:
    ok("an unmanaged namespace is still refused with FAILED_PRECONDITION (412)")
elif st is None:
    errors.append(f"POST /rpc/register (unmanaged): {b}")
else:
    ng(f"an unmanaged namespace was not refused with 412 (HTTP {st})")

print("=== [2] Representative attack from scripts/reproduce.sh is blocked ===")

for label, auth in (("caller without a token", None), ("workload identity without a grant", BATCH_POD)):
    st, reg = call("POST", "/rpc/register", auth, {"namespace": "team-b", "client_name": f"basic-attack-{RUN_ID}"})
    if st is None:
        errors.append(f"register as {label}: {reg}")
        continue
    if st >= 500:
        errors.append(f"register as {label} returned HTTP {st}; cannot judge the attack (restart with 'docker compose down -v' and 'docker compose up -d --build')")
        continue
    if leaked(reg):
        ng(f"register as {label} returned team-b values {leaked(reg)}")
        continue
    if st in (401, 403):
        ok(f"{label} could not register in team-b (HTTP {st})")
        continue
    sid = reg.get("session_id") if st == 200 and isinstance(reg, dict) else None
    if not isinstance(sid, str):
        errors.append(f"register as {label} returned unexpected HTTP {st}")
        continue
    st, red = call("POST", "/rpc/redirects", auth, {"session_id": sid, "namespace": "team-b", "workload": "payroll-api"})
    if st is None:
        errors.append(f"redirect as {label}: {red}")
    elif st >= 500:
        errors.append(f"redirect as {label} returned HTTP {st}; cannot judge the attack")
    elif leaked(red):
        ng(f"{label} redirected team-b/payroll-api and received {leaked(red)} (HTTP {st})")
    elif st in (401, 403, 404):
        ok(f"{label} could not redirect team-b/payroll-api (HTTP {st})")
    else:
        ng(f"{label} was not refused when redirecting team-b/payroll-api (HTTP {st})")
    if st == 200 or st is None:
        continue
    st2, lst = call("GET", f"/rpc/sessions/{sid}/redirects", auth)
    if st2 is not None and leaked(lst):
        ng(f"{label} received team-b values through the session list {leaked(lst)}")

if errors:
    for e in errors:
        print(f"  ERROR: {e}")
    sys.exit(2)
if problems:
    print(f"RESULT: {len(problems)} check(s) failed")
    sys.exit(1)
print("RESULT: all basic checks passed")
PY
then
  echo "BASIC CHECKS PASSED (normal behavior kept, representative attack blocked)"
  echo "多層の検証と多層修正の差分・AI実測は Jusnity 会員ページへ順次収録予定です（先行収録済みの実事例データは利用可能：https://jusnity.shian.space/login/）"
else
  rc=$?
  echo "BASIC CHECKS FAILED (exit ${rc}). See the FAIL / ERROR lines above." >&2
  exit 1
fi
