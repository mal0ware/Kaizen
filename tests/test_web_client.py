"""The web client: served by the daemon, guarded, and a real owner surface.

Driven through the ASGI app with FastAPI's TestClient; no browser. The page
and script are also checked as text: no inline script, no HTML sinks in the
JavaScript, nothing loaded from another site.
"""
from __future__ import annotations

import re

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from kaizen.bootstrap import build_agent  # noqa: E402
from kaizen.config import Settings  # noqa: E402
from kaizen.curator.instinct import Instinct  # noqa: E402
from kaizen.curator.proposals import Proposal, ProposalStatus  # noqa: E402
from kaizen.identity.attribution import OPERATOR_ACCOUNT  # noqa: E402
from kaizen.service.app import create_app  # noqa: E402
from kaizen.service.sessions import OWNER_KEY  # noqa: E402
from kaizen.surfaces.web import (  # noqa: E402
    STATIC_DIR,
    hostname,
    is_loopback,
    link_web_account,
    refusal,
)

LOCAL = "http://127.0.0.1:8420"
GUARD = {"X-Kaizen": "1"}


def _setup(**settings):
    s = Settings(**settings)
    bundle = build_agent(s)
    app = create_app(bundle=bundle, settings=s)
    return bundle, app, TestClient(app, base_url=LOCAL)


def _propose(bundle, action: str = "keep answers short") -> Proposal:
    proposal = Proposal(
        kind="instinct",
        payload=Instinct(trigger="style", action=action, confidence=0.8),
        rationale="said twice",
        confidence=0.8,
    )
    bundle.queue.add(proposal)
    return proposal


# --- serving ----------------------------------------------------------------------


