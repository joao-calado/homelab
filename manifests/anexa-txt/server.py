#!/usr/bin/env python3
"""anexa-txt: aplicação mínima para testar PVC no K3s.

Lista o pod e o nó que responderam, permite enviar arquivos .txt e
criar um arquivo de teste em /data para comprovar a persistência.
"""

from __future__ import annotations

import html
import os
import re
import tempfile
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
POD_NAME = os.environ.get("POD_NAME", "local")
NODE_NAME = os.environ.get("NODE_NAME", "local")
MAX_FILE_BYTES = int(os.environ.get("MAX_FILE_BYTES", str(1024 * 1024)))
MAX_BODY_BYTES = int(os.environ.get("MAX_BODY_BYTES", str(5 * 1024 * 1024)))
PORT = int(os.environ.get("PORT", "8080"))


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def sanitize_txt_name(raw: str) -> str | None:
    """Retorna um nome de arquivo .txt seguro ou None."""
    if not isinstance(raw, str):
        return None
    name = raw.replace("\\", "/").split("/")[-1].strip()
    if not name or name in {".", ".."} or "\x00" in name:
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        return None
    if not name.lower().endswith(".txt"):
        return None
    if len(name.encode("utf-8")) > 200:
        return None
    return name


def format_size(size: int) -> str:
    if size < 1024:
        return f"{size} bytes"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size / (1024 * 1024):.1f} MiB"


def list_files() -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    try:
        entries = list(os.scandir(DATA_DIR))
    except OSError:
        return items
    for entry in entries:
        if not entry.is_file() or not entry.name.lower().endswith(".txt"):
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        items.append({"name": entry.name, "size": stat.st_size, "mtime": stat.st_mtime})
    items.sort(key=lambda item: str(item["name"]).lower())
    return items


def write_file_atomic(name: str, data: bytes) -> None:
    fd, tmp_path = tempfile.mkstemp(prefix=".upload-", suffix=".tmp", dir=DATA_DIR)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, DATA_DIR / name)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def parse_content_disposition(value: str) -> dict[str, str]:
    params: dict[str, str] = {}
    for match in re.finditer(r';\s*([A-Za-z0-9_-]+)\s*=\s*(?:"((?:\\.|[^"])*)"|([^;\s]*))', value):
        key = match.group(1).lower()
        if match.group(2) is not None:
            params[key] = match.group(2).replace('\\"', '"')
        else:
            params[key] = match.group(3)
    return params


def extract_uploaded_file(content_type: str | None, body: bytes) -> tuple[str | None, bytes | None]:
    if not content_type or not content_type.lower().startswith("multipart/form-data"):
        return None, None
    boundary_match = re.search(r'boundary\s*=\s*(?:"([^"]+)"|([^;\s]+))', content_type, re.IGNORECASE)
    if not boundary_match:
        return None, None
    boundary = (boundary_match.group(1) or boundary_match.group(2)).encode("latin-1")
    for chunk in body.split(b"--" + boundary)[1:]:
        if chunk.startswith(b"--"):
            break
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        elif chunk.startswith(b"\n"):
            chunk = chunk[1:]
        header_end = chunk.find(b"\r\n\r\n")
        separator_len = 4
        if header_end == -1:
            header_end = chunk.find(b"\n\n")
            separator_len = 2
        if header_end == -1:
            continue
        raw_headers = chunk[:header_end].decode("utf-8", "replace").splitlines()
        headers: dict[str, str] = {}
        for line in raw_headers:
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        disposition = headers.get("content-disposition", "")
        if not disposition.lower().startswith("form-data"):
            continue
        params = parse_content_disposition(disposition)
        filename = params.get("filename")
        if params.get("name") != "file" or not filename:
            continue
        payload = chunk[header_end + separator_len:]
        if payload.endswith(b"\r\n"):
            payload = payload[:-2]
        elif payload.endswith(b"\n"):
            payload = payload[:-1]
        return filename, payload
    return None, None


