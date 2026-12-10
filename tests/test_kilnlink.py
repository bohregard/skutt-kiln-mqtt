"""The KilnLink cloud client, against a fake cloud: relay, login and token, view, and the change of
a view kiln into the upload format. No test sends anything to the real cloud."""
import base64
import json
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from skutt_kiln_mqtt.kilnlink import KilnLink, KilnLinkError, to_upload
from skutt_kiln_mqtt.model import parse_upload

FIXTURES = Path(__file__).parent / "fixtures"
ENCODED = b'{"data":"2tvYtnoLH4v41anj8nBhi5pOjebgH2SVRckJm7WDrDBeQ6+ZuhQ="}'
NOW = 1_800_000_000.0


def jwt(exp: float) -> str:
    """A token with only the parts the client reads. The client never checks the signature."""
    part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'none'})}.{part({'exp': int(exp), 'token_use': 'id'})}.sig"


def view() -> dict:
    return json.loads((FIXTURES / "kilnlink_view_firing.json").read_text())


class FakeCloud:
    def __init__(self) -> None:
        self.relayed: list[tuple[bytes, dict]] = []
        self.logins: list[dict] = []
        self.views: list[tuple[dict, dict]] = []
        self.token_lifetime = 4 * 3600
        self.view_status = 200
        self.reject_tokens: set[str] = set()
        self.clock = lambda: NOW
        app = web.Application()
        app.router.add_post("/firings", self.firings)
        app.router.add_post("/users/login", self.login)
        app.router.add_post("/kilns/view", self.kilns_view)
        self.server = TestServer(app)

    def url(self, path: str) -> str:
        return str(self.server.make_url(path))

    async def firings(self, request):
        self.relayed.append((await request.read(), dict(request.headers)))
        return web.json_response({"success": True, "data": {}})

    async def login(self, request):
        form = await request.post()
        self.logins.append(dict(form))
        if form.get("password") != "right":
            return web.json_response({"message": "wrong"}, status=401)
        token = jwt(self.clock() + self.token_lifetime) + f".{len(self.logins)}"
        return web.json_response({"token": token, "kiln_info": [{"id": "100000001", "name": "Kiln"}]})

    async def kilns_view(self, request):
        self.views.append((await request.json(), dict(request.headers)))
        if request.headers.get("x-access-token") in self.reject_tokens:
            return web.json_response({"message": "expired"}, status=401)
        if self.view_status != 200:
            return web.json_response({}, status=self.view_status)
        return web.json_response(view())


@pytest.fixture
async def cloud():
    c = FakeCloud()
    await c.server.start_server()
    yield c
    await c.server.close()


@pytest.fixture
async def session():
    async with aiohttp.ClientSession() as s:
        yield s


def client(cloud, session, password="right", clock=None) -> KilnLink:
    return KilnLink("user@example.com", password, session, relay_url=cloud.url("/firings"),
                    login_url=cloud.url("/users/login"), view_url=cloud.url("/kilns/view"),
                    clock=clock or (lambda: NOW))


async def test_the_relay_sends_the_body_and_the_kiln_headers_unchanged(cloud, session):
    status = await client(cloud, session).relay(ENCODED)
    assert status == 200
    body, headers = cloud.relayed[0]
    assert body == ENCODED
    assert headers["User-Agent"] == "Genesis"
    assert headers["Content-Type"] == "application/json"
    assert headers["Accept"] == "application/json"


async def test_the_relay_needs_no_login(cloud, session):
    await client(cloud, session).relay(ENCODED)
    assert cloud.logins == []


async def test_kilns_logs_in_and_reads_the_view(cloud, session):
    kilns = await client(cloud, session).kilns()
    assert [k["serial_number"] for k in kilns] == ["100000001"]
    assert cloud.logins == [{"email": "user@example.com", "password": "right"}]
    ids, headers = cloud.views[0]
    assert ids == {"ids": ["100000001"]}
    assert headers["x-app-name-token"] == "kiln-link"
    assert headers["x-access-token"].startswith(jwt(NOW + 4 * 3600))


