"""The MQTT client against a real Mosquitto broker. Set MQTT_TEST_HOST to run (scripts/test.sh does)."""
import asyncio
import os

import aiomqtt
import pytest

from skutt_kiln_mqtt.forwarder import PublishError
from skutt_kiln_mqtt.mqtt import MqttPublisher

HOST = os.environ.get("MQTT_TEST_HOST")
pytestmark = pytest.mark.skipif(not HOST, reason="MQTT_TEST_HOST is not set")
STATUS = "skutt_kiln_test/status"


async def retained(topic: str) -> str:
    """The retained payload on `topic`, read with a separate client."""
    async with aiomqtt.Client(HOST) as c:
        await c.subscribe(topic)
        async with asyncio.timeout(5):
            async for message in c.messages:
                return message.payload.decode()


@pytest.fixture
async def publisher():
    connects = asyncio.Event()

    async def on_connect():
        connects.set()

    p = MqttPublisher(HOST, 1883, None, None, STATUS, on_connect, retry_seconds=0.2)
    task = asyncio.create_task(p.run())
    async with asyncio.timeout(10):
        await connects.wait()
    yield p
    await p.close()
    task.cancel()


async def test_connect_sets_the_status_online(publisher):
    assert publisher.connected is True
    assert await retained(STATUS) == "online"


async def test_a_message_is_retained(publisher):
    await publisher.publish("skutt_kiln_test/1/state", '{"status": "Complete"}')
    assert await retained("skutt_kiln_test/1/state") == '{"status": "Complete"}'


async def test_close_sets_the_status_offline():
    p = MqttPublisher(HOST, 1883, None, None, STATUS, lambda: asyncio.sleep(0), retry_seconds=0.2)
    task = asyncio.create_task(p.run())
    async with asyncio.timeout(10):
        while not p.connected:
            await asyncio.sleep(0.05)
    await p.close()
    task.cancel()
    assert await retained(STATUS) == "offline"
    with pytest.raises(PublishError):
        await p.publish("skutt_kiln_test/x", "y")


async def test_no_broker_is_not_connected_and_publish_fails():
    p = MqttPublisher("127.0.0.1", 1, None, None, STATUS, lambda: asyncio.sleep(0), retry_seconds=0.2)
    task = asyncio.create_task(p.run())
    await asyncio.sleep(0.5)
    assert p.connected is False
    with pytest.raises(PublishError):
        await p.publish("skutt_kiln_test/x", "y")
    task.cancel()
