import json
import os
import platform
import socket
import threading
import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from flask import request, Response, jsonify
from werkzeug.serving import make_server

# Import the existing Engine singletons without modifying nvidia_rp_cleaner.py
from nvidia_rp_cleaner import (
    app,
    engine,
    set_http_session,
    TermColors,
    NVIDIA_BASE_URL,
)

DEFAULT_HTTP_PORT = int(os.environ.get("SERVER_HTTP_PORT", 5000))
LOCALHOST_BIND = "127.0.0.1"


class ServerRuntimeState:
    """
    Holds live local server state and NVIDIA upstream connectivity diagnostics
    so cli.py can inspect and control the localhost-only HTTP server.
    """
    def __init__(self):
        self.lock = threading.RLock()
        self.is_running = False
        self.http_port = DEFAULT_HTTP_PORT
        self.bind_host = LOCALHOST_BIND
        self.platform_name = "Unknown"
        self.internet_online = False
        self.nvidia_reachable = False
        self.last_net_check = 0.0
        self.last_net_error = None
        self.http_server = None
        self.ipv6_http_server = None
        self.server_thread = None


server_state = ServerRuntimeState()


def detect_platform_environment():
    """
    Detects whether the script is running inside Android Termux, Linux,
    Windows, or macOS so logs adapt dynamically.
    """
    prefix = os.environ.get("PREFIX", "")
    if "com.termux" in prefix or os.path.exists("/data/data/com.termux"):
        return "Android (Termux)"
    sys_name = platform.system()
    if sys_name == "Windows":
        return "Windows"
    if sys_name == "Darwin":
        return "macOS"
    if sys_name == "Linux":
        return "Linux"
    return sys_name or "Unknown OS"


def check_nvidia_and_internet_connectivity(timeout=5.0):
    """
    Verifies whether the device has an active network connection and can reach
    NVIDIA's API endpoint (`integrate.api.nvidia.com`) without crashing.
    """
    try:
        nvidia_host = "integrate.api.nvidia.com"
        resolved_ip = socket.gethostbyname(nvidia_host)
    except OSError as dns_err:
        msg = (
            "No Internet / DNS Resolution Failed: Unable to resolve 'integrate.api.nvidia.com'. "
            "Please check that your Wi-Fi or mobile data is turned on."
        )
        with server_state.lock:
            server_state.internet_online = False
            server_state.nvidia_reachable = False
            server_state.last_net_check = time.time()
            server_state.last_net_error = msg
        return {
            "ok": False,
            "nvidia_reachable": False,
            "message": msg,
            "detail": str(dns_err)
        }

    try:
        resp = requests.get(
            f"{NVIDIA_BASE_URL}/models",
            timeout=timeout
        )
        reachable = resp.status_code in [200, 401, 403, 404]
        with server_state.lock:
            server_state.internet_online = True
            server_state.nvidia_reachable = reachable
            server_state.last_net_check = time.time()
            server_state.last_net_error = None if reachable else f"HTTP {resp.status_code}"

        return {
            "ok": reachable,
            "resolved_nvidia_ip": resolved_ip,
            "nvidia_reachable": reachable,
            "message": "Connected to network and NVIDIA NIM API is reachable."
        }
    except requests.exceptions.RequestException as req_err:
        msg = (
            "Network Unreachable: Cannot connect to NVIDIA server (https://integrate.api.nvidia.com). "
            "Check your internet connection, firewall, or VPN."
        )
        with server_state.lock:
            server_state.internet_online = False
            server_state.nvidia_reachable = False
            server_state.last_net_check = time.time()
            server_state.last_net_error = msg
        return {
            "ok": False,
            "nvidia_reachable": False,
            "message": msg,
            "detail": str(req_err)
        }


