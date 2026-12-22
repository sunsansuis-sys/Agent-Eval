"""Windows-only M11 launcher. Bind only the configured Bailian TLS tunnel to WLAN."""
import argparse
from contextlib import closing
import os
import select
import socket
import socketserver
import subprocess
import sys
import threading
from urllib.parse import urlsplit

import httpx
from eval_platform import night_budget
from eval_platform.security import load_env


class Tunnel(socketserver.BaseRequestHandler):
    def handle(self):
        client = self.request
        client.settimeout(20)
        try:
            header = b""
            while not header.endswith(b"\r\n\r\n"):
                part = client.recv(2048)
                if not part or len(header) + len(part) > 8192:
                    return
                header += part
            host = self.server.host
            if header.split(b"\r\n", 1)[0] != f"CONNECT {host}:443 HTTP/1.1".encode():
                client.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as remote:
                remote.settimeout(20)
                # Windows IP_UNICAST_IF expects a network-order interface index.
                remote.setsockopt(socket.IPPROTO_IP, 31, socket.htonl(self.server.interface))
                remote.connect((host, 443))
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                # No TLS termination here. The model SDK validates the original peer.
                while True:
                    readable = select.select([client, remote], [], [], 120)[0]
                    if not readable:
                        return
                    for src in readable:
                        part = src.recv(65536)
                        if not part:
                            return
                        (remote if src is client else client).sendall(part)
        except OSError:
            return


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("interface", type=int)
    parser.add_argument("action", choices=["check", "start", "resume"])
    args, extra = parser.parse_known_args()
    if sys.platform != "win32" or args.interface <= 0:
        parser.error("A Windows WLAN interface index is required")
    load_env()
    base = night_budget.endpoint()
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Tunnel) as server:
        server.daemon_threads = True
        server.host = urlsplit(base).hostname
        server.interface = args.interface
        threading.Thread(target=server.serve_forever, daemon=True).start()
        proxy = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            for _ in range(2):
                with httpx.Client(proxy=proxy, timeout=20, trust_env=False) as client:
                    response = client.get(base + "/models")
                    if response.status_code != 401:
                        raise RuntimeError("Unexpected status from unauthenticated endpoint")
            print("WLAN HTTPS preflight passed", flush=True)
            if args.action == "check":
                return 0
            env = dict(os.environ, HTTPS_PROXY=proxy, NO_PROXY="localhost,127.0.0.1")
            module = "scripts.context_runtime" if args.action == "resume" else "eval_platform.context_campaign"
            return subprocess.call([sys.executable, "-X", "utf8", "-u", "-m",
                                    module, args.action, *extra], env=env)
        finally:
            server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
