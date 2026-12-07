"""The HTTP side: what the kiln and other clients get, and what goes to MQTT."""
import pytest
from aiohttp.test_utils import TestClient, TestServer

from skutt_kiln_mqtt.server import CLOUD_REPLY, make_app
from tests.conftest import complete_body

STATE = "skutt_kiln/100000001/state"
EXPECTED_REPLY = b'{"success":true,"message":"Request to API is not encoded"}'  # both clouds, 2026-12-05


def client_for(forwarder, publisher, allowed):
    app = make_app(forwarder, publisher, allowed=allowed, publish_paths={"/firings"},
                   reply_paths={"/firings", "/ingestion"})
    return TestClient(TestServer(app))


@pytest.fixture
async def http(forwarder, publisher):
    async with client_for(forwarder, publisher, frozenset({"127.0.0.1"})) as c:
        yield c


async def test_the_reply_is_the_cloud_reply_byte_for_byte():
    assert CLOUD_REPLY == EXPECTED_REPLY


async def test_an_upload_to_firings(http, publisher):
    r = await http.post("/firings", data=complete_body(), headers={"Content-Type": "application/json"})
    assert r.status == 200
    assert await r.read() == EXPECTED_REPLY
    assert r.headers["Content-Type"] == "application/json; charset=utf-8"
    assert STATE in publisher.topics()


async def test_ingestion_gets_the_reply_but_publishes_nothing(http, publisher):
    r = await http.post("/ingestion", data=complete_body())
    assert r.status == 200
    assert await r.read() == EXPECTED_REPLY
    assert publisher.messages == []


async def test_an_unknown_path(http, publisher):
    r = await http.post("/other", data=complete_body())
    assert r.status == 404
    assert publisher.messages == []


async def test_a_client_that_is_not_allowed(forwarder, publisher):
    async with client_for(forwarder, publisher, frozenset({"192.168.10.204"})) as c:
        r = await c.post("/firings", data=complete_body())
        assert r.status == 403
    assert publisher.messages == []


async def test_all_clients_when_the_list_is_empty(forwarder, publisher):
    async with client_for(forwarder, publisher, frozenset()) as c:
        r = await c.post("/firings", data=complete_body())
        assert r.status == 200


async def test_mqtt_down_still_gives_the_kiln_its_reply(http, publisher):
    publisher.connected = False
    r = await http.post("/firings", data=complete_body())
    assert r.status == 200
    assert await r.read() == EXPECTED_REPLY


async def test_health_from_inside_the_container(forwarder, publisher):
    async with client_for(forwarder, publisher, frozenset({"192.168.10.204"})) as c:
        assert (await c.get("/healthz")).status == 200
        publisher.connected = False
        assert (await c.get("/healthz")).status == 503
