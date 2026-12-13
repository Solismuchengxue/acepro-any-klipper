"""Intake-gated toolhead transfer: the load and unload motion for a toolhead
whose extruder gear sits between two filament sensors.

- The *intake* sensor counts filament movement in front of the gear: its
  first count says the ACE has brought the tip to the gear.
- The *toolhead* sensor (the one every strategy uses) sits behind the gear:
  only the extruder can move filament to it or off it.

So a load is "ACE feeds to the intake, extruder pulls to the toolhead
sensor", and an unload is "extruder retracts until the toolhead sensor
clears and on until the intake stops counting, then the ACE pulls the
freed filament back". Both stop on the sensors; the configured lengths are
limits. This is the sequence Anycubic's
firmware runs on the Kobra X (ACE feed and unwind state machines).

Selected with ``toolhead_strategy: intake_gated``; the default,
``sensor_push``, is the fixed-length motion in instance.py / manager.py.
"""

from .i18n import tr
from .config import SENSOR_TOOLHEAD, FeedAbortedByFirmware
from .rollback_assist import rollback_assist

STRATEGY_SENSOR_PUSH = "sensor_push"
STRATEGY_INTAKE_GATED = "intake_gated"
STRATEGIES = (STRATEGY_SENSOR_PUSH, STRATEGY_INTAKE_GATED)

# toolhead_paths: whether a filament parked at the intake is in the way of
# another tool. "shared": the tools meet in one tube in front of the
# toolhead. "per_tool": every tool has its own tube to its own intake.
PATHS_SHARED = "shared"
PATHS_PER_TOOL = "per_tool"
PATHS = (PATHS_SHARED, PATHS_PER_TOOL)

# The ACE feed is polled for the intake count at this rate.
INTAKE_POLL_S = 0.05
# Extruder motion is queued in stretches this long, one per sensor read, so
# the move stays continuous. The extruder runs past the sensor by one
# stretch plus the planner's own lead.
EXTRUDER_STEP_S = 0.1
SPEED_CHANGE_TRIES = 3
# A parked filament stands in the gear. Pulled this far, the intake has
# counted if the gear moves it (several counts' worth); if not, it is not
# there.
RESUME_PROBE_MM = 15.0


def resolve_intake_sensor(printer, name):
    """The printer object named by ``filament_intake_sensor_name``.

    It must offer ``intake_edges()``: a count that only grows, of filament
    movement in the path currently in front of the extruder.
    """
    sensor = printer.lookup_object(name, None)
    if sensor is None:
        raise ValueError(
            tr("ACE: filament_intake_sensor_name '{0}' is not a printer object (toolhead_strategy: {1} needs one)", name, STRATEGY_INTAKE_GATED)
        )
    if not callable(getattr(sensor, "intake_edges", None)):
        raise ValueError(
            tr("ACE: filament_intake_sensor_name '{0}' has no intake_edges() and cannot serve as intake sensor", name)
        )
    return sensor


