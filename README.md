# skutt-kiln-mqtt

This container connects a Skutt kiln with a Bartlett Genesis controller (for example, the KilnMaster Touchscreen) to MQTT and Home Assistant. The data stays on your local network. It does not go through the KilnLink cloud.

## How it operates

The kiln sends its full status each 60 seconds. It uses plain HTTP, with no authentication. It sends the same JSON body to two cloud hosts:

- `kiln.bartinst.com/firings` (Bartlett, used by the KilnLink app)
- `api.skutt.com/ingestion` (Skutt)

This container replaces the two hosts on your network:

1. Your DNS server sends the two host names to the address of this container.
2. The container receives each upload. It replies to the kiln with the same text as the clouds: `{"success":true,"message":"Request to API is not encoded"}`.
3. The container publishes the values to MQTT. It also publishes Home Assistant MQTT discovery messages. Home Assistant then makes a device and its entities. You do not install an integration.

The container does not send data to the clouds, with one exception: the KilnLink option below. Without that option, the KilnLink app does not get new data while you use this container.

## During a firing

During a firing, the kiln does not send plain JSON. Each 30 seconds it sends an encrypted body, `{"data":"..."}`, to `kiln.bartinst.com/firings` only. Only the KilnLink cloud can decrypt it. The container always gives the kiln its usual reply. You can choose what the container does with the data:

- **No KilnLink login (default):** each encrypted upload shows that the kiln is on and firing. `status` is `Firing`, and the live values (temperature, step, set point, time remaining) are unknown. When the firing ends, the kiln sends plain JSON again, and the results of the firing come in (time, cost, peak).
- **With a KilnLink login** (`KILNLINK_EMAIL` and `KILNLINK_PASSWORD`): the container sends each encrypted upload, without a change, to `kiln.bartinst.com`. Then it reads the decrypted values from the KilnLink API, as the KilnLink app does. You get the live values during the firing, and `time_remaining` is the time that the controller calculates.

With a KilnLink login, these items go to the cloud:

- the encrypted uploads during a firing;
- the login and the reads of the KilnLink API.

The plain uploads (when the kiln does not fire) stay on your network. The kiln always gets its reply from the container, not from the cloud. Thus, the cloud cannot send commands or firmware to the kiln.

Your DNS server sends `kiln.bartinst.com` to the container. Thus, the container must use a public DNS server (for example, `dns: [1.1.1.1, 1.0.0.1]` in Docker Compose). If not, the container sends the uploads to itself. At startup, the container logs a warning if `kiln.bartinst.com` resolves to an address on your network. With a public DNS server, Docker still resolves the names of the other containers (for example, `mqtt`).

## Requirements

- An MQTT broker (for example, Mosquitto) and the Home Assistant MQTT integration.
- A DNS server where you can set rewrites (for example, AdGuard Home or Pi-hole).
- Port 80 on a LAN address for the container. If port 80 on your Docker host is in use, give the container its own address (see `docker-compose.example.yml`).
- A DHCP reservation for the kiln, if you use `ALLOWED_CLIENTS`.

## Installation

1. Copy `docker-compose.example.yml` and change the addresses, the interface and the MQTT settings.
2. Make the data folder writable for user 1000 (`chown 1000 kiln-mqtt`). If the folder is not writable, the container operates, but a restart loses the state.
3. Start the container.
4. In your DNS server, set `kiln.bartinst.com` and `api.skutt.com` to the address of the container.
5. Wait one minute. Home Assistant shows the device with the name of `KILN_NAME` when the kiln is on.

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `MQTT_HOST` | `mqtt` | The MQTT broker |
| `MQTT_PORT` | `1883` | The port of the broker |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | none | The login for the broker |
| `KILN_NAME` | `Kiln` | The device name. It also gives the entity IDs, for example `sensor.kiln_temperature`. A second kiln gets `<name> <serial>`. |
| `ALLOWED_CLIENTS` | all | IP addresses that can send uploads, separated by commas. Other clients get 403. |
| `SILENCE_SECONDS` | `180` | The time with no upload before the kiln is "Off" |
| `TOPIC_PREFIX` | `skutt_kiln` | The first part of each MQTT topic |
| `DISCOVERY_PREFIX` | `homeassistant` | The Home Assistant discovery prefix |
| `LISTEN_PORT` | `80` | The HTTP port in the container |
| `STATE_FILE` | `/data/state.json` | The state file |
| `LOG_LEVEL` | `INFO` | The log level |
| `KILNLINK_EMAIL`, `KILNLINK_PASSWORD` | none | Your KilnLink login. With both, the container sends the encrypted uploads to KilnLink during a firing and reads the values back (see "During a firing"). |

