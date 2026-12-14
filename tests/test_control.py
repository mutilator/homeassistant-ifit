"""Tests for allowing control, and for changing the speed and incline."""

from __future__ import annotations

from typing import Any

import pytest

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ifit import coordinator as coordinator_module
from custom_components.ifit.diagnostics import async_get_config_entry_diagnostics

from .conftest import DEVICE_INFO, IDLE, PAUSE, RUNNING, FakeConsole, switch_on, wait_for
from .test_init import binary, connect, set_up, state

pytestmark = [pytest.mark.usefixtures("enable_bluetooth", "mock_connect"), pytest.mark.control]

SPEED = "number.treadmill_12ab_target_speed"
INCLINE = "number.treadmill_12ab_target_incline"
OWN_CODE = bytes(range(36))


@pytest.fixture
def controlled_entry(hass: HomeAssistant, config_entry: MockConfigEntry) -> MockConfigEntry:
    """A treadmill that may be controlled."""
    hass.config_entries.async_update_entry(config_entry, options={"control": True})
    return config_entry


async def run(hass: HomeAssistant, entry: MockConfigEntry, console: FakeConsole) -> None:
    """Connect while somebody runs at 5 km/h."""
    console.set(mode=RUNNING, speed=5, incline=1)
    await connect(hass, entry)
    assert state(hass, "status") == "running"


async def set_number(hass: HomeAssistant, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )


async def submit(hass: HomeAssistant, entry: MockConfigEntry, control: bool) -> dict[str, Any]:
    """Open the options and submit the first form."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "init"
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"control": control}
    )


# ---------- allowing control ----------
async def test_no_control_by_default(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Nothing to control with until it is allowed."""
    await run(hass, config_entry, console)
    assert not hass.states.async_entity_ids("number")


async def test_allow_and_disallow(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """The calculated code is tried, and the numbers come and go with the option."""
    await run(hass, config_entry, console)
    result = await submit(hass, config_entry, True)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {"control": True}
    assert console.commands.count(0x90) == 1
    await hass.async_block_till_done()
    switch_on(hass)
    await wait_for(lambda: hass.states.get(SPEED).state == "5.0")

    result = await submit(hass, config_entry, False)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get(SPEED) is None
    assert hass.states.get(INCLINE) is None
    assert console.writes == []


async def test_allowing_needs_a_connection(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """The code can only be tried on a treadmill that is there. The form can be retried."""
    await set_up(hass, config_entry)
    result = await submit(hass, config_entry, True)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "not_connected"}
    assert config_entry.options == {}
    switch_on(hass)
    await wait_for(lambda: binary(hass, "connectivity") == "on")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"control": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize("silent", [False, True])
async def test_entering_a_code(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole, silent: bool
) -> None:
    """If the calculated code is refused or not answered, one can be entered."""
    console.code = OWN_CODE
    console.silent_on_wrong_code = silent
    await run(hass, config_entry, console)
    result = await submit(hass, config_entry, True)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "activation_code"
    assert not result["errors"]
    for text, errors in (
        ("not a code", {"activation_code": "invalid_code"}),
        ("0011", {"activation_code": "invalid_code"}),
        ("ff" * 36, {"base": "activation_refused"}),
    ):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"activation_code": text}
        )
        assert result["errors"] == errors
        assert config_entry.options == {}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"activation_code": OWN_CODE.hex(":").upper()}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {"control": True, "activation_code": OWN_CODE.hex()}

    await hass.async_block_till_done()
    switch_on(hass)
    await wait_for(lambda: hass.states.get(SPEED).state == "5.0")
    await set_number(hass, SPEED, 6)
    assert console.writes == [(0, 6)]
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diagnostics["own_activation_code"] is True
    assert OWN_CODE.hex() not in str(diagnostics)

    # Switching control off and on again keeps the code.
    await submit(hass, config_entry, False)
    await hass.async_block_till_done()
    switch_on(hass)
    await wait_for(lambda: binary(hass, "connectivity") == "on")
    result = await submit(hass, config_entry, True)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options["activation_code"] == OWN_CODE.hex()


