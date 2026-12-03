"""Entrypoint for starting the OrcaTalk PC hub server."""

from __future__ import annotations

import socket
import uvicorn


def get_lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            ips.append(ip)
    except Exception:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            addr = info[4][0]
            if addr and not addr.startswith("127.") and addr not in ips:
                ips.append(addr)
    except Exception:
        pass
    return ips


def main() -> None:
    port = 8000
    print("=" * 60)
    print("  OrcaTalk Local LLM Chat Hub Server")
    print("=" * 60)
    print(f"  PC ブラウザ:      http://localhost:{port}")
    lan_ips = get_lan_ips()
    if lan_ips:
        for ip in lan_ips:
            print(f"  Android (LAN):    http://{ip}:{port}")
    else:
        print(f"  Android (LAN):    http://<このPCのIPアドレス>:{port}")
    print("  LLM (llama.cpp):  http://localhost:8080/v1 (設定GUIで変更可)")
    print("=" * 60)
    uvicorn.run("backend.main:app", host="0.0.0.0", port=port, reload=False)


if __name__ == "__main__":
    main()