class ResilientNvidiaSession:
    """
    Wraps `requests.Session` with high-concurrency connection pooling, TCP keep-alive,
    and graceful offline/DNS failure interception.
    """
    def __init__(self, pool_connections=100, pool_maxsize=100):
        self._session = requests.Session()
        retry_strategy = Retry(
            total=2,
            connect=1,
            read=1,
            backoff_factor=0.6,
            status_forcelist=[429, 502, 503, 504],
            allowed_methods=["GET", "POST"]
        )
        adapter = HTTPAdapter(
            pool_connections=pool_connections,
            pool_maxsize=pool_maxsize,
            max_retries=retry_strategy
        )
        self._session.mount("https://", adapter)
        self._session.mount("http://", adapter)

    def _build_offline_response(self, friendly_message):
        c = TermColors
        now_str = time.strftime("%H:%M:%S")
        print(
            f"{c.DIM}[{now_str}]{c.RESET} {c.BOLD}{c.RED}⚠️ NETWORK OFFLINE:{c.RESET} "
            f"{c.YELLOW}{friendly_message}{c.RESET}",
            flush=True
        )
        synthetic = requests.Response()
        synthetic.status_code = 503
        synthetic.encoding = "utf-8"
        synthetic.headers["Content-Type"] = "application/json; charset=utf-8"
        payload = {
            "error": {
                "message": friendly_message,
                "type": "network_unavailable",
                "code": "wifi_or_nvidia_unreachable"
            }
        }
        synthetic._content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return synthetic

    def post(self, url, *args, **kwargs):
        try:
            return self._session.post(url, *args, **kwargs)
        except requests.exceptions.ConnectionError:
            return self._build_offline_response(
                "Device is not connected to Wi-Fi/Internet or cannot reach NVIDIA servers (integrate.api.nvidia.com). "
                "Please reconnect to Wi-Fi and try again."
            )
        except requests.exceptions.Timeout:
            return self._build_offline_response(
                "Connection to NVIDIA server timed out. Your internet connection may be unstable or NVIDIA NIM is overloaded."
            )
        except requests.exceptions.RequestException as e:
            return self._build_offline_response(
                f"Network error while communicating with NVIDIA server: {str(e)}"
            )

    def get(self, url, *args, **kwargs):
        try:
            return self._session.get(url, *args, **kwargs)
        except requests.exceptions.RequestException as e:
            return self._build_offline_response(
                f"Unable to reach NVIDIA server: {str(e)}"
            )

    def __getattr__(self, name):
        return getattr(self._session, name)


_middleware_attached = False


def _apply_universal_cors_headers(response):
    """
    Applies WhatWG Fetch & Chrome Private Network Access (CORS-RFC1918) compliant headers.
    Crucially avoids combining `Access-Control-Allow-Origin: *` with
    `Access-Control-Allow-Credentials: true`, which causes Chrome/Edge/Brave on
    Android & Windows to abort `fetch('http://localhost:5000/...')` with `Failed to fetch`.
    """
    origin = request.headers.get("Origin")
    if origin:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Vary"] = "Origin"
    else:
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers.pop("Access-Control-Allow-Credentials", None)

    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"

    req_headers = request.headers.get("Access-Control-Request-Headers")
    if req_headers:
        response.headers["Access-Control-Allow-Headers"] = req_headers
    else:
        response.headers["Access-Control-Allow-Headers"] = (
            "Content-Type, Authorization, X-Requested-With, Accept, Origin, "
            "X-Thinking, X-Enable-Thinking, X-Model-Override, X-RP-Mode, OpenAI-Beta, HTTP-Referer, X-Title"
        )

    # Required by Chrome / Edge / Brave for HTTPS websites calling http://127.0.0.1 or http://localhost
    response.headers["Access-Control-Allow-Private-Network"] = "true"
    response.headers["Access-Control-Max-Age"] = "86400"
    return response


def attach_server_middleware_and_routes():
    """
    Attaches Private Network Access (CORS-RFC1918) headers for localhost browsers,
    pre-request internet guard, and `/v1/engine/network` onto the imported Flask `app`
    without modifying `nvidia_rp_cleaner.py`.
    """
    global _middleware_attached
    if _middleware_attached:
        return

    app.url_map.strict_slashes = False

    @app.before_request
    def network_guard_and_preflight():
        # Handle CORS + Private Network preflight immediately with exact Origin reflection
        if request.method == "OPTIONS":
            resp = Response(status=204)
            return _apply_universal_cors_headers(resp)

        # Pre-flight check on chat completions if internet is completely down
        if request.path.endswith("/chat/completions") and request.method == "POST":
            try:
                socket.gethostbyname("integrate.api.nvidia.com")
                with server_state.lock:
                    server_state.internet_online = True
            except OSError:
                with server_state.lock:
                    server_state.internet_online = False
                    server_state.nvidia_reachable = False
                c = TermColors
                now_str = time.strftime("%H:%M:%S")
                print(
                    f"{c.DIM}[{now_str}]{c.RESET} {c.BOLD}{c.RED}❌ NO INTERNET / WI-FI DISCONNECTED:{c.RESET} "
                    f"{c.YELLOW}Cannot reach NVIDIA server (integrate.api.nvidia.com).{c.RESET}",
                    flush=True
                )
                err_resp = jsonify({
                    "error": {
                        "message": (
                            "No Internet Connection: Your device is offline or not connected to Wi-Fi, "
                            "so the server cannot reach NVIDIA's API (integrate.api.nvidia.com). "
                            "Please check your Wi-Fi / mobile data connection and try again."
                        ),
                        "type": "network_offline_error",
                        "code": "nvidia_unreachable"
                    }
                })
                err_resp.status_code = 503
                return _apply_universal_cors_headers(err_resp)

    @app.after_request
    def add_local_cors_and_private_network_headers(response):
        # Preserve valid Origin reflection instead of overwriting with "*"
        return _apply_universal_cors_headers(response)

    @app.route("/v1/engine/network", methods=["GET"])
    def engine_network_diagnostics():
        """REST endpoint for cli.py to inspect localhost URLs and NVIDIA reachability."""
        refresh = request.args.get("refresh", "false").lower() in ["1", "true", "yes"]
        if refresh or (time.time() - server_state.last_net_check > 30):
            check_nvidia_and_internet_connectivity(timeout=3.0)

        with server_state.lock:
            return jsonify({
                "status": "running" if server_state.is_running else "idle",
                "platform": server_state.platform_name,
                "http_port": server_state.http_port,
                "localhost_http_url": f"http://127.0.0.1:{server_state.http_port}/v1/chat/completions",
                "localhost_url": f"http://localhost:{server_state.http_port}/v1/chat/completions",
                "internet_online": server_state.internet_online,
                "nvidia_reachable": server_state.nvidia_reachable,
                "last_network_error": server_state.last_net_error,
            })

    _middleware_attached = True


