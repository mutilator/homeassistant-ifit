# iFIT Bluetooth integration for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://github.com/hacs/integration)

`ifit` is a _custom component_ for [Home Assistant](https://www.home-assistant.io/). It monitors iFIT treadmills (NordicTrack, ProForm and others) over Bluetooth, locally, with no iFIT account or cloud.

If you allow it, it can also **change the speed and incline while the belt is running**. This is off by default. It can't start or stop the belt.

## Supported devices

Treadmills whose console advertises over Bluetooth as `I_TL`, the kind that the iFIT app ("iFIT Workouts" on Google Play) connects to.

| Treadmill | Monitoring | Changing speed and incline |
|---|---|---|
| NordicTrack T 6.5 | Works | Works |
| Others with an `I_TL` console | Should work, untested | Should work, untested |

Changing the speed and incline follows what other projects do with real `I_TL` consoles (see [docs/protocol.md](docs/protocol.md)). If you try it, or have another model, please [open an issue](https://github.com/mutilator/homeassistant-ifit/issues) with what you see, good or bad.

Treadmills with a built-in iFIT touchscreen often have no such Bluetooth console and can't be used.

## Requirements

- Home Assistant 2025.8 or newer (tested with 2026.11.1).
- A Bluetooth adapter that can make **connections** and is within range of the treadmill. Either works:
  - an adapter on the Home Assistant host, or
  - an [ESPHome Bluetooth proxy](https://esphome.io/components/bluetooth_proxy.html) with `active: true`.

## Installation

### HACS (recommended)

**iFIT Bluetooth** is in the [HACS](https://hacs.xyz/) default store, so you don't need to add a custom repository.

[![Open this repository in HACS on your Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=mutilator&repository=homeassistant-ifit&category=integration)

1. Use the button above, or open **HACS** in Home Assistant and search for **iFIT Bluetooth**.
2. Select **Download**.
3. Restart Home Assistant.

### Manual

1. Copy `custom_components/ifit` into your `config/custom_components/` folder.
2. Restart Home Assistant.

### Add your treadmill

Switch the treadmill on, and close the iFIT app on your phone or tablet. The treadmill is discovered automatically: go to **Settings → Devices & services** and confirm it. You can also add it by hand with **Add integration → iFIT Bluetooth**.

The treadmill is named after the four-digit code its console shows when pairing, for example "Treadmill 12AB".

## Using it together with the iFIT app

The treadmill accepts **one Bluetooth connection at a time**. While Home Assistant is connected, the iFIT app can't find the treadmill. While the app is connected, Home Assistant can't read it.

Turn the **Monitoring** switch off before using the app. Home Assistant then disconnects and stays away until you turn it on again. An automation can do this for you, for example from a button or an NFC tag on the treadmill.

## How it works

Home Assistant connects when the treadmill is switched on, and stays connected until it is switched off. It reads every 2 seconds during a workout, every 5 seconds otherwise, and every 30 seconds while the console sleeps. The console's own buttons keep working as usual.

Workouts are recognised whether you start them on the console or otherwise. A warm-up and cool-down are part of the workout. If the connection drops or the safety key is pulled during a workout, it counts as finished when it doesn't go on within 3 minutes. Anything under 30 seconds isn't counted as a workout.

## Entities

| Entity | Notes |
|---|---|
| Status | `idle`, `running`, `warm_up`, `cool_down`, `paused`, `summary`, `safety_key_out`, `sleeping`, `service`, `demo`, `locked` |
| Running | On while the belt is running |
| Speed, Incline | `I_TL` consoles don't report the belt's measured speed, so this is the speed it is set to |
| Distance, Duration, Calories | Of the current workout; they start again at 0 with the next |
| Heart rate | From the hand grips or a monitor paired with the treadmill; the `source` attribute says which |
| Power | The console's estimate. Disabled by default |
| Last workout | When it ended. Attributes: `started_at`, `duration` (s), `distance` (m), `calories`, `average_speed`, `max_speed` (km/h), `max_incline` (%), `average_heart_rate`, `max_heart_rate` |
| Connectivity | Whether Home Assistant is connected |
| Monitoring | Switch; see above |
| Target speed, Target incline | What the belt is set to. Only if you allow control; see below |

The device page, here with **Power** enabled and control allowed:

![Treadmill device page in Home Assistant, showing its controls, sensors, Monitoring switch and Connectivity](docs/images/entities.png)

Live values are unavailable while the treadmill is off. **Last workout** is kept, also through restarts. Home Assistant shows speed and distance in your own units; you can change them per entity.

## Changing the speed and incline

Treadmills accept changes only after an **activation code**, which the iFIT app sends without showing it. You don't need to look it up: the integration works it out from the treadmill's own answers.

1. Switch the treadmill on and check that **Connectivity** is on.
2. Go to **Settings → Devices & services → iFIT Bluetooth → Configure** and turn on **Allow changing speed and incline**. The code is tried right away.
3. If the treadmill refuses it, you are asked for a code. Enter the one the iFIT app sends to your treadmill (72 hexadecimal characters) if you have captured it; otherwise please open an issue with the diagnostics file.

This adds **Target speed** and **Target incline**:

- They work only while the belt is running. Start it on the console as usual.
- They stay within the limits that the treadmill itself reports. Without those limits they are unavailable.
- Every change is read back. If the treadmill refuses or ignores it, the action fails with an error.
- They also show changes made on the console, whose buttons, START and STOP included, keep working.

**Be careful with automations:** they change the belt under whoever is running on it. Try it for the first time standing beside the belt, with the safety key within reach, and in small steps.

## What it writes to your treadmill

Monitoring only reads: it identifies the console and reads its values, as iFIT's app does. Beyond that, the integration sends only these writes:

| Write | When | Checked on | Observed effect |
|---|---|---|---|
| Activation code (command `90`) | When you allow control, before the first change of each connection, and on a console that refuses to be read without it | NordicTrack T 6.5, console firmware 0.1.06122017.0908 | Accepted. The treadmill then took speed and incline changes. |
| Target speed (command `02`, field 0) | Only if you allow control, when you or an automation change **Target speed** while the belt is running | Same treadmill | The belt changed speed, and the new speed was read back. |
| Target incline (command `02`, field 1) | Only if you allow control, when you or an automation change **Target incline** while the belt is running | Same treadmill | The incline changed, and the new incline was read back. |

**Other treadmills with an `I_TL` console haven't been checked.** They get the same writes only if you turn on **Allow changing speed and incline** yourself. If you do, please report what happens.

It never writes the workout mode, which starts and stops the belt, and never sends the console's calibration, firmware-update or bootloader commands. The tests fail if it tries.

```yaml
# Slow down when the heart rate stays too high
triggers:
  - trigger: numeric_state
    entity_id: sensor.treadmill_12ab_heart_rate
    above: 165
    for: "00:00:30"
conditions:
  - condition: numeric_state
    entity_id: number.treadmill_12ab_target_speed
    above: 6
actions:
  - action: number.set_value
    target:
      entity_id: number.treadmill_12ab_target_speed
    data:
      value: 6
```

Target speed uses the units of your Home Assistant, mph or km/h, and so do the values in your automations (the example is in km/h). You can choose another unit in the entity's settings.

## Automations

Two events are fired:

- `ifit_workout_started`
- `ifit_workout_finished`, with the same data as the attributes of **Last workout**, plus `ended_at`

Both include `device_id` and `address`. Distances are in metres, durations in seconds and speeds in km/h.

```yaml
triggers:
  - trigger: event
    event_type: ifit_workout_finished
actions:
  - action: notify.notify
    data:
      message: >
        Workout done: {{ (trigger.event.data.distance / 1000) | round(2) }} km
        in {{ (trigger.event.data.duration / 60) | round }} minutes
```

```yaml
# Fan on while running
triggers:
  - trigger: state
    entity_id: binary_sensor.treadmill_12ab_running
    to: "on"
actions:
  - action: fan.turn_on
    target:
      entity_id: fan.gym
```

Ready to use in [examples/](examples/README.md): workouts you start from a dashboard, with Home Assistant setting the speed and incline of each interval; a log of how much of each workout you ran; and notifications.

![The example treadmill dashboard, with the last workout, the workouts to start, a run/walk workout of your own, and a table and charts of progress](docs/images/treadmill-dashboard.png)

## Security and privacy

The treadmill uses no Bluetooth pairing or encryption, and its activation code can be worked out from its own answers. So anyone within range can connect to it, read it and change it. This is a property of the treadmill, not of this integration.

Some consoles may refuse even to be read until they get the activation code. The integration then sends it, also if you don't allow control. That makes the console answer; it doesn't start or change anything.

## Troubleshooting

- **Treadmill not discovered:** check that it is on, that no phone or tablet is connected to it, and that a Bluetooth adapter or proxy that supports connections is near it.
- **Connectivity stays off:** check the **Monitoring** switch, and close the iFIT app.
- **"The treadmill accepted the change but did not apply it":** nothing has changed. Please open an issue with a debug log.
- **To share logs when reporting an issue:** enable debug logging for `custom_components.ifit`. The log then shows every byte sent and received, your workout values included, so don't post it unredacted. Attach the diagnostics file too. It leaves out your workout values and the treadmill's name and address.

## Credits

The protocol was worked out by others: [zwifit](https://github.com/dawsontoth/zwifit), [ianchi/ifit](https://github.com/ianchi/ifit), [STRIDE](https://github.com/keranm/strideApp), [OpenFit](https://github.com/BaconWappedBitcoin/openfit) and [qdomyos-zwift](https://github.com/cagnulein/qdomyos-zwift).

## Disclaimer

Not affiliated with or endorsed by iFIT Health & Fitness, NordicTrack or ProForm. Not a safety device: always use the treadmill's safety key.
