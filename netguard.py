"""HTTPS CONNECT proxy for scan browsers. Pin every connection to a public IP."""

import ipaddress
import select
import socket
import socketserver
import threading
from urllib.parse import urlsplit


def public_socket(host, port):
    for family, kind, proto, _, address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(address[0])
        if not ip.is_global or ip.is_multicast or getattr(ip, "ipv4_mapped", None):
            raise ValueError("Public storefront addresses only")
        sock = socket.socket(family, kind, proto)
        sock.settimeout(10)
        try:
            sock.connect(address)
            return sock
        except OSError:
            sock.close()
    raise OSError("Could not connect to storefront")


class Tunnel(socketserver.StreamRequestHandler):
    timeout = 15

    def handle(self):
        try:
            verb, target, _ = self.rfile.readline(8192).decode().split()
            headers = 0
            while True:
                row = self.rfile.readline(8192)
                headers += len(row)
                if headers > 32768:
                    raise ValueError("Header limit")
                if row in (b"\r\n", b""):
                    break
            url = urlsplit("//" + target)
            if verb != "CONNECT" or url.port != 443:
                raise ValueError("HTTPS required")
            with public_socket(url.hostname, 443) as remote:
                self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                while True:
                    ready, _, _ = select.select([self.connection, remote], [], [], 25)
                    if not ready:
                        return
                    for src in ready:
                        data = src.recv(65536)
                        if not data:
                            return
                        (remote if src is self.connection else self.connection).sendall(data)
        except (OSError, ValueError, TypeError):
            return


def start_proxy():
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Tunnel)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]
