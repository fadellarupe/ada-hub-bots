import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeServer:
    """Servidor HTTP de prueba: routes = {(metodo, ruta): funcion(body, headers, path) -> (codigo, dict)}."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                try:
                    body = json.loads(raw) if raw else None
                except ValueError:
                    body = raw.decode()   # formularios (OAuth) no son JSON
                outer.calls.append((self.command, self.path, body, dict(self.headers)))
                key = (self.command, self.path.split("?")[0])
                fn = outer.routes.get(key) or next((f for (m, p), f in outer.routes.items()
                                                    if m == self.command and p.endswith("*") and self.path.startswith(p[:-1])), None)
                code, out = fn(body, self.headers, self.path) if fn else (404, {"error": "no route"})
                data = json.dumps(out).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_DELETE = _do

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


class Mem:
    """Destino en memoria para probar los canales sin red."""

    def __init__(self):
        self.ops, self.n = {}, 0

    def add(self, op, chat=""):
        self.n += 1
        self.ops[str(self.n)] = op
        return str(self.n)

    def delete(self, i, chat=""):
        del self.ops[i]

    def summary(self, chat=""):
        return f"{len(self.ops)} ops"