async def test_the_token_is_used_again_until_it_nearly_expires(cloud, session):
    now = [NOW]
    kl = client(cloud, session, clock=lambda: now[0])
    await kl.kilns()
    now[0] += 3 * 3600  # one hour left
    await kl.kilns()
    assert len(cloud.logins) == 1
    now[0] += 3600 - 200  # less than 5 minutes left
    await kl.kilns()
    assert len(cloud.logins) == 2


async def test_a_rejected_token_logs_in_again_one_time(cloud, session):
    kl = client(cloud, session)
    await kl.kilns()
    cloud.reject_tokens.add(cloud.views[0][1]["x-access-token"])
    kilns = await kl.kilns()
    assert len(kilns) == 1
    assert len(cloud.logins) == 2


async def test_a_wrong_password_is_an_error_and_is_not_logged(cloud, session, caplog):
    with pytest.raises(KilnLinkError) as err:
        await client(cloud, session, password="wrong-secret").kilns()
    assert "wrong-secret" not in str(err.value)
    assert "wrong-secret" not in caplog.text


async def test_a_view_that_fails_is_an_error(cloud, session):
    cloud.view_status = 500
    with pytest.raises(KilnLinkError):
        await client(cloud, session).kilns()


async def test_a_cloud_that_does_not_answer_is_an_error(session):
    kl = KilnLink("user@example.com", "right", session, relay_url="http://127.0.0.1:9/firings",
                  login_url="http://127.0.0.1:9/users/login", view_url="http://127.0.0.1:9/kilns/view")
    with pytest.raises(KilnLinkError):
        await kl.relay(ENCODED)
    with pytest.raises(KilnLinkError):
        await kl.kilns()


def test_the_password_is_not_in_the_repr(session=None):
    kl = KilnLink("user@example.com", "s3cret", None)
    assert "s3cret" not in repr(kl)


# The view kiln in the upload format: the expected values come from the fixture by hand.

def test_a_view_kiln_as_an_upload():
    up_raw = to_upload(view()["kilns"][0])
    up = parse_upload(up_raw)
    assert up_raw["source"] == "kilnlink"
    assert up.serial == "100000001"
    assert up.mac == "a1b2c3d4e5f6"
    assert up.firmware == "SDI-1.17.0"
    assert up.mode == "Firing"
    assert up.temperature == 135
    assert up.set_point == 137
    assert up.step_text == "Ramp 1 of 6"
    assert up.firing_minutes == 69
    assert up.cost == 0.10  # cost_raw is cents; "cost" is a dollar text
    assert up.peak == 135
    assert up.remaining_minutes == 21 * 60 + 29
    assert up.firings == 179
    assert up.program.name == "Cone 05 8hr hold"
    assert up.program.steps[0].temperature == 212
    assert up.program.steps[0].hold_minutes == 8 * 60


def test_a_view_kiln_has_the_cone_without_the_word_cone():
    # The kiln sends "5"; the view sends "Cone 05".
    assert parse_upload(to_upload(view()["kilns"][0])).program.cone == "05"


@pytest.mark.parametrize("cone", ["5", "", None, 6])
def test_a_view_kiln_cone_without_the_word_cone_does_not_change(cone):
    kiln = view()["kilns"][0]
    kiln["program"]["cone"] = cone
    assert to_upload(kiln)["program"]["cone"] == cone


def test_a_view_kiln_with_only_the_dollar_cost():
    kiln = view()["kilns"][0]
    del kiln["status"]["firing"]["cost_raw"]
    kiln["status"]["firing"]["cost"] = "11.33"
    assert parse_upload(to_upload(kiln)).cost == 11.33


def test_a_view_kiln_with_no_serial_is_none():
    kiln = view()["kilns"][0]
    del kiln["serial_number"]
    assert to_upload(kiln) is None


# The DNS loop check: on a LAN that rewrites kiln.bartinst.com, the relay would reach the forwarder.

async def test_a_host_that_resolves_to_this_network_is_reported():
    from skutt_kiln_mqtt.kilnlink import local_addresses
    assert "127.0.0.1" in await local_addresses("localhost")


async def test_a_public_address_is_not_reported():
    from skutt_kiln_mqtt.kilnlink import local_addresses
    assert await local_addresses("1.1.1.1") == []


async def test_a_name_that_does_not_resolve_is_not_reported():
    from skutt_kiln_mqtt.kilnlink import local_addresses
    assert await local_addresses("no-such-host.invalid") == []
