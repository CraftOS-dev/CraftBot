"""Phone access: who gets in, what a phone is told, and when it is notified."""

import asyncio
import json
import re
import time
from types import SimpleNamespace

import pytest

from app.agent_app.framework_origins import RequestOrigins
from app.phone import access as access_module
from app.phone import apps as apps_module
from app.phone import push
from app.phone.access import PhoneAccess, PhoneError, own_address, preview
from app.phone.devices import (
    CODE_ATTEMPTS,
    CODE_LIFETIME_S,
    SESSION_LIFETIME_S,
    TICKET_LIFETIME_S,
    DeviceStore,
)
from app.phone.keys import CHALLENGE_LIFETIME_S, Challenges, is_public_key
from app.phone.relay import (
    COOKIE,
    DEVICE_HEADER,
    SESSION_HEADER,
    SIGN_IN_HEADER,
    device_name,
    local_path,
)

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) Safari/604.1"
# RFC 8291, Appendix A.
RFC = {
    "text": b"When I grow up, I want to be a watermelon",
    "sender": "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw",
    "p256dh": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    "auth": "BTBZMqHH6r4Tts7J_aSIgg",
    "salt": "DGv6ra1nlYgDCS1FRnbzlw",
    "body": "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN",
}


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def store(tmp_path):
    return DeviceStore(tmp_path / "phone_access.json", clock=Clock())


class Phone:
    """A phone as its browser works: a key pair, of which it shows one half."""

    def __init__(self):
        from cryptography.hazmat.primitives.asymmetric import ec

        self._key = ec.generate_private_key(ec.SECP256R1())
        self.public_key = push.b64(push._raw_public(self._key.public_key()))

    def answer(self, origin, challenge):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

        text = f"craftbot-phone\n{origin}\n{challenge}".encode()
        numbers = decode_dss_signature(self._key.sign(text, ec.ECDSA(hashes.SHA256())))
        return push.b64(b"".join(n.to_bytes(32, "big") for n in numbers))

    async def sign_in(self, http, device_id, origin, page=None):
        """As the phone does it; ``page``: the address its page is at."""
        headers = {"Origin": page or origin}
        asked = await http.post("/phone/challenge", json={}, headers=headers)
        challenge = (await asked.json())["challenge"]
        return await http.post(
            "/phone/session",
            json={
                "device": device_id,
                "challenge": challenge,
                "signature": self.answer(origin, challenge),
            },
            headers=headers,
        )


def connected(store, phone=None):
    """A connected phone, signed in. Returns its session."""
    device = store.pair(store.new_code().code, "iPhone", (phone or Phone()).public_key)
    return store.new_session(device.id)


def subscription(endpoint="https://push.example.com/abc"):
    return push.Subscription(endpoint, RFC["p256dh"], RFC["auth"])


# ── Push ────────────────────────────────────────────────────────────────


def test_encrypts_as_the_standard_says():
    body = push.encrypt(
        subscription(),
        RFC["text"],
        _sender=push._load_private_key(RFC["sender"]),
        _salt=push.unb64(RFC["salt"]),
    )
    assert push.b64(body) == RFC["body"]


def test_a_push_is_signed_for_its_service():
    import httpx
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    seen = []

    def service(request):
        seen.append(request)
        return httpx.Response(201)

    key = push.new_private_key()
    asyncio.run(
        push.send(
            subscription(),
            {"title": "こんにちは"},
            key,
            ttl_s=60,
            _transport=httpx.MockTransport(service),
        )
    )
    request = seen[0]
    assert request.headers["TTL"] == "60"
    assert request.headers["Content-Encoding"] == "aes128gcm"
    token, sender = request.headers["Authorization"].removeprefix("vapid ").split(", ")
    assert sender == f"k={push.public_key(key)}"
    head, claims, signature = token.removeprefix("t=").split(".")
    assert json.loads(push.unb64(claims))["aud"] == "https://push.example.com"
    raw = push.unb64(signature)
    ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), push.unb64(push.public_key(key))
    ).verify(
        encode_dss_signature(
            int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
        ),
        f"{head}.{claims}".encode(),
        ec.ECDSA(hashes.SHA256()),
    )


@pytest.mark.parametrize(
    "status, error",
    [(410, push.SubscriptionGone), (404, push.SubscriptionGone), (403, push.PushError)],
)
def test_a_refused_push_is_told_apart(status, error):
    import httpx

    transport = httpx.MockTransport(lambda request: httpx.Response(status))
    with pytest.raises(error):
        asyncio.run(
            push.send(
                subscription(),
                {},
                push.new_private_key(),
                ttl_s=1,
                _transport=transport,
            )
        )


