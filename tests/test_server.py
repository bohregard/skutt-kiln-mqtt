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


async def test_an_encoded_upload_gets_the_reply_at_once_while_the_cloud_is_slow(tmp_path, publisher):
    """The kiln must never wait for the cloud: the relay runs on its own worker."""
    import asyncio
    import time
    from datetime import timedelta

    from skutt_kiln_mqtt.discovery import Topics
    from skutt_kiln_mqtt.forwarder import Forwarder
    from skutt_kiln_mqtt.tracker import Tracker

    class SlowCloud:
        async def relay(self, body):
            await asyncio.sleep(5)
            return 200

        async def kilns(self):
            return []

    tracker = Tracker(kiln_name="Calcifer", silence=timedelta(seconds=180), state_file=tmp_path / "s.json")
    fw = Forwarder(tracker, publisher, Topics("skutt_kiln", "homeassistant"), "1.1.0", cloud=SlowCloud())
    worker = asyncio.create_task(fw.relay_worker())
    try:
        async with client_for(fw, publisher, frozenset()) as http:
            start = time.monotonic()
            r = await http.post("/firings", data=b'{"data":"2tvYtnoLH4v41anj8nBhi5pOjebgH2SVRckJm7WDrDBeQ6+ZuhQ="}')
            assert r.status == 200
            assert await r.read() == EXPECTED_REPLY
            assert time.monotonic() - start < 1
            r = await http.post("/firings", data=b'{"data":"AAAA"}')  # the next one too
            assert time.monotonic() - start < 1
    finally:
        worker.cancel()
