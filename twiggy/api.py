"""HTTP app: commerce REST API, MCP at /mcp, and the Genie web app."""
import asyncio
import contextlib
import json
import logging
import os
from pathlib import Path

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Mount, Route

from genie.agent import Genie, Session
from genie.llm import LLM

from .auth import create_user, issue_token, login, user_for_token
from .commerce import Commerce, CommerceError
from .dataset import seed
from .db import DB
from .mcp_server import build_mcp

ROOT = Path(__file__).resolve().parent.parent
COOKIE = "tg_session"


def error(message: str, status: int = 400):
    return JSONResponse({"error": message}, status_code=status)


async def body_of(request: Request) -> dict:
    # Requiring JSON also blocks cross-site form posts.
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise ValueError("send application/json")
    data = await request.json()
    if not isinstance(data, dict):
        raise ValueError("body must be a JSON object")
    return data


def whole_rupees(value) -> int:
    if value in (None, ""):
        return 500
    try:
        return int(value)
    except (ValueError, TypeError):
        raise ValueError("budget must be a whole number of rupees, such as 500") from None


def create_app(db_path=None, data_dir=None, llm=None) -> Starlette:
    port = os.getenv("PORT", "8000")
    base_url = os.getenv("BASE_URL", f"http://localhost:{port}")
    internal_mcp = os.getenv("INTERNAL_MCP_URL", f"http://127.0.0.1:{port}/mcp")
    db = DB(db_path or os.getenv("DB_PATH", "twiggy.db"))
    if not db.one("SELECT 1 x FROM restaurants"):
        seed(db, data_dir or os.getenv("DATA_DIR", str(ROOT / "data" / "official")))
    commerce = Commerce(db)
    mcp, mcp_app = build_mcp(commerce, base_url)
    genie = Genie(llm or LLM())
    sessions: dict[str, tuple[Session, str, asyncio.Lock]] = {}

    def web_user(request) -> int | None:
        return user_for_token(db, request.cookies.get(COOKIE, ""), "web")

    def authed(handler):
        async def wrapped(request):
            user_id = web_user(request)
            if not user_id:
                return error("log in first", 401)
            try:
                return await handler(request, user_id)
            except CommerceError as e:
                return JSONResponse({"error": e.message, "code": e.code}, status_code=409)
            except (ValueError, KeyError, TypeError) as e:
                return error(str(e))
        return wrapped

    def with_cookie(user_id):
        response = JSONResponse(commerce.profile(user_id))
        response.set_cookie(COOKIE, issue_token(db, user_id, "web", 7), httponly=True, samesite="strict",
                            secure=base_url.startswith("https"), max_age=7 * 86400)
        return response

    async def signup(request):
        try:
            b = await body_of(request)
            email, password = str(b["email"]), str(b["password"])
            if "@" not in email or len(password) < 8:
                raise ValueError("enter a valid email and a password of 8+ characters")
            user_id = create_user(db, email=email, password=password, diet=b["diet"], city=b["city"],
                                  budget=whole_rupees(b.get("budget")), allergen_list=b.get("allergens", []),
                                  address=str(b.get("address", ""))[:200])
        except (ValueError, KeyError, TypeError) as e:
            return error(str(e))
        return with_cookie(user_id)

    async def do_login(request):
        try:
            b = await body_of(request)
            user_id = login(db, str(b["email"]), str(b["password"]))
        except (ValueError, KeyError) as e:
            return error(str(e))
        return with_cookie(user_id) if user_id else error("wrong email or password", 401)

    async def eval_token(request):
        if os.getenv("EVAL_ENABLED", "1") != "1":
            return error("disabled", 404)
        try:
            b = await body_of(request)
            user_id = create_user(db, diet=b["diet"], city=b["city"], budget=b["budget"],
                                  allergen_list=b.get("allergens", []))
        except (ValueError, KeyError, TypeError) as e:
            return error(str(e))
        return JSONResponse({"token": issue_token(db, user_id, "mcp", 1)})

    async def cities(request):
        return JSONResponse([r["city"] for r in db.all("SELECT DISTINCT city FROM restaurants ORDER BY city")])

    async def me(request, user_id):
        return JSONResponse(commerce.profile(user_id))

    async def mcp_token(request, user_id):
        await body_of(request)
        return JSONResponse({"token": issue_token(db, user_id, "mcp"), "url": f"{base_url}/mcp"})

    async def restaurants(request, user_id):
        q = request.query_params
        number = lambda key, kind=int: kind(q[key]) if q.get(key) else None
        return JSONResponse(commerce.search(
            user_id, query=q.get("q"), cuisine=q.get("cuisine"), veg_only=q.get("veg") == "1",
            max_price=number("max_price"), min_rating=number("min_rating", float),
            max_eta_min=number("max_eta"), limit=number("limit") or 10))

    async def menu(request, user_id):
        return JSONResponse(commerce.menu(user_id, request.path_params["rid"]))

    async def cart(request, user_id):
        return JSONResponse(commerce.view_cart(user_id))

    async def chat(request, user_id):
        message = str((await body_of(request))["message"]).strip()[:2000]
        if not message:
            raise ValueError("empty message")
        key = request.cookies[COOKIE]
        if key not in sessions:
            sessions[key] = (Session(commerce.profile(user_id)), issue_token(db, user_id, "mcp", 7),
                             asyncio.Lock())
        session, token, lock = sessions[key]

        async def events():
            async with lock:  # one turn at a time, so two "yes" clicks cannot race
                try:
                    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30) as http:
                        async with Client(streamable_http_client(internal_mcp, http_client=http)) as client:
                            async for event in genie.turn(session, client, message):
                                if event["type"] != "usage":
                                    yield f"data: {json.dumps(event)}\n\n"
                except Exception as e:  # report it in the chat instead of dropping the stream
                    sessions.pop(key, None)  # history may be half-written
                    while isinstance(e, BaseExceptionGroup):  # the MCP client wraps errors
                        e = e.exceptions[0]
                    logging.getLogger("genie").error("chat turn failed", exc_info=e)  # full detail in the terminal
                    text = str(e) if isinstance(e, RuntimeError) else (
                        f"Something went wrong ({type(e).__name__}). The terminal has the details.")
                    yield f"data: {json.dumps({'type': 'text', 'text': text})}\n\n"
                yield f"data: {json.dumps({'type': 'cart', 'cart': commerce.view_cart(user_id)})}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    async def order_events(request, user_id):
        order_id = request.path_params["oid"]
        commerce.track_order(user_id, order_id)  # ownership check before streaming

        async def events():
            last = None
            while True:
                status = commerce.track_order(user_id, order_id)["status"]
                if status != last:
                    last = status
                    yield f"data: {json.dumps({'status': status})}\n\n"
                if status in ("DELIVERED", "CANCELLED") or await request.is_disconnected():
                    return
                await asyncio.sleep(1)

        return StreamingResponse(events(), media_type="text/event-stream")

    @contextlib.asynccontextmanager
    async def lifespan(app):
        step = float(os.getenv("SIM_STEP_SECONDS", "20"))

        async def simulate():
            while True:
                commerce.tick(step)
                await asyncio.sleep(min(step, 1))

        async with mcp.session_manager.run():
            task = asyncio.create_task(simulate())
            try:
                yield
            finally:
                task.cancel()

    app = Starlette(lifespan=lifespan, routes=[
        Route("/", lambda r: FileResponse(ROOT / "genie" / "static" / "index.html")),
        Route("/api/signup", signup, methods=["POST"]),
        Route("/api/login", do_login, methods=["POST"]),
        Route("/api/eval/token", eval_token, methods=["POST"]),
        Route("/api/cities", cities),
        Route("/api/me", authed(me)),
        Route("/api/mcp-token", authed(mcp_token), methods=["POST"]),
        Route("/api/restaurants", authed(restaurants)),
        Route("/api/restaurants/{rid}/menu", authed(menu)),
        Route("/api/cart", authed(cart)),
        Route("/api/chat", authed(chat), methods=["POST"]),
        Route("/api/orders/{oid}/events", authed(order_events)),
        Mount("/", app=mcp_app),
    ])
    app.state.commerce = commerce
    return app
