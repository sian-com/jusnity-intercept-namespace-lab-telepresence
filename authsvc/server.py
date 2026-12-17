"""模擬の身元確認サービス（教材用・架空データのみ）。

クラスタの API サーバーが持つ「トークンの確認（TokenReview に相当）」と
「操作の権限の確認（SubjectAccessReview に相当）」だけを、最小の形でまねる。

- 0.0.0.0:9000（compose の内部ネットワークだけで届く）
    GET  /healthz
    POST /review/token   {"spec": {"token": "..."}}
    POST /review/access  {"spec": {"user": "...", "groups": [...],
                                    "resourceAttributes": {"namespace", "verb", "resource", "subresource"}}}
- 127.0.0.1:9001（コンテナの中からだけ届く管理用。教材の採点・検証用に、架空の身元を足す・失効させるのに使う）
    POST /admin/identities  {"token", "username", "groups", "grants": [...]}
    POST /admin/revoke      {"token"}
"""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA_FILE = os.environ.get("IDENTITY_FILE", "/app/data/identities.json")
MAX_BODY = 16 * 1024

_lock = threading.Lock()
TOKENS: dict[str, dict] = {}  # token -> {"username", "groups", "revoked"}
GRANTS: dict[str, list[dict]] = {}  # username -> [{"namespace", "verb", "resource", "subresource"}]


def _add_identity(item: dict) -> None:
    token = str(item["token"])
    username = str(item["username"])
    groups = [str(g) for g in item.get("groups", [])]
    TOKENS[token] = {"username": username, "groups": groups, "revoked": bool(item.get("revoked", False))}
    if "grants" in item:
        GRANTS[username] = [
            {
                "namespace": str(g.get("namespace", "")),
                "verb": str(g.get("verb", "")),
                "resource": str(g.get("resource", "")),
                "subresource": str(g.get("subresource", "")),
            }
            for g in item["grants"]
        ]


def load_seed() -> None:
    with open(DATA_FILE, encoding="utf-8") as f:
        seed = json.load(f)
    with _lock:
        for item in seed["identities"]:
            _add_identity(item)


def review_token(token: str) -> dict:
    with _lock:
        ident = TOKENS.get(token)
        if not token or ident is None or ident["revoked"]:
            return {"authenticated": False, "error": "token is not valid"}
        return {"authenticated": True, "user": {"username": ident["username"], "groups": list(ident["groups"])}}


def review_access(user: str, attrs: dict) -> dict:
    with _lock:
        grants = list(GRANTS.get(user, []))
    for g in grants:
        if (
            g["namespace"] == attrs.get("namespace")
            and g["verb"] == attrs.get("verb")
            and g["resource"] == attrs.get("resource")
            and g["subresource"] == (attrs.get("subresource") or "")
        ):
            return {"allowed": True}
    return {"allowed": False, "reason": "no matching grant"}


class Handler(BaseHTTPRequestHandler):
    server_version = "lab-authsvc"
    sys_version = ""
    admin = False

    def log_message(self, fmt, *args):  # noqa: D401 - 標準のアクセスログは出さない（トークンを書かない）
        return

    def _send(self, status: int, obj: dict) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict | None:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if n <= 0 or n > MAX_BODY:
            return None
        try:
            obj = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return obj if isinstance(obj, dict) else None

    def do_GET(self):
        if self.path == "/healthz":
            self._send(200, {"ok": True, "service": "lab-authsvc"})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        body = self._body()
        if body is None:
            self._send(400, {"error": "invalid json body"})
            return
        if self.admin:
            self._admin(body)
            return
        spec = body.get("spec") if isinstance(body.get("spec"), dict) else {}
        if self.path == "/review/token":
            self._send(200, {"status": review_token(str(spec.get("token") or ""))})
            return
        if self.path == "/review/access":
            attrs = spec.get("resourceAttributes") if isinstance(spec.get("resourceAttributes"), dict) else {}
            self._send(200, {"status": review_access(str(spec.get("user") or ""), attrs)})
            return
        self._send(404, {"error": "not found"})

    def _admin(self, body: dict) -> None:
        if self.path == "/admin/identities":
            if not body.get("token") or not body.get("username"):
                self._send(400, {"error": "token and username are required"})
                return
            with _lock:
                _add_identity(body)
            self._send(200, {"ok": True})
            return
        if self.path == "/admin/revoke":
            with _lock:
                ident = TOKENS.get(str(body.get("token") or ""))
                if ident is None:
                    self._send(404, {"error": "unknown token"})
                    return
                ident["revoked"] = True
            self._send(200, {"ok": True})
            return
        self._send(404, {"error": "not found"})


class AdminHandler(Handler):
    admin = True


def main() -> None:
    load_seed()
    admin = ThreadingHTTPServer(("127.0.0.1", 9001), AdminHandler)
    threading.Thread(target=admin.serve_forever, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 9000), Handler).serve_forever()


if __name__ == "__main__":
    main()
