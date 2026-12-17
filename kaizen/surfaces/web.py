"""The web client: a small browser surface served by the daemon (ADR 0004).

``python -m kaizen serve`` serves a static page at ``/`` (plain HTML, CSS and
JavaScript from ``web_static/``, no build step, nothing loaded from another
site). The page is a thin client like the terminal: it attaches to the owner's
conversation as surface ``web`` (private), sends turns, shows the replies, and
offers the terminal's management views: pending proposals with approve and
reject, held proposals, traits, skills and ``/where``, plus a read-only view
of the world-awareness queue (proposed proactive messages, ADR 0011). The
service has no streaming endpoint, so a reply shows up whole when the turn
finishes.

Trust model: the same as the rest of the API, which trusts whoever can reach
it on this machine. On top of that, because a browser also visits other
sites:

- The client is installed only when the daemon listens on a loopback address,
  and its pages and routes answer only to a loopback ``Host`` (``127.0.0.1``,
  ``localhost``, ``::1``), which stops DNS rebinding.
- Every state-changing web request must carry ``X-Kaizen: 1``. A page on
  another site cannot add a custom header without a CORS preflight, and the
  daemon allows no cross-origin requests, so a forged form post is refused.
- For every route (the plain API too), a state-changing request that a browser
  marks as cross-site, or that carries a non-loopback ``Origin``, is refused.
- When the daemon listens on a loopback address, every route (reads of the
  plain API included) answers only to a loopback ``Host``.
  Non-browser clients (the terminal, the Discord bot) send neither header.
- Pages carry a strict Content-Security-Policy with no inline script or
  style, and the JavaScript renders every model and user string with
  ``textContent``; ``tests/test_web_client.py`` checks the source for
  ``innerHTML`` and friends.
- Approve and reject go through :func:`kaizen.service.decisions.decide`, the
  same path as ``/approve`` in the terminal. The model has no tool for it.

The browser speaks as the local operator: turns are sent with author
``local`` on surface ``web``, and before the first one the ``web``/``local``
account is linked to the operator's entity (when the terminal user is the
owner), so facts said in the terminal are recalled in the browser and the
other way round.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from kaizen.core.models import Message, Role, Session
from kaizen.identity.attribution import OPERATOR_ACCOUNT
from kaizen.service.decisions import decide
from kaizen.service.schemas import DecisionOut, MessageOut, ProposalOut, SessionOut, SkillOut
from kaizen.service.sessions import Owners, SessionStore, conversation_key, describe_surfaces

if TYPE_CHECKING:
    from fastapi import FastAPI

    from kaizen.bootstrap import AgentBundle
    from kaizen.config import Settings
    from kaizen.identity.store import IdentityGraph

WEB_SURFACE = "web"
WEB_AUTHOR = "local"
WORLD_ITEMS_SHOWN = 50
CSRF_HEADER = "x-kaizen"
CSRF_VALUE = "1"
WEB_LINK_REASON = "the local web client"
API_PREFIX = "/web/api"
STATIC_DIR = Path(__file__).resolve().parent / "web_static"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MAX_MESSAGE_CHARS = 20_000

CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
SECURITY_HEADERS: dict[str, str] = {
    "content-security-policy": CONTENT_SECURITY_POLICY,
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    "cache-control": "no-store",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}

# Served path -> (file in web_static/, content type).
ASSETS: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/web/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/web/app.css": ("app.css", "text/css; charset=utf-8"),
}


def hostname(host: str) -> str:
    """``"127.0.0.1:8420"`` -> ``"127.0.0.1"``, ``"[::1]:8420"`` -> ``"::1"``."""
    host = host.strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    if host.count(":") == 1:
        return host.split(":", 1)[0]
    return host


def is_loopback(host: str) -> bool:
    return hostname(host) in LOOPBACK_HOSTS


def web_client_enabled(settings: Settings) -> bool:
    return settings.web_client and is_loopback(settings.service_host)


def link_web_account(graph: IdentityGraph) -> None:
    """Join the browser's ``web``/``local`` account to the operator's entity.

    Does nothing when it is already joined, so restarts add no log entries.
    """
    operator_account = graph.observe(*OPERATOR_ACCOUNT)
    assert operator_account.entity_id is not None  # observe always links
    operator = graph.canonical(operator_account.entity_id)
    account = graph.observe(WEB_SURFACE, WEB_AUTHOR)
    assert account.entity_id is not None
    if graph.canonical(account.entity_id).id != operator.id:
        graph.link(account, operator, 1.0, WEB_LINK_REASON)


# --------------------------------------------------------------------------- guard


def _headers(scope: dict[str, Any]) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}


def _is_web_path(path: str) -> bool:
    return path in ASSETS or path.startswith("/web/")


def refusal(scope: dict[str, Any], loopback_only: bool = False) -> str | None:
    """Why a request must be refused, or ``None`` to let it through.

    ``loopback_only`` (the daemon listens on a loopback address) applies the
    loopback ``Host`` check to every route, reads included, so a page that
    rebinds its own DNS name to 127.0.0.1 can't read proposals, traits or
    sessions. The terminal and the Discord bot connect to 127.0.0.1, so their
    ``Host`` passes.
    """
    path: str = scope.get("path", "")
    method: str = scope.get("method", "GET").upper()
    headers = _headers(scope)
    if not is_loopback(headers.get("host", "")):
        if _is_web_path(path):
            return "the web client answers on 127.0.0.1 or localhost only"
        if loopback_only:
            return "this daemon answers on 127.0.0.1 or localhost only"
    if method in SAFE_METHODS:
        return None
    if headers.get("sec-fetch-site", "") in {"cross-site", "same-site"}:
        return "cross-site request refused"
    origin = headers.get("origin")
    if origin is not None and not is_loopback(urlsplit(origin).netloc):
        return "cross-origin request refused"
    if path.startswith(API_PREFIX) and headers.get(CSRF_HEADER) != CSRF_VALUE:
        return f"missing {CSRF_HEADER} header"
    return None


class WebGuard:
    """ASGI middleware: the checks in :func:`refusal`, plus security headers
    on every web response."""

    def __init__(self, app: Any, loopback_only: bool = False) -> None:
        self.app = app
        self.loopback_only = loopback_only

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        reason = refusal(scope, self.loopback_only)
        if reason is not None:
            from fastapi.responses import JSONResponse

            response = JSONResponse({"detail": reason}, status_code=403)
            await response(scope, receive, send)
            return
        if not _is_web_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                existing = {k.lower() for k, _ in message.get("headers", [])}
                extra = [
                    (k.encode("latin-1"), v.encode("latin-1"))
                    for k, v in SECURITY_HEADERS.items()
                    if k.encode("latin-1") not in existing
                ]
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        await self.app(scope, receive, send_with_headers)


# --------------------------------------------------------------------------- routes


class WebMessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


class WhereOut(BaseModel):
    surfaces: list[str]
    text: str


class WorldItemOut(BaseModel):
    id: str
    kind: str
    text: str
    score: float
    reasons: list[str]
    status: str
    created_at: datetime


class WorldOut(BaseModel):
    enabled: bool
    messages: list[WorldItemOut]


def _message_out(message: Message) -> MessageOut:
    return MessageOut(
        role=message.role.value,
        content=message.content,
        name=message.name,
        created_at=message.created_at,
    )


def _proposal_out(proposal: Any) -> ProposalOut:
    summary = getattr(proposal.payload, "action", None) or getattr(proposal.payload, "name", "")
    return ProposalOut(
        id=proposal.id,
        kind=proposal.kind,
        status=proposal.status.value,
        confidence=proposal.confidence,
        rationale=proposal.rationale,
        summary=str(summary),
        trial=proposal.trial.summary() if proposal.trial is not None else None,
    )


def build_router(bundle: AgentBundle, sessions: SessionStore, owners: Owners) -> APIRouter:
    router = APIRouter(prefix=API_PREFIX)
    key = conversation_key(owners, WEB_SURFACE, WEB_AUTHOR)

    def session() -> Session:
        return sessions.attach(key, surface=WEB_SURFACE, shared=False)

    @router.post("/attach", response_model=SessionOut)
    async def attach() -> SessionOut:
        s = session()
        return SessionOut(
            id=s.id,
            surface=s.surface,
            created_at=s.created_at,
            messages=[
                _message_out(m) for m in s.messages if m.role in (Role.USER, Role.ASSISTANT)
            ],
            key=s.key,
            surfaces=list(s.surfaces),
        )

    @router.post("/messages", response_model=MessageOut)
    async def send(body: WebMessageIn) -> MessageOut:
        s = session()
        message = Message(
            role=Role.USER, content=body.content, author_id=WEB_AUTHOR, surface=WEB_SURFACE
        )
        async with sessions.lock(s.id):
            if owners.terminal and bundle.identity is not None:
                # Done on the first turn rather than at startup, so a daemon
                # nobody has talked to holds no people yet.
                link_web_account(bundle.identity)
            s.touch(WEB_SURFACE)
            reply = await bundle.loop.handle(s, message)
            sessions.snapshot()
        return _message_out(reply)

    @router.get("/where", response_model=WhereOut)
    async def where() -> WhereOut:
        s = session()
        return WhereOut(surfaces=list(s.surfaces), text=describe_surfaces(list(s.surfaces)))

    @router.get("/proposals", response_model=list[ProposalOut])
    async def proposals() -> list[ProposalOut]:
        return [_proposal_out(p) for p in bundle.queue.pending()]

    @router.get("/held", response_model=list[ProposalOut])
    async def held() -> list[ProposalOut]:
        return [_proposal_out(p) for p in bundle.queue.held()]

    def _decide(proposal_id: str, approve: bool) -> DecisionOut:
        try:
            proposal, note = decide(bundle, proposal_id, approve)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="unknown proposal") from exc
        except ValueError as exc:  # already decided
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return DecisionOut(id=proposal_id, status=proposal.status.value, note=note)

    @router.post("/proposals/{proposal_id}/approve", response_model=DecisionOut)
    async def approve(proposal_id: str) -> DecisionOut:
        return _decide(proposal_id, approve=True)

    @router.post("/proposals/{proposal_id}/reject", response_model=DecisionOut)
    async def reject(proposal_id: str) -> DecisionOut:
        return _decide(proposal_id, approve=False)

    @router.get("/world", response_model=WorldOut)
    async def world() -> WorldOut:
        # Read-only: nothing here delivers, approves or edits a proactive
        # message. The queue is built from the operator's interests, so a
        # browser that is not the owner (KAIZEN_TERMINAL_IS_OWNER=false) sees
        # nothing, as if the feature were off.
        if bundle.world is None or not owners.terminal:
            return WorldOut(enabled=False, messages=[])
        items = sorted(bundle.world.queue.messages, key=lambda m: m.created_at, reverse=True)
        return WorldOut(
            enabled=True,
            messages=[
                WorldItemOut(id=m.id, kind=m.kind, text=m.text, score=m.score,
                             reasons=list(m.reasons), status=m.status, created_at=m.created_at)
                for m in items[:WORLD_ITEMS_SHOWN]
            ],
        )

    @router.get("/traits", response_model=list[str])
    async def traits() -> list[str]:
        return list(bundle.learned_traits)

    @router.get("/skills", response_model=list[SkillOut])
    async def skills() -> list[SkillOut]:
        return [SkillOut(name=s["name"], description=s["description"])
                for s in bundle.skills.specs()]

    return router


def install_web_client(
    app: FastAPI,
    bundle: AgentBundle,
    sessions: SessionStore,
    owners: Owners,
    settings: Settings,
) -> None:
    """Add the guard to ``app`` and, on a loopback daemon, the web client."""
    app.add_middleware(WebGuard, loopback_only=is_loopback(settings.service_host))
    if not web_client_enabled(settings):
        return

    for path, (filename, media_type) in ASSETS.items():
        app.add_api_route(
            path,
            _asset_route((STATIC_DIR / filename).read_bytes(), media_type),
            methods=["GET"],
            include_in_schema=False,
        )
    app.include_router(build_router(bundle, sessions, owners))


def _asset_route(body: bytes, media_type: str) -> Any:
    from fastapi.responses import Response

    async def serve() -> Response:
        return Response(content=body, media_type=media_type)

    return serve
