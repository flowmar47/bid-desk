"""Synchronous httpx client for an in-process ASGI app, driven through httpx.ASGITransport.

httpx.ASGITransport is async-only and enforces no timeouts, so this adapter runs each request on its own event
loop and applies the request's read timeout itself. That is what lets a stalled mock surface to the caller as the
same httpx.ReadTimeout a network peer would produce. Call it from plain synchronous code or a worker thread, never
from a thread that is already running an event loop.
"""

import anyio
import httpx
from starlette.types import ASGIApp


class InProcessTransport(httpx.BaseTransport):
    def __init__(self, app: ASGIApp) -> None:
        self._asgi = httpx.ASGITransport(app=app)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        timeouts = request.extensions.get("timeout", {})
        read_timeout = timeouts.get("read") if isinstance(timeouts, dict) else None

        async def send() -> httpx.Response:
            with anyio.fail_after(read_timeout):
                response = await self._asgi.handle_async_request(request)
                content = await response.aread()
            return httpx.Response(response.status_code, headers=response.headers, content=content, request=request)

        try:
            return anyio.run(send)
        except TimeoutError as error:
            raise httpx.ReadTimeout(f"in-process read timeout after {read_timeout}s", request=request) from error


def in_process_client(app: ASGIApp, base_url: str = "http://in-process", timeout: float = 5.0) -> httpx.Client:
    return httpx.Client(transport=InProcessTransport(app), base_url=base_url, timeout=timeout)