## MQTT topics

| Topic | Content |
|---|---|
| `skutt_kiln/status` | `online` or `offline` (retained; `offline` is the last will) |
| `skutt_kiln/<serial>/state` | The values that Home Assistant uses (JSON, retained) |
| `skutt_kiln/<serial>/upload` | The upload from the kiln, with `received_at` and `client` (JSON, retained). During a firing with a KilnLink login, it is the decrypted values from KilnLink, with `client` set to `kilnlink`. |
| `skutt_kiln/unparsed` | An upload that the container cannot read |
| `homeassistant/device/skutt_kiln_<serial>/config` | The discovery message (retained) |

## Entities

The entity IDs are `<domain>.<name>_<key>`.

| Key | Type | Value |
|---|---|---|
| `temperature` | sensor | The kiln temperature (the mean of the zones that have a probe) |
| `zone_1` to `zone_3` | sensor | The temperature of each zone (only for a kiln with more than one zone) |
| `status` | sensor | The kiln mode (for example, `Idle`, `Firing`, `Complete`), or `Off`. Attributes: `interrupted`, `last_upload`, `error`. |
| `set_point`, `step`, `hold_time` | sensor | The set point, the step (for example, "Ramp 2 of 6") and the hold time, only during a firing |
| `time_remaining`, `estimated_end` | sensor | Only during a firing: the controller's time remaining (with a KilnLink login), or an estimate from the program steps |
| `firing_time`, `firing_cost`, `peak_temperature` | sensor | The values of the current or last firing. When the kiln is `Idle`, they stay the values of the last firing. |
| `firing_started`, `firing_ended` | sensor | The start and end times of the current or last firing |
| `program` | sensor | The program name. Attributes: `type`, `cone`, `speed`, `cone_step`, `alarm_temperature`, `steps`. |
| `firings` | sensor | The number of firings |
| `firing` | binary sensor | On during a firing |
| `problem` | binary sensor | On when the kiln reports an error, or when an upload cannot be read |
| `online` | binary sensor | On when the kiln sends uploads |
| `last_upload`, `board_temperature`, `amps_1` to `amps_3`, `no_load_voltage`, `full_load_voltage`, `error_code` | sensor | Diagnostic values. The amps entities are disabled by default. |

## When the kiln is off

The kiln has no "off" message. When you set the kiln to off, its Wi-Fi also stops, and the uploads stop.

- After `SILENCE_SECONDS` with no upload, `status` shows `Off` and `online` is off. This is not a fault, and `problem` stays off.
- The live values (temperature, zones, set point, step, time remaining, board temperature, amps) become unknown. The values of the last firing stay.
- If the last upload was during a firing, `firing` stays on and the `status` attribute `interrupted` becomes true. This shows that the kiln lost contact during a firing.
- When the container stops, all entities become unavailable.

## Limits

- Without a KilnLink login, the time remaining is an estimate from the program steps. For one firing from 2023, it gave 468 minutes, and the KilnLink cloud gave 467 minutes. The meaning of the hold time in the upload is not confirmed.
- The container cannot decrypt the uploads during a firing. Without a KilnLink login, it shows no live values during a firing.
- With a KilnLink login, the live values depend on the cloud. If the cloud does not reply, the container shows the kiln as firing with unknown values. The cloud refuses an upload that is too old, so the container drops an upload that waited more than 15 seconds.
- If the container cannot read an upload that is not encrypted, `problem` comes on and the upload goes to `skutt_kiln/unparsed`.

## Development

Run all tests in Docker:

```bash
scripts/test.sh
```

The script runs the unit tests, the tests against a temporary Mosquitto, and the contract tests in the Home Assistant test harness.

## License

MIT