def render_page(message: str = "", error: str = "") -> str:
    rows: list[str] = []
    for item in list_files():
        name = str(item["name"])
        href = "/files/" + quote(name, safe="")
        mtime = datetime.fromtimestamp(float(item["mtime"]), timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        rows.append(
            "<tr>"
            f'<td><a href="{html.escape(href, quote=True)}">{html.escape(name)}</a></td>'
            f"<td>{html.escape(format_size(int(item['size'])))}</td>"
            f"<td>{html.escape(mtime)}</td>"
            "</tr>"
        )
    if rows:
        files_html = (
            "<table>"
            "<thead><tr><th>Arquivo</th><th>Tamanho</th><th>Modificado (UTC)</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody>"
            "</table>"
        )
    else:
        files_html = "<p class='muted'>Nenhum arquivo .txt ainda.</p>"

    notices = ""
    if message:
        notices += f"<div class='notice ok'>{html.escape(message)}</div>"
    if error:
        notices += f"<div class='notice err'>{html.escape(error)}</div>"

    pod = html.escape(POD_NAME)
    node = html.escape(NODE_NAME)
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>anexa-txt</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ font-family: system-ui, -apple-system, "Segoe UI", sans-serif; margin: 0; padding: 2rem 1rem; background: #f5f7fa; color: #1f2937; }}
  main {{ max-width: 820px; margin: 0 auto; background: #fff; border: 1px solid #dbe2ea; border-radius: 12px; padding: 1.5rem 2rem; box-shadow: 0 1px 3px rgba(0,0,0,.06); }}
  h1 {{ margin-top: 0; font-size: 1.6rem; }}
  .info {{ background: #eef6ff; border: 1px solid #c7e0ff; border-radius: 8px; padding: .75rem 1rem; margin-bottom: 1rem; }}
  .info p {{ margin: .25rem 0; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }}
  .muted {{ color: #6b7280; }}
  .notice {{ padding: .65rem .9rem; border-radius: 8px; margin-bottom: 1rem; }}
  .notice.ok {{ background: #ecfdf5; border: 1px solid #a7f3d0; color: #065f46; }}
  .notice.err {{ background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; }}
  section {{ margin-top: 1.5rem; }}
  form {{ display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; }}
  button {{ background: #2563eb; color: #fff; border: 0; border-radius: 7px; padding: .55rem .9rem; cursor: pointer; font-size: .95rem; }}
  button:hover {{ background: #1d4ed8; }}
  input[type=file] {{ font-size: .95rem; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: .6rem; font-size: .93rem; }}
  th, td {{ text-align: left; padding: .5rem .6rem; border-bottom: 1px solid #e5e7eb; }}
  th {{ color: #4b5563; font-weight: 600; }}
  a {{ color: #1d4ed8; }}
  .warn {{ margin-top: 1.5rem; font-size: .85rem; color: #92400e; background: #fffbeb; border: 1px solid #fde68a; border-radius: 8px; padding: .7rem .9rem; }}
</style>
</head>
<body>
<main>
  <h1>anexa-txt</h1>
  <div class="info">
    <p>Pod: {pod}</p>
    <p>Nó: {node}</p>
  </div>
  {notices}
  <section>
    <h2>Enviar arquivo .txt</h2>
    <form action="/upload" method="post" enctype="multipart/form-data">
      <input type="file" name="file" accept=".txt,text/plain" required>
      <button type="submit">Enviar</button>
    </form>
  </section>
  <section>
    <h2>Arquivo de teste</h2>
    <form action="/teste" method="post">
      <button type="submit">Criar arquivo de teste deste pod</button>
    </form>
  </section>
  <section>
    <h2>Arquivos em /data</h2>
    {files_html}
  </section>
  <div class="warn">Aplicação de laboratório, sem autenticação. Use apenas na rede local.</div>
</main>
</body>
</html>
"""


class AppHandler(BaseHTTPRequestHandler):
    server_version = "anexa-txt"
    sys_version = ""

    def _add_common_headers(self) -> None:
        self.send_header("X-Pod-Name", POD_NAME)
        self.send_header("X-Node-Name", NODE_NAME)
        self.send_header("Cache-Control", "no-store")

    def _send(
        self,
        status: int | HTTPStatus,
        body: bytes | str = b"",
        content_type: str = "text/plain; charset=utf-8",
    ) -> None:
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._add_common_headers()
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, status: int | HTTPStatus, message: str) -> None:
        self._send(status, message + "\n")

    def _redirect(self, message: str) -> None:
        location = "/?" + urlencode({"msg": message})
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self._add_common_headers()
        self.end_headers()

    def _read_body(self) -> bytes | None:
        length_header = self.headers.get("Content-Length")
        if not length_header:
            self._error(HTTPStatus.LENGTH_REQUIRED, "Content-Length ausente.")
            return None
        try:
            length = int(length_header)
        except ValueError:
            self._error(HTTPStatus.BAD_REQUEST, "Content-Length inválido.")
            return None
        if length < 0:
            self._error(HTTPStatus.BAD_REQUEST, "Content-Length inválido.")
            return None
        if length > MAX_BODY_BYTES:
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Requisição grande demais.")
            return None
        body = self.rfile.read(length)
        if len(body) != length:
            self._error(HTTPStatus.BAD_REQUEST, "Corpo da requisição incompleto.")
            return None
        return body

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/healthz":
            self._send(HTTPStatus.OK, "ok\n")
            return
        if path == "/":
            query = parse_qs(parsed.query)
            message = (query.get("msg") or [""])[0][:300]
            error = (query.get("err") or [""])[0][:300]
            self._send(HTTPStatus.OK, render_page(message, error), "text/html; charset=utf-8")
            return
        if path.startswith("/files/"):
            raw_name = unquote(path[len("/files/"):])
            if "/" in raw_name or "\\" in raw_name:
                self._error(HTTPStatus.BAD_REQUEST, "Nome de arquivo inválido.")
                return
            name = sanitize_txt_name(raw_name)
            if not name:
                self._error(HTTPStatus.BAD_REQUEST, "Use apenas arquivos .txt.")
                return
            file_path = DATA_DIR / name
            try:
                if not file_path.is_file():
                    self._error(HTTPStatus.NOT_FOUND, "Arquivo não encontrado.")
                    return
                data = file_path.read_bytes()
            except OSError:
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Falha ao ler o arquivo.")
                return
            self._send(HTTPStatus.OK, data, "text/plain; charset=utf-8")
            return
        self._error(HTTPStatus.NOT_FOUND, "Rota não encontrada.")

    def do_POST(self) -> None:
        parsed = urlsplit(self.path)
        if parsed.path == "/teste":
            self._handle_test()
            return
        if parsed.path == "/upload":
            self._handle_upload()
            return
        self._error(HTTPStatus.NOT_FOUND, "Rota não encontrada.")

    def _handle_test(self) -> None:
        safe_pod = re.sub(r"[^A-Za-z0-9._-]+", "-", POD_NAME).strip("-") or "pod"
        filename = f"teste-{safe_pod}.txt"
        content = (
            f"Arquivo criado pelo pod {POD_NAME}\n"
            f"Nó: {NODE_NAME}\n"
            f"Data/hora (UTC): {utc_now()}\n"
        ).encode("utf-8")
        try:
            write_file_atomic(filename, content)
        except OSError as exc:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"Falha ao gravar o arquivo: {exc}")
            return
        self._redirect(f"Arquivo de teste criado: {filename}")

    def _handle_upload(self) -> None:
        body = self._read_body()
        if body is None:
            return
        filename, data = extract_uploaded_file(self.headers.get("Content-Type"), body)
        if filename is None or data is None:
            self._error(HTTPStatus.BAD_REQUEST, "Envie um arquivo no campo 'file'.")
            return
        name = sanitize_txt_name(filename)
        if not name:
            self._error(HTTPStatus.BAD_REQUEST, "Apenas arquivos .txt são aceitos.")
            return
        if len(data) > MAX_FILE_BYTES:
            self._error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Arquivo maior que o limite de {MAX_FILE_BYTES} bytes.",
            )
            return
        try:
            write_file_atomic(name, data)
        except OSError as exc:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"Falha ao gravar o arquivo: {exc}")
            return
        self._redirect(f"Arquivo enviado: {name} ({len(data)} bytes)")


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), AppHandler)
    server.daemon_threads = True
    print(
        f"anexa-txt: pod={POD_NAME} node={NODE_NAME} data={DATA_DIR} port={PORT}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
