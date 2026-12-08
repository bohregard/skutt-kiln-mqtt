"""Start the forwarder: MQTT connection, HTTP server for the kiln, and the silence monitor."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from datetime import timedelta
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

from . import __version__
from .config import Config, ConfigError
from .discovery import Topics
from .forwarder import Forwarder
from .kilnlink import RELAY_URL, KilnLink, local_addresses
from .mqtt import MqttPublisher
from .server import make_app
from .tracker import Tracker

_LOGGER = logging.getLogger("skutt_kiln_mqtt")
TICK_SECONDS = 30


async def _ticker(forwarder: Forwarder) -> None:
    while True:
        await asyncio.sleep(TICK_SECONDS)
        await forwarder.tick()


async def main(config: Config) -> None:
    topics = Topics(config.topic_prefix, config.discovery_prefix)
    tracker = Tracker(config.kiln_name, timedelta(seconds=config.silence_seconds), config.state_file)
    forwarder: Forwarder | None = None

    async def on_connect() -> None:
        if forwarder is not None:
            await forwarder.republish()

    publisher = MqttPublisher(config.mqtt_host, config.mqtt_port, config.mqtt_username, config.mqtt_password,
                              topics.status, on_connect)
    session: aiohttp.ClientSession | None = None
    cloud: KilnLink | None = None
    if config.kilnlink:
        session = aiohttp.ClientSession()
        cloud = KilnLink(config.kilnlink_email, config.kilnlink_password, session)
        host = urlsplit(RELAY_URL).hostname or ""
        if looped := await local_addresses(host):
            _LOGGER.warning("%s resolves to %s on this network: the relay can reach this forwarder, not "
                            "KilnLink. Give the container a public DNS server.", host, ", ".join(looped))
    forwarder = Forwarder(tracker, publisher, topics, __version__, cloud=cloud)
    app = make_app(forwarder, publisher, allowed=config.allowed_clients, publish_paths=config.publish_paths,
                   reply_paths=config.reply_paths)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.listen_port).start()
    _LOGGER.info("skutt-kiln-mqtt %s: HTTP on port %s, MQTT %s:%s, allowed clients: %s, KilnLink relay: %s",
                 __version__, config.listen_port, config.mqtt_host, config.mqtt_port,
                 ", ".join(sorted(config.allowed_clients)) or "all", "on" if cloud else "off")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    tasks = [asyncio.create_task(publisher.run()), asyncio.create_task(_ticker(forwarder))]
    if cloud is not None:
        tasks.append(asyncio.create_task(forwarder.relay_worker()))
    await stop.wait()
    _LOGGER.info("Stopping")
    await publisher.close()
    for task in tasks:
        task.cancel()
    for task in tasks:
        with contextlib.suppress(asyncio.CancelledError):
            await task
    await runner.cleanup()
    if session is not None:
        await session.close()


def run() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        config = Config.from_env(os.environ)
    except ConfigError as err:
        raise SystemExit(f"Configuration error: {err}") from None
    asyncio.run(main(config))


if __name__ == "__main__":
    run()