@pytest.mark.parametrize(
    "data",
    [
        None,
        {},
        {
            "endpoint": "http://push.example.com",
            "keys": {"p256dh": RFC["p256dh"], "auth": RFC["auth"]},
        },
        {
            "endpoint": "https://push.example.com",
            "keys": {"p256dh": "AAAA", "auth": RFC["auth"]},
        },
        {
            "endpoint": "https://push.example.com",
            "keys": {"p256dh": RFC["p256dh"], "auth": "AA"},
        },
    ],
)
def test_an_unusable_subscription_is_refused(data):
    assert push.Subscription.from_dict(data) is None


# ── Phones ──────────────────────────────────────────────────────────────


def test_a_code_connects_one_phone(store):
    code = store.new_code().code
    typed = f"{code[:4].lower()}-{code[4:]}"
    device = store.pair(typed, "iPhone", Phone().public_key)
    assert store.authenticate(store.new_session(device.id)).name == "iPhone"
    assert store.pair(code, "Another", Phone().public_key) is None


def test_a_code_expires(store):
    code = store.new_code().code
    store._clock.now += CODE_LIFETIME_S + 1
    assert store.pair(code, "iPhone", Phone().public_key) is None


def test_a_code_cannot_be_guessed(store):
    code, key = store.new_code().code, Phone().public_key
    for _ in range(CODE_ATTEMPTS):
        assert store.pair("22222222", "x", key) is None
    assert store.pair(code, "iPhone", key) is None


def test_the_file_lets_no_one_in(store, tmp_path):
    session = connected(store)
    ticket = store.new_ticket(store.devices()[0].id)
    text = (tmp_path / "phone_access.json").read_text(encoding="utf-8")
    assert session not in text and ticket not in text
    again = DeviceStore(tmp_path / "phone_access.json", clock=store._clock)
    assert [d.name for d in again.devices()] == ["iPhone"]
    assert again.authenticate(session) is None  # it signs in again
    assert again.authenticate("") is None
    assert again.join(ticket, Phone().public_key).name == "iPhone"


def test_a_session_ends(store):
    session = connected(store)
    store._clock.now += SESSION_LIFETIME_S - 1
    assert store.authenticate(session)
    store._clock.now += 2
    assert store.authenticate(session) is None


def test_the_ticket_of_an_icon_works_once_and_not_forever(store):
    connected(store)
    device = store.devices()[0]
    used, late = store.new_ticket(device.id), store.new_ticket(device.id)
    assert store.join("wrong", Phone().public_key) is None
    assert store.join(used, Phone().public_key) is device
    assert store.join(used, Phone().public_key) is None
    assert len(device.public_keys) == 2
    store._clock.now += TICKET_LIFETIME_S + 1
    assert store.join(late, Phone().public_key) is None


def test_a_removed_phone_is_out(store):
    session = connected(store)
    ticket = store.new_ticket(store.devices()[0].id)
    store.remove(store.devices()[0].id)
    assert store.authenticate(session) is None
    assert store.join(ticket, Phone().public_key) is None


