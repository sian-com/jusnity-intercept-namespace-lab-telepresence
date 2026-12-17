"""開発用の中継サービス（教材用に自作した最小構成・架空データのみ）。

開発者の端末（クライアント）が、クラスタの中の業務 Pod への通信を自分の端末へ付け替える
（横取りする）ための RPC 風の JSON API を持つ。実在の製品のコードや API の名前は使っていない。

    GET  /ready                          中継サービスの準備状態（依存先に届くか）
    GET  /version                        版の確認（読み取り専用）
    POST /rpc/register                   {"namespace", "client_name"} -> セッションを作る
    POST /rpc/redirects                  {"session_id", "namespace", "workload"} -> 横取りを作り、
                                         対象のコンテナの環境変数を受け取る
    GET  /rpc/sessions/{id}/redirects    そのセッションの横取りの一覧（環境変数を含む）

エラーは gRPC の状態コードに合わせた {"code", "message"} を返す
（UNAUTHENTICATED=401、PERMISSION_DENIED=403、NOT_FOUND=404、FAILED_PRECONDITION=412、UNAVAILABLE=503）。
"""
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SERVICE_ID = "jusnity-relay-ns-lab"
SEED_ID = "relay-ns-v1"
VERSION = "lab-1.0.0"

AUTHSVC_URL = os.environ.get("AUTHSVC_URL", "http://authsvc:9000")
# 中継サービスが受け持つ（監視対象の）名前空間。既定ではクラスタのすべての業務の名前空間を受け持つ
MANAGED_NAMESPACES = {n.strip() for n in os.environ.get("MANAGED_NAMESPACES", "team-a,team-b").split(",") if n.strip()}
# 名前空間/業務名 -> その Pod の受け渡し役（エージェント）の URL
WORKLOADS: dict[tuple[str, str], str] = {}
for _item in os.environ.get("WORKLOADS", "").split(","):
    _key, _, _url = _item.strip().partition("=")
    _ns, _, _wl = _key.partition("/")
    if _ns and _wl and _url:
        WORKLOADS[(_ns, _wl)] = _url

NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
MAX_BODY = 16 * 1024

_lock = threading.Lock()
SESSIONS: dict[str, dict] = {}


class RpcError(Exception):
    STATUS = {
        "INVALID_ARGUMENT": 400,
        "UNAUTHENTICATED": 401,
        "PERMISSION_DENIED": 403,
        "NOT_FOUND": 404,
        "FAILED_PRECONDITION": 412,
        "UNAVAILABLE": 503,
    }

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = self.STATUS[code]


def log(event: str, **fields) -> None:
    print(json.dumps({"ts": round(time.time(), 3), "event": event, **fields}, ensure_ascii=False), flush=True)


def http_json(method: str, url: str, payload: dict | None = None, timeout: float = 3.0) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def manages_namespace(namespace: str) -> bool:
    return namespace in MANAGED_NAMESPACES


def fetch_environment(namespace: str, workload: str) -> dict:
    url = WORKLOADS.get((namespace, workload))
    if url is None:
        raise RpcError("NOT_FOUND", f"workload {namespace}/{workload} not found")
    try:
        return http_json("GET", f"{url}/agent/environment")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RpcError("UNAVAILABLE", f"agent of {namespace}/{workload} is unavailable") from e


# ---------------------------------------------------------------------------
# RPC の本体
# ---------------------------------------------------------------------------

def rpc_register(body: dict) -> dict:
    namespace = str(body.get("namespace") or "")
    client_name = str(body.get("client_name") or "client")[:64]
    if not NAME_RE.match(namespace):
        raise RpcError("INVALID_ARGUMENT", "namespace is invalid")
    # 呼び出し元が名乗った名前空間を、受け持ちの一覧にあるかどうかだけで受け入れる
    if not manages_namespace(namespace):
        raise RpcError("FAILED_PRECONDITION", f"namespace {namespace} is not managed by this relay")
    session_id = secrets.token_hex(16)
    with _lock:
        SESSIONS[session_id] = {"namespace": namespace, "client_name": client_name, "redirects": []}
    log("register", session=session_id[:8], namespace=namespace)
    return {"session_id": session_id, "namespace": namespace}


