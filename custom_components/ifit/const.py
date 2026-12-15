"""Constants for the iFIT Bluetooth integration."""

from typing import Final

DOMAIN: Final = "ifit"
MANUFACTURER: Final = "iFIT"

# Options.
CONF_CONTROL: Final = "control"
CONF_ACTIVATION_CODE: Final = "activation_code"  # hex; only if entered by hand

# How often to read the console, in seconds.
POLL_IN_WORKOUT: Final = 2
POLL_IDLE: Final = 5
POLL_SLEEPING: Final = 30
# Give up on a connection after this many polls in a row without an answer.
MAX_FAILED_POLLS: Final = 3

# After a change of speed or incline, look this often, this many seconds apart,
# whether the console took it over.
CONFIRM_ATTEMPTS: Final = 4
CONFIRM_INTERVAL: Final = 0.5

# How often to check whether the treadmill is advertising again.
LOOK_INTERVAL: Final = 5
# Wait after a failed connection: doubles each time, up to the maximum.
RETRY_MIN: Final = 10
RETRY_MAX: Final = 300

# The console reports a missing safety key in short bursts. Hold on to it this
# long after each one.
SAFETY_KEY_HOLD: Final = 5

# A workout counts as finished after this long without a connection or the safety key.
WORKOUT_GRACE: Final = 180

STORAGE_VERSION: Final = 1

EVENT_WORKOUT_STARTED: Final = f"{DOMAIN}_workout_started"
EVENT_WORKOUT_FINISHED: Final = f"{DOMAIN}_workout_finished"