def test_a_challenge_is_answered_once_and_soon(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("app.phone.keys.time.monotonic", lambda: now[0])
    challenges = Challenges()
    one, two = challenges.new(), challenges.new()
    assert challenges.is_open(one) and challenges.is_open(two)
    assert not challenges.is_open(one[:-1] + ("0" if one[-1] != "0" else "1"))
    assert not challenges.is_open("") and not Challenges().is_open(one)
    assert challenges.answer(one) and not challenges.answer(one)
    now[0] += CHALLENGE_LIFETIME_S + 1
    assert not challenges.is_open(two)


def test_only_a_real_public_key_is_taken():
    assert is_public_key(Phone().public_key)
    for wrong in (None, "", "abc", "ü", push.b64(b"\x04" + b"1" * 64)):
        assert not is_public_key(wrong)


def test_names_and_paths():
    assert device_name(IPHONE) == "iPhone"
    assert device_name("Mozilla/5.0 (Linux; Android 15; Pixel 9)") == "Android"
    assert local_path("/session/abc?x=1") == "/session/abc?x=1"
    for away in (
        "//evil.example",
        "/\\evil.example",
        "https://evil.example",
        "evil",
        "",
        None,
    ):
        assert local_path(away) == "/"


def test_own_address():
    assert own_address(" https://Bot.Example.com/ ") == "https://bot.example.com"
    assert own_address("bot.example.com:8443") == "https://bot.example.com:8443"
    assert own_address("") == ""
    for wrong in (
        "http://bot.example.com",
        "https://bot.example.com/x",
        "https://",
        "https://a:b@c.d",
    ):
        with pytest.raises(PhoneError):
            own_address(wrong)


# ── The relay ───────────────────────────────────────────────────────────


class FakeTunnel:
    """Leads "https://one.example" (then "two", ...) to the relay."""

    def __init__(self):
        self.opened = 0
        self.open = False

    async def _connect(self, project, port):
        self.opened += 1
        self.open = True
        return f"https://{['one', 'two', 'three'][self.opened - 1]}.example"

    async def answers(self, url):
        return True

    async def _disconnect(self, project):
        self.open = False

    def runs(self, project):
        return self.open

    async def connected(self, project):
        return self.open


@pytest.fixture
def sent(monkeypatch):
    """What went to the push services, in place of sending it."""
    messages = []

    async def send(target, message, key, *, ttl_s):
        messages.append((target.endpoint, message, ttl_s))

    monkeypatch.setattr(access_module.push, "send", send)
    return messages


def new_access(store, port=1, tunnel=None, changes=None):
    return PhoneAccess(
        port,
        changed=(lambda: None) if changes is None else (lambda: changes.append(1)),
        chat_title=lambda session_id: f"Chat {session_id}",
        store=store,
        tunnel=tunnel or FakeTunnel(),
    )


async def until(condition, seconds=5):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "did not happen in time"
        await asyncio.sleep(0.01)


async def with_phone_access(store, body):
    """Run ``body(access, http, backend_requests)`` with a relay in front of a
    small backend."""
    import aiohttp
    from aiohttp import web

    requests = []

    async def backend(request):
        requests.append(request)
        if request.headers.get("Upgrade", "").lower() == "websocket":
            ws = web.WebSocketResponse(protocols=("craftbot",))
            await ws.prepare(request)
            async for message in ws:
                await ws.send_str(message.data)
            return ws
        return web.Response(text="<html></html>", content_type="text/html")

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", backend)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    access = new_access(store, site._server.sockets[0].getsockname()[1])
    try:
        access.start()
        await access.set_enabled(True)
        await until(lambda: access.status == "on")
        async with aiohttp.ClientSession(
            f"http://127.0.0.1:{access.store.port}", cookie_jar=aiohttp.DummyCookieJar()
        ) as http:
            await body(access, http, requests)
    finally:
        await access.shutdown()
        await runner.cleanup()


def cookie(key):
    return {"Cookie": f"{COOKIE}={key}"}


def test_a_stranger_sees_only_the_code_page(store):
    async def body(access, http, requests):
        page = await http.get(
            "/", headers={"Accept": "text/html"}, allow_redirects=False
        )
        assert (page.status, page.headers["Location"]) == (303, "/phone/pair?to=/")
        assert (await http.get("/api/session-token")).status == 401
        assert (await http.get("/assets/index.js")).status == 401
        assert (await http.get("/phone/pair")).status == 200
        for private in ("/phone/app.webmanifest", "/phone/welcome"):
            answer = await http.get(private, allow_redirects=False)
            assert answer.headers["Location"] == "/phone/pair"
        for wrong in ("/phone/subscription", "/phone/test"):
            assert (
                await http.post(wrong, json={}, headers={"Origin": access.origin})
            ).status == 401
        assert requests == []

    asyncio.run(with_phone_access(store, body))


def test_connecting_a_phone(store):
    async def body(access, http, requests):
        code = access.new_code()
        assert code["url"] == "https://one.example/phone/pair"
        assert len(code["qr"]) == len(code["qr"][0]) >= 21
        origin = {"Origin": access.origin, "User-Agent": IPHONE}
        phone = Phone()
        own = {"code": code["code"], "publicKey": phone.public_key}
        assert (
            await http.post(
                "/phone/pair", json={**own, "code": "22222222"}, headers=origin
            )
        ).status == 403
        assert (
            await http.post("/phone/pair", json={"code": code["code"]}, headers=origin)
        ).status == 400
        elsewhere = {"Origin": "https://evil.example"}
        assert (
            await http.post("/phone/pair", json=own, headers=elsewhere)
        ).status == 403
        paired = await http.post("/phone/pair", json=own, headers=origin)
        assert paired.status == 200
        told = await paired.json()
        assert told["device"] == store.devices()[0].id and "session" not in told
        flags = paired.headers["Set-Cookie"]
        assert "Secure" in flags and "HttpOnly" in flags and "SameSite=Lax" in flags
        key = flags.partition("=")[2].partition(";")[0]
        assert access.state()["devices"][0]["name"] == "iPhone"

        page = await http.get(
            "/session/abc",
            headers={
                "Cookie": f'odd={{"a":1}}; {COOKIE}={key}; other=2',
                DEVICE_HEADER: "forged",
            },
        )
        assert page.status == 200 and page.headers["X-CraftBot"] == "1"
        seen = requests[-1].headers
        assert seen[DEVICE_HEADER] == store.devices()[0].id
        assert COOKIE not in seen["Cookie"] and "other=2" in seen["Cookie"]
        assert seen["Host"].startswith("127.0.0.1:")

        manifest = await (
            await http.get("/phone/app.webmanifest", headers=cookie(key))
        ).json(content_type=None)
        # The icon: its page has no key yet, and gets in with the ticket once.
        assert manifest["start_url"].startswith("/phone/enter?ticket=")
        start = await http.get(manifest["start_url"])
        assert start.status == 200 and "Set-Cookie" not in start.headers
        ticket = manifest["start_url"].split("ticket=")[1].split("&")[0]
        icon = {"ticket": ticket, "publicKey": Phone().public_key}
        joined = await http.post("/phone/join", json=icon, headers=origin)
        assert (await joined.json())["notifications"] is False
        assert COOKIE in joined.headers["Set-Cookie"]
        icon["publicKey"] = Phone().public_key
        again = await http.post("/phone/join", json=icon, headers=origin)
        assert again.status == 403
        assert len(store.devices()) == 1

        # An hour later the phone signs in with its key.
        store._clock.now += SESSION_LIFETIME_S + 1
        ended = await http.get("/api/state", headers=cookie(key))
        assert ended.status == 401 and SIGN_IN_HEADER in ended.headers
        signed_in = await phone.sign_in(http, told["device"], access.origin)
        assert signed_in.status == 200 and "session" not in await signed_in.json()
        fresh = signed_in.headers["Set-Cookie"].partition("=")[2].partition(";")[0]
        assert (await http.get("/api/state", headers=cookie(fresh))).status == 200

    asyncio.run(with_phone_access(store, body))


def test_signing_in_needs_the_phones_own_key(store):
    async def body(access, http, requests):
        phone = Phone()
        connected(store, phone)
        device_id, here = store.devices()[0].id, access.origin
        assert (await phone.sign_in(http, device_id, here)).status == 200
        assert (await Phone().sign_in(http, device_id, here)).status == 403
        assert (await phone.sign_in(http, "unknown", here)).status == 403
        # An answer meant for another address is of no use here.
        assert (
            await phone.sign_in(http, device_id, "https://evil.example")
        ).status == 403

        # Nor is one that was used already, or one to an invented question.
        challenge = (await (await http.post("/phone/challenge", json={})).json())[
            "challenge"
        ]
        answer = {
            "device": device_id,
            "challenge": challenge,
            "signature": phone.answer(here, challenge),
        }
        assert (await http.post("/phone/session", json=answer)).status == 200
        assert (await http.post("/phone/session", json=answer)).status == 403
        invented = {**answer, "challenge": "1.x.y"}
        invented["signature"] = phone.answer(here, "1.x.y")
        assert (await http.post("/phone/session", json=invented)).status == 400

        store.remove(device_id)
        assert (await phone.sign_in(http, device_id, here)).status == 403

    asyncio.run(with_phone_access(store, body))


def test_another_site_cannot_use_a_connected_phone(store):
    async def body(access, http, requests):
        key = connected(store)
        evil = {**cookie(key), "Origin": "https://evil.example"}
        assert (await http.post("/api/workspace/upload", headers=evil)).status == 403
        assert (
            await http.post("/api/workspace/upload", headers=cookie(key))
        ).status == 403
        import aiohttp

        with pytest.raises(aiohttp.WSServerHandshakeError):
            await http.ws_connect("/ws", headers=evil)
        assert requests == []
        away = await http.get(
            "/phone/enter?to=//evil.example",
            headers=cookie(key),
            allow_redirects=False,
        )
        assert away.headers["Location"] == "/"

    asyncio.run(with_phone_access(store, body))


def test_a_phone_at_an_earlier_address_asks_with_its_session(store):
    """Its page stays where it started; the session comes in a header."""
    earlier = {"Origin": "https://earlier.example"}

    async def body(access, http, requests):
        phone = Phone()
        connected(store, phone)
        device_id = store.devices()[0].id
        asked = {**earlier, "Access-Control-Request-Method": "PUT"}
        name = SESSION_HEADER.lower()
        may = await http.options(
            "/api/x", headers={**asked, "Access-Control-Request-Headers": name}
        )
        assert may.status == 204
        assert may.headers["Access-Control-Allow-Origin"] == earlier["Origin"]
        assert may.headers["Access-Control-Allow-Headers"] == name
        assert requests == []

        signed_in = await phone.sign_in(
            http, device_id, access.origin, page=earlier["Origin"]
        )
        assert "Set-Cookie" not in signed_in.headers
        assert signed_in.headers["Access-Control-Allow-Origin"] == earlier["Origin"]
        session = (await signed_in.json())["session"]
        mine = {**earlier, SESSION_HEADER: session}
        for method, path in (("GET", "/"), ("PUT", "/api/x")):
            answer = await http.request(method, path, headers=mine)
            assert answer.status == 200
            assert answer.headers["Access-Control-Allow-Origin"] == earlier["Origin"]
            assert requests[-1].headers[DEVICE_HEADER] == device_id
            assert SESSION_HEADER not in requests[-1].headers

        # A WebSocket takes a ticket, which opens one of them and nothing else.
        socket = await (await http.post("/phone/socket", headers=mine)).json()
        address, ticket = socket["url"].split("?")
        assert address == "wss://one.example/ws"
        assert (await http.get(f"/api/x?{ticket}", headers=earlier)).status == 401
        ws = await http.ws_connect(
            f"/ws?{ticket}", headers=earlier, protocols=("craftbot",)
        )
        await ws.send_str("hi")
        assert (await ws.receive_str()) == "hi"
        await ws.close()
        import aiohttp

        with pytest.raises(aiohttp.WSServerHandshakeError):
            await http.ws_connect(f"/ws?{ticket}", headers=earlier)
        # At this address the cookie does it.
        own = {**cookie(session), "Origin": access.origin}
        here = await http.post("/phone/socket", headers=own)
        assert await here.json() == {"url": None}

        # Its cookie alone is no way in from another address.
        seen = len(requests)
        assert (
            await http.put("/api/x", headers={**earlier, **cookie(session)})
        ).status == 403
        access.remove(device_id)
        for path in ("/", "/phone/pair"):
            gone = await http.get(path, headers=mine)
            assert gone.status == 401 and "any more" in await gone.text()
            assert gone.headers["Access-Control-Allow-Origin"] == earlier["Origin"]
            assert SIGN_IN_HEADER in gone.headers
        assert (await http.get("/phone/icon-180.png", headers=mine)).status == 200
        assert len(requests) == seen

    asyncio.run(with_phone_access(store, body))


def test_the_page_that_asks_goes_back_to_where_the_app_was():
    from app.phone import pages

    text, _headers = pages.welcome_page("key")
    assert "query.get('to')" in text and "location.replace(target)" in text
    # Each name is declared once: two would stop the whole script.
    for name in ("query", "target", "identity", "$", "home"):
        assert len(re.findall(rf"(?:const|,) {re.escape(name)} = ", text)) == 1, name


def test_the_phones_worker_carries_its_waiting_page():
    from app.phone import pages

    worker = pages.service_worker()
    assert "__WAITING_PAGE__" not in worker and "__IDENTITY__" not in worker
    assert "CraftBot does not answer" in worker


# ── Agent Apps on a phone ───────────────────────────────────────────────


class AppHost:
    """The app list of one app, which records what it was asked."""

    def __init__(self, tmp_path, port, status="running"):
        self.store = SimpleNamespace(path=tmp_path / "host.sqlite3")
        self.origins = RequestOrigins()
        self.row = {
            "path": "C:/apps/notes",
            "id": "notes",
            "status": status,
            "port": port,
        }

    async def selected(self, path, app_id):
        assert (path, app_id) == ("C:/apps/notes", "notes")
        return self.row

    async def changed(self):
        pass


async def with_app(tmp_path, monkeypatch, body, status="running"):
    """Run ``body(apps, host, http)`` with a small app and a tunnel that leads
    to its relay here."""
    import aiohttp
    from aiohttp import web

    async def page(request):
        answer = web.Response(
            text="<html><head></head><body>app</body></html>", content_type="text/html"
        )
        answer.set_cookie("session", request.cookies.get("session", "new"))
        return answer

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", page)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    host = AppHost(tmp_path, site._server.sockets[0].getsockname()[1], status)
    monkeypatch.setattr(
        apps_module.framework, "configured_cli", lambda: SimpleNamespace(home=tmp_path)
    )

    class Tunnel(FakeTunnel):
        async def _connect(self, project, port):
            await super()._connect(project, port)
            return f"http://127.0.0.1:{port}"

    apps = apps_module.PhoneApps(Tunnel())
    try:
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as http:
            await body(apps, host, http)
    finally:
        await apps.close()
        await runner.cleanup()


NOTES = ("C:/apps/notes", "notes")


def test_an_app_opens_on_a_phone_when_asked(tmp_path, monkeypatch):
    async def body(apps, host, http):
        assert await apps.address(host, *NOTES, "phone", open_it=False) is None
        url = await apps.address(host, *NOTES, "phone", open_it=True)
        assert await apps.address(host, *NOTES, "phone", open_it=False) == url
        origin = url.split("/__craftbot")[0]

        # Nobody gets in without the key of a phone.
        assert (await http.get(origin + "/")).status == 401
        assert (await http.get(url[:-3] + "abc")).status == 401
        entered = await http.get(url)
        assert entered.status == 200
        given = entered.headers["Set-Cookie"]
        for needed in ("HttpOnly", "Secure", "SameSite=None", "Partitioned"):
            assert needed in given
        inside = {"Cookie": given.split(";")[0]}

        shown = await http.get(origin + "/", headers={**inside, "Accept": "text/html"})
        assert "/__craftbot/view.js" in await shown.text()
        # The app's own cookie works inside CraftBot's page too, and comes back.
        kept = shown.headers["Set-Cookie"]
        assert kept.endswith("SameSite=None; Secure; Partitioned")
        again = await http.get(
            origin + "/",
            headers={"Cookie": f"{inside['Cookie']}; {kept.split(';')[0]}"},
        )
        assert "=new" in again.headers["Set-Cookie"]
        script = await (
            await http.get(origin + "/__craftbot/view.js", headers=inside)
        ).text()
        assert 'flags = "SameSite=None; Secure; Partitioned"' in script

        # Another site may not write through it.
        evil = {**inside, "Origin": "https://evil.example"}
        assert (await http.post(origin + "/", headers=evil)).status == 403

        # A removed phone is out; another one stays in.
        other = await apps.address(host, *NOTES, "other", open_it=False)
        apps.forget("phone")
        assert (await http.get(origin + "/", headers=inside)).status == 401
        assert (await http.get(other)).status == 200

    asyncio.run(with_app(tmp_path, monkeypatch, body))


def test_an_open_app_follows_the_app_list(tmp_path, monkeypatch):
    async def body(apps, host, http):
        url = await apps.address(host, *NOTES, "phone", open_it=True)
        origin = url.split("/__craftbot")[0]
        inside = {"Cookie": (await http.get(url)).headers["Set-Cookie"].split(";")[0]}
        await apps.sync([{**host.row, "status": "stopped"}])
        assert (await http.get(origin + "/", headers=inside)).status == 502
        await apps.sync([host.row])
        assert (await http.get(origin + "/", headers=inside)).status == 200
        await apps.sync([])
        assert await apps.address(host, *NOTES, "phone", open_it=False) is None

    asyncio.run(with_app(tmp_path, monkeypatch, body))


def test_a_stopped_app_is_started_first(tmp_path, monkeypatch):
    async def body(apps, host, http):
        started = []

        async def change(path, app_id, operation, *, reason):
            started.append(operation)
            host.row["status"] = "running"
            return {"status": "success"}

        monkeypatch.setattr(apps_module.framework, "change_app_state", change)
        assert await apps.address(host, *NOTES, "phone", open_it=False) is None
        assert started == []
        assert await apps.address(host, *NOTES, "phone", open_it=True)
        assert started == ["start"]

    asyncio.run(with_app(tmp_path, monkeypatch, body, status="stopped"))


def test_removing_a_phone_ends_what_it_has_open(store):
    async def body(access, http, requests):
        key = connected(store)
        headers = {**cookie(key), "Origin": access.origin}
        async with http.ws_connect(
            "/ws", headers=headers, protocols=("craftbot",)
        ) as ws:
            await ws.send_str("hello")
            assert (await ws.receive(timeout=5)).data == "hello"
            access.remove(store.devices()[0].id)
            closed = await ws.receive(timeout=5)
            assert closed.type.name in ("CLOSE", "CLOSED", "CLOSING")
        assert (await http.get("/api/state", headers=cookie(key))).status == 401

    asyncio.run(with_phone_access(store, body))


def test_off_means_closed(store):
    import aiohttp

    async def body(access, http, requests):
        await access.set_enabled(False)
        assert access.state()["status"] == "off" and not access._tunnel.open
        with pytest.raises(aiohttp.ClientConnectorError):
            await http.get("/phone/pair")
        with pytest.raises(PhoneError):
            access.new_code()

    asyncio.run(with_phone_access(store, body))
    assert DeviceStore(store._path).enabled is False


def test_a_new_address_is_opened_only_once_its_name_exists(monkeypatch):
    import dns.asyncquery
    import dns.asyncresolver
    from aiohttp import web

    from app.agent_app.sharing import TunnelChannel

    seen = []

    async def resolve(name, kind):
        assert not name.startswith("127."), "the new name was looked up too early"
        return [SimpleNamespace(target="ns.example.")]

    async def udp(query, server, timeout):
        seen.append("name server")
        return SimpleNamespace(answer=["here"] if len(seen) > 2 else [])

    async def page(request):
        seen.append("page")
        return web.Response(status=530 if seen.count("page") == 1 else 200)

    async def run():
        app = web.Application()
        app.router.add_get("/", page)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            return await TunnelChannel(None).answers(f"http://127.0.0.1:{port}/")
        finally:
            await runner.cleanup()

    monkeypatch.setattr(dns.asyncresolver, "resolve", resolve)
    monkeypatch.setattr(dns.asyncquery, "udp", udp)
    assert asyncio.run(run()) is True
    assert seen == ["name server"] * 3 + ["page"] * 2


def test_a_new_address_reaches_the_phone(store, sent):
    async def body(access, http, requests):
        connected(store)
        store.set_subscription(store.devices()[0].id, subscription())
        await access._close()
        access._open()
        await until(lambda: access.status == "on")
        assert access.origin == "https://two.example"
        endpoint, message, _ttl = sent[-1]
        assert message["silent"] is True
        # Only the address: the phone signs in there with its key.
        assert message["home"] == "https://two.example"
        assert message["url"] == "https://two.example/"
        assert set(message) == {"title", "body", "tag", "silent", "url", "home"}

    asyncio.run(with_phone_access(store, body))


def test_a_lost_tunnel_is_replaced(store, monkeypatch):
    monkeypatch.setattr(access_module, "_WATCH_S", 0.01)
    monkeypatch.setattr(access_module, "_LOST_LOOKS", 3)
    monkeypatch.setattr(access_module, "_RETRY_S", (0.01, 0.01))

    async def body(access, http, requests):
        looks = []

        async def connected(project):
            looks.append(1)
            return len(looks) in (1, 3)  # one miss alone changes nothing

        monkeypatch.setattr(access._tunnel, "connected", connected)
        await until(lambda: access.origin == "https://two.example")
        assert len(looks) >= 6

    asyncio.run(with_phone_access(store, body))


def test_an_own_address_needs_no_tunnel(store, sent):
    async def body(access, http, requests):
        connected(store)
        store.set_subscription(store.devices()[0].id, subscription())
        opened = access._tunnel.opened
        await access.set_address("https://bot.example.com")
        await until(lambda: access.status == "on")
        assert access.origin == "https://bot.example.com"
        assert access._tunnel.opened == opened
        # The phone is told once; the address is the same after a restart.
        assert [m["url"] for _e, m, _ttl in sent] == ["https://bot.example.com/"]
        await access._close()
        access._open()
        await until(lambda: access.status == "on")
        assert len(sent) == 1

    asyncio.run(with_phone_access(store, body))


# ── Notifications ───────────────────────────────────────────────────────


@pytest.fixture
def clock(monkeypatch):
    """Time that passes only while something sleeps, and then at once."""
    now = Clock()
    yield_once = asyncio.sleep

    async def sleep(seconds):
        now.now += seconds
        await yield_once(0)

    monkeypatch.setattr(
        access_module, "time", SimpleNamespace(monotonic=now, time=time.time)
    )
    monkeypatch.setattr(access_module.asyncio, "sleep", sleep)

    async def settle():
        for _ in range(100):
            await yield_once(0)

    now.settle = settle
    return now


@pytest.fixture
def ready(store, sent, clock):
    """Phone access that is on, with one phone that takes notifications."""
    connected(store)
    store.set_subscription(store.devices()[0].id, subscription())
    access = new_access(store)
    access.status = "on"
    access._relay = SimpleNamespace(origin="https://one.example")
    return access


def answer(**values):
    data = {
        "style": "agent",
        "content": "**Done.** The report is ready.",
        "messageId": "m1",
        "sessionId": "abc",
        **values,
    }
    return {"type": "chat_message", "data": data}


SEEN = {"type": "session_seen", "data": {"sessionId": "abc", "messageId": "m1"}}


def observed(ready, clock, *messages):
    """Let phone access see the messages, and time pass."""

    async def run():
        for message in messages:
            ready.observe(message)
        await clock.settle()

    asyncio.run(run())


def test_an_answer_notifies_once(ready, clock, sent):
    observed(ready, clock, answer(), answer())
    [(_endpoint, message, ttl)] = sent
    assert message == {
        "title": "Chat abc",
        "body": "Done. The report is ready.",
        "tag": "abc",
        "url": "https://one.example/session/abc",
        "home": "https://one.example",
    }
    assert ttl > 80_000


@pytest.mark.parametrize(
    "values",
    [
        {"style": "user"},
        {"style": "system"},
        {"streaming": True},
        {"continueWork": True},
        {"content": " \n "},
        {"messageId": ""},
    ],
)
def test_what_does_not_wait_for_the_user_is_quiet(ready, clock, sent, values):
    observed(ready, clock, answer(**values))
    assert sent == []


def test_a_question_during_a_run_notifies(ready, clock, sent):
    observed(ready, clock, answer(continueWork=True, questions=[{"q": 1}]))
    assert len(sent) == 1


def test_no_notification_for_what_the_user_saw(ready, clock, sent):
    async def run():
        ready.observe(answer())
        ready.user_active("window")
        ready.observe(SEEN)
        await clock.settle()

    asyncio.run(run())
    assert sent == []


def test_an_open_window_with_nobody_there_does_not_count(ready, clock, sent):
    # The window marks the open chat as seen by itself.
    observed(ready, clock, answer(), SEEN)
    assert len(sent) == 1


def test_it_waits_while_the_user_is_busy_elsewhere_in_craftbot(ready, clock, sent):
    ready.user_active("window")
    left_at = clock.now
    observed(ready, clock, answer())
    assert len(sent) == 1
    assert clock.now - left_at >= access_module._ACTIVE_S


@pytest.mark.parametrize("left_first", [True, False])
def test_it_does_not_wait_for_a_minimised_window(ready, clock, sent, left_first):
    async def run():
        ready.user_active("window")
        clock.now += 1
        if left_first:
            ready.user_left("window", idle_s=0)
            clock.now += 1
        ready.observe(answer())
        # The window marks the open chat as seen, minimised or not.
        ready.observe(SEEN)
        if not left_first:
            clock.now += 1
            ready.user_left("window", idle_s=5)
        await clock.settle()

    asked_at = clock.now
    asyncio.run(run())
    assert len(sent) == 1
    assert clock.now - asked_at < 10


def test_who_saw_the_answer_and_then_left_is_not_notified(ready, clock, sent):
    async def run():
        ready.user_active("window")
        ready.observe(answer())
        ready.observe(SEEN)
        clock.now += 3
        # The last input came after the answer, and was not reported yet.
        ready.user_left("window", idle_s=1)
        await clock.settle()

    asyncio.run(run())
    assert sent == []


def test_it_waits_while_another_window_is_in_use(ready, clock, sent):
    ready.user_active("window")
    ready.user_active("phone")
    ready.user_left("window", idle_s=0)
    asked_at = clock.now
    observed(ready, clock, answer())
    assert len(sent) == 1
    assert clock.now - asked_at >= access_module._ACTIVE_S


def approval(**values):
    data = {
        "id": "a1",
        "session_id": "abc",
        "action_display_name": "Run command",
        "expires_at": time.time() + 120,
        **values,
    }
    return {"type": "security_approval_request", "data": data}


def test_an_approval_notifies_until_it_is_answered(ready, clock, sent):
    resolved = {"type": "security_approval_resolved", "data": {"id": "a2"}}
    observed(ready, clock, approval(), approval(id="a2"), resolved)
    [(_endpoint, message, ttl)] = sent
    assert message["body"] == "Run command · Chat abc" and message["tag"] == "a1"
    assert message["url"] == "https://one.example/session/abc"
    assert 90 < ttl <= 120


def test_a_phone_that_turned_notifications_off_is_not_asked(ready, clock, monkeypatch):
    async def gone(*args, **kwargs):
        raise push.SubscriptionGone()

    monkeypatch.setattr(access_module.push, "send", gone)
    assert ready.can_ask()
    observed(ready, clock, answer())
    assert not ready.can_ask()


def test_use_through_another_app_counts_as_use():
    """What the user writes in an app connected through ACP is not a reason to
    call them to the phone; what the app asks by itself says nothing."""
    from aiohttp import WSMsgType

    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    class Socket:
        def __init__(self, *kinds):
            self.kinds = list(kinds)

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self.kinds:
                raise StopAsyncIteration
            data = json.dumps({"type": self.kinds.pop(0)})
            return SimpleNamespace(type=WSMsgType.TEXT, data=data)

        async def send_str(self, text):
            pass

    async def used(*kinds):
        uses, left, channels = [], [], []

        async def nothing(*args):
            pass

        async def detach(ws):
            await channels.pop().close()

        adapter = SimpleNamespace(
            _acp=SimpleNamespace(
                closed=False,
                allowed=lambda: True,
                attach=lambda ws, channel: channels.append(channel),
                handle=nothing,
                detach=detach,
            ),
            _phone=SimpleNamespace(
                user_active=lambda ws: uses.append(ws), user_left=left.append
            ),
            run_task=asyncio.ensure_future,
        )
        socket = Socket(*kinds)
        await BrowserAdapter._serve_acp(adapter, socket)
        assert left == [socket] and set(uses) <= {socket}
        return len(uses)

    assert asyncio.run(used("session_open", "status", "session_list")) == 0
    assert asyncio.run(used("message", "security_approval_response")) == 2


def test_the_page_for_a_phone_names_the_phone_and_no_port():
    from app.instance import inject_runtime_config

    page = inject_runtime_config(b"<head></head>", 7926, "ab</script>c").decode()
    config = page.split("window.__CRAFTBOT__=", 1)[1].split("</script>", 1)[0]
    assert json.loads(config) == {"phone": "ab</script>c", "mascotColors": None}


def test_preview_is_one_plain_line():
    assert preview("# Title\n\n- **a** `b`\n```\nx\n```") == "Title - a b"
    assert preview("Done:\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\nBye.") == "Done: Bye."
    assert preview("```\nprint(1)\n```") == "print(1)"
    assert len(preview("x" * 500)) == 180


def test_every_language_has_every_text():
    from pathlib import Path

    import app.i18n

    folder = Path(app.i18n.__file__).parent
    catalogs = {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in folder.glob("ui_messages.*.json")
    }
    english = {k for k in catalogs["ui_messages.en.json"] if k.startswith("phone_")}
    assert english
    for name, catalog in catalogs.items():
        assert english <= catalog.keys(), name