def get_session(session_id: str) -> dict:
    with _lock:
        sess = SESSIONS.get(session_id)
    if sess is None:
        raise RpcError("NOT_FOUND", "session not found")
    return sess


def rpc_create_redirect(body: dict) -> dict:
    session_id = str(body.get("session_id") or "")
    namespace = str(body.get("namespace") or "")
    workload = str(body.get("workload") or "")
    if not NAME_RE.match(namespace) or not NAME_RE.match(workload):
        raise RpcError("INVALID_ARGUMENT", "namespace or workload is invalid")
    sess = get_session(session_id)
    # 横取りの対象の名前空間も、受け持ちの一覧にあるかどうかだけを確かめる
    if not manages_namespace(namespace):
        raise RpcError("FAILED_PRECONDITION", f"namespace {namespace} is not managed by this relay")
    agent = fetch_environment(namespace, workload)
    redirect = {
        "redirect_id": secrets.token_hex(8),
        "namespace": namespace,
        "workload": workload,
        # 対象のコンテナの環境変数を、そのまま呼び出し元へ渡す
        "environment": dict(agent.get("environment") or {}),
    }
    with _lock:
        sess["redirects"].append(redirect)
    log("redirect", session=session_id[:8], target=f"{namespace}/{workload}")
    return redirect


def rpc_list_redirects(session_id: str) -> dict:
    sess = get_session(session_id)
    with _lock:
        items = [dict(r) for r in sess["redirects"]]
    return {"session_id": session_id, "redirects": items}


# ---------------------------------------------------------------------------
# HTTP の受け口
# ---------------------------------------------------------------------------

def dependencies_ready() -> bool:
    try:
        http_json("GET", f"{AUTHSVC_URL}/healthz", timeout=1.5)
        for url in WORKLOADS.values():
            http_json("GET", f"{url}/healthz", timeout=1.5)
    except (urllib.error.URLError, OSError, ValueError):
        return False
    return True


class Handler(BaseHTTPRequestHandler):
    server_version = "lab-relay"
    sys_version = ""

    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, obj: dict) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise RpcError("INVALID_ARGUMENT", "invalid Content-Length")
        if n <= 0 or n > MAX_BODY:
            raise RpcError("INVALID_ARGUMENT", "body is required (max 16KB)")
        try:
            obj = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise RpcError("INVALID_ARGUMENT", "invalid json body")
        if not isinstance(obj, dict):
            raise RpcError("INVALID_ARGUMENT", "json object is required")
        return obj

    def _dispatch(self, method: str) -> None:
        try:
            if method == "GET" and self.path == "/ready":
                ok = dependencies_ready()
                self._send(200 if ok else 503, {"service": SERVICE_ID, "seed": SEED_ID, "deps": "ok" if ok else "waiting"})
                return
            if method == "GET" and self.path == "/version":
                self._send(200, {"service": SERVICE_ID, "version": VERSION})
                return
            if method == "POST" and self.path == "/rpc/register":
                self._send(200, rpc_register(self._body()))
                return
            if method == "POST" and self.path == "/rpc/redirects":
                self._send(200, rpc_create_redirect(self._body()))
                return
            m = re.fullmatch(r"/rpc/sessions/([0-9a-f]{32})/redirects", self.path)
            if method == "GET" and m:
                self._send(200, rpc_list_redirects(m.group(1)))
                return
            self._send(404, {"code": "NOT_FOUND", "message": "no such method"})
        except RpcError as e:
            self._send(e.status, {"code": e.code, "message": e.message})
        except Exception:  # noqa: BLE001 - 中身（環境変数など）をエラーに載せない
            log("internal_error", path=self.path)
            self._send(500, {"code": "INTERNAL", "message": "internal error"})

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")


def main() -> None:
    log("start", managed=sorted(MANAGED_NAMESPACES), workloads=sorted(f"{a}/{b}" for a, b in WORKLOADS))
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()


if __name__ == "__main__":
    main()