# ---------- controlling ----------
async def test_change_speed_and_incline(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """The code is sent before the first change only, and the state follows at once."""
    await run(hass, controlled_entry, console)
    attributes = hass.states.get(SPEED).attributes
    assert (attributes["min"], attributes["max"], attributes["step"]) == (1.6, 16, 0.1)
    assert attributes["mode"] == "box"
    assert (hass.states.get(INCLINE).attributes["min"], hass.states.get(INCLINE).attributes["max"]) == (0, 12)
    assert 0x90 not in console.commands

    await set_number(hass, SPEED, 7.5)
    assert float(hass.states.get(SPEED).state) == 7.5
    assert float(state(hass, "speed")) == 7.5
    await set_number(hass, INCLINE, 2.5)
    assert float(hass.states.get(INCLINE).state) == 2.5
    assert console.writes == [(0, 7.5), (1, 2.5)]
    assert console.commands.count(0x90) == 1

    # The other way round: somebody presses a button on the console.
    console.set(mode=RUNNING, speed=9, incline=0)
    await wait_for(lambda: float(hass.states.get(SPEED).state) == 9)


async def test_miles_per_hour(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """The speed follows Home Assistant's unit system; the console always gets km/h."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    console.values[30] = (1607).to_bytes(2, "little")  # 9.985 mph
    await run(hass, controlled_entry, console)
    console.set(mode=RUNNING, speed=8.05, incline=1)
    await wait_for(lambda: hass.states.get(SPEED).state == "5.0")
    attributes = hass.states.get(SPEED).attributes
    assert attributes["unit_of_measurement"] == "mph"
    assert (attributes["min"], attributes["max"], attributes["step"]) == (1, 10, 0.1)
    sensor = hass.states.get("sensor.treadmill_12ab_speed")
    assert sensor.attributes["unit_of_measurement"] == "mph"
    assert float(sensor.state) == pytest.approx(5, abs=0.01)
    assert hass.states.get(INCLINE).attributes["unit_of_measurement"] == "%"

    await set_number(hass, SPEED, 6)
    assert hass.states.get(SPEED).state == "6.0"
    await set_number(hass, SPEED, 10)  # what is shown as the maximum, but not above the real one
    assert hass.states.get(SPEED).state == "10.0"
    assert console.writes == [(0, 9.66), (0, 16.07)]
    for value in (0.9, 10.1, 16):
        with pytest.raises(ServiceValidationError):
            await set_number(hass, SPEED, value)
    assert len(console.writes) == 2


async def test_ignored_step_in_miles_per_hour_is_reported(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """The smallest step is noticed in mph too."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    console.ignores_writes = True
    await run(hass, controlled_entry, console)
    console.set(mode=RUNNING, speed=8.05, incline=1)
    await wait_for(lambda: hass.states.get(SPEED).state == "5.0")
    with pytest.raises(HomeAssistantError) as err:
        await set_number(hass, SPEED, 5.1)
    assert err.value.translation_key == "change_ignored"


async def test_unit_can_be_changed(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """For this entity alone, or for all of Home Assistant."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    await run(hass, controlled_entry, console)
    registry = er.async_get(hass)
    registry.async_update_entity_options(SPEED, "number", {"unit_of_measurement": "km/h"})
    await wait_for(lambda: hass.states.get(SPEED).attributes["unit_of_measurement"] == "km/h")
    assert hass.states.get(SPEED).state == "5.0"
    await set_number(hass, SPEED, 8.1)
    assert console.writes == [(0, 8.1)]

    registry.async_update_entity_options(SPEED, "number", None)
    await wait_for(lambda: hass.states.get(SPEED).attributes["unit_of_measurement"] == "mph")
    hass.config.units = METRIC_SYSTEM
    await wait_for(lambda: hass.states.get(SPEED).attributes["unit_of_measurement"] == "km/h")
    assert hass.states.get(SPEED).state == "8.1"


async def test_activated_again_after_a_reconnect(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """The console forgets the code with the connection."""
    await run(hass, controlled_entry, console)
    await set_number(hass, SPEED, 6)
    console.drop()
    await wait_for(lambda: binary(hass, "connectivity") == "off")
    assert hass.states.get(SPEED).state == STATE_UNAVAILABLE
    switch_on(hass)
    await wait_for(lambda: binary(hass, "connectivity") == "on")
    await set_number(hass, SPEED, 7)
    assert console.commands.count(0x90) == 2
    assert console.writes == [(0, 6), (0, 7)]


async def test_nothing_is_sent_after_the_connection_ended(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Not even by something that still holds on to the coordinator."""
    await run(hass, controlled_entry, console)
    console.drop()
    await wait_for(lambda: binary(hass, "connectivity") == "off")
    sent = len(console.commands)
    with pytest.raises(HomeAssistantError) as err:
        await controlled_entry.runtime_data.async_set_target(coordinator_module.TARGET_SPEED, 6)
    assert err.value.translation_key == "control_failed"
    assert len(console.commands) == sent


@pytest.mark.parametrize("mode", [IDLE, PAUSE])
async def test_only_while_the_belt_runs(
    hass: HomeAssistant,
    controlled_entry: MockConfigEntry,
    console: FakeConsole,
    monkeypatch: pytest.MonkeyPatch,
    mode: int,
) -> None:
    """Also if the belt stopped after the last reading."""
    monkeypatch.setattr(coordinator_module, "POLL_IN_WORKOUT", 60)
    await run(hass, controlled_entry, console)
    console.set(mode=mode)
    assert state(hass, "status") == "running"
    for entity_id in (SPEED, INCLINE):
        with pytest.raises(ServiceValidationError) as err:
            await set_number(hass, entity_id, 5)
        assert err.value.translation_key == "not_running"
    assert console.writes == []


@pytest.mark.parametrize(("entity_id", "value"), [(SPEED, 0), (SPEED, 1.5), (SPEED, 16.1), (INCLINE, 12.5), (INCLINE, -1)])
async def test_outside_the_limits(
    hass: HomeAssistant,
    controlled_entry: MockConfigEntry,
    console: FakeConsole,
    entity_id: str,
    value: float,
) -> None:
    """Neither Home Assistant nor the session lets it through."""
    await run(hass, controlled_entry, console)
    with pytest.raises(ServiceValidationError):
        await set_number(hass, entity_id, value)
    target = coordinator_module.TARGET_SPEED if entity_id == SPEED else coordinator_module.TARGET_INCLINE
    for bad in (value, float("nan")):
        with pytest.raises(HomeAssistantError, match="control_failed|not within"):
            await controlled_entry.runtime_data.async_set_target(target, bad)
    assert console.writes == []


async def test_unknown_limits(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Without the treadmill's own limits there is no control."""
    console.refused_fields = {30}
    await run(hass, controlled_entry, console)
    assert hass.states.get(SPEED).state == STATE_UNAVAILABLE
    assert float(hass.states.get(INCLINE).state) == 1


async def test_declined_belt(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Treadmills that go below level."""
    console.values[28] = (-300).to_bytes(2, "little", signed=True)
    await run(hass, controlled_entry, console)
    await set_number(hass, INCLINE, -2.5)
    assert console.writes == [(1, -2.5)]
    assert float(state(hass, "incline")) == -2.5


async def test_ignored_change_is_reported(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Even the smallest step: a console may answer "done" and do nothing."""
    console.ignores_writes = True
    await run(hass, controlled_entry, console)
    for entity_id, value in ((SPEED, 5.1), (INCLINE, 1.5)):
        with pytest.raises(HomeAssistantError) as err:
            await set_number(hass, entity_id, value)
        assert err.value.translation_key == "change_ignored"
    assert float(hass.states.get(SPEED).state) == 5


async def test_refused_change_is_reported(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Not sent again."""
    console.write_status = 4
    await run(hass, controlled_entry, console)
    with pytest.raises(HomeAssistantError) as err:
        await set_number(hass, SPEED, 6)
    assert err.value.translation_key == "control_failed"
    assert "failed" in err.value.translation_placeholders["error"]
    assert len(console.writes) == 1
    assert binary(hass, "connectivity") == "on"


async def test_refused_code_sends_nothing(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """No change without activation, but monitoring goes on."""
    console.code = OWN_CODE
    await run(hass, controlled_entry, console)
    with pytest.raises(HomeAssistantError) as err:
        await set_number(hass, SPEED, 6)
    assert err.value.translation_key == "control_failed"
    assert console.writes == []
    assert binary(hass, "connectivity") == "on"


async def test_console_that_locked_itself_again(
    hass: HomeAssistant, controlled_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Activate and repeat the change, but only once."""
    await run(hass, controlled_entry, console)
    await set_number(hass, SPEED, 6)
    console.relocks = 1
    await set_number(hass, SPEED, 7)
    assert console.writes == [(0, 6), (0, 7), (0, 7)]
    assert float(hass.states.get(SPEED).state) == 7
    console.relocks = 5
    with pytest.raises(HomeAssistantError):
        await set_number(hass, SPEED, 8)
    assert len(console.writes) == 5
    assert float(hass.states.get(SPEED).state) == 7


async def test_old_board_needs_no_code(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Software version 75 and lower."""
    body = DEVICE_INFO[:4] + bytes([75]) + DEVICE_INFO[5:-1]
    console.device_info = body + bytes([sum(body) & 0xFF])
    console.code = None
    await run(hass, config_entry, console)
    result = await submit(hass, config_entry, True)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    switch_on(hass)
    await wait_for(lambda: hass.states.get(SPEED).state == "5.0")
    await set_number(hass, SPEED, 6)
    assert console.writes == [(0, 6)]
    assert 0x90 not in console.commands
