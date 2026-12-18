# The iFIT console protocol ("FitPro") over Bluetooth

What this integration relies on, and how sure each part is. Checked on 2026-12-14.

## Sources

| Source | Licence | What it adds |
|---|---|---|
| [zwifit](https://github.com/dawsontoth/zwifit) | MIT | Framing, commands, field converters |
| [ianchi/ifit](https://github.com/ianchi/ifit) | MIT (README) | Version, part and serial number replies; monitoring needs no activation |
| [STRIDE](https://github.com/keranm/strideApp/blob/main/protocol/FITPRO_PROTOCOL.md) | Apache-2.0 | Field and mode names, security block, the unlock calculation (over USB) |
| [OpenFit](https://github.com/BaconWappedBitcoin/openfit) | GPL-3.0 | Captures of a NordicTrack T 6.5 with an `I_TL` console, and its quirks |
| [qdomyos-zwift](https://github.com/cagnulein/qdomyos-zwift) | GPL-3.0 | Independent confirmation on more models |
| GATT dump of the NordicTrack T 6.5 (`I_TL`) this was written for, 2026-02-07 | | Service, characteristics and advertisement |

This integration's code is its own. From the GPL projects it uses only facts about the protocol and published captures.

## Bluetooth

- Service `00001533-1412-efde-1523-785feabcd123`
  - `00001534-…` read, write: requests. It does **not** offer write-without-response.
  - `00001535-…` read, notify: replies.
- Advertisement: company id 421, data ending in `DD` and the console's four-digit code, low byte first. `…DD BA DB` is code `DBBA`. Some consoles don't advertise the service.
- No pairing.

## Layers

**Chunks** of 20 bytes:

```
FE 02 LL NN          header: LL = message length, NN = chunks including this one
II SS <SS bytes>     II = 0, 1, ... and FF for the last; SS at most 18
```

Request chunks after the header must be padded to 20 bytes, or the console answers `01 00 00 00`. Padding in replies holds stale bytes.

**Message:** `02 04 02 LL` + frame for requests, `01 04 02 LL` + frame for replies.

**Frame:** `device length command content checksum`. `length` is the whole frame and `checksum` the low byte of the sum of everything before it. The first content byte of a reply is a status: 2 is done, 4 failed, 8 security block.

Devices: 2 is the console in general, 4 a treadmill, 5 an incline trainer. The reply to `81` comes from the console's own address, which is used from then on.

## Start of a connection

The console answers reads only after this sequence, which is the iFIT app's:

| Command | To | Content | Reply data (after the status) |
|---|---|---|---|
| `81` DeviceInfo | 2 | | `[0]` software version, `[2:6]` serial, `[8]` bitmap size, `[9:]` bitmap of supported fields |
| `80` SupportedDevices | 4 | | |
| `88` SupportedCommands | 4 | | |
| `82` SystemInfo | 2 | `00 00 00` (older: `00 00`) | `[3:7]` model, `[7:11]` part number |
| `84` VersionInfo | 2 | `00 00` | `[0]` library version, `[3:]` firmware text |

## Reading

Command `02` with content `00` (nothing to write), the size of a bitmap, and the bitmap of fields to read. The reply holds the values in ascending field order.

| Field | | Size | Encoding |
|---|---|---|---|
| 0 | Target speed | 2 | unsigned, 0.01 km/h |
| 1 | Target incline | 2 | **signed**, 0.01 % |
| 3 | Watts | 2 | |
| 4 | Distance of this workout | 4 | m |
| 10 | Pulse | 4 | bpm, average, count, source (1 hand grips, 4 Bluetooth) |
| 12 | Mode | 1 | see `models.py` |
| 16 / 17 | Actual speed / incline | 2 | as 0 and 1 |
| 20 | Time of this workout | 4 | s |
| 21 | Calories of this workout | 4 | × 1024 / 10⁸ kcal |
| 27 / 28, 30 / 31 | Maximum / minimum incline, speed | 2 | as 0 and 1 |
| 34 / 35 | Idle / pause timeout | 2 | s |
| 36 | Units | 1 | 1 = metric |
| 69 / 70 | Motor total distance / total time | 4 | units unconfirmed, so only in diagnostics |

Quirks:

- **Field 49 (maximum pulse) is never answered** by an `I_TL`, although it lists it as supported. A read that includes it gets no reply at all.
- One field the console refuses fails the whole read. The session then tries them one by one.
- `I_TL` reports an actual speed of 0 with the belt running. The target speed is used instead.
- Mode 8 (safety key out) comes in short bursts, or on a T 6.5 for as long as the key is out. Distance and time are 0 at once.
- Field 20 (time) runs down from 5:00 during the warm-up (mode 10) of a T 6.5, while the distance goes up. What both do when the warm-up ends, and during a cool-down, hasn't been seen yet.

## Activation

Command `90` to the console's own address, with a 36-byte code. Status 2 means activated. A wrong code is refused or not answered at all.

iFIT's app calculates the code from the replies to `81`, `82` and `84`, and so does `protocol.compute_activation_code`. The test checks it against what the app sent to a real T 6.5. Boards with software version 75 or lower need no code.

It is needed for changes. Sources disagree on reading: over Bluetooth, OpenFit and qdomyos-zwift read `I_TL` consoles without it, while STRIDE saw a locked board refuse reads over USB with status 8. So the code is sent only before the first change of a connection, and in answer to a status 8. A board can lock itself again at any time.

## Changing the speed and incline

Command `02` with a bitmap of the fields to write, their values, and an empty read section:

```
04 09 02  01 01  BC 02  00  CF      target speed 7.00 km/h
04 09 02  01 02  BC 02  00  D0      target incline 7.00 %
```

Without the final `00` the console doesn't answer and drops the connection. The answer is a bare status. Status 8 means the change was **not** applied: the session activates and sends it once more.

"Done" doesn't prove that the belt follows:

- While the console is idle, a new speed is accepted and ignored (STRIDE). A speed of 0 is refused while running (OpenFit). So changes are sent only while the mode says that the belt is running, and within the limits in fields 27, 28, 30 and 31.
- OpenFit's notes say that a console ignores changes until it is *armed* (field 108 set to 1, field 95 set to 0). STRIDE and ianchi/ifit change the speed without that. Arming also hands the console's START button over to the app, so this integration doesn't do it. It reads the target back instead, and reports a change that was ignored.

## Never sent

- Any field other than 0 and 1. The mode (12) in particular, which starts and stops the belt. `protocol.write_content` refuses them.
- Commands `06` (calibrate), `09` (firmware update; `02 04 09 0F` alone resets the board) and `38` (bootloader).

The fake console in the tests fails on all of these.

## Confirmed on hardware

- Changes during a workout started on the console work without arming, for both speed and incline, on a NordicTrack T 6.5 with console firmware 0.1.06122017.0908. OpenFit, which changes the speed of a T 6.5, always arms it first.

## Not confirmed yet

1. Units of fields 69 and 70.