def _start_optional_ipv6_loopback_listener(port):
    """
    On Windows 11 and Android, `localhost` often resolves to IPv6 `::1` first.
    If Werkzeug only listens on IPv4 `127.0.0.1`, `fetch('http://localhost:5000')` fails!
    This spins up an auxiliary `::1` listener so both `localhost` (IPv6) and `127.0.0.1` (IPv4) work.
    """
    if not getattr(socket, "has_ipv6", False):
        return None
    try:
        srv_v6 = make_server("::1", port, app, threaded=True)
        t_v6 = threading.Thread(
            target=srv_v6.serve_forever,
            name=f"IPv6Loopback_{port}",
            daemon=True
        )
        t_v6.start()
        return srv_v6
    except Exception:
        return None


def start_plain_http_engine_listener(http_port, host=LOCALHOST_BIND):
    """
    Runs the full Flask `app` on plain `http://127.0.0.1:5000` (loopback only)
    plus an auxiliary IPv6 `[::1]:5000` loopback listener.
      - Modern browsers treat `http://127.0.0.1:5000` and `http://localhost:5000` as a
        natively trusted W3C Secure Context, so HTTPS sites like JanitorAI, Chub,
        SillyTavern, and VS Code extensions can call the local API directly.
      - Binding to loopback only keeps the server off the LAN.
    """
    try:
        srv = make_server(host, http_port, app, threaded=True)
        t = threading.Thread(target=srv.serve_forever, name="PlainHTTPEngineThread", daemon=True)
        t.start()
        v6_srv = _start_optional_ipv6_loopback_listener(http_port)
        with server_state.lock:
            server_state.ipv6_http_server = v6_srv
        return srv, t
    except OSError:
        return None, None


def configure_engine_networking(pool_connections=100, pool_maxsize=100):
    """
    Replaces `nvidia_rp_cleaner.py`'s default HTTP session with our high-concurrency,
    offline-safe `ResilientNvidiaSession` and attaches localhost middleware.
    """
    resilient_session = ResilientNvidiaSession(
        pool_connections=pool_connections,
        pool_maxsize=pool_maxsize
    )
    set_http_session(resilient_session)
    attach_server_middleware_and_routes()


def get_network_status(refresh=True):
    """
    Programmatic helper for `cli.py` to query OS platform, localhost HTTP URLs,
    and live NVIDIA server connectivity.
    """
    if refresh:
        check_nvidia_and_internet_connectivity(timeout=3.5)
    with server_state.lock:
        return {
            "is_running": server_state.is_running,
            "platform": server_state.platform_name,
            "http_port": server_state.http_port,
            "localhost_http_endpoint": f"http://127.0.0.1:{server_state.http_port}/v1/chat/completions",
            "localhost_endpoint": f"http://localhost:{server_state.http_port}/v1/chat/completions",
            "internet_online": server_state.internet_online,
            "nvidia_reachable": server_state.nvidia_reachable,
            "last_error": server_state.last_net_error,
        }


