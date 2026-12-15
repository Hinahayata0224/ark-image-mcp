"""Static bearer-token authentication for the HTTP transport.

A token may arrive either as ``Authorization: Bearer <token>`` or as a
``?token=<token>`` query parameter. The query form is kept for phone clients
(Chatbox) whose remote-MCP UI only offers a URL field. Keep that URL private and
serve over HTTPS: query strings can leak into proxy logs.
"""

import urllib.parse


class BearerAuthMiddleware:
    """Reject HTTP requests that do not carry an acceptable token.

    Tokens are matched per path: the MCP endpoint needs the main token, while
    the upload page, its PWA assets and the share target also accept the
    narrower upload token (falling back to the main token when no separate one
    is configured).
    """

    # Everything the phone upload page touches; the upload-only token is enough
    # for these because they can only read/write files in the input directory.
    _UPLOAD_PATHS = frozenset({
        "/upload", "/recent", "/share",
        "/manifest.webmanifest", "/icon-192.png", "/icon-512.png", "/sw.js",
    })

    def __init__(self, app, token: str, upload_token: str = "") -> None:
        self.app = app
        self.token = token
        self.upload_token = upload_token

    def _accepted(self, path: str) -> set:
        accepted = {t for t in (self.token,) if t}
        if path.rstrip("/") in self._UPLOAD_PATHS:
            accepted.add(self.upload_token or self.token)
            accepted.discard("")
        return accepted

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        headers = {k.lower(): v for k, v in (scope.get("headers") or [])}
        raw = headers.get(b"authorization", b"")
        supplied = raw.decode("latin-1") if isinstance(raw, (bytes, bytearray)) else str(raw)
        bearer = supplied[7:] if supplied.lower().startswith("bearer ") else ""

        query = scope.get("query_string", b"")
        if isinstance(query, (bytes, bytearray)):
            query = query.decode("latin-1")
        params = urllib.parse.parse_qs(str(query))
        query_tokens = set(params.get("token", []))

        accepted = self._accepted(scope.get("path", ""))
        if bearer and bearer in accepted:
            return await self.app(scope, receive, send)
        if query_tokens & accepted:
            return await self.app(scope, receive, send)

        await send({
            "type": "http.response.start",
            "status": 401,
            "headers": [(b"content-type", b"application/json"),
                        (b"www-authenticate", b"Bearer")],
        })
        await send({"type": "http.response.body",
                    "body": b'{"error":"unauthorized"}'})
