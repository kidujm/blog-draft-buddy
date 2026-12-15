import json
import subprocess
import urllib.request

import server
from settings import S, browser

PORT_FILE = server.APP / ".server.json"


def alive(port):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1)
        return True
    except OSError:
        return False


def open_window(port):
    w, h = S["window_size"]
    subprocess.Popen([browser(), f"--app=http://127.0.0.1:{port}/", f"--window-size={w},{h}"])


try:
    port = json.loads(PORT_FILE.read_text())["port"]
except (OSError, ValueError, KeyError):
    port = None

if port and alive(port):
    open_window(port)
else:
    httpd = server.make_server()
    port = httpd.server_address[1]
    PORT_FILE.write_text(json.dumps({"port": port}))
    open_window(port)
    server.run(httpd)
    PORT_FILE.unlink(missing_ok=True)