def print_server_banner():
    """
    Prints the localhost-only HTTP boot banner summarizing:
      - Active platform (Windows / Linux / macOS / Termux)
      - HTTP Port 5000 (loopback only — localhost & 127.0.0.1)
      - NVIDIA NIM API reachability
      - Any last network error
    Uses ANSI colors from `TermColors` to stay consistent with the rest of the engine logs.
    """
    c = TermColors
    now_str = time.strftime("%H:%M:%S")

    with server_state.lock:
        platform_name = server_state.platform_name or "Unknown"
        http_port = server_state.http_port
        internet_online = server_state.internet_online
        nvidia_reachable = server_state.nvidia_reachable
        last_error = server_state.last_net_error

    print(f"\n{c.DIM}[{now_str}]{c.RESET} {c.BOLD}{c.GREEN}==============================================================={c.RESET}")
    print(f"{c.BOLD}{c.GREEN}  NVIDIAFKU Local Engine — Server Banner{c.RESET}")
    print(f"{c.BOLD}{c.GREEN}==============================================================={c.RESET}")

    # Platform
    print(f"  {c.BOLD}{c.CYAN}Platform          :{c.RESET} {c.BOLD}{platform_name}{c.RESET}")

    # HTTP (Port 5000) — localhost only
    print(f"  {c.BOLD}{c.CYAN}HTTP  (Port {http_port})  :{c.RESET} {c.GREEN}http://localhost:{http_port}/v1{c.RESET}")
    print(f"  {c.BOLD}{c.CYAN}                    :{c.RESET} {c.GREEN}http://127.0.0.1:{http_port}/v1{c.RESET}")

    # NVIDIA upstream reachability
    if internet_online and nvidia_reachable:
        nvidia_status = f"{c.GREEN}ONLINE — NVIDIA NIM API reachable{c.RESET}"
    elif internet_online and not nvidia_reachable:
        nvidia_status = f"{c.YELLOW}Online but NVIDIA NIM returned non-OK status{c.RESET}"
    else:
        nvidia_status = f"{c.RED}OFFLINE — No internet / Wi-Fi disconnected{c.RESET}"
    print(f"  {c.BOLD}{c.CYAN}NVIDIA NIM Status :{c.RESET} {nvidia_status}")

    # Last network error (if any)
    if last_error:
        print(f"  {c.BOLD}{c.RED}Last Net Error    :{c.RESET} {c.YELLOW}{last_error}{c.RESET}")

    print(f"{c.BOLD}{c.GREEN}==============================================================={c.RESET}")
    print(f"{c.DIM}  Tip: JanitorAI / SillyTavern / VS Code — use http://localhost:{http_port}/v1{c.RESET}")
    print(f"{c.BOLD}{c.GREEN}==============================================================={c.RESET}\n", flush=True)


def start_server(
    host=LOCALHOST_BIND,
    port=DEFAULT_HTTP_PORT,
    background=False,
    use_flask_run=False,
):
    """
    Launches the localhost-only HTTP server on `http://localhost:5000/v1`
    (and `http://127.0.0.1:5000/v1`). Binds exclusively to loopback (127.0.0.1 + ::1)
    so no other device on the LAN can connect.
    """
    with server_state.lock:
        if server_state.is_running:
            return get_network_status(refresh=False)

        server_state.platform_name = detect_platform_environment()
        server_state.http_port = int(port)
        server_state.bind_host = host

    # 1. Configure engine's HTTP session & attach middleware
    configure_engine_networking()

    # 2. Check NVIDIA upstream connectivity
    check_nvidia_and_internet_connectivity(timeout=4.0)

    # 3. Print status & diagnostics banner
    print_server_banner()

    # 4. Optional direct `app.run` fallback
    if use_flask_run and not background:
        with server_state.lock:
            server_state.is_running = True
        try:
            app.run(host=host, port=port, threaded=True, use_reloader=False)
        finally:
            with server_state.lock:
                server_state.is_running = False
        return get_network_status(refresh=False)

    # 5. Create loopback HTTP server (IPv4 127.0.0.1 + auxiliary IPv6 ::1)
    wsgi_srv = make_server(host, port, app, threaded=True)
    v6_srv = _start_optional_ipv6_loopback_listener(port)

    with server_state.lock:
        server_state.http_server = wsgi_srv
        server_state.ipv6_http_server = v6_srv
        server_state.is_running = True

    if background:
        t = threading.Thread(target=wsgi_srv.serve_forever, name="NVIDIANIMHTTPServer", daemon=True)
        t.start()
        with server_state.lock:
            server_state.server_thread = t
        return get_network_status(refresh=False)
    else:
        try:
            wsgi_srv.serve_forever()
        except KeyboardInterrupt:
            stop_server()
        return get_network_status(refresh=False)


def stop_server():
    """Gracefully shuts down the localhost HTTP server listeners."""
    with server_state.lock:
        for srv_attr in ("http_server", "ipv6_http_server"):
            srv_obj = getattr(server_state, srv_attr, None)
            if srv_obj:
                try:
                    srv_obj.shutdown()
                except Exception:
                    pass
                setattr(server_state, srv_attr, None)

        server_state.is_running = False
    return {"status": "stopped"}
