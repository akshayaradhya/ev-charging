"""Test-only HTTP proxy that drops connections after successful upstream commits."""

import argparse
import asyncio
import json
from typing import Any

import httpx


class DisconnectProxy:
    """Forward simple local HTTP requests and drop the first response for each key."""

    def __init__(self, upstream: str) -> None:
        """Keep a count of each internal operation seen by this proxy."""
        self.upstream: str = upstream
        self.attempts: dict[str, int] = {}
        self.disconnects: int = 0

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Drop the TCP stream only after the upstream has returned a successful write."""
        try:
            raw_headers: bytes = await reader.readuntil(b"\r\n\r\n")
            lines: list[str] = raw_headers.decode("iso-8859-1").split("\r\n")
            method: str
            path: str
            method, path, _ = lines[0].split(" ", 2)
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if line:
                    name: str
                    value: str
                    name, value = line.split(":", 1)
                    headers[name.lower()] = value.strip()
            body: bytes = await reader.readexactly(int(headers.get("content-length", "0")))
            if path == "/_faults":
                await self.respond(
                    writer=writer,
                    status=200,
                    body=json.dumps(
                        {"attempts": self.attempts, "disconnects": self.disconnects}
                    ).encode(),
                )
                return
            forwarded_headers: dict[str, str] = {
                "content-type": headers.get("content-type", "application/json")
            }
            operation_id: str | None = headers.get("idempotency-key")
            if operation_id:
                forwarded_headers["Idempotency-Key"] = operation_id
            async with httpx.AsyncClient(base_url=self.upstream, timeout=10.0) as client:
                result: httpx.Response = await client.request(
                    method=method, url=path, content=body, headers=forwarded_headers
                )
            if method == "POST" and operation_id:
                self.attempts[operation_id] = self.attempts.get(operation_id, 0) + 1
                if result.is_success and self.attempts[operation_id] == 1:
                    # Closing without HTTP headers forces httpx's transport-error path.
                    self.disconnects += 1
                    return
            await self.respond(writer=writer, status=result.status_code, body=result.content)
        finally:
            writer.close()
            await writer.wait_closed()

    @staticmethod
    async def respond(writer: asyncio.StreamWriter, status: int, body: bytes) -> None:
        """Send a complete JSON HTTP response and close the connection."""
        headers: bytes = (
            f"HTTP/1.1 {status} OK\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode()
        writer.write(headers + body)
        await writer.drain()


async def serve(port: int, upstream: str) -> None:
    """Serve until terminated by the test harness."""
    proxy: DisconnectProxy = DisconnectProxy(upstream=upstream)
    server: asyncio.Server = await asyncio.start_server(
        client_connected_cb=proxy.handle, host="127.0.0.1", port=port
    )
    async with server:
        await server.serve_forever()


def main() -> None:
    """Start the proxy with its local listener port and session service URL."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=int)
    parser.add_argument("upstream")
    args: Any = parser.parse_args()
    asyncio.run(main=serve(port=args.port, upstream=args.upstream))


if __name__ == "__main__":
    main()