class IntakeGatedTransfer:
    """Load and unload motion of one AceInstance. Runs inside the gcode
    command that asked for it, like the instance's other moves."""

    def __init__(self, instance, intake):
        self.instance = instance
        self.intake = intake

    def _at_toolhead_sensor(self):
        return self.instance.manager.get_switch_state(SENSOR_TOOLHEAD)

    def _clear_of_toolhead_sensor(self):
        return not self.instance.manager.get_instant_switch_state(SENSOR_TOOLHEAD)

    def _extruder_until(self, done, direction, speed, limit):
        """Turn the extruder until ``done()``, at most ``limit`` mm; returns
        the distance turned. Queued in short moves so it can stop."""
        step = speed * EXTRUDER_STEP_S
        travelled = 0.0
        while travelled < limit and not done():
            length = min(step, limit - travelled)
            self._extruder_stretch(direction * length, speed)
            travelled += length
        self.instance.manager._wait_toolhead_move_finished()
        return travelled

    def _extruder_stretch(self, length, speed):
        """Queue one stretch of a sensor-stopped move and wait its time.
        Started at once: left in the planner's look-ahead it would run
        that much later, on past the sensor."""
        instance = self.instance
        instance._extruder_move(length, speed)
        instance.manager._start_queued_toolhead_moves()
        instance.dwell(abs(length) / speed)

    # --- load ------------------------------------------------------------
    def load(self, local_slot, parked=False, push_through=0.):
        """Bring the slot's filament to the toolhead sensor and leave feed
        assist on. ``parked``: park() left it at the gear, so the extruder
        pulls first; not found there, it is fed like any other.
        ``push_through`` (mm): a runout's cut old piece sits at the toolhead
        sensor, so reaching it proves only that piece moved; the extruder
        pulls this much further with the ACE still feeding and the intake
        counting, which brings the refilled filament into the gear. Raises
        ValueError, with the ACE stopped and the extruder's pull turned
        back, when it does not arrive."""
        instance = self.instance
        instance._disable_feed_assist(local_slot)
        if self._at_toolhead_sensor():
            instance._enable_feed_assist(local_slot)
            return
        if parked and self._resume(local_slot):
            return
        self._feed_to_intake(local_slot)
        self._pull_to_toolhead_sensor(local_slot)
        if push_through > 0.:
            self._pull_through(local_slot, push_through)
        instance._stop_feed(local_slot)
        instance.wait_ready()
        instance._enable_feed_assist(local_slot)

    def _resume(self, local_slot):
        """Pull a parked filament the short way back to the toolhead sensor,
        feed assist following as it follows a print; returns whether it
        came, feed assist then left on. An ACE feed is no use here: the
        gear holds the filament."""
        instance = self.instance
        speed = instance.extruder_feeding_speed
        limit = instance.extruder_feeding_length
        mark = self.intake.intake_edges()
        instance._enable_feed_assist(local_slot)
        pulled = self._extruder_until(self._at_toolhead_sensor, 1, speed,
                                      min(RESUME_PROBE_MM, limit))
        moving = self.intake.intake_edges() != mark
        if moving and not self._at_toolhead_sensor():
            # Parked further back than the probe: a park overshoots the
            # sensor by the motion still queued when it cleared.
            pulled += self._extruder_until(self._at_toolhead_sensor, 1, speed,
                                           limit - pulled)
        if self._at_toolhead_sensor():
            instance.gcode.respond_info(
                tr('ACE[{0}]: Parked filament of slot {1} back at the toolhead sensor after {2}mm of extruder pull', instance.instance_num, local_slot, f'{pulled:.1f}')
            )
            return True
        instance._extruder_move(-pulled, speed, wait_for_move_end=True)
        instance._disable_feed_assist(local_slot)
        if moving:
            # In the gear, so an ACE feed could only push against it.
            raise ValueError(
                tr('ACE[{0}]: The parked filament of slot {1} moves but did not reach the toolhead sensor after {2}mm of extruder pull.', instance.instance_num, local_slot, f'{limit:.0f}')
            )
        return False

    def _feed_to_intake(self, local_slot):
        instance = self.instance
        name = f"ACE[{instance.instance_num}]"
        length = instance.toolchange_load_length
        speed = instance.intake_feed_speed
        mark = self.intake.intake_edges()
        instance.execute_feed_with_retries(local_slot, length, speed)
        timeout_s = length / speed * instance.timeout_multiplier
        waited = 0.0
        while self.intake.intake_edges() == mark and not self._at_toolhead_sensor():
            error = slot_error = None
            if waited > instance.FEED_ERROR_GRACE_S:
                slot_error = instance._get_slot_feed_error(local_slot)
                if slot_error is not None:
                    error = tr("{0}: Firmware aborted the feed on slot {1}: {2}. Filament cannot "
                               "advance - check spool, slot outlet and filament path.",
                               name, local_slot, slot_error)
            if error is None and waited > timeout_s:
                error = tr("{0}: Filament of slot {1} did not reach the intake sensor within {2:.0f}mm of feed.",
                           name, local_slot, length)
            if error is not None:
                instance._stop_feed(local_slot)
                if slot_error is not None:
                    raise FeedAbortedByFirmware(error)
                raise ValueError(error)
            instance.dwell(INTAKE_POLL_S)
            waited += INTAKE_POLL_S

        slow = instance.extruder_feeding_speed
        for _ in range(SPEED_CHANGE_TRIES):
            if instance._change_feed_speed(local_slot, slow):
                return
            instance.dwell(0.2)
        instance._stop_feed(local_slot)
        raise ValueError(
            tr('{0}: Failed to change feed speed to {1}mm/s for the extruder to take the filament over', name, slow)
        )

    def _pull_to_toolhead_sensor(self, local_slot):
        instance = self.instance
        speed = instance.extruder_feeding_speed
        limit = instance.extruder_feeding_length
        pulled = self._extruder_until(self._at_toolhead_sensor, 1, speed, limit)
        if self._at_toolhead_sensor():
            return
        instance._stop_feed(local_slot)
        # Out of the gear again, or the ACE could not take the filament back.
        instance._extruder_move(-pulled, speed, wait_for_move_end=True)
        raise ValueError(
            tr('ACE[{0}]: Filament of slot {1} reached the intake but not the toolhead sensor after {2}mm of extruder pull.', instance.instance_num, local_slot, f'{limit:.0f}')
        )

    def _pull_through(self, local_slot, length):
        """Pull `length` mm on past the toolhead sensor, the intake counting
        within every intake_clear_length; the ACE is still feeding."""
        instance = self.instance
        speed = instance.extruder_feeding_speed
        step = speed * EXTRUDER_STEP_S
        mark = self.intake.intake_edges()
        travelled = quiet = 0.0
        while travelled < length:
            stretch = min(step, length - travelled)
            self._extruder_stretch(stretch, speed)
            travelled += stretch
            edges = self.intake.intake_edges()
            if edges != mark:
                mark = edges
                quiet = 0.0
                continue
            quiet += stretch
            if quiet >= instance.intake_clear_length:
                instance.manager._wait_toolhead_move_finished()
                instance._stop_feed(local_slot)
                raise ValueError(
                    tr('ACE[{0}]: The filament of slot {1} stopped moving through the intake {2}mm into the {3}mm pull past the toolhead sensor - the refilled filament did not follow the old piece.', instance.instance_num, local_slot, f'{travelled:.0f}', f'{length:.0f}'))
        instance.manager._wait_toolhead_move_finished()

    # --- park and unload -------------------------------------------------
    def park(self, local_slot, extruder_limit, extruder_speed):
        """Take the slot's cut filament out of the hotend and no further:
        the extruder retracts until the toolhead sensor clears (at most
        ``extruder_limit`` mm) and the ACE does not pull. The tip stays in
        the gear, for load(parked=True). Raises ValueError when the sensor
        does not clear."""
        instance = self.instance
        with rollback_assist(instance, local_slot):
            retracted = self._extruder_until(self._clear_of_toolhead_sensor,
                                             -1, extruder_speed, extruder_limit)
        if not self._clear_of_toolhead_sensor():
            raise ValueError(
                tr('ACE[{0}]: Toolhead sensor still sees filament after {1}mm of extruder retract.', instance.instance_num, f'{extruder_limit:.0f}')
            )
        instance.gcode.respond_info(
            tr('ACE[{0}]: Slot {1} clear of the toolhead sensor after {2}mm of extruder retract', instance.instance_num, local_slot, f'{retracted:.1f}')
        )

    def unload(self, local_slot, extruder_limit, extruder_speed, park=None):
        """Take the slot's cut filament out of the toolhead: the extruder
        retracts until the toolhead sensor clears (at most
        ``extruder_limit`` mm) and on until the gear has let go, then the
        ACE pulls it back - by parkposition_to_toolhead_length, or as
        ``park()`` does it (a setup with a sensor on the way back stops on
        that). The ACE does not pull while the gear still holds the
        filament. Returns whether the park step succeeded; raises
        ValueError when the filament does not leave sensor or gear."""
        instance = self.instance
        with rollback_assist(instance, local_slot):
            self._extruder_until(self._clear_of_toolhead_sensor, -1,
                                 extruder_speed, extruder_limit)
            if not self._clear_of_toolhead_sensor():
                raise ValueError(
                    tr('ACE[{0}]: Toolhead sensor still sees filament after {1}mm of extruder retract.', instance.instance_num, f'{extruder_limit:.0f}')
                )
            self._retract_out_of_gear(extruder_speed)
        slow_pull = instance.protocol.slow_first_unwind()
        if slow_pull is not None:
            length, speed = slow_pull
            instance.gcode.respond_info(
                tr('ACE[{0}]: Slow first pull of slot {1}: {2}mm at {3}mm/s', instance.instance_num, local_slot, f'{length:.0f}', f'{speed:.0f}'))
            instance._retract(local_slot, length, speed)
        if park is not None:
            return park()
        instance._retract(local_slot, instance.parkposition_to_toolhead_length,
                          instance.retract_speed)
        return True

    def _retract_out_of_gear(self, speed):
        """Keep retracting until the intake has not counted for
        intake_clear_length: the toolhead sensor is behind the gear, so its
        clearing leaves the tip still in the gear. Out of it, the extruder
        turns and nothing moves."""
        instance = self.instance
        limit = instance.extruder_feeding_length
        clear_length = instance.intake_clear_length
        step = speed * EXTRUDER_STEP_S
        mark = self.intake.intake_edges()
        travelled = quiet = 0.0
        while quiet < clear_length and travelled < limit:
            length = min(step, limit - travelled)
            self._extruder_stretch(-length, speed)
            travelled += length
            edges = self.intake.intake_edges()
            if edges != mark:
                mark = edges
                quiet = 0.0
            else:
                quiet += length
        instance.manager._wait_toolhead_move_finished()
        if quiet < clear_length:
            raise ValueError(
                tr('ACE[{0}]: The intake sensor still counts after {1}mm of extruder retract past the toolhead sensor - the filament has not left the gear.', instance.instance_num, f'{limit:.0f}')
            )
