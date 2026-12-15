# Changelog

All notable changes to the iFIT Bluetooth Home Assistant integration will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.1]

### Fixed

- A warm-up no longer counts as a new workout at every reading. The console's clock runs down during a warm-up, which was taken for a restart. Warm-up, run and cool-down are now one workout.
- Stopping with the safety key now finishes the workout after 3 minutes. It stayed open until the treadmill was next used or switched off.

## [1.1.0]

### Added

- Option to allow changing the speed and incline while the belt is running, with Target speed and Target incline entities. Off by default. Not yet tried on a real treadmill.
- The activation code this needs is worked out from the treadmill's own answers and tried when you turn the option on. If the treadmill refuses it, you can enter a code.

### Changed

- Diagnostics: `needed_unlock` is now `activated`.

### Removed

- The command-line tool.

## [1.0.0]

### Added

- First version: local, read-only Bluetooth monitoring of iFIT treadmills, with no account, activation code or cloud. Not yet tested on a real treadmill.
- Bluetooth discovery.
- Status, speed, incline, distance, duration, calories, heart rate and power, plus running and connectivity.
- Last workout summary, and `ifit_workout_started` and `ifit_workout_finished` events.
- Monitoring switch, to free the treadmill's only connection for the iFIT app.
- Tested against Home Assistant 2026.11.1.
