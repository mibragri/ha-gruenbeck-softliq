# Grünbeck softliQ (unofficial)

A community integration for Grünbeck softliQ water softeners. It reads the softener's values and settings through the Grünbeck cloud. It is not affiliated with Grünbeck, and it may break whenever the cloud changes.

## Installation

Requires Home Assistant 2026.3 or newer (the integration ships its own brand icon, which older versions do not read).

1. In HACS, open **Custom repositories** and add `https://github.com/mibragri/ha-gruenbeck-softliq` as an **Integration**.
2. Install "Grünbeck softliQ (unofficial)" and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and choose "Grünbeck softliQ (unofficial)".

## Setup

Enter the email address and password of the account you use in the Grünbeck app. If the older "Grünbeck Cloud" integration is installed, the setup offers to take over its account. The credentials are copied inside Home Assistant and are never shown.

## Entities

**Sensors:** salt range, salt consumption, salt used on the last reported day, remaining capacity (and as a volume), current flow, soft water total, water used on the last reported day, number of regenerations, regeneration step and the time remaining in it, next regeneration, last service, days until next service, raw water hardness, soft water hardness, and the time of the last live value.

**Binary sensors:** error, cloud connection, live connection.

**Selects:** operating mode (eco, comfort, power, individual), regeneration mode (automatic or fixed times), hardness unit, and an operating mode for each weekday.

**Numbers:** raw water hardness setting and soft water hardness setting.

**Times:** up to three regeneration times for each weekday, used in the fixed-times mode.

**Switches:** automatic daylight saving time, buzzer on error, push notifications, email notifications.

**Button:** start regeneration.

The weekday operating modes and the regeneration times are disabled by default. Enable them in the entity settings if you need them.

## How live values work

The Grünbeck cloud only delivers live values (current flow, regeneration step and similar) while a live session is open. The integration opens one shortly after start, then a short session of about 60 seconds every 5 minutes. It repeats a session at once while water flows or a regeneration runs. During a fault it tries every 15 minutes. There is no permanent connection.

## When live values stop

If no live values arrive, "Live connection" turns off and the live sensors become unavailable. If for 3 hours the cloud refuses to start live sessions (HTTP 5xx) while everything else works, a repair notice suggests switching the softener off at the mains for about 30 seconds: this is the softener's own cloud connection hanging. Network problems do not raise that notice.

Example automation, using the live connection sensor staying `off` for 3 hours:

```yaml
automation:
  - alias: Softener live values missing
    triggers:
      - trigger: state
        entity_id: binary_sensor.softener_live_connection
        to: "off"
        for: "03:00:00"
    actions:
      - action: notify.notify
        data:
          message: "The softener has delivered no live values for 3 hours."
```

Replace `softener` with the name of your device.

## Events

When the softener reports an error, the event `gruenbeck_softliq_error` is fired with the fields `entry_id`, `code`, `message`, `description`, `type` and `date`.

## Not included

Installer and service parameters.

## Removal

1. Go to **Settings → Devices & services**, open "Grünbeck softliQ (unofficial)" and delete the entry (⋮ → **Delete**). This also removes its devices, entities and repair notices.
2. In HACS, open the integration and choose **Remove**.
3. Restart Home Assistant.

## Privacy

Your credentials stay in Home Assistant and go only to Grünbeck's sign-in service. Logs and diagnostics are redacted.

## Credits

The knowledge of how the Grünbeck cloud works (sign-in flow, API endpoints, live-value sessions) comes from the MIT-licensed [pygruenbeck_cloud](https://github.com/p0l0/pygruenbeck_cloud) library and the [hagruenbeck_cloud](https://github.com/p0l0/hagruenbeck_cloud) integration by p0l0. This integration is a separate implementation; no code was taken from either project. Thank you for working out the protocol.

## Trademarks

This is an independent community project. It is not affiliated with, endorsed by or supported by Grünbeck AG. "Grünbeck", "softliQ" and the product names mentioned here are trademarks of their respective owners and are used only to say which devices the integration works with. The integration icon is original artwork made for this project (drawn by `tools/brand_icon.py`), not the manufacturer's logo.

## License

MIT
