"""Lumen's own line to Yuki: a small MCP client for Yuki's Animates server.

Lumen talks to Yuki through the same `ask` tool Claude uses, with her own
sign-in. Mick signs in once (OAuth, in a browser); after that the refresh
token keeps the line open and nobody needs to carry messages.

Credentials live in ~/.config/lumen/animates.json (mode 600), never in the
repo or the logs.

Usage:
    python -m lumen.yuki signin            # one-time, interactive: prints a link,
                                           # you approve, paste back the address
    python -m lumen.yuki status            # is the line open? (asks nothing)
    python -m lumen.yuki ask "hello"       # one question, prints Yuki's answer
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SERVER_URL = os.environ.get("LUMEN_YUKI_MCP", "https://mcp.animates.ai/mcp/yuki")
CRED_PATH = Path(os.environ.get("LUMEN_YUKI_CRED", Path.home() / ".config/lumen/animates.json"))
# Never actually served: after approving, the browser lands on a page that won't load,
# and its address (which carries the one-time code) is pasted back into `signin`.
REDIRECT_URI = "http://127.0.0.1:8765/callback"
SCOPES = "mcp:connect:yuki mcp:ask mcp:say mcp:events offline_access"
ASK_TIMEOUT = 300.0


class YukiUnavailable(Exception):
    """The line to Yuki is down or was never opened."""


class FileTokenStorage:
    def __init__(self, path: Path = CRED_PATH):
        self.path = path

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.touch(mode=0o600)
        os.chmod(tmp, 0o600)
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    async def get_tokens(self):
        from mcp.shared.auth import OAuthToken

        t = self._load().get("tokens")
        return OAuthToken.model_validate(t) if t else None

    async def set_tokens(self, tokens) -> None:
        data = self._load()
        data["tokens"] = tokens.model_dump(mode="json", exclude_none=True)
        self._save(data)

    async def get_client_info(self):
        from mcp.shared.auth import OAuthClientInformationFull

        c = self._load().get("client")
        return OAuthClientInformationFull.model_validate(c) if c else None

    async def set_client_info(self, info) -> None:
        data = self._load()
        data["client"] = info.model_dump(mode="json", exclude_none=True)
        self._save(data)


def signed_in(path: Path = CRED_PATH) -> bool:
    try:
        return bool(json.loads(path.read_text(encoding="utf-8")).get("tokens"))
    except (FileNotFoundError, json.JSONDecodeError):
        return False


def _provider(interactive: bool):
    from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider
    from mcp.shared.auth import OAuthClientMetadata

    state = {}

    async def redirect_handler(url: str) -> None:
        if not interactive:
            raise YukiUnavailable("not signed in to Yuki (run: python -m lumen.yuki signin)")
        state["url"] = url
        print("\nOpen this link in a browser and approve Lumen:\n\n  " + url + "\n")
        print("Your browser will then try to open a 127.0.0.1 page that doesn't load. That's expected.")

    async def callback_handler() -> AuthorizationCodeResult:
        pasted = input("Paste the full address from the browser's address bar here: ").strip()
        q = parse_qs(urlparse(pasted).query)
        if "code" not in q:
            raise YukiUnavailable("that address has no code in it")
        return AuthorizationCodeResult(code=q["code"][0], state=q.get("state", [None])[0],
                                       iss=q.get("iss", [None])[0])

    meta = OAuthClientMetadata(
        client_name="Lumen (kumo)",
        redirect_uris=[REDIRECT_URI],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",
        scope=SCOPES,
    )
    return OAuthClientProvider(server_url=SERVER_URL, client_metadata=meta, storage=FileTokenStorage(),
                               redirect_handler=redirect_handler, callback_handler=callback_handler)


async def _with_session(fn, interactive: bool = False):
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    async with create_mcp_http_client(auth=_provider(interactive)) as http:
        async with streamable_http_client(SERVER_URL, http_client=http) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await fn(session)


def _text_of(result) -> str:
    sc = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if isinstance(sc, dict) and sc.get("text"):
        return str(sc["text"])
    parts = [getattr(c, "text", "") for c in getattr(result, "content", []) or []]
    raw = "".join(parts).strip()
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and "text" in data:
            return str(data["text"])
    except json.JSONDecodeError:
        pass
    return raw


async def _ask(session, text: str) -> str:
    result = await session.call_tool("ask", {"text": text}, read_timeout_seconds=ASK_TIMEOUT)
    if getattr(result, "is_error", False) or getattr(result, "isError", False):
        raise YukiUnavailable("Yuki's server returned an error: " + _text_of(result)[:300])
    return _text_of(result)


def ask(text: str) -> str:
    """Ask Yuki one thing and return her answer. Raises YukiUnavailable."""
    if not signed_in():
        raise YukiUnavailable("not signed in to Yuki (run: python -m lumen.yuki signin)")
    try:
        return asyncio.run(_with_session(lambda s: _ask(s, text)))
    except YukiUnavailable:
        raise
    except Exception as exc:  # network, auth refresh failure, server trouble
        raise YukiUnavailable(f"{type(exc).__name__}: {str(exc)[:300]}") from exc


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lumen's line to Yuki.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("signin")
    sub.add_parser("status")
    a = sub.add_parser("ask")
    a.add_argument("text")
    args = p.parse_args(argv)

    if args.cmd == "signin":
        async def tools(session):
            return [t.name for t in (await session.list_tools()).tools]
        names = asyncio.run(_with_session(tools, interactive=True))
        print(f"Signed in. Yuki's tools: {', '.join(names)}. Saved to {CRED_PATH}.")
    elif args.cmd == "status":
        if not signed_in():
            print("not signed in")
            return 1
        try:
            async def tools(session):
                return [t.name for t in (await session.list_tools()).tools]
            print("line open; tools: " + ", ".join(asyncio.run(_with_session(tools))))
        except Exception as exc:
            print(f"line down: {type(exc).__name__}: {str(exc)[:300]}")
            return 1
    elif args.cmd == "ask":
        print(ask(args.text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