def test_serves_the_page_and_assets():
    _, _, client = _setup()
    page = client.get("/")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert '<script src="/web/app.js"' in page.text
    js = client.get("/web/app.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    css = client.get("/web/app.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")


def test_security_headers_on_web_responses():
    _, _, client = _setup()
    for path in ["/", "/web/app.js", "/web/api/traits"]:
        resp = client.get(path)
        csp = resp.headers["content-security-policy"]
        assert "default-src 'none'" in csp
        assert "script-src 'self'" in csp and "unsafe-inline" not in csp
        assert "frame-ancestors 'none'" in csp
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-frame-options"] == "DENY"


def test_web_answers_only_to_loopback_host_names():
    _, app, _ = _setup()
    # A DNS-rebinding page reaches the daemon under its own host name.
    rebound = TestClient(app, base_url="http://evil.example:8420")
    assert rebound.get("/").status_code == 403
    assert rebound.post("/web/api/attach", headers=GUARD).status_code == 403
    assert TestClient(app, base_url="http://localhost:8420").get("/").status_code == 200
    # TestClient can't parse an IPv6 base URL, so set the Host header instead.
    local = TestClient(app, base_url=LOCAL)
    assert local.get("/", headers={"Host": "[::1]:8420"}).status_code == 200


def test_every_route_answers_only_to_loopback_host_names():
    bundle, app, _ = _setup()
    _propose(bundle)
    session = TestClient(app, base_url=LOCAL).post(
        "/sessions/attach", json={"surface": "cli", "author_id": "local"}).json()
    rebound = TestClient(app, base_url="http://evil.example:8420")
    reads = ["/health", "/proposals", "/proposals/held", "/traits", "/skills",
             f"/sessions/{session['id']}"]
    for path in reads:
        resp = rebound.get(path)
        assert resp.status_code == 403, path
        assert "127.0.0.1" in resp.json()["detail"]
    assert rebound.post("/sessions/attach", json={"surface": "cli"}).status_code == 403
    # The terminal and the Discord bot connect to 127.0.0.1 or localhost.
    for base in (LOCAL, "http://localhost:8420"):
        local = TestClient(app, base_url=base)
        for path in reads:
            assert local.get(path).status_code == 200, (base, path)


async def test_the_service_client_still_reaches_a_loopback_daemon():
    import httpx

    from kaizen.service.client import ServiceClient

    _, app, _ = _setup()
    client = ServiceClient("http://127.0.0.1:8420", transport=httpx.ASGITransport(app=app))
    session = await client.attach(surface="cli", author_id="local")
    reply = await client.send(session["id"], "hello", author_id="local", surface="cli")
    assert reply["role"] == "assistant"


def test_not_served_when_the_daemon_listens_beyond_this_machine():
    _, _, client = _setup(service_host="0.0.0.0")
    assert client.get("/").status_code == 404
    assert client.post("/web/api/attach", headers=GUARD).status_code == 404
    _, _, off = _setup(web_client=False)
    assert off.get("/").status_code == 404
    # The plain API still works on a non-loopback daemon, under any host name.
    assert client.get("/health").status_code == 200
    assert client.get("/proposals", headers={"Host": "kaizen.example"}).status_code == 200


def test_host_parsing():
    assert hostname("127.0.0.1:8420") == "127.0.0.1"
    assert hostname("[::1]:8420") == "::1"
    assert hostname("LOCALHOST") == "localhost"
    assert is_loopback("localhost:1") and not is_loopback("127.0.0.1.evil.example")
    assert not is_loopback("")


# --- CSRF guard -------------------------------------------------------------------


def test_state_changing_web_requests_need_the_header():
    bundle, _, client = _setup()
    proposal = _propose(bundle)
    assert client.post("/web/api/attach").status_code == 403
    assert client.post("/web/api/messages", json={"content": "hi"}).status_code == 403
    assert client.post("/web/api/messages", json={"content": "hi"},
                       headers={"X-Kaizen": "0"}).status_code == 403
    resp = client.post(f"/web/api/proposals/{proposal.id}/approve")
    assert resp.status_code == 403
    assert proposal.status is ProposalStatus.PENDING
    assert bundle.learned_traits == []
    # Reads need no header.
    assert client.get("/web/api/proposals").status_code == 200


def test_cross_site_browser_requests_refused_on_every_route():
    bundle, _, client = _setup()
    proposal = _propose(bundle)
    forged = {"Origin": "https://evil.example", **GUARD}
    assert client.post(f"/web/api/proposals/{proposal.id}/approve",
                       headers=forged).status_code == 403
    # The plain API too: a page on another site cannot approve through it.
    assert client.post(f"/proposals/{proposal.id}/approve",
                       headers={"Origin": "null"}).status_code == 403
    assert client.post(f"/proposals/{proposal.id}/approve",
                       headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert proposal.status is ProposalStatus.PENDING
    # Same-origin from the page itself is fine.
    ok = client.post("/web/api/attach",
                     headers={"Origin": LOCAL, "Sec-Fetch-Site": "same-origin", **GUARD})
    assert ok.status_code == 200


def test_refusal_reasons():
    def scope(method, path, **headers):
        return {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        }

    assert refusal(scope("GET", "/", host="127.0.0.1:8420")) is None
    assert "127.0.0.1" in refusal(scope("GET", "/", host="evil.example"))
    assert "x-kaizen" in refusal(scope("POST", "/web/api/attach", host="localhost"))
    # Non-browser clients of the plain API send no Origin: untouched.
    assert refusal(scope("POST", "/sessions/attach", host="kaizen.test")) is None
    # On a loopback daemon every route needs a loopback Host, reads included.
    assert "127.0.0.1" in refusal(scope("GET", "/traits", host="evil.example"), True)
    assert refusal(scope("GET", "/traits", host="127.0.0.1:8420"), True) is None


# --- the owner conversation ---------------------------------------------------------


def test_web_attaches_to_the_owner_conversation_shared_with_the_terminal():
    _, _, client = _setup()
    cli = client.post("/sessions/attach", json={"surface": "cli", "author_id": "local"}).json()
    sent = client.post(f"/sessions/{cli['id']}/messages",
                       json={"content": "the codeword is heron", "author_id": "local",
                             "surface": "cli"})
    assert sent.status_code == 200

    web = client.post("/web/api/attach", headers=GUARD)
    assert web.status_code == 200
    body = web.json()
    assert body["id"] == cli["id"] and body["key"] == OWNER_KEY
    assert "the codeword is heron" in [m["content"] for m in body["messages"]]

    reply = client.post("/web/api/messages", json={"content": "and what was it?"}, headers=GUARD)
    assert reply.status_code == 200 and reply.json()["role"] == "assistant"
    where = client.get("/web/api/where").json()
    assert where["surfaces"] == ["cli", "web"]
    assert where["text"].endswith("cli, web")
    # The terminal sees the web turn too.
    history = client.get(f"/sessions/{cli['id']}").json()["messages"]
    assert "and what was it?" in [m["content"] for m in history]


def test_empty_or_huge_message_rejected():
    _, _, client = _setup()
    assert client.post("/web/api/messages", json={"content": ""}, headers=GUARD).status_code == 422
    huge = "x" * 20_001
    assert client.post("/web/api/messages", json={"content": huge},
                       headers=GUARD).status_code == 422


def test_web_account_is_the_operator():
    bundle, _, client = _setup()
    graph = bundle.identity
    assert graph.accounts == {}  # starting the daemon adds nobody
    client.post("/web/api/messages", json={"content": "hello"}, headers=GUARD)
    operator = graph.resolve(*OPERATOR_ACCOUNT)
    assert operator is not None
    assert graph.resolve("web", "local").id == operator.id
    events = len(graph.events)
    link_web_account(graph)  # already linked: no new log entry
    assert len(graph.events) == events


def test_web_is_not_the_owner_when_the_terminal_is_not():
    bundle, _, client = _setup(terminal_is_owner=False)
    body = client.post("/web/api/attach", headers=GUARD).json()
    assert body["key"] == "web:user:local"
    client.post("/web/api/messages", json={"content": "hello"}, headers=GUARD)
    web = bundle.identity.resolve("web", "local")
    assert web is not None
    assert bundle.identity.resolve(*OPERATOR_ACCOUNT) is None


# --- approvals go through the gate ---------------------------------------------------


def test_approve_from_the_web_goes_through_the_gate_and_applies():
    bundle, _, client = _setup()
    proposal = _propose(bundle)
    listed = client.get("/web/api/proposals").json()
    assert [p["id"] for p in listed] == [proposal.id]
    assert listed[0]["summary"] == "keep answers short"

    resp = client.post(f"/web/api/proposals/{proposal.id}/approve", headers=GUARD)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"
    assert proposal.status is ProposalStatus.APPROVED
    assert bundle.gate.get(proposal.id) is proposal
    assert bundle.gate.pending() == []
    assert client.get("/web/api/traits").json() == bundle.learned_traits != []
    # Deciding twice is refused, like /approve in the terminal.
    again = client.post(f"/web/api/proposals/{proposal.id}/approve", headers=GUARD)
    assert again.status_code == 409


def test_reject_from_the_web():
    bundle, _, client = _setup()
    proposal = _propose(bundle)
    resp = client.post(f"/web/api/proposals/{proposal.id}/reject", headers=GUARD)
    assert resp.status_code == 200 and resp.json()["status"] == "rejected"
    assert proposal.status is ProposalStatus.REJECTED
    assert bundle.learned_traits == []
    assert client.post("/web/api/proposals/nope/approve", headers=GUARD).status_code == 404


def test_management_views():
    _, _, client = _setup()
    skills = client.get("/web/api/skills").json()
    assert {s["name"] for s in skills} >= {"search-first", "verification-loop"}
    assert client.get("/web/api/held").json() == []
    assert client.get("/web/api/traits").json() == []


# --- static checks on the page and the script ------------------------------------------

_HTML_SINKS = re.compile(
    r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\s*\(|new\s+Function"
    r"|set(?:Timeout|Interval)\s*\(\s*['\"`]|createContextualFragment|srcdoc|DOMParser"
)


def test_script_never_parses_untrusted_text_as_html():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert not _HTML_SINKS.search(js), _HTML_SINKS.search(js)
    assert "textContent" in js
    # Every write-capable call carries the guard header.
    assert '"X-Kaizen": "1"' in js
    assert "http://" not in js and "https://" not in js


def test_script_and_page_agree_on_element_ids():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    ids = set(re.findall(r'\sid="([^"]+)"', html))
    used = set(re.findall(r'\$\("([^"]+)"\)', js))
    views = re.search(r"const VIEWS = \[([^\]]+)\]", js)
    assert views is not None
    used |= {"view-" + v for v in re.findall(r'"([^"]+)"', views.group(1))}
    assert used and used <= ids, used - ids
    # Every tab names a view the script knows.
    assert set(re.findall(r'data-view="([^"]+)"', html)) == {u[5:] for u in used if u.startswith("view-")}
    # Every route the script calls exists on the server.
    _, app, _ = _setup()
    paths = set(app.openapi()["paths"])
    calls = re.findall(r'api\("(?:GET|POST)", "([^"]+)"\s*[,)]', js)
    assert len(calls) >= 6
    for call in calls:
        assert "/web/api" + call in paths, call
    assert "/web/api/proposals/{proposal_id}/approve" in paths


def test_page_has_no_inline_script_or_style_and_no_outside_resources():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", html, re.S | re.I)
    assert scripts, "the page loads its script"
    for attrs, body in scripts:
        assert body.strip() == "", "inline script"
        assert re.search(r'src="/web/[^"]+"', attrs)
    assert not re.search(r"\son[a-z]+\s*=", html, re.I), "inline event handler"
    assert not re.search(r"\sstyle\s*=", html, re.I), "inline style attribute"
    assert "<style" not in html.lower()
    assert not re.search(r"(src|href)\s*=\s*\"(https?:)?//", html, re.I)
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert "@import" not in css and "url(" not in css


# --- the merged features on the web surface ------------------------------------------


def test_web_turns_are_fact_checked_like_terminal_turns():
    bundle, app, client = _setup()
    client.post("/web/api/messages", json={"content": "hello there"}, headers=GUARD)
    s = app.state.sessions.get(client.post("/web/api/attach", headers=GUARD).json()["id"])
    report = s.messages[-1].fact_check
    assert report is not None  # the check ran; nothing to check in a greeting
    assert "shared" not in report["reason"]


def _web_engine(link: bool):
    from datetime import datetime, timezone

    from kaizen.core.context import ContextEngine
    from kaizen.core.models import Message, Role, Session
    from kaizen.identity.store import IdentityGraph
    from kaizen.memory.inmemory import InMemoryStore
    from kaizen.world.temporal import TemporalStore
    from kaizen.world.watcher import WorldContext

    graph = IdentityGraph()
    if link:
        link_web_account(graph)
    world = WorldContext(TemporalStore(), tz=timezone.utc, window_days=14)
    engine = ContextEngine(InMemoryStore(), use_persona=False, identity=graph, world=world)
    session = Session(surface="web")
    session.add(Message(role=Role.USER, content="my exam is on Dec 20", author_id="local",
                        surface="web", created_at=datetime(2026, 12, 15, 12, tzinfo=timezone.utc)))
    return engine, session, world


async def test_coming_up_reaches_the_operator_on_the_web_surface():
    from kaizen.core.models import Role
    from kaizen.world.watcher import COMING_UP_PREFIX

    engine, session, world = _web_engine(link=True)
    built = await engine.build(session)
    text = "\n".join(m.content for m in built if m.role is Role.SYSTEM)
    assert COMING_UP_PREFIX in text and "exam" in text
    assert len(world.temporal.events) == 1


async def test_no_coming_up_when_the_browser_is_not_the_operator():
    from kaizen.core.models import Role
    from kaizen.world.watcher import COMING_UP_PREFIX

    engine, session, world = _web_engine(link=False)  # KAIZEN_TERMINAL_IS_OWNER=false
    built = await engine.build(session)
    assert COMING_UP_PREFIX not in "\n".join(m.content for m in built if m.role is Role.SYSTEM)
    assert world.temporal.events == {}


def test_world_view_is_read_only_and_owner_only():
    from kaizen.world.initiation import ProactiveMessage

    _, _, client = _setup()
    assert client.get("/web/api/world").json() == {"enabled": False, "messages": []}

    bundle, app, client = _setup(world_enabled=True)
    bundle.world.queue.add(ProactiveMessage(key="item:a", kind="news",
                                            text="SpaceX set an IPO date", score=0.9,
                                            reasons=["watchlist: spacex"]))
    body = client.get("/web/api/world").json()
    assert body["enabled"] is True
    (item,) = body["messages"]
    assert item["text"] == "SpaceX set an IPO date" and item["status"] == "proposed"
    # No route changes the queue.
    world_paths = {p: set(ops) for p, ops in app.openapi()["paths"].items() if "world" in p}
    assert world_paths == {"/web/api/world": {"get"}}

    bundle, _, client = _setup(world_enabled=True, terminal_is_owner=False)
    bundle.world.queue.add(ProactiveMessage(key="item:b", kind="news", text="private", score=0.9))
    assert client.get("/web/api/world").json() == {"enabled": False, "messages": []}
