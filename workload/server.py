"""架空の業務 Pod 役（教材用）。

中継サービスから「横取り（転送の付け替え）」が作られたときに、この Pod のコンテナの環境変数を
中継サービスへ渡す、Pod 側の受け渡し役（エージェント）をまねる。

- 環境変数は、このプロセスの本物の環境（os.environ）ではなく、架空の定義ファイル
  /app/data/env.json から組み立てる。Secret 由来に当たる値は /app/data/ の中の架空のファイル
  （例：/app/data/demo_secret.txt）から読む。
- 0.0.0.0:8080（compose の内部ネットワークだけで届く）
    GET /healthz
    GET /agent/environment  -> {"namespace", "workload", "environment": {...}, "secret_sourced": [...]}
    GET /                   -> 業務の応答（架空）
"""
import json
import os
import re
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROFILE = os.environ.get("POD_PROFILE", "team-a")
NAMESPACE = os.environ.get("POD_NAMESPACE", "team-a")
WORKLOAD = os.environ.get("POD_WORKLOAD", "orders-api")
SEED_DIR = f"/app/seed/{PROFILE}"
DATA_DIR = "/app/data"
SAFE_FILE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def prepare_data() -> None:
    """起動時に、架空のデータを seed から /app/data へ写す（コンテナの中だけで完結する）。"""
    for name in os.listdir(SEED_DIR):
        dst = os.path.join(DATA_DIR, name)
        if not os.path.exists(dst):
            shutil.copyfile(os.path.join(SEED_DIR, name), dst)


def read_secret_file(name: str) -> str:
    # 架空のデータ置き場（/app/data）の中のファイル名だけを受け付ける
    if not SAFE_FILE.match(name) or name.startswith("."):
        return ""
    path = os.path.join(DATA_DIR, name)
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def container_environment() -> tuple[dict, list]:
    with open(os.path.join(DATA_DIR, "env.json"), encoding="utf-8") as f:
        spec = json.load(f)
    env: dict[str, str] = {}
    secret_sourced: list[str] = []
    for item in spec.get("env", []):
        name = str(item.get("name", ""))
        if not name:
            continue
        if "secretFile" in item:
            env[name] = read_secret_file(str(item["secretFile"]))
            secret_sourced.append(name)
        else:
            env[name] = str(item.get("value", ""))
            if item.get("source") == "secret":
                secret_sourced.append(name)
    return env, secret_sourced


class Handler(BaseHTTPRequestHandler):
    server_version = "lab-workload"
    sys_version = ""

    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, obj: dict) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/healthz":
            self._send(200, {"ok": True, "namespace": NAMESPACE, "workload": WORKLOAD})
        elif self.path == "/agent/environment":
            env, secret_sourced = container_environment()
            self._send(200, {"namespace": NAMESPACE, "workload": WORKLOAD, "environment": env, "secret_sourced": secret_sourced})
        elif self.path == "/":
            self._send(200, {"workload": WORKLOAD, "namespace": NAMESPACE, "message": "demo business response"})
        else:
            self._send(404, {"error": "not found"})


def main() -> None:
    prepare_data()
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()


if __name__ == "__main__":
    main()
