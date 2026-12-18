# Examples: treadmill workouts and a workout log

Ready-made Home Assistant configuration for the iFIT Bluetooth integration:

- **Workouts you start from a dashboard.** Tap one, press START on the console, and Home Assistant sets the speed and incline of each interval for you.
- **A workout log** that the treadmill itself doesn't keep: how much of each workout you ran, your longest run without a break, and how much of a workout you got through.
- **A dashboard** with what the treadmill is doing, the workouts, a run/walk workout of your own, and your progress.
- **Automations**: a summary after each workout, spoken warnings before each change of speed, and a reminder when you haven't worked out for a while.

![The treadmill dashboard: the last workout and the treadmill's sensors; the workouts, each with when it last ran; the run/walk settings and what they add up to; and progress as a table of recent workouts, a bar chart of running and walking minutes per day, and a line chart of the longest run](../docs/images/treadmill-dashboard.png)

*The dashboard after a few weeks of workouts. The workouts in it are made up.*

| File | What it is |
|---|---|
| [packages/treadmill.yaml](packages/treadmill.yaml) | The workouts, the log and the helpers, as a [package](https://www.home-assistant.io/docs/configuration/packages/) |
| [dashboards/treadmill.yaml](dashboards/treadmill.yaml) | The dashboard. Built-in cards only |
| [automations/workout_finished.yaml](automations/workout_finished.yaml) | A notification after each logged workout |
| [automations/announce_intervals.yaml](automations/announce_intervals.yaml) | Says what's coming before each change of speed or incline |
| [automations/workout_reminder.yaml](automations/workout_reminder.yaml) | A nudge after 2 days without a workout. Needs only the integration |

## Setting it up

1. **Find your treadmill's name.** Open the treadmill's device page and click any entity. Its entity ID is something like `sensor.treadmill_12ab_speed`; the part in between, `treadmill_12ab`, is the name. In each file you use, replace every `treadmill_12ab` with yours.
2. **Allow changing speed and incline** in the integration's options (**Settings → Devices & services → iFIT Bluetooth → Configure**). The workouts need it; the log and the automations don't. Read [Changing the speed and incline](../README.md#changing-the-speed-and-incline) first.
3. **Add the package.** If your `configuration.yaml` has no packages yet, add:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

   Then copy `packages/treadmill.yaml` into the `packages` folder next to `configuration.yaml`, check the configuration (**Developer tools → YAML → Check configuration**) and restart Home Assistant.
4. **Add the dashboard.** **Settings → Dashboards → Add dashboard → New dashboard from scratch**. Open it, choose **Edit dashboard → ⋮ → Raw configuration editor** and paste in `dashboards/treadmill.yaml`.
5. **Set your run/walk workout.** Its five settings on the dashboard start at their lowest values.
6. **Add the automations you want.** **Settings → Automations & scenes → Create automation → ⋮ → Edit in YAML**, paste one in, and change its notification or speaker to yours.

The speeds in the package are in mph. Workouts are converted if your treadmill's entities use km/h. For run/walk speeds in km/h, change their unit and ranges in the package.

## How a workout runs

1. Tap a workout on the dashboard and confirm. The dashboard asks you to press START.
2. Start a manual workout on the console, not one of its own programs. Home Assistant can't start or stop the belt. If the belt doesn't start within 10 minutes, the workout is called off.
3. Two seconds after the belt moves, the first interval's speed and incline are set, and then each interval's in turn. The dashboard shows the interval you're in, the next one, the time left in this one and when the workout ends.
4. You can change the speed and incline on the console as usual. Your change lasts until the next interval.
5. **Pause** on the console and the workout pauses with it. Start the belt again within 10 minutes and it goes on where it was, at the interval's speed and incline.
6. **Stopping the belt** on the console or **pulling the safety key** ends the workout. So does **Stop the workout** on the dashboard, which leaves the belt as it is.
7. After the last interval the belt keeps going at its last speed. Stop it on the console.

**Be careful.** A workout changes the belt under you. Ten seconds before each change it fires an event; the [announcement automation](automations/announce_intervals.yaml) turns it into speech so that a change doesn't take you by surprise. Try a workout for the first time with the safety key clipped on, and change the speeds to suit you: those in the examples are a starting point, not advice. Check with a doctor before you start hard intervals.

## The workouts

| Workout | Length | What it is | Source |
|---|---|---|---|
| Couch to 5K: week 1 | 28½ min | A 5 minute walk, 1 minute running and 1½ minutes walking 7 times, a last minute of running, and a 5 minute walk | [NHS](https://www.nhs.uk/better-health/get-active/get-running-with-couch-to-5k/couch-to-5k-running-plan/) |
| Japanese interval walking | 33 min | 3 minutes slow and 3 minutes fast, 5 times over, then 3 slow | [Cleveland Clinic](https://health.clevelandclinic.org/japanese-walking) |
| 12-3-30 | 40 min | 30 minutes at 3 mph up a 12% incline, with 5 minutes flat before and after. Treadmills that don't go up to 12% use their steepest incline | [Cleveland Clinic](https://health.clevelandclinic.org/12-3-30-workout) |
| Norwegian 4×4 | 43 min | A 10 minute warm-up, then 4 minutes hard (85 to 95% of your maximum heart rate) and 3 minutes easy, 4 times over, and 5 minutes to cool down | [On](https://www.on.com/en-us/stories/4x4-interval-training) |
| Hill pyramid walk | 28 min | The incline climbs 2% every 2 minutes up to 10% and comes back down, with 5 minutes flat before and after | |
| Run/walk intervals | Yours | 5 minutes walking, your runs and walks, 5 minutes walking. Set on the dashboard; make the runs longer as you get fitter | |

## Your own workouts

A workout is a script that starts `script.treadmill_workout` with a name, the unit of its speeds, and a list of intervals:

```yaml
treadmill_my_intervals:
  alias: My intervals
  icon: mdi:run
  sequence:
    - action: script.turn_on
      target:
        entity_id: script.treadmill_workout
      data:
        variables:
          name: My intervals
          unit: mph
          intervals:
            - {label: Warm-up, minutes: 5, speed: 3.0, incline: 1}
            - repeat: 6
              intervals:
                - {label: Run, minutes: 1.5, speed: 5.5}
                - {label: Walk, minutes: 2, speed: 3.2}
            - {label: Cool-down, minutes: 5, speed: 2.8, incline: 0}
```

Put it under `script:` in the package, or make it in the script editor. Then copy one of the workout tiles on the dashboard and point it at your script.

- Each interval needs `minutes` (fractions are fine) and `speed`. `incline` (%) and `label` are optional; an interval without an incline keeps the one before it, and the first starts flat.
- An item with `repeat` and its own `intervals` stands for those intervals that many times over. It can't hold another `repeat`.
- `unit` is `mph` or `km/h`.
- Speeds and inclines beyond what your treadmill can do are set to its limit, and the dashboard says so.

## The workout log

A workout is logged when the integration reports it finished, up to 3 minutes after the belt stops. Workouts under 2 minutes aren't logged.

- `sensor.treadmill_workout_log` counts them. Its `workouts` attribute keeps the last 50, oldest first, each with `start` (Unix time), `seconds`, `running` (seconds), `longest_run` (seconds), `metres`, and, for a workout run from the dashboard, `program` (its name) and `done` (the percentage of it you got through).
- `sensor.treadmill_running_time` and `sensor.treadmill_walking_time` add up the minutes. They only grow, so the dashboard's bar chart of their daily change is your time per day.
- `sensor.treadmill_longest_run` is the longest run without a break in the last workout, in minutes.

**Running** means 6.4 km/h (4 mph) and faster. To change that, or the shortest workout logged, edit `running_from` and `shortest` in the package.

The log starts when you add the package. The integration's own **Last workout** sensor is there too, with or without it.

## For your own automations

- `sensor.treadmill_program` is the workout now running or last run: `waiting` (for the belt), `running`, `paused`, `finished`, `stopped` or `problem`. Its attributes are `name`, `unit`, `plan` (the intervals, in your treadmill's unit and limits), `total` (seconds), `interval` (the one running, counted from 1), `done` (seconds before it), `started_at` and `message`.
- `timer.treadmill_interval` counts down the interval.
- The event `treadmill_workout_heads_up` comes 10 seconds before a change of speed or incline, with `name`, `seconds`, `unit`, `label`, `speed`, `incline`, `from_speed` and `from_incline`.
- The event `treadmill_workout_progress` carries each change of `sensor.treadmill_program`.
