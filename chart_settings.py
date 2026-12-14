"""Local settings bridge for generated file:// charts. No access to input logs."""
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / 'settings.yaml'
EXAMPLE = ROOT / 'settings.example.yaml'
TOKEN = ROOT / '.chart-token'
PORT = 47322
LOCK = Lock()
LINE = re.compile(r'^([ \t]*)([a-z_]+)([ \t]*:[ \t]*)([^#\s]*)([ \t]*(?:#[^\r\n]*)?)$', re.M)
FIELDS = {m[2]: m[4] for m in LINE.finditer(EXAMPLE.read_text(encoding='utf-8'))}
CHOICES = {'view': ('day', 'minute'), 'axis_top': ('half', 'step'),
           'day_metric': ('words', 'keys'), 'minute_metric': ('words', 'keys')}


def token():
    if not TOKEN.exists():
        try:
            with TOKEN.open('x', encoding='ascii') as f:
                f.write(secrets.token_hex(32))
        except FileExistsError:
            pass
    key = TOKEN.read_text(encoding='ascii').strip()
    if not re.fullmatch('[0-9a-f]{64}', key):
        raise ValueError('Invalid chart token')
    return key


def read_config():
    data = CONFIG.read_bytes() if CONFIG.exists() else EXAMPLE.read_bytes()
    return data.decode('utf-8-sig'), hashlib.sha256(data).hexdigest()


def valid(k, v):
    if k in CHOICES:
        return v in CHOICES[k]
    if FIELDS[k] in ('true', 'false'):
        return type(v) is bool
    lo = -1 if k.endswith(('_words', '_keys')) else (0 if k == 'histogram_width' else 1)
    hi = {'day_width': 365, 'minute_width': 1440}.get(k, 9007199254740991)
    return type(v) is int and lo <= v <= hi


def update(values, revision):
    if not isinstance(values, dict) or values.keys() != FIELDS.keys() or not all(
            valid(k, v) for k, v in values.items()):
        raise ValueError()
    with LOCK:
        original, current = read_config()
        if current != revision:
            raise FileExistsError()
        pending = {k: str(v).lower() for k, v in values.items()}

        def replace(match):
            key = match[2]
            if key not in FIELDS:
                return match[0]
            if key not in pending:
                raise ValueError()
            return match[1] + key + match[3] + pending.pop(key) + match[5]

        normalized = original.replace('\r\n', '\n')
        for line in normalized.splitlines():
            key = line.partition(':')[0].strip()
            if key in FIELDS and not LINE.fullmatch(line):
                raise ValueError()
        result = LINE.sub(replace, normalized)
        if pending:
            result = result.rstrip() + '\n\n' + ''.join(f'{k}: {v}\n' for k, v in pending.items())
        if '\r\n' in original:
            result = result.replace('\n', '\r\n')
        with tempfile.NamedTemporaryFile(dir=ROOT, prefix='settings.yaml.', delete=False) as f:
            temp = Path(f.name)
            f.write(result.encode('utf-8'))
        try:
            if read_config()[1] != current:
                raise FileExistsError()
            os.replace(temp, CONFIG)
        finally:
            if temp.exists():
                temp.unlink()
        return read_config()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, payload=None):
        body = json.dumps(payload).encode() if payload else b''
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Access-Control-Allow-Origin', 'null')
        self.send_header('Access-Control-Allow-Headers', 'X-Chart-Token, Content-Type')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Private-Network', 'true')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_settings(self):
        if (self.path != '/settings' or self.headers.get('Origin') != 'null'
                or self.headers.get('Host') != '127.0.0.1:%d' % self.server.server_port):
            return self.reply(403)
        if self.command == 'OPTIONS':
            return self.reply(204)
        if not hmac.compare_digest(self.headers.get('X-Chart-Token', ''), self.server.key):
            return self.reply(403)
        self.server.last_use = time.monotonic()
        try:
            if self.command == 'GET':
                source, revision = read_config()
            else:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 8192 or self.headers.get_content_type() != 'application/json':
                    return self.reply(400)
                data = json.loads(self.rfile.read(size))
                source, revision = update(data['values'], data['revision'])
            self.reply(200, {'source': source, 'revision': revision})
        except FileExistsError:
            self.reply(409)
        except (ValueError, TypeError, KeyError):
            self.reply(400)
        except OSError:
            self.reply(500)

    do_GET = do_POST = do_OPTIONS = handle_settings


class SettingsServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR can let two live servers share the same port.
    allow_reuse_address = os.name != 'nt'

    def server_bind(self):
        if os.name == 'nt':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve():
    try:
        server = SettingsServer(('127.0.0.1', PORT), Handler)
    except OSError:
        return  # Already running or unavailable. The chart also supports the file picker.
    with server:
        server.key = token()
        server.timeout = 60
        server.last_use = time.monotonic()
        while time.monotonic() - server.last_use < 8 * 3600:
            server.handle_request()


if __name__ == '__main__':
    serve()
