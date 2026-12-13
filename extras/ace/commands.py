"""
Gcode command handlers for ACE Pro module.

All commands are registered globally and dispatched to appropriate
instances based on INSTANCE parameter or tool mapping.
"""

from .i18n import tr
import json
import os
import traceback
import logging
import re

from . import ace2_ota
from . import connection_pause
from . import monitor_events
from . import print_tools
from . import setup_tools
from .version import get_driver_version
from .config import (
    ACE_INSTANCES,
    INSTANCE_MANAGERS,
    SENSOR_TOOLHEAD,
    SENSOR_RDM,
    FILAMENT_STATE_BOWDEN,
    FILAMENT_STATE_SPLITTER,
    FILAMENT_STATE_TOOLHEAD,
    FILAMENT_STATE_NOZZLE,
    RFID_STATE_NO_INFO,
    RFID_STATE_FAILED,
    RFID_STATE_IDENTIFIED,
    RFID_STATE_IDENTIFYING,
    get_instance_from_tool,
    get_local_slot,
    get_tool_offset,
    SLOTS_PER_ACE,
    OVERRIDABLE_PARAMS,
)


def get_printer():
    """Get the Klipper printer object from the first AceManager."""
    if len(INSTANCE_MANAGERS) == 0:
        raise RuntimeError(tr('No ACE instances available to get printer'))
    manager = list(INSTANCE_MANAGERS.values())[0]
    return manager.get_printer()


def ace_get_instance(gcmd):
    """
    Resolve which ACE instance to use for a command.

    Priority:
    1. INSTANCE= parameter if given
    2. TOOL= parameter to map to instance
    3. Fallback to instance 0
    """
    params = gcmd.get_command_parameters()

    if "INSTANCE" in params:
        instance_id = gcmd.get_int("INSTANCE")
        ace = ACE_INSTANCES.get(instance_id)
        if ace is None:
            raise gcmd.error(tr('No ACE instance {0}', instance_id))
        return ace

    if "TOOL" in params:
        tool = gcmd.get_int("TOOL")
        inst_num = get_instance_from_tool(tool)
        if inst_num < 0:
            raise gcmd.error(tr('No ACE instance manages tool {0}', tool))
        ace = ACE_INSTANCES.get(inst_num)
        if ace is None:
            raise gcmd.error(tr('Instance {0} not available', inst_num))
        return ace

    ace = ACE_INSTANCES.get(0)
    if ace is None:
        raise gcmd.error(tr('No ACE instances configured'))
    return ace


def rgb_to_mainsail_color(r, g, b):
    """
    Map RGB values to closest Mainsail color name using HSV heuristics.

    Returns one of: 'primary', 'secondary', 'accent', 'info', 'success', 'error', 'warning'

    Algorithm:
    1. Check for grayscale/low saturation → 'secondary'
    2. Use Hue to determine color family:
       - Red (0-30°, 330-360°) → 'error'
       - Orange/Yellow (30-60°) → 'warning'
       - Green (60-150°) → 'success'
       - Cyan (150-210°) → 'info'
       - Blue (210-270°) → 'primary'
       - Magenta (270-330°) → 'accent'
    """
    # Normalize to 0-1 range
    r_norm = r / 255.0
    g_norm = g / 255.0
    b_norm = b / 255.0

    # Calculate HSV
    max_val = max(r_norm, g_norm, b_norm)
    min_val = min(r_norm, g_norm, b_norm)
    delta = max_val - min_val

    # Value (brightness)
    value = max_val

    # Saturation
    saturation = 0 if max_val == 0 else delta / max_val

    # Check for grayscale (low saturation)
    # Increased threshold to 30% to catch bluish-grey, greenish-grey, etc.
    if saturation < 0.30:
        # Very bright = white (no color class, shows as terminal default)
        if value > 0.85:
            return None  # White - use terminal default color
        # Very dark = black
        elif value < 0.15:
            return 'secondary'  # Black/dark gray
        # Mid-range = gray
        else:
            return 'secondary'  # Gray

    # Calculate Hue (0-360)
    if delta == 0:
        hue = 0
    elif max_val == r_norm:
        hue = 60 * (((g_norm - b_norm) / delta) % 6)
    elif max_val == g_norm:
        hue = 60 * (((b_norm - r_norm) / delta) + 2)
    else:
        hue = 60 * (((r_norm - g_norm) / delta) + 4)

    # Map hue to Mainsail color
    if hue < 30 or hue >= 330:
        return 'error'      # Red
    elif hue < 60:
        return 'warning'    # Orange/Yellow
    elif hue < 150:
        return 'success'    # Green
    elif hue < 210:
        return 'info'       # Cyan
    elif hue < 270:
        return 'primary'    # Blue
    else:
        return 'accent'     # Magenta/Pink


def ace_get_manager(instance_num=0):
    """Get the AceManager for an instance."""
    return INSTANCE_MANAGERS[instance_num]


def for_each_instance(callback):
    """
    Execute callback for each ACE instance.

    Args:
        callback: Function(inst_num, manager, instance) to execute for each instance
    """
    for inst_num in sorted(INSTANCE_MANAGERS.keys()):
        manager = INSTANCE_MANAGERS[inst_num]
        instance = manager.instances[inst_num]
        callback(inst_num, manager, instance)


def validate_feed_and_retract_arguments(gcmd, ace, slot, length, speed):
    """Validate common arguments for feed and retract operations."""
    if not (0 <= slot < ace.SLOT_COUNT):
        raise gcmd.error(tr('Invalid slot {0}', slot))

    if length <= 0:
        raise gcmd.error(tr('LENGTH must be positive, got {0}', length))

    if speed <= 0:
        raise gcmd.error(tr('SPEED must be positive, got {0}', speed))


def safe_gcode_command(func):
    """
    Decorator: Wrap gcode commands to catch all exceptions.

    Prevents Klipper shutdown by catching exceptions and logging them.
    """
    def wrapper(gcmd):
        try:
            return func(gcmd)
        except Exception as e:
            # A G-code error is the command's answer to its caller (a macro,
            # a printer-side tool changer, the start sequence) and is safe to
            # raise; only other exceptions would shut Klipper down.
            if isinstance(gcmd.error, type) and isinstance(e, gcmd.error):
                raise
            traceback.print_exc()
            error_msg = tr('ACE ERROR: {0}: {1}', type(e).__name__, e)
            gcmd.respond_info(error_msg)

            try:
                printer = get_printer()
                gcode = printer.lookup_object("gcode")

                gcode.run_script_from_command(
                    'RESPOND TYPE=command MSG="action:prompt_begin ' + tr('ACE Error') + '"'
                )

                error_text = str(e).replace('"', '\\"')
                exception_type = type(e).__name__
                prompt_text = (
                    tr('An error occurred in ACE command: {0} - Error Type: {1} - {2} - Check the console for detailed traceback.', func.__name__, exception_type, error_text)
                )

                gcode.run_script_from_command(
                    f'RESPOND TYPE=command MSG="action:prompt_text {prompt_text}"'
                )

                gcode.run_script_from_command(
                    'RESPOND TYPE=command MSG="action:prompt_footer_button ' + tr('Continue') + '|RESPOND TYPE=command MSG=action:prompt_end|secondary"'
                )

                gcode.run_script_from_command(
                    'RESPOND TYPE=command MSG="action:prompt_show"'
                )

            except Exception as dialog_error:
                print(f"Failed to show error dialog: {dialog_error}")

    return wrapper


def cmd_ACE_GET_STATUS(gcmd):
    """Query ACE status. INSTANCE= (omit to query all instances). VERBOSE=1 for detailed output."""
    try:
        instance_num = gcmd.get_int("INSTANCE", None)
        verbose = gcmd.get_int("VERBOSE", 0)

        def build_status_request(ace_instance):
            """Build one protocol-correct status request without leaking transport details here."""
            return ace_instance.protocol.build_get_status_request()

        def format_verbose_status(result, inst_num, ace_instance=None):
            """Format all status information in a readable, grouped format."""
            lines = []
            lines.append(tr('=== ACE Instance {0} Status ===', inst_num))

            # Track which keys we've explicitly handled
            handled_keys = set()

            # ACE2 responses carry raw protobuf debug data (bytes values,
            # not JSON-serializable and unreadable in gcode output)
            handled_keys.add('raw_fields')

            # Main status and temperature
            lines.append(tr('Status: {0}', f"{result.get('status', 'unknown')}"))
            handled_keys.add('status')
            lines.append(tr('Current Temperature: {0}°C', f"{result.get('temp', 0)}"))
            handled_keys.add('temp')

            # Dryer status (all on one line) - check both 'dryer' and 'dryer_status'
            dryer = result.get('dryer_status') or result.get('dryer', {})
            if dryer:
                handled_keys.add('dryer_status')
                handled_keys.add('dryer')
                dryer_parts = []
                dryer_handled = set()

                # Known dryer fields
                if 'status' in dryer:
                    dryer_parts.append(f"status={dryer['status']}")
                    dryer_handled.add('status')
                if 'target_temp' in dryer:
                    dryer_parts.append(f"target_temp={dryer['target_temp']}°C")
                    dryer_handled.add('target_temp')
                if 'duration' in dryer:
                    dryer_parts.append(f"duration={dryer['duration']}min")
                    dryer_handled.add('duration')
                if 'remain_time' in dryer:
                    dryer_parts.append(f"remain_time={dryer['remain_time']}s")
                    dryer_handled.add('remain_time')

                # Any unknown dryer fields
                for key, value in dryer.items():
                    if key not in dryer_handled:
                        dryer_parts.append(f"{key}={value}")

                dryer_line = tr('Dryer: {0}', f"{', '.join(dryer_parts)}")
                lines.append(dryer_line)

            # RFID and fan status
            if 'enable_rfid' in result:
                lines.append(tr('RFID Enabled: {0}', result['enable_rfid']))
                handled_keys.add('enable_rfid')
            if 'fan_speed' in result:
                lines.append(tr('Fan Speed: {0} RPM', result['fan_speed']))
                handled_keys.add('fan_speed')

            # Feed assist status
            if 'feed_assist_count' in result:
                lines.append(tr('Feed Assist Count: {0}', result['feed_assist_count']))
                handled_keys.add('feed_assist_count')
            if 'cont_assist_time' in result:
                lines.append(tr('Continuous Assist Time: {0}s', result['cont_assist_time']))
                handled_keys.add('cont_assist_time')

            # Slot information (one line per slot)
            slots = result.get('slots', [])
            if slots:
                handled_keys.add('slots')
                lines.append(tr('\nSlots ({0} total):', f'{len(slots)}'))
                for slot in slots:
                    slot_handled = set()
                    slot_parts = []

                    # Get slot index for inventory lookup
                    slot_idx = slot.get('index')
                    inv_data = {}
                    if ace_instance is not None and slot_idx is not None:
                        if 0 <= slot_idx < len(ace_instance.inventory):
                            inv_data = ace_instance.inventory[slot_idx]

                    # Known slot fields in preferred order
                    if 'index' in slot:
                        idx = slot['index']
                        slot_parts.append(f"index={idx}")
                        slot_handled.add('index')
                    if 'status' in slot:
                        slot_parts.append(f"status={slot['status']}")
                        slot_handled.add('status')
                    if 'sku' in slot:
                        sku = slot['sku']
                        if sku:  # Only show if not empty
                            slot_parts.append(f"sku={sku}")
                        slot_handled.add('sku')
                    if 'type' in slot:
                        slot_type = slot['type']
                        if slot_type:  # Only show if not empty
                            slot_parts.append(f"type={slot_type}")
                        slot_handled.add('type')
                    if 'color' in slot:
                        color = slot['color']
                        if isinstance(color, list) and len(color) >= 3:
                            slot_parts.append(f"color=RGB({color[0]},{color[1]},{color[2]})")
                        else:
                            slot_parts.append(f"color={color}")
                        slot_handled.add('color')
                    if 'rfid' in slot:
                        rfid_val = slot['rfid']
                        # Format RFID nicely with named constants
                        rfid_labels = {
                            RFID_STATE_NO_INFO: "no_tag",
                            RFID_STATE_FAILED: "failed",
                            RFID_STATE_IDENTIFIED: "identified",
                            RFID_STATE_IDENTIFYING: "identifying"
                        }
                        rfid_str = rfid_labels.get(rfid_val, str(rfid_val))
                        slot_parts.append(f"rfid={rfid_str}")
                        slot_handled.add('rfid')
                    if 'icon_type' in slot:
                        slot_parts.append(f"icon_type={slot['icon_type']}")
                        slot_handled.add('icon_type')
                    if 'colors' in slot:
                        # colors is an array of RGBA arrays - format compactly
                        colors = slot['colors']
                        if isinstance(colors, list) and colors:
                            if len(colors) == 1 and len(colors[0]) >= 3:
                                # Single color - show as RGBA
                                c = colors[0]
                                slot_parts.append(f"rgba=RGBA({c[0]},{c[1]},{c[2]},{c[3] if len(c) > 3 else 255})")
                            else:
                                # Multiple colors - show count
                                slot_parts.append(f"colors={len(colors)}_colors")
                        slot_handled.add('colors')

                    # Add RFID temperature data from inventory (if available)
                    if inv_data:
                        extruder_temp = inv_data.get('extruder_temp')
                        if extruder_temp and isinstance(extruder_temp, dict):
                            t_min = extruder_temp.get('min', 0)
                            t_max = extruder_temp.get('max', 0)
                            if t_min > 0 or t_max > 0:
                                slot_parts.append(f"extruder_temp={t_min}-{t_max}°C")

                        hotbed_temp = inv_data.get('hotbed_temp')
                        if hotbed_temp and isinstance(hotbed_temp, dict):
                            b_min = hotbed_temp.get('min', 0)
                            b_max = hotbed_temp.get('max', 0)
                            if b_min > 0 or b_max > 0:
                                slot_parts.append(f"hotbed_temp={b_min}-{b_max}°C")

                        diameter = inv_data.get('diameter')
                        if diameter is not None and diameter > 0:
                            slot_parts.append(f"diameter={diameter}mm")

                        total = inv_data.get('total')
                        current = inv_data.get('current')
                        if total is not None and total > 0:
                            if current is not None:
                                slot_parts.append(f"spool={current}/{total}m")
                            else:
                                slot_parts.append(f"spool_total={total}m")

                    # Any unknown slot fields (default=repr: ACE2 payloads
                    # may contain non-JSON-serializable values like bytes)
                    for key, value in slot.items():
                        if key not in slot_handled:
                            if isinstance(value, (dict, list)):
                                slot_parts.append(f"{key}={json.dumps(value, default=repr)}")
                            else:
                                slot_parts.append(f"{key}={value}")

                    slot_line = tr('  Slot: {0}', f"{', '.join(slot_parts)}")
                    lines.append(slot_line)

            # Catch any unknown top-level keys (default=repr: ACE2 payloads
            # may contain non-JSON-serializable values like bytes)
            unknown_keys = []
            for key, value in result.items():
                if key not in handled_keys:
                    if isinstance(value, (dict, list)):
                        unknown_keys.append(f"{key}={json.dumps(value, default=repr)}")
                    else:
                        unknown_keys.append(f"{key}={value}")

            if unknown_keys:
                lines.append(tr('\nAdditional Fields:'))
                for item in unknown_keys:
                    lines.append(f"  {item}")

            return "\n".join(lines)

        if instance_num is not None:
            ace = ace_get_instance(gcmd)

            def status_callback(response):
                if response and response.get("code") == 0:
                    result = response.get("result", {})
                    inst_num = ace.instance_num if hasattr(ace, "instance_num") else 0

                    if verbose:
                        # Verbose output: all information nicely formatted
                        formatted = format_verbose_status(result, inst_num, ace)
                        gcmd.respond_info(formatted)
                    else:
                        # Standard output: compact JSON
                        # Check both 'dryer_status' and 'dryer' for backward compatibility
                        dryer_data = result.get("dryer_status") or result.get("dryer", {})
                        status_info = {
                            "instance": inst_num,
                            "status": result.get("status", "unknown"),
                            "temp": result.get("temp", 0),
                            "dryer_status": dryer_data
                        }
                        gcmd.respond_info(f"// {json.dumps(status_info)}")
                else:
                    msg = response.get("msg") if response else tr('No response')
                    gcmd.respond_info(tr('Status query failed: {0}', msg))

            ace.send_request(build_status_request(ace), status_callback)
        else:
            if verbose:
                gcmd.respond_info(tr('=== ACE Status (All Instances - Verbose) ===\n'))
            else:
                gcmd.respond_info(tr('=== ACE Status (All Instances) ==='))

            def query_instance(inst_num, manager, ace):
                def status_callback(response):
                    if response and response.get("code") == 0:
                        result = response.get("result", {})

                        if verbose:
                            # Verbose output: all information nicely formatted
                            formatted = format_verbose_status(result, inst_num, ace)
                            gcmd.respond_info(formatted + "\n")
                        else:
                            # Standard output: compact JSON
                            # Check both 'dryer_status' and 'dryer' for backward compatibility
                            dryer_data = result.get("dryer_status") or result.get("dryer", {})
                            status_info = {
                                "instance": inst_num,
                                "status": result.get("status", "unknown"),
                                "temp": result.get("temp", 0),
                                "dryer_status": dryer_data
                            }
                            gcmd.respond_info(f"// {json.dumps(status_info)}")
                    else:
                        msg = response.get("msg") if response else tr('No response')
                        gcmd.respond_info(tr('Instance {0}: Status query failed: {1}', inst_num, msg))

                ace.send_request(build_status_request(ace), status_callback)

            for_each_instance(query_instance)

    except Exception as e:
        gcmd.respond_info(tr('ACE_GET_STATUS error: {0}', e))


def cmd_ACE_GET_CONNECTION_STATUS(gcmd):
    """Get connection status for all ACE instances."""
    try:
        lines = []
        lines.append(tr('=== ACE Connection Status ==='))

        for inst_num in sorted(ACE_INSTANCES.keys()):
            ace = ACE_INSTANCES[inst_num]
            status = ace.serial_mgr.get_connection_status()

            # Build status line
            if status["connected"]:
                if status["stable"]:
                    conn_state = tr("Connected (stable)")
                else:
                    conn_state = tr("Connected (stabilizing, {0:.0f}s)", status["time_connected"])
            else:
                conn_state = tr("Disconnected")

            # Port and topology info
            port = status.get("port", "unknown")
            topology = status.get("usb_topology", "unknown")
            port_info = f" (port={port}, usb={topology})"

            lines.append(f"ACE[{inst_num}]: {conn_state}{port_info}")

            # Layer 1: Serial Communication Health Supervision
            sup = status.get("supervision", {})
            timeout_cnt = sup.get("timeout_count", 0)
            timeout_thr = sup.get("timeout_threshold", 0)
            unsol_cnt = sup.get("unsolicited_count", 0)
            unsol_thr = sup.get("unsolicited_threshold", 0)
            sup_window = sup.get("window_seconds", 30)
            sup_enabled = ace.serial_mgr._supervision_enabled

            health_status = tr("healthy") if (timeout_cnt < timeout_thr or unsol_cnt < unsol_thr) else tr("UNHEALTHY")
            sup_status = tr("enabled") if sup_enabled else tr("disabled")
            # Duplicate replies = two units answering one device_id (identity
            # collision); only shown when present so the healthy case stays clean
            dup_cnt = sup.get("duplicate_count", 0)
            dup_info = tr(", {0} duplicates (device_id collision!)", dup_cnt) if dup_cnt else ""
            lines.append(
                tr('  ├─ Layer 1 - Serial Health: {0} ({1}) - {2}/{3} timeouts, {4}/{5} unsolicited (last {6}s){7}', health_status, sup_status, timeout_cnt, timeout_thr, unsol_cnt, unsol_thr, f'{int(sup_window)}', dup_info)
            )

            # Layer 2: Exponential Backoff
            reconnects = status["recent_reconnects"]
            backoff = ace.serial_mgr._reconnect_backoff
            backoff_min = ace.serial_mgr.RECONNECT_BACKOFF_MIN
            backoff_max = ace.serial_mgr.RECONNECT_BACKOFF_MAX
            backoff_window = ace.serial_mgr.INSTABILITY_WINDOW

            if status["connected"]:
                backoff_status = tr("current={0:.1f}s (reset on next failure)", backoff)
            else:
                backoff_status = tr("next retry in {0:.1f}s (min={1:.0f}s, max={2:.0f}s)",
                                    backoff, backoff_min, backoff_max)

            lines.append(
                tr('  ├─ Layer 2 - Backoff: {0}, {1} failures (last {2}s)', backoff_status, reconnects, f'{int(backoff_window)}')
            )

            # Layer 3: Manager Stability Supervision
            threshold = ace.serial_mgr.INSTABILITY_THRESHOLD
            grace_period = ace.serial_mgr.STABILITY_GRACE_PERIOD

            if reconnects >= threshold:
                stability_status = tr("UNSTABLE ({0}/{1} reconnects)", reconnects, threshold)
            elif status["connected"] and status["time_connected"] < grace_period:
                stability_status = tr("stabilizing ({0:.0f}s/{1}s)", status["time_connected"], int(grace_period))
            elif status["connected"]:
                stability_status = tr("stable")
            else:
                stability_status = tr("disconnected ({0}/{1} reconnects)", reconnects, threshold)

            lines.append(
                tr('  └─ Layer 3 - Manager: {0}', stability_status)
            )

        gcmd.respond_info("\n".join(lines))

    except Exception as e:
        gcmd.respond_info(tr('ACE_GET_CONNECTION_STATUS error: {0}', e))


def cmd_ACE_RECONNECT(gcmd):
    """Reconnect ACE serial connection. [INSTANCE=] [DELAY=5] - omit INSTANCE to reconnect all."""
    try:
        instance_num = gcmd.get_int("INSTANCE", None)
        delay = gcmd.get_float("DELAY", 5.0)

        if instance_num is not None:
            ace = ace_get_instance(gcmd)
            ace.serial_mgr.reconnect(delay=delay)
            gcmd.respond_info(tr('ACE[{0}]: Disconnected, reconnecting in {1}s...', instance_num, f'{delay:.1f}'))
        else:
            # Shared-bus ACE2 instances may reuse the same serial manager.
            # Reconnect each transport once to avoid duplicate schedule spam.
            seen_transports = set()
            for inst_num in sorted(ACE_INSTANCES.keys()):
                ace = ACE_INSTANCES[inst_num]
                serial_mgr = getattr(ace, "serial_mgr", None)
                transport_id = id(serial_mgr)
                if transport_id in seen_transports:
                    continue
                seen_transports.add(transport_id)
                serial_mgr.reconnect(delay=delay)
                gcmd.respond_info(
                    tr('ACE[{0}]: Disconnected, reconnecting in {1}s...', inst_num, f'{delay:.1f}')
                )

    except Exception as e:
        gcmd.respond_info(tr('ACE_RECONNECT error: {0}', e))


def ace_get_instance_and_slot(gcmd):
    """
    Resolve ACE instance and slot index from command parameters.

    Priority:
    1. T= parameter (maps tool to instance + local slot)
    2. INSTANCE= + INDEX= parameters (both required)
    3. Error if neither option provided

    Returns:
        tuple: (ace_instance, slot_index)
    """
    params = gcmd.get_command_parameters()

    # Option 1: T= parameter (tool number)
    if "T" in params:
        tool = gcmd.get_int("T")

        # Map tool to instance
        inst_num = get_instance_from_tool(tool)
        if inst_num < 0:
            raise gcmd.error(tr('No ACE instance manages tool T{0}', tool))

        ace = ACE_INSTANCES.get(inst_num)
        if ace is None:
            raise gcmd.error(tr('Instance {0} not available', inst_num))

        # Get local slot index
        slot = get_local_slot(tool, inst_num)

        return ace, slot

    # Option 2: INSTANCE= + INDEX= parameters
    if "INSTANCE" in params and "INDEX" in params:
        ace = ace_get_instance(gcmd)
        slot = gcmd.get_int("INDEX")
        return ace, slot

    # Error: neither provided
    raise gcmd.error(tr('Must specify either T=<tool> or INSTANCE=<inst> INDEX=<slot>'))


def cmd_ACE_FEED(gcmd):
    """Feed filament from slot."""
    try:
        ace, slot = ace_get_instance_and_slot(gcmd)
        length = gcmd.get_int("LENGTH")
        speed = gcmd.get_int("SPEED", ace.feed_speed)

        validate_feed_and_retract_arguments(gcmd, ace, slot, length, speed)
        ace._feed(slot, length, speed)
    except Exception as e:
        raise gcmd.error(tr('ACE_FEED error: {0}', e)) from e


def cmd_ACE_STOP_FEED(gcmd):
    """Stop feeding filament."""
    try:
        ace, slot = ace_get_instance_and_slot(gcmd)

        if not (0 <= slot < ace.SLOT_COUNT):
            raise gcmd.error(tr('Invalid slot {0}', slot))

        ace._stop_feed(slot)
    except Exception as e:
        raise gcmd.error(tr('ACE_STOP_FEED error: {0}', e)) from e


def cmd_ACE_RETRACT(gcmd):
    """Retract filament."""
    try:
        ace, slot = ace_get_instance_and_slot(gcmd)
        length = gcmd.get_int("LENGTH")
        speed = gcmd.get_int("SPEED", ace.retract_speed)

        validate_feed_and_retract_arguments(gcmd, ace, slot, length, speed)
        ace._retract(slot, length, speed)
    except Exception as e:
        raise gcmd.error(tr('ACE_RETRACT error: {0}', e)) from e


def cmd_ACE_STOP_RETRACT(gcmd):
    """Stop retracting filament."""
    try:
        ace, slot = ace_get_instance_and_slot(gcmd)

        if not (0 <= slot < ace.SLOT_COUNT):
            raise gcmd.error(tr('Invalid slot {0}', slot))

        ace._stop_retract(slot)
    except Exception as e:
        raise gcmd.error(tr('ACE_STOP_RETRACT error: {0}', e)) from e


# Predefined color names mapping (0.0-1.0 float range converted to 0-255 RGB)
COLOR_NAMES = {
    "BLACK": [0, 0, 0],
    "BLUE": [0, 0, 255],
    "BLUEISH": [128, 128, 255],
    "CYAN": [0, 255, 255],
    "DARK_GRAY": [64, 64, 64],
    "DARK_YELLOW": [128, 128, 0],
    "GRAY": [128, 128, 128],
    "GREEN": [0, 255, 0],
    "GREENISH": [128, 255, 128],
    "LIGHT_GRAY": [191, 191, 191],
    "MAGENTA": [255, 0, 255],
    "ORANGE": [235, 128, 66],
    "RED": [255, 0, 0],
    "REDISH": [255, 128, 128],
    "YELLOW": [255, 255, 0],
    "WHITE": [255, 255, 255],
    "ORCA": [0, 150, 136],
}


def cmd_ACE_SET_SLOT(gcmd):
    """Set slot inventory information."""
    try:
        ace, idx = ace_get_instance_and_slot(gcmd)

        if not (0 <= idx < ace.SLOT_COUNT):
            raise gcmd.error(tr('Invalid slot {0}', idx))

        if gcmd.get_int("EMPTY", 0):
            ace.inventory[idx] = {"status": "empty", "color": [0, 0, 0], "material": "", "temp": 0, "rfid": False,
                                  "custom_name": ""}
            manager = ace_get_manager(ace.instance_num)
            manager._sync_inventory_to_persistent(ace.instance_num)
            gcmd.respond_info(tr('Slot {0} set to empty', idx))
            return

        color_str = gcmd.get("COLOR", None)
        material = gcmd.get("MATERIAL", "")
        temp = gcmd.get_int("TEMP", 0)
        # acepro-any-klipper: optional slicer preset name (read from the raw parameters so the
        # required COLOR/MATERIAL/TEMP parsing above is unchanged)
        try:
            custom_name = str((gcmd.get_command_parameters() or {}).get("FILAMENT_SETTINGS_ID", "") or "")
        except Exception:
            custom_name = ""

        if not color_str or not material or temp <= 0 or temp > 300:
            raise gcmd.error(tr('COLOR, MATERIAL, and TEMP (1-300) must be set unless EMPTY=1'))

        # Parse color - check for named color first, then R,G,B format
        color_upper = color_str.upper()
        if color_upper in COLOR_NAMES:
            color = COLOR_NAMES[color_upper]
        else:
            try:
                color = [int(x) for x in color_str.split(",")]
                if len(color) != 3:
                    raise ValueError()
                # Clamp RGB values to valid 0-255 range
                color = [max(0, min(255, c)) for c in color]
            except (ValueError, AttributeError):
                raise gcmd.error(
                    tr('COLOR must be a named color ({0}) or R,G,B format', f"{', '.join(COLOR_NAMES.keys())}")
                )

        ace.inventory[idx] = {"status": "ready", "color": color, "material": material, "temp": temp, "rfid": False,
                              "custom_name": custom_name}
        manager = ace_get_manager(ace.instance_num)
        manager._sync_inventory_to_persistent(ace.instance_num)
        gcmd.respond_info(tr('Slot {0}: color={1}, material={2}, temp={3}', idx, color, material, temp)
                          + (tr(', custom_name={0}', custom_name) if custom_name else ""))
    except Exception as e:
        raise gcmd.error(tr('ACE_SET_SLOT error: {0}', e)) from e


def cmd_ACE_SAVE_INVENTORY(gcmd):
    """Save inventory to persistent storage."""
    ace = ace_get_instance(gcmd)
    manager = ace_get_manager(ace.instance_num)
    manager._sync_inventory_to_persistent(ace.instance_num)
    gcmd.respond_info(tr('Inventory saved'))


def _dryer_start_callback(gcmd, inst_num, ace, temperature, duration):
    """Response handler for a dryer start: reports the start once until a
    confirmed stop (_dryer_stop_callback) re-arms it."""
    def callback(response):
        if response and response.get("code") == 0:
            if not getattr(ace, "_dryer_start_logged", False):
                gcmd.respond_info(tr('ACE[{0}]: Dryer started: {1}°C for {2}min', inst_num, temperature, duration))
                ace._dryer_start_logged = True
        else:
            msg = response.get("msg", tr("Unknown error")) if response else ""
            gcmd.respond_info(tr('ACE[{0}]: Dryer start failed: {1}', inst_num, msg))

    return callback


def cmd_ACE_START_DRYING(gcmd):
    """Start filament dryer. [INSTANCE=] TEMP= [DURATION=240] - omit INSTANCE to affect all."""
    try:
        manager = ace_get_manager()
        if not manager._ace_pro_enabled:
            raise gcmd.error(tr('ACE Pro is disabled — cannot start dryer'))

        instance_num = gcmd.get_int("INSTANCE", None)
        temperature = gcmd.get_int("TEMP")
        duration = gcmd.get_int("DURATION", 240)

        if duration <= 0:
            raise gcmd.error(tr('DURATION must be positive'))

        if instance_num is not None:
            ace = ace_get_instance(gcmd)

            if temperature <= 0 or temperature > ace.max_dryer_temperature:
                raise gcmd.error(tr('TEMP must be between 1 and {0}°C', ace.max_dryer_temperature))

            ace.start_drying(temperature, duration,
                             _dryer_start_callback(gcmd, instance_num, ace, temperature, duration))
        else:
            if len(ACE_INSTANCES) > 1:
                gcmd.respond_info(
                    tr('ACE_START_DRYING: INSTANCE not provided - applying to all ACE instances')
                )

            def start_dryer(inst_num, manager, ace):
                if temperature <= 0 or temperature > ace.max_dryer_temperature:
                    gcmd.respond_info(tr('ACE[{0}]: Temp {1}°C out of range, skipping', inst_num, temperature))
                    return

                ace.start_drying(temperature, duration,
                                 _dryer_start_callback(gcmd, inst_num, ace, temperature, duration))

            for_each_instance(start_dryer)

    except Exception as e:
        gcmd.respond_info(tr('ACE_START_DRYING error: {0}', e))


def _dryer_stop_callback(gcmd, inst_num, ace):
    """Response handler for a dryer stop: a confirmed stop lets the next
    start report itself again."""
    def callback(response):
        if response and response.get("code") == 0:
            gcmd.respond_info(tr('ACE[{0}]: Dryer stopped', inst_num))
            ace._dryer_start_logged = False
        else:
            msg = response.get("msg", tr("Unknown error")) if response else ""
            gcmd.respond_info(tr('ACE[{0}]: Dryer stop failed: {1}', inst_num, msg))

    return callback


def cmd_ACE_STOP_DRYING(gcmd):
    """Stop filament dryer. [INSTANCE=] - omit to affect all instances."""
    try:
        instance_num = gcmd.get_int("INSTANCE", None)

        if instance_num is not None:
            ace = ace_get_instance(gcmd)
            ace.stop_drying(_dryer_stop_callback(gcmd, instance_num, ace))
        else:
            if len(ACE_INSTANCES) > 1:
                gcmd.respond_info(
                    tr('ACE_STOP_DRYING: INSTANCE not provided - applying to all ACE instances')
                )

            def stop_dryer(inst_num, manager, ace):
                ace.stop_drying(_dryer_stop_callback(gcmd, inst_num, ace))

            for_each_instance(stop_dryer)

    except Exception as e:
        gcmd.respond_info(tr('ACE_STOP_DRYING error: {0}', e))


def cmd_ACE_ENABLE_FEED_ASSIST(gcmd):
    """Enable filament feed assist for smooth loading. T=<tool> or INSTANCE= INDEX="""
    ace, slot = ace_get_instance_and_slot(gcmd)

    if not (0 <= slot < ace.SLOT_COUNT):
        raise gcmd.error(tr('Invalid slot {0}', slot))

    ace._enable_feed_assist(slot)
    gcmd.respond_info(tr('Feed assist enabled for slot {0}', slot))


def cmd_ACE_DISABLE_FEED_ASSIST(gcmd):
    """Disable filament feed assist. T=<tool> or INSTANCE= INDEX="""
    ace, slot = ace_get_instance_and_slot(gcmd)

    if not (0 <= slot < ace.SLOT_COUNT):
        raise gcmd.error(tr('Invalid slot {0}', slot))

    ace._disable_feed_assist(slot)
    gcmd.respond_info(tr('Feed assist disabled for slot {0}', slot))


def cmd_ACE_SET_PURGE_AMOUNT(gcmd):
    """
    Set purge amount and speed for the NEXT toolchange only.

    After that change the config defaults (default_color_change_purge_length/_speed)
    are used again, until this command is sent again.

    Usage: ACE_SET_PURGE_AMOUNT PURGELENGTH=<mm> [PURGESPEED=<mm/min>] [INSTANCE=]

    PURGESPEED is optional, defaults to default_color_change_purge_speed from config (mm/min).
    INSTANCE is optional, defaults to instance 0.
    """
    try:
        purge_length = gcmd.get_float('PURGELENGTH', None)

        if purge_length is None:
            raise gcmd.error(tr('PURGELENGTH parameter is required'))

        # Get manager (instance 0 by default, or specified)
        instance_num = gcmd.get_int('INSTANCE', 0)
        manager = ace_get_manager(instance_num)

        # Allow PURGESPEED to be optional - use default if not specified
        purge_speed = gcmd.get_float(
            'PURGESPEED',
            manager.default_color_change_purge_speed
        )

        manager.toolchange_purge_length = purge_length
        manager.toolchange_purge_speed = purge_speed
        manager.purge_override_pending = True

        gcmd.respond_info(
            tr('ACE: Purge settings updated - Length: {0}mm, Speed: {1}mm/min (next tool change only)', purge_length, purge_speed)
        )

    except Exception as e:
        gcmd.respond_info(tr('ACE_SET_PURGE_AMOUNT error: {0}', e))


def cmd_ACE_QUERY_SLOTS(gcmd):
    """Query slot inventory. [INSTANCE=] or [TOOL=] - omit both to query all instances. VERBOSE=1 for full details."""
    params = gcmd.get_command_parameters()
    verbose = gcmd.get_int("VERBOSE", 0)

    def format_slot(idx, slot, verbose, inst_num=0, ace_connected=True):
        status = slot.get('status', 'empty')
        material = slot.get('material', '')
        color = slot.get("color", [0, 0, 0])
        temp = slot.get('temp', 0)
        rfid = slot.get('rfid', False)
        sku = slot.get('sku', '')
        brand = slot.get('brand', '')
        extruder_temp = slot.get('extruder_temp', {})
        hotbed_temp = slot.get('hotbed_temp', {})

        # If ACE is not connected, show ??? for non-empty slots to indicate uncertain status
        if not ace_connected and status != 'empty':
            status = '???'

        tool_num = get_tool_offset(inst_num) + idx

        # Plain text values for padding calculations
        status_text = '-----' if status == 'empty' else status
        # Show "???" for missing/unknown material on loaded slots, "Empty" only for empty slots
        if status == 'empty':
            material_text = 'Empty'
        elif not material or material == 'Unknown':
            material_text = '???'
        else:
            material_text = material
        rfid_text = "RFID" if rfid else "----"
        sku_text = sku if sku else '---'
        brand_text = brand if brand else '---'
        r, g, b = color[0], color[1], color[2]
        rgb_text = f"RGB({r},{g},{b})"
        # Map RGB to closest Mainsail color for circle indicator
        color_name = rgb_to_mainsail_color(r, g, b)
        temp_text = f"{temp}°C"

        # Format temperature ranges
        if extruder_temp and isinstance(extruder_temp, dict):
            ext_min = extruder_temp.get('min', 0)
            ext_max = extruder_temp.get('max', 0)
            extruder_range = f"{ext_min}-{ext_max}°C" if ext_min or ext_max else "---"
        else:
            extruder_range = "---"

        if hotbed_temp and isinstance(hotbed_temp, dict):
            bed_min = hotbed_temp.get('min', 0)
            bed_max = hotbed_temp.get('max', 0)
            bed_range = f"{bed_min}-{bed_max}°C" if bed_min or bed_max else "---"
        else:
            bed_range = "---"

        # Apply padding to plain text first
        status_padded = status_text.ljust(6)
        rfid_padded = rfid_text.ljust(8)
        sku_padded = sku_text.ljust(12)
        brand_padded = brand_text.ljust(12)
        material_padded = material_text.ljust(15)
        # Add colored circle before RGB text (circle + space + RGB = needs less padding)
        rgb_with_circle = f"⬤ {rgb_text}"
        rgb_padded = rgb_with_circle.ljust(18)  # Extra space for circle
        temp_padded = temp_text.rjust(6)
        extruder_padded = extruder_range.ljust(12)
        bed_padded = bed_range.ljust(12)

        # Wrap padded text with color tags (preserving the padding)
        if status == 'empty':
            status_display = f'<span class=secondary--text>{status_padded}</span>'
        elif status == 'ready':
            status_display = f'<span class=success--text>{status_padded}</span>'
        elif status == 'active':
            status_display = f'<span class=info--text>{status_padded}</span>'
        else:
            status_display = status_padded

        if status == 'empty':
            material_display = f'<span class=secondary--text>{material_padded}</span>'
        elif material.startswith('PLA'):
            material_display = f'<span class=success--text>{material_padded}</span>'
        elif material in ('PETG',):
            material_display = f'<span class=info--text>{material_padded}</span>'
        elif material in ('ABS', 'ASA'):
            material_display = f'<span class=warning--text>{material_padded}</span>'
        elif material in ('TPU',):
            material_display = f'<span class=accent--text>{material_padded}</span>'
        elif material == 'Unknown':
            # Bright warning color for missing material data
            material_display = f'<span class=warning--text>{material_padded}</span>'
        else:
            material_display = material_padded

        rfid_display = f'<span class=accent--text>{rfid_padded}</span>' if rfid else rfid_padded

        # Color the RGB display with circle using mapped color
        if status == 'empty':
            rgb_display = f'<span class=secondary--text>{rgb_padded}</span>'
        elif color_name is None:
            # No color class = white, use terminal default
            rgb_display = rgb_padded
        else:
            rgb_display = f'<span class={color_name}--text>{rgb_padded}</span>'

        if temp == 0:
            temp_display = f'<span class=info--text>{temp_padded}</span>'
        else:
            temp_display = f'<span class=error--text>{temp_padded}</span>'

        # Format with consistent column widths
        line1 = (
            f"  [{idx}] T{tool_num} | {status_display} | {rfid_display} | {sku_padded} | "
            f"{brand_padded} | {material_display} | {rgb_display} | {temp_display} | "
            f"{extruder_padded} | {bed_padded}"
        )

        # Line 2: Additional RFID metadata (only if VERBOSE=1 and data present)
        if verbose:
            extra_parts = []
            if "sku" in slot:
                extra_parts.append(f"sku={slot.get('sku')}")
            if "brand" in slot:
                extra_parts.append(f"brand={slot.get('brand')}")
            for key in ("icon_type", "extruder_temp", "hotbed_temp", "diameter", "total", "current"):
                if key in slot:
                    extra_parts.append(f"{key}={slot.get(key)}")

            if extra_parts:
                line2 = "     " + ", ".join(extra_parts)
                return line1 + "\n" + line2

        return line1

    # Table header and separator (defined once)
    header_line = (tr('  [#] T# | Status | RFID     | SKU          | Brand        | Material        |         Color       |   Temp | Extruder     | Bed'))
    separator_line = ("  -------+--------+----------+--------------+--------------+"
                      "-----------------+---------------------+--------+--------------+------------")

    def format_instance_slots(ace, inst_num):
        """Format slots for a single ACE instance."""
        ace_connected = ace.serial_mgr.is_connected() if hasattr(ace, 'serial_mgr') else False
        conn_indicator = "" if ace_connected else tr(' <span class=error--text>[DISCONNECTED - cached data]</span>')

        lines = []
        lines.append(tr('<span class=warning--text>=== ACE Instance {0} Slots ===</span>{1}', inst_num, conn_indicator))
        lines.append(header_line)
        lines.append(separator_line)
        for idx, slot in enumerate(ace.inventory):
            lines.append(format_slot(idx, slot, verbose, inst_num, ace_connected))
        return lines

    if "INSTANCE" not in params and "TOOL" not in params:
        # Query all instances
        lines = []
        for inst_num in sorted(ACE_INSTANCES.keys()):
            ace = ACE_INSTANCES[inst_num]
            lines.extend(format_instance_slots(ace, inst_num))
        gcmd.respond_info("\n".join(lines))
    else:
        # Query single instance
        ace = ace_get_instance(gcmd)
        inst_num = ace.instance_num if hasattr(ace, "instance_num") else 0
        lines = format_instance_slots(ace, inst_num)
        gcmd.respond_info("\n".join(lines))


def _sync_tangle_detection(manager, enabled):
    """Set both the python flag and [output_pin TANGLE_DETECTION] (if configured) so the slider never lies about the runtime state."""
    try:
        pin = manager.printer.lookup_object(
            "output_pin TANGLE_DETECTION", None
        )
    except Exception:
        pin = None
    if pin is not None:
        manager.gcode.run_script_from_command(
            f"SET_PIN PIN=TANGLE_DETECTION VALUE={1.0 if enabled else 0.0}"
        )
    manager.runout_monitor.set_tangle_detection_enabled(enabled)


def cmd_ACE_TANGLE_DETECTION(gcmd):
    """Toggle tangle detection live.  ENABLE=0/1 (no arg → query)."""
    manager = ace_get_manager(0)
    monitor = manager.runout_monitor

    enable_arg = gcmd.get_int("ENABLE", default=None, minval=0, maxval=1)
    if enable_arg is None:
        active = monitor._is_tangle_detection_active()
        state = tr("enabled") if active else tr("disabled")
        gcmd.respond_info(
            tr('ACE: tangle detection {0} (threshold {1}s)', state, f'{monitor.tangle_pump_time:.1f}')
        )
        return

    _sync_tangle_detection(manager, bool(enable_arg))
    state = "ENABLED" if enable_arg else "DISABLED"
    gcmd.respond_info(tr('ACE: tangle detection {0}', tr(state)))
    logging.info("ACE: tangle detection %s via gcode", state)


def cmd__ACE_TANGLE_DISABLE_AND_RESUME(gcmd):
    """Internal: disable tangle detection and resume.  Wired to the
    "Disable & Resume" button on the tangle-detected prompt."""
    manager = ace_get_manager(0)
    _sync_tangle_detection(manager, False)
    gcmd.respond_info(tr('ACE: tangle detection DISABLED, resuming'))
    logging.info("ACE: tangle detection disabled + resume via prompt button")
    manager.gcode.run_script_from_command("RESUME")


def cmd_ACE_ENABLE_ENDLESS_SPOOL(gcmd):
    """Enable endless spool (automatic material matching on runout)."""
    manager = ace_get_manager(0)
    manager.state.set_and_save("ace_endless_spool_enabled", True)

    logging.info("ACE: Endless spool ENABLED (persisted)")


def cmd_ACE_DISABLE_ENDLESS_SPOOL(gcmd):
    """Disable endless spool (stop automatic material matching on runout)."""
    manager = ace_get_manager(0)
    manager.state.set_and_save("ace_endless_spool_enabled", False)

    logging.info("ACE: Endless spool DISABLED (persisted)")


def cmd_ACE_RESET_PERSISTENT_INVENTORY(gcmd):
    """Reset persistent filament inventory to empty slots. INSTANCE= for single, omit for all."""
    instance_num = gcmd.get_int("INSTANCE", default=None)

    if instance_num is not None:
        # Reset specific instance
        ace = ace_get_instance(gcmd)
        ace.reset_persistent_inventory()
        manager = ace_get_manager(ace.instance_num)
        manager._sync_inventory_to_persistent(ace.instance_num)
        gcmd.respond_info(tr('ACE[{0}]: Inventory reset to empty', ace.instance_num))
    else:
        # Reset ALL instances
        manager = ace_get_manager()
        for inst_num in sorted(ACE_INSTANCES.keys()):
            ace = ACE_INSTANCES[inst_num]
            ace.reset_persistent_inventory()
            manager._sync_inventory_to_persistent(inst_num, flush=False)
            gcmd.respond_info(tr('ACE[{0}]: Inventory reset to empty', inst_num))
        manager.state.flush()
        gcmd.respond_info(tr('All {0} ACE instances reset', f'{len(ACE_INSTANCES)}'))


def cmd_ACE_REDETECT(gcmd):
    """Re-detect instances mis-typed by an incomplete startup USB scan.

    Recovers an instance frozen on the wrong protocol - typically one stuck on
    ace1_json because its ACE2 RS-485 adapter (CH340) enumerated after protocol
    resolution, so it never finds the ACE2. Adoption is gated on ACE2
    DISCOVER_DEVICE proving an unbound unit exists, so it can never over-
    subscribe the shared bus (safe to run even if an ACE1 is mid-reset).

    Run this after confirming all ACE units are powered and enumerated.
    """
    manager = ace_get_manager(0)
    manager.redetect_transports(gcmd=gcmd)


def cmd_ACE_CLEANUP_STALE_VARS(gcmd):
    """List or remove obsolete ACE-owned save_variables keys.

    Dry run by default: lists stale binding and inventory keys. CONFIRM=1
    deletes them - required because stale ace_inventory_N keys hold
    user-entered spool data that cannot be rebuilt (startup only ever
    auto-removes rebuildable binding keys).
    """
    manager = ace_get_manager(0)
    manager.cleanup_stale_persistent_vars(gcmd)


def cmd_ACE_RESET_SHARED_BUS_BINDINGS(gcmd):
    """Clear persisted ACE2 shared-bus instance↔UID bindings.

    Optional args:
      RECONNECT=1/0 (default 1): reconnect shared transports after clearing.
      DELAY=<seconds> (default 2.0): reconnect delay when RECONNECT=1.
    """
    manager = ace_get_manager(0)
    reconnect = bool(gcmd.get_int("RECONNECT", 1, minval=0, maxval=1))
    delay = gcmd.get_float("DELAY", 2.0, minval=0.0)

    variables = manager.state.get_all()
    binding_keys = sorted(
        key for key in variables.keys() if key.startswith("ace2_bus_bindings_")
    )

    if not binding_keys:
        gcmd.respond_info(tr('ACE: No persisted shared-bus bindings found'))
    else:
        for key in binding_keys:
            manager.state.set(key, {})
            gcmd.respond_info(tr('ACE: Cleared {0}', key))
        manager.state.flush()
        gcmd.respond_info(
            tr("ACE: Cleared 1 shared-bus binding entry") if len(binding_keys) == 1
            else tr("ACE: Cleared {0} shared-bus binding entries", len(binding_keys))
        )

    if not reconnect:
        gcmd.respond_info(tr('ACE: Shared-bus reconnect skipped (RECONNECT=0)'))
        return

    # Reconnect each shared transport once.
    seen_transports = set()
    reconnected = 0
    for inst_num in sorted(ACE_INSTANCES.keys()):
        ace = ACE_INSTANCES[inst_num]
        if getattr(ace, "bus_session", None) is None:
            continue
        serial_mgr = getattr(ace, "serial_mgr", None)
        transport_id = id(serial_mgr)
        if transport_id in seen_transports:
            continue
        seen_transports.add(transport_id)
        serial_mgr.reconnect(delay=delay)
        reconnected += 1
        gcmd.respond_info(
            tr('ACE[{0}]: Shared-bus transport reconnect scheduled in {1}s', inst_num, f'{delay:.1f}')
        )

    if reconnected == 0:
        gcmd.respond_info(tr('ACE: No active shared-bus transport found to reconnect'))


def cmd_ACE_RESET_ACTIVE_TOOLHEAD(gcmd):
    """Reset all feed assist states and clear current tool index. Affects all instances.

    Also clears ace_target_index: this is a full "no tool is active/pending"
    reset, so any in-flight/unconfirmed toolchange attempt tracked separately
    from ace_current_index must be cleared too, or KlipperScreen (and other
    consumers) would keep reporting a stale "unconfirmed" toolchange after
    this reset.
    """
    for inst_num in sorted(ACE_INSTANCES.keys()):
        ace = ACE_INSTANCES[inst_num]
        ace.reset_feed_assist_state()

    manager = ace_get_manager()
    manager.state.set("ace_current_index", -1)
    manager.state.set("ace_target_index", -1)
    manager.state.set_and_save("ace_filament_pos", FILAMENT_STATE_BOWDEN)

    manager.gcode.run_script_from_command(
        "SET_GCODE_VARIABLE MACRO=_ACE_STATE VARIABLE=active VALUE=-1"
    )

    gcmd.respond_info(tr('ACE[{0}]: Active toolhead state reset', ace.instance_num))


def _check_ace_tool(gcmd, tool):
    """Refuse a TOOL= that is neither -1 (none) nor one of the ACE's tools."""
    first = get_tool_offset(0)
    last = first + len(ACE_INSTANCES) * SLOTS_PER_ACE - 1
    if tool != -1 and not (first <= tool <= last):
        raise gcmd.error(
            tr('TOOL={0} is out of range. Valid: -1 (none) or T{1}-T{2}', tool, first, last)
        )


def cmd_ACE_DEBUG_SET_CURRENT_INDEX(gcmd):
    """Manually override ace_current_index.

    TOOL=-1  (or omit TOOL) to set 'no tool loaded'.
    TOOL=<n> to declare tool <n> as the currently loaded tool.

    This only updates the saved-state variable — it does NOT physically
    move or retract any filament.  Use it to correct a stale persisted
    value after manual intervention.

    Also clears ace_target_index to -1: manually asserting the confirmed
    tool means there is no toolchange attempt still in flight/unconfirmed.
    """
    manager = ace_get_manager()

    # Default -1 = no tool loaded
    tool = gcmd.get_int("TOOL", default=-1)

    _check_ace_tool(gcmd, tool)

    prev = manager.state.get("ace_current_index", -1)
    manager.state.set_and_save("ace_current_index", tool)
    manager.state.set_and_save("ace_target_index", -1)

    if tool == -1:
        gcmd.respond_info(
            tr('ACE: ace_current_index reset to -1 (no tool loaded). Was: T{0}. ace_target_index cleared to -1.', prev)
        )
    else:
        gcmd.respond_info(
            tr('ACE: ace_current_index set to T{0}. Was: T{1}. ace_target_index cleared to -1.', tool, prev)
        )


def cmd_ACE_DEBUG_SET_TARGET_INDEX(gcmd):
    """Manually override ace_target_index.

    TOOL=-1  (or omit TOOL) to clear the in-flight toolchange attempt.
    TOOL=<n> to declare tool <n> as the attempted (unconfirmed) target.

    ace_target_index tracks a toolchange attempt that is still in flight or
    was left unconfirmed by a failure -- distinct from ace_current_index,
    which only reflects the last CONFIRMED physically loaded tool. This
    command only updates the saved-state variable — it does NOT physically
    move or retract any filament. Use it to correct a stale persisted value
    after manual intervention.
    """
    manager = ace_get_manager()

    # Default -1 = no toolchange in flight
    tool = gcmd.get_int("TOOL", default=-1)

    _check_ace_tool(gcmd, tool)

    prev = manager.state.get("ace_target_index", -1)
    manager.state.set_and_save("ace_target_index", tool)

    if tool == -1:
        gcmd.respond_info(
            tr('ACE: ace_target_index cleared to -1 (no toolchange in flight). Was: T{0}', prev)
        )
    else:
        gcmd.respond_info(
            tr('ACE: ace_target_index set to T{0}. Was: T{1}', tool, prev)
        )


def cmd_ACE_DEBUG_SET_FILAMENT_STATE(gcmd):
    """Manually override ace_filament_pos.

    STATE=bowden|splitter|toolhead|nozzle

    Valid states:
      bowden   - filament retracted to park position (default 'unloaded')
      splitter - filament tip is at the RDM / 4-in-1 splitter
      toolhead - filament tip is at the toolhead sensor
      nozzle   - filament loaded all the way into the nozzle

    This only updates the saved-state variable — it does NOT physically
    move any filament.  Use it to correct a stale persisted value after
    manual intervention.
    """
    manager = ace_get_manager()

    valid_states = {
        "bowden":   FILAMENT_STATE_BOWDEN,
        "splitter": FILAMENT_STATE_SPLITTER,
        "toolhead": FILAMENT_STATE_TOOLHEAD,
        "nozzle":   FILAMENT_STATE_NOZZLE,
    }

    raw = gcmd.get("STATE", default=None)
    if raw is None:
        # Show current value and valid options when called without STATE=
        current = manager.state.get("ace_filament_pos", FILAMENT_STATE_BOWDEN)
        gcmd.respond_info(
            tr("ACE: Current filament state: '{0}'\nValid values: {1}", current, f"{', '.join(valid_states.keys())}")
        )
        return

    state_key = raw.strip().lower()
    if state_key not in valid_states:
        raise gcmd.error(
            tr("Invalid STATE='{0}'. Valid values: {1}", raw, f"{', '.join(valid_states.keys())}")
        )

    new_state = valid_states[state_key]
    prev = manager.state.get("ace_filament_pos", FILAMENT_STATE_BOWDEN)
    manager.state.set_and_save("ace_filament_pos", new_state)

    gcmd.respond_info(
        tr("ACE: ace_filament_pos set to '{0}'. Was: '{1}'", new_state, prev)
    )


def cmd_ACE_GET_CURRENT_INDEX(gcmd):
    """Query currently loaded tool index from persistent storage (returns -1 if no tool loaded).

    Also reports ace_target_index: a tool index other than -1 there means a
    toolchange to that tool is still in flight or was left unconfirmed by a
    failed attempt (distinct from the confirmed current_index).
    """
    manager = ace_get_manager(0)
    current_index = manager.state.get("ace_current_index", -1)
    target_index = manager.state.get("ace_target_index", -1)
    gcmd.respond_info(tr('Current tool index: {0}', current_index))
    if target_index != -1:
        gcmd.respond_info(
            tr('Target tool index: {0} (toolchange unconfirmed)', target_index)
        )
    else:
        gcmd.respond_info(tr('Target tool index: -1 (no toolchange in flight)'))


def cmd_ACE_ENDLESS_SPOOL_STATUS(gcmd):
    """Show endless spool status (enabled/disabled and scope across all instances)."""
    try:
        manager = ace_get_manager(0)
        endless_spool_enabled = manager.state.get("ace_endless_spool_enabled", False)

        gcmd.respond_info(tr('=== ACE Endless Spool Status ==='))
        gcmd.respond_info(tr('Endless spool enabled: {0}', endless_spool_enabled))
        gcmd.respond_info(tr('Mode: Automatic switching on runout detection'))
        gcmd.respond_info(tr('Scope: Global (searches across all ACE instances)'))
        gcmd.respond_info(tr('Total ACE instances: {0}', f'{len(INSTANCE_MANAGERS)}'))

    except Exception as e:
        gcmd.respond_info(tr('ACE_ENDLESS_SPOOL_STATUS error: {0}', e))


def cmd_ACE_DEBUG(gcmd):
    """Send debug request to ACE device. METHOD= [PARAMS=] [INSTANCE=] - PARAMS must be JSON."""
    ace = ace_get_instance(gcmd)

    method = gcmd.get("METHOD", "get_status")
    params_str = gcmd.get("PARAMS", "{}")

    try:
        params = json.loads(params_str)
    except json.JSONDecodeError:
        raise gcmd.error(tr('Invalid JSON in PARAMS: {0}', params_str))

    def callback(response):
        # Some protocol debug payloads contain raw bytes (e.g. raw_fields).
        # Use default=str so debug output never crashes callback handling.
        gcmd.respond_info(tr('Debug response: {0}', f'{json.dumps(response, default=str)}'))

    request = ace.protocol.build_debug_request(method, params)
    ace.send_request(request, callback)


def cmd_ACE_SMART_UNLOAD(gcmd):
    """Unload with sensor-aware fallback strategy. [TOOL=] - omit for current tool."""
    manager = ace_get_manager(0)
    if not manager.get_ace_global_enabled():
        gcmd.respond_info(tr('ACE: Global ACE Pro support disabled - smart unload ignored'))
        return

    explicit_tool = gcmd.get_int("TOOL", -1)
    tool_index = explicit_tool
    if tool_index < 0:
        tool_index = manager.state.get("ace_current_index", -1)

    gcmd.respond_info(tr('ACE: Smart unload tool {0}', tool_index))

    try:
        # Without an explicit TOOL= this is the operator-level "free my
        # filament path" command: it may escalate to cycling all slots when
        # the direct unload leaves the path blocked. With TOOL= (and for all
        # internal callers) a blocked path stays a hard error.
        success = manager.smart_unload(
            tool_index, cycle_on_blocked=(explicit_tool < 0)
        )
        if success:
            gcmd.respond_info(tr('ACE: Smart unload succeeded'))
            manager.state.set_and_save("ace_current_index", -1)
        else:
            gcmd.respond_info(tr('ACE: Smart unload failed - path blocked'))
    except Exception as e:
        gcmd.respond_info(tr('ACE: Smart unload error: {0}', e))


def cmd_ACE_HANDLE_PRINT_END(gcmd):
    """Handle print end - unload filament, clear active tool, disable runout detection."""
    manager = ace_get_manager(0)
    if manager.tool_map.clear():
        gcmd.respond_info(tr('ACE: Tool map cleared for print end'))
    if not manager.get_ace_global_enabled():
        gcmd.respond_info(tr('ACE: Global ACE Pro support disabled - print_end handler does nothing'))
        return

    manager.runout_monitor.runout_detection_active = False
    logging.info("ACE: Runout detection disabled for print end")

    do_cut = gcmd.get_int('CUT_TIP', 1)

    if not do_cut:
        gcmd.respond_info(tr('ACE: Print end - skipping unload (CUT_TIP=0), tool remains loaded'))

        # Disable feed assist on all instances when print ends.
        tool_index = manager.state.get("ace_current_index", -1)
        if tool_index >= 0:
            for_each_instance(lambda inst_num, mgr, instance: instance._disable_feed_assist(instance._feed_assist_index))
            gcmd.respond_info(
                tr('ACE: Feed assist disabled for all instances'))

        # Refresh Orca lane_data snapshot after print end even when keeping filament loaded
        manager._sync_moonraker_lane_data(force=True, reason="print_end_skip_cut")
        # Flush deferred state to disk
        manager.state.flush()
        return

    try:
        tool_index = manager.state.get("ace_current_index", -1)

        if tool_index < 0:
            gcmd.respond_info(tr('ACE: No active tool for print end'))
            return

        gcmd.respond_info(tr('ACE: PRINT_END: unloading tool T{0}', tool_index))

        success = manager.smart_unload(tool_index, prepare_toolhead=True)
        if success:
            gcmd.respond_info(tr('ACE: Tool T{0} successfully unloaded', tool_index))
            manager.state.set("ace_current_index", -1)
            for_each_instance(lambda inst_num, mgr, instance: instance._disable_feed_assist(instance._feed_assist_index))
        else:
            gcmd.respond_info(tr('ACE: WARNING - Tool T{0} unload may have failed', tool_index))

    except Exception as e:
        gcmd.respond_info(tr('ACE: PRINT_END error: {0}', e))
    finally:
        # Flush all deferred state changes to disk now that the print is over.
        try:
            manager.state.flush()
        except Exception:
            logging.exception("ACE: Failed to flush state at print end")
        # Always refresh Moonraker lane_data so Orca sees the latest inventory post-print.
        manager._sync_moonraker_lane_data(force=True, reason="print_end")


def cmd_ACE_SMART_LOAD(gcmd):
    """Load all non-empty slots to verification sensor (toolhead) for inventory verification."""
    manager = ace_get_manager(0)
    if not manager.get_ace_global_enabled():
        gcmd.respond_info(tr('ACE: Global ACE Pro support disabled - smart load ignored'))
        return

    gcmd.respond_info(tr('ACE: Smart load - cycling all slots to verification sensor'))

    try:
        success = manager.smart_load()
        if success:
            gcmd.respond_info(tr('ACE: Smart load succeeded'))
        else:
            gcmd.respond_info(tr('ACE: Smart load failed'))
    except Exception as e:
        gcmd.respond_info(tr('ACE: Smart load error: {0}', e))


def cmd_ACE_CHECK_TOOL(gcmd):
    """One tool's spool to the toolhead sensor and back to its park; an
    error when it fails, so a print start running it stops."""
    tool = gcmd.get_int("TOOL", minval=0)
    manager = ace_get_manager(0)
    try:
        manager.check_tool(tool)
    except Exception as e:
        raise gcmd.error(f"ACE: {e}")
    gcmd.respond_info(tr('ACE: T{0} reached the toolhead and is parked', tool))


def cmd__ACE_MONITOR_EVENT(gcmd):
    """A runout monitor event the monitor queued; see monitor_events."""
    manager = ace_get_manager(0)
    try:
        monitor_events.run(manager.runout_monitor, gcmd.get("EVENT"),
                           gcmd.get_int("TOOL"))
    except ValueError as e:
        raise gcmd.error(f"ACE: {e}") from e


def cmd__ACE_CONNECTION_PAUSE(gcmd):
    """The pause the connection monitor queued; see connection_pause."""
    connection_pause.run_pause(ace_get_manager(0))


def cmd_ACE_CHECK_PRINT_TOOLS(gcmd):
    """Refuse the print when a tool its file uses has no ACE slot or no
    usable spool; the start macro's first command, so nothing moves first."""
    manager = ace_get_manager(0)
    if not manager.get_ace_global_enabled():
        gcmd.respond_info(tr('ACE: ACE Pro disabled - print tools not checked'))
        return
    printer = manager.get_printer()
    sdcard = printer.lookup_object("virtual_sdcard", None)
    path = sdcard.file_path() if sdcard is not None else None
    if path is None:
        gcmd.respond_info(tr('ACE: no file printing, no tools to check'))
        return
    reactor = printer.get_reactor()
    used = print_tools.tools_used(path, lambda: reactor.pause(reactor.NOW))
    problems = print_tools.unusable_tools(used)
    if problems:
        details = "; ".join(f"T{tool}: {reason}" for tool, reason in problems)
        raise gcmd.error(tr('ACE: the print uses {0} without a usable spool ({1}). Load it and start again', f'{print_tools.tool_names((t for t, _ in problems))}', details))
    gcmd.respond_info(tr('ACE: the print uses {0}, each with a usable spool', f"{print_tools.tool_names(used) or 'no tool'}"))


def toolchange_homing_script(needed_axes, homed_axes):
    """The homing a tool change runs first, or None: only axes it needs
    (toolchange_homing_axes) and that are not homed yet. Needing all three
    is a plain G28, which keeps the printer's own homing order."""
    missing = [axis for axis in needed_axes if axis not in homed_axes]
    if not missing:
        return None
    if set(needed_axes) == set("xyz"):
        return "G28"
    return "G28 " + " ".join(axis.upper() for axis in missing)


def cmd_ACE_CHANGE_TOOL(manager, gcmd, tool_index):
    """Handle tool change command."""
    if not manager.get_ace_global_enabled():
        if getattr(manager, "tool_changer_owns_tools", False) is True:
            # Ignoring it would let the tool changer record a tool that
            # never loaded.
            raise gcmd.error(
                tr('ACE: Global ACE Pro support disabled - cannot change to T{0}', tool_index)
            )
        gcmd.respond_info(tr('ACE: Global ACE Pro support disabled - tool change ignored'))
        return

    printer = get_printer()

    if tool_index == -1:
        current_tool = manager.state.get("ace_current_index", -1)
        if current_tool < 0:
            current_tool = manager.tool_at_toolhead()

        # PARK=1: out of the hotend only, parked at the toolhead's intake.
        park = gcmd.get_int("PARK", 0) and current_tool >= 0
        try:
            if park:
                success = manager.park_tool(current_tool)
            else:
                success = manager.smart_unload(current_tool)
            if success:
                # gcmd.respond_info(f"ACE: Tool {current_tool} unloaded successfully")
                manager.state.set("ace_current_index", -1)
            else:
                gcmd.respond_info(tr('ACE: Smart unload of tool {0} failed', current_tool))
        except Exception as e:
            gcmd.respond_info(tr('ACE: Smart unload error: {0}', e))

        return

    printer = get_printer()

    try:
        current_tool = manager.state.get("ace_current_index", -1)

        # Empty-slot guard BEFORE homing/heating/feeding: ACE2 firmware ACKs
        # a feed on an empty slot and spins for minutes until the toolhead
        # sensor timeout. Raising routes into the failure handling below
        # (pause + Retry prompt mid-print, macro abort at startup, plain
        # message when idle).
        manager.ensure_tool_slot_loaded(tool_index)

        try:
            toolhead = printer.lookup_object('toolhead')
            reactor = printer.get_reactor()
            kin_status = toolhead.get_kinematics().get_status(reactor.monotonic())
            homed_axes = kin_status.get('homed_axes', '')

            homing = toolchange_homing_script(
                manager.toolchange_homing_axes, homed_axes)
            if homing is not None:
                gcode = printer.lookup_object("gcode")
                gcode.respond_info(tr('ACE: Printer not homed, homing now ({0})...', homing))
                gcode.run_script_from_command(homing)

        except Exception as e:
            gcode = printer.lookup_object("gcode")
            gcode.respond_info(tr('ACE: Warning - could not verify homing: {0}', e))

        status = manager.perform_tool_change(current_tool, tool_index)
        printer.lookup_object("gcode").respond_info(tr('ACE: perform_tool_change result status: {0}', status))
        printer.lookup_object("gcode").run_script_from_command("SET_IDLE_TIMEOUT")
        printer.lookup_object("gcode").respond_info(status)

    except Exception as e:
        gcode = printer.lookup_object("gcode")

        print_stats = printer.lookup_object('print_stats', None)
        is_printing = False
        print_state = ''

        if print_stats:
            reactor = printer.get_reactor()
            stats = print_stats.get_status(reactor.monotonic())
            print_state = stats.get('state') or ''
            is_printing = print_state in ['printing', 'paused']

        # Check if this is a startup toolchange (G9111) vs regular print toolchange.
        # During startup we must NOT pin the requested tool on failure just because
        # print_stats already reports "printing".
        ace_state = printer.lookup_object('gcode_macro _ACE_STATE', None)
        is_startup = False
        if ace_state and hasattr(ace_state, 'variables'):
            is_startup = ace_state.variables.get('startup_toolchange', 0) == 1

        # Decide which tool is physically in the path after the failure —
        # in every context the deciding evidence is filament_pos: "nozzle"/
        # "splitter" means the previous tool never left the path.
        fallback_tool = current_tool if 'current_tool' in locals() else manager.state.get("ace_current_index", -1)
        filament_pos = None
        try:
            filament_pos = manager.state.get("ace_filament_pos")
        except Exception:
            filament_pos = None

        if is_printing and not is_startup:
            # Mid-print failure. Pinning the REQUESTED tool as current is only
            # valid when the sequence got past the unload (target filament may
            # be partially in the path, e.g. "feed to toolhead failed").
            # If filament_pos still reads "nozzle"/"splitter", the failure
            # happened BEFORE the previous tool was unloaded (e.g. the
            # empty-slot pre-flight guard) — the previous tool is still
            # physically loaded, so it must stay the current tool. Otherwise
            # the Retry prompt re-runs T<n> with current==target and lands in
            # the "already loaded" reselection path, which trusts the poisoned
            # index, skips the real toolchange, and enables a second feed
            # assist in parallel with the still-loaded previous tool's.
            # The exception: perform_tool_change itself recorded the
            # requested tool as loaded, and a later step (the purge) failed.
            load_confirmed = manager.state.get("ace_current_index", -1) == tool_index
            if (filament_pos in (FILAMENT_STATE_NOZZLE, FILAMENT_STATE_SPLITTER)
                    and not load_confirmed):
                active_tool = fallback_tool
            else:
                active_tool = tool_index
        else:
            # Idle/startup failure. Decide which tool is physically in the path.
            if filament_pos == FILAMENT_STATE_BOWDEN:
                # The unload of the previous tool completed (filament_pos only
                # becomes "bowden" after a successful retract). If the sensors
                # still report filament, the tool we just tried to LOAD is stuck
                # in the path, so it must become the current tool — otherwise the
                # next toolchange loses track of it and cycles blindly through
                # parked slots (which can pull an innocent slot out of the ACE).
                if manager.is_filament_path_free_instant():
                    active_tool = -1
                else:
                    active_tool = tool_index
            else:
                # The unload did not complete (filament_pos still "nozzle"/
                # "splitter") — the previous tool is still in the path.
                active_tool = fallback_tool

        manager.state.set(
            "ace_current_index",
            active_tool
        )

        gcode.run_script_from_command(
            f"SET_GCODE_VARIABLE MACRO=_ACE_STATE VARIABLE=active VALUE={active_tool}"
        )

        gcode.respond_info(tr('ACE: Tool change to T{0} FAILED: {1}', tool_index, e))
        if is_printing:
            if active_tool == tool_index:
                gcode.respond_info(
                    tr('ACE: State updated - current tool marked as T{0} (failed load, print recovery)', tool_index)
                )
            else:
                gcode.respond_info(
                    tr('ACE: State preserved - current tool remains T{0} (failed before unload, previous tool still loaded)', active_tool)
                )
        else:
            if active_tool == -1 and filament_pos == FILAMENT_STATE_BOWDEN:
                gcode.respond_info(tr('ACE: State updated - no active tool (idle/startup failure after unload)'))
            else:
                gcode.respond_info(
                    tr('ACE: State preserved - current tool remains T{0} (idle/startup failure)', active_tool)
                )

        # During G9111: startup_toolchange=1 -> raise exception to abort macro
        # During print: startup_toolchange=0 -> pause and show dialog for recovery

        # instance_num = get_instance_from_tool(tool_index)
        # slot_index = get_local_slot(tool_index, instance_num)

        if (is_printing and not is_startup
                and getattr(manager, "tool_changer_owns_tools", False) is True):
            # The tool changer holds the print and offers its own retry; a
            # pause and prompt of ours would run beside it, and no RESUME
            # of ours follows to use ace_target_index.
            manager.state.set("ace_target_index", -1)
            raise gcmd.error(tr('Tool change to T{0} failed: {1}', tool_index, f'{str(e)}'))

        if is_printing and not is_startup:
            gcode.run_script_from_command('PAUSE')

            try:
                gcode.run_script_from_command(
                    'RESPOND TYPE=command MSG="action:prompt_begin ' + tr('Tool Change Failed') + '"'
                )

                error_text = str(e).split('\n')[0].replace('"', '\\"')
                prompt_text = tr('Tool change to T{0} failed! Error: {1}', tool_index, error_text)

                gcode.run_script_from_command(
                    f'RESPOND TYPE=command MSG="action:prompt_text {prompt_text}"'
                )

                gcode.run_script_from_command(
                    'RESPOND TYPE=command MSG="action:prompt_button ' + tr('Retry T{0}', tool_index) + '|ACE_CHANGE_TOOL TOOL={0}|primary"'.format(tool_index)
                )

                gcode.run_script_from_command(
                    'RESPOND TYPE=command MSG="action:prompt_button ' + tr('Extrude 100mm') + '|_EXTRUDE LENGTH=100 SPEED=300|secondary"'
                )

                gcode.run_script_from_command(
                    'RESPOND TYPE=command MSG="action:prompt_button ' + tr('Retract 100mm') + '|_RETRACT LENGTH=100 SPEED=300|secondary"'
                )

                gcode.run_script_from_command(
                    'RESPOND TYPE=command MSG="action:prompt_footer_button ' + tr('Resume') + '|RESUME|primary"'
                )

                gcode.run_script_from_command(
                    'RESPOND TYPE=command MSG="action:prompt_footer_button ' + tr('Cancel Print') + '|CANCEL_PRINT|error"'
                )

                gcode.run_script_from_command(
                    'RESPOND TYPE=command MSG="action:prompt_show"'
                )

            except Exception as dialog_error:
                gcode.respond_info(tr('Failed to show error dialog: {0}', dialog_error))

            # A failure while print_stats still reports PAUSED means this
            # toolchange was issued by a resume-in-flight (the RESUME macro
            # re-activating the tool before BASE_RESUME).  The PAUSE above
            # is then a no-op - the printer never left the paused state -
            # and returning normally would let the RESUME macro continue:
            # purge with no filament, BASE_RESUME, and printing into air.
            # Raising aborts the remaining macro lines; the Retry prompt
            # above stays up and the printer stays paused.
            if print_state == 'paused':
                raise gcmd.error(
                    tr('Tool change to T{0} failed - aborting resume, printer stays paused. Use the prompt to retry or cancel.', tool_index)
                )
        else:
            # No RESUME cycle will follow this failure (idle/manual toolchange,
            # or startup toolchange that aborts the macro via gcmd.error below)
            # -- the RESUME macro's use of ace_target_index only applies to the
            # is_printing PAUSE/prompt branch above. Clear it here so callers
            # (KlipperScreen, ACE_GET_CURRENT_INDEX, etc.) stop reporting a
            # permanently "unconfirmed" toolchange for an attempt that has
            # already been resolved (ace_current_index already reflects the
            # outcome above).
            manager.state.set("ace_target_index", -1)

            gcode.run_script_from_command("M104 S0")

            if is_startup:
                gcode.respond_info(
                    tr('ACE: Initial toolchange failed, cancel print and switching extruder heater off')
                )
                raise gcmd.error(
                    tr('Tool change to T{0} failed during startup: {1}', tool_index, f'{str(e)}')
                )

            # Plain idle/manual toolchange - no print is running, nothing to cancel
            gcode.respond_info(tr('ACE: Toolchange failed, switching extruder heater off'))
            raise gcmd.error(tr('Tool change to T{0} failed: {1}', tool_index, f'{str(e)}'))


def cmd_ACE_SET_RETRACT_SPEED(gcmd):
    """Update retract speed during operation. T=<tool> or INSTANCE= INDEX=, SPEED= required."""
    ace, slot = ace_get_instance_and_slot(gcmd)
    speed = gcmd.get_float("SPEED")

    if not (0 <= slot < ace.SLOT_COUNT):
        raise gcmd.error(tr('Invalid slot {0}', slot))
    if speed <= 0:
        raise gcmd.error(tr('SPEED must be positive, got {0}', speed))

    if ace._change_retract_speed(slot, speed):
        gcmd.respond_info(
            tr('ACE[{0}]: Retract speed updated to {1}mm/s on slot {2}', ace.instance_num, speed, slot)
        )
    else:
        gcmd.respond_info(
            tr('ACE[{0}]: Retract speed update to {1}mm/s on slot {2} failed', ace.instance_num, speed, slot)
        )


def cmd_ACE_SET_FEED_SPEED(gcmd):
    """Update feed speed during operation. T=<tool> or INSTANCE= INDEX=, SPEED= required."""
    ace, slot = ace_get_instance_and_slot(gcmd)
    speed = gcmd.get_float("SPEED")

    if not (0 <= slot < ace.SLOT_COUNT):
        raise gcmd.error(tr('Invalid slot {0}', slot))
    if speed <= 0:
        raise gcmd.error(tr('SPEED must be positive, got {0}', speed))

    if ace._change_feed_speed(slot, speed):
        gcmd.respond_info(
            tr('ACE[{0}]: Feed speed updated to {1}mm/s on slot {2}', ace.instance_num, speed, slot)
        )
    else:
        gcmd.respond_info(
            tr('ACE[{0}]: Feed speed update to {1}mm/s on slot {2} failed', ace.instance_num, speed, slot)
        )


def cmd_ACE_DEBUG_SENSORS(gcmd):
    """Debug: Print all sensor states (toolhead, RDM, path-free) - sensors are shared across all ACE instances."""
    try:
        if not INSTANCE_MANAGERS:
            gcmd.respond_info(tr('ACE: No instances configured'))
            return

        gcmd.respond_info(tr('=== Printer Filament Sensor Debug Info ==='))

        # Get any manager - sensors are shared across all instances
        manager = list(INSTANCE_MANAGERS.values())[0]

        try:
            toolhead_state = manager.get_switch_state(SENSOR_TOOLHEAD)
            state_str = tr("TRIGGERED") if toolhead_state else tr("CLEAR")
            gcmd.respond_info(tr('Toolhead Sensor: {0}', state_str))
        except Exception as e:
            gcmd.respond_info(tr('Toolhead Sensor: ERROR - {0}', e))

        if manager.has_rdm_sensor():
            try:
                rdm_state = manager.get_switch_state(SENSOR_RDM)
                state_str = tr("TRIGGERED") if rdm_state else tr("CLEAR")
                gcmd.respond_info(tr('RDM Sensor: {0}', state_str))
            except Exception as e:
                gcmd.respond_info(tr('RDM Sensor: ERROR - {0}', e))

        try:
            path_free = manager.is_filament_path_free()
            state_str = tr("YES") if path_free else tr("NO")
            gcmd.respond_info(tr('Path Free: {0}', state_str))
        except Exception as e:
            gcmd.respond_info(tr('Path Free: ERROR - {0}', e))

        gcmd.respond_info(tr('\n=== End Sensor Debug ==='))

    except Exception as e:
        gcmd.respond_info(tr('ACE_DEBUG_SENSORS error: {0}', e))


def cmd_ACE_DEBUG_STATE(gcmd):
    """Debug: Print manager and instance state information for all instances."""
    try:
        if not INSTANCE_MANAGERS:
            gcmd.respond_info(tr('ACE: No instances configured'))
            return

        gcmd.respond_info(tr('=== ACE State Debug Info ==='))
        gcmd.respond_info(tr('ACEPRO driver: {0}', f'{get_driver_version()}'))

        def debug_instance_state(instance_num, mgr, instance):
            gcmd.respond_info(tr('\nACE Manager[{0}]:', instance_num))

            try:
                gcmd.respond_info(tr('  ACE Count: {0}', mgr.ace_count))
                runout_active = mgr.runout_monitor.runout_detection_active
                gcmd.respond_info(tr('  Runout Detection: {0}', runout_active))
                current_index = mgr.state.get("ace_current_index", -1)
                target_index = mgr.state.get("ace_target_index", -1)
                gcmd.respond_info(tr('  Current Tool Index: {0}', current_index))
                gcmd.respond_info(tr('  Target Tool Index: {0}', target_index))
            except Exception as e:
                gcmd.respond_info(tr('  Manager state ERROR: {0}', e))

            try:
                if hasattr(mgr, "instances"):
                    for inst in mgr.instances:
                        if hasattr(inst, "instance_num"):
                            inst_num = inst.instance_num
                        else:
                            inst_num = "?"
                        gcmd.respond_info(tr('\n  Instance[{0}]:', inst_num))

                        try:
                            if hasattr(inst, "tool_offset"):
                                offset = inst.tool_offset
                                gcmd.respond_info(tr('    Tool: T{0}-T{1}', offset, f'{offset + 3}'))
                        except Exception:
                            pass

                        try:
                            if hasattr(inst, "current_slot"):
                                slot = inst.current_slot
                                gcmd.respond_info(tr('    Current Slot: {0}', slot))
                        except Exception:
                            pass

                        try:
                            if hasattr(inst, "is_connected"):
                                connected = inst.is_connected
                                gcmd.respond_info(tr('    Connected: {0}', connected))
                        except Exception:
                            pass

                        try:
                            if hasattr(inst, "inventory"):
                                loaded = sum(1 for item in inst.inventory if item and item.get("status") == "loaded")
                                gcmd.respond_info(tr('    Inventory: {0}/4 loaded', loaded))
                        except Exception:
                            pass

            except Exception as e:
                gcmd.respond_info(tr('  Instance ERROR: {0}', e))

        for_each_instance(debug_instance_state)

        gcmd.respond_info(tr('\n=== End State Debug ==='))

    except Exception as e:
        gcmd.respond_info(tr('ACE_DEBUG_STATE error: {0}', e))


def _set_rfid_sync_for_instance_or_all(gcmd, enabled):
    """Helper: Set RFID sync state for specific instance or all instances."""
    instance_num = gcmd.get_int("INSTANCE", None)
    state_name = tr("ENABLED") if enabled else tr("DISABLED")

    if instance_num is not None:
        if instance_num not in INSTANCE_MANAGERS:
            gcmd.respond_info(tr('ERROR: Instance {0} not found', instance_num))
            return

        manager = INSTANCE_MANAGERS[instance_num]
        instance = manager.instances[instance_num]
        instance.rfid_inventory_sync_enabled = enabled
        gcmd.respond_info(tr('ACE[{0}]: RFID inventory sync {1}', instance_num, state_name))
    else:
        count = 0

        def set_rfid(inst_num, manager, instance):
            nonlocal count
            instance.rfid_inventory_sync_enabled = enabled
            count += 1

        for_each_instance(set_rfid)
        gcmd.respond_info(tr('ACE: RFID inventory sync {0} for all {1} instances', state_name, count))


def cmd_ACE_ENABLE_RFID_SYNC(gcmd):
    """Enable RFID inventory sync. [INSTANCE=] - omit to enable all instances."""
    try:
        _set_rfid_sync_for_instance_or_all(gcmd, True)
    except Exception as e:
        gcmd.respond_info(tr('ACE_ENABLE_RFID_SYNC error: {0}', e))


def cmd_ACE_DISABLE_RFID_SYNC(gcmd):
    """Disable RFID inventory sync. [INSTANCE=] - omit to disable all instances."""
    try:
        _set_rfid_sync_for_instance_or_all(gcmd, False)
    except Exception as e:
        gcmd.respond_info(tr('ACE_DISABLE_RFID_SYNC error: {0}', e))


def cmd_ACE_RFID_SYNC_STATUS(gcmd):
    """Query RFID inventory sync status. [INSTANCE=] - omit to show all instances."""
    try:
        instance_num = gcmd.get_int("INSTANCE", None)

        if instance_num is not None:
            if instance_num not in INSTANCE_MANAGERS:
                gcmd.respond_info(tr('ERROR: Instance {0} not found', instance_num))
                return

            manager = INSTANCE_MANAGERS[instance_num]
            instance = manager.instances[instance_num]
            status = tr("ENABLED") if instance.rfid_inventory_sync_enabled else tr("DISABLED")
            gcmd.respond_info(tr('ACE[{0}]: RFID inventory sync is {1}', instance_num, status))
        else:
            gcmd.respond_info(tr('=== ACE RFID Inventory Sync Status ==='))

            def show_rfid_status(inst_num, manager, instance):
                status = tr("ENABLED") if instance.rfid_inventory_sync_enabled else tr("DISABLED")
                gcmd.respond_info(tr('  Instance {0}: {1}', inst_num, status))

            for_each_instance(show_rfid_status)

    except Exception as e:
        gcmd.respond_info(tr('ACE_RFID_SYNC_STATUS error: {0}', e))


def cmd_ACE_DEBUG_INJECT_SENSOR_STATE(gcmd):
    """Debug: Inject sensor state for testing. TOOLHEAD=0/1 RDM=0/1 or RESET=1. All optional."""
    try:
        manager = ace_get_manager(0)

        if gcmd.get_int("RESET", 0):
            manager._sensor_override = None
            gcmd.respond_info(tr('ACE: Sensor override DISABLED - using real sensors'))
            return

        toolhead = gcmd.get_int("TOOLHEAD", None)
        rdm = gcmd.get_int("RDM", None)

        if toolhead is None and rdm is None:
            gcmd.respond_info(tr('ACE: No sensor state specified. Use TOOLHEAD=0/1, RDM=0/1, or RESET=1'))
            return

        override = {
            **({SENSOR_TOOLHEAD: bool(toolhead)} if toolhead is not None else {}),
            **({SENSOR_RDM: bool(rdm)} if rdm is not None else {})
        }

        manager._sensor_override = override

        def format_sensor_state(sensor):
            value = override.get(sensor, None)
            if value is True:
                return "TRIGGERED"
            elif value is False:
                return "CLEAR"
            else:
                return "NOT SET"

        gcmd.respond_info(tr('ACE: Sensor override ENABLED:'))
        gcmd.respond_info(tr('  Toolhead: {0}', f'{format_sensor_state(SENSOR_TOOLHEAD)}'))
        gcmd.respond_info(f"  RDM: {format_sensor_state(SENSOR_RDM)}")

    except Exception as e:
        gcmd.respond_info(tr('ACE_DEBUG_INJECT_SENSOR_STATE error: {0}', e))


def cmd_ACE_SET_ENDLESS_SPOOL_MODE(gcmd):
    """Set endless spool match mode. MODE=exact|material|next"""
    try:
        mode = gcmd.get("MODE", "exact").lower()
        valid_modes = {"exact": "EXACT", "material": "MATERIAL", "next": "NEXT READY"}

        if mode not in valid_modes:
            gcmd.respond_info(tr('ACE: Invalid mode. Use MODE=exact, MODE=material, or MODE=next'))
            return

        manager = ace_get_manager(0)
        manager.state.set_and_save(
            "ace_endless_spool_match_mode", mode
        )
        gcmd.respond_info(tr('ACE: Endless spool mode set to: {0}', valid_modes[mode]))

    except Exception as e:
        gcmd.respond_info(tr('ACE_SET_ENDLESS_SPOOL_MODE error: {0}', e))


def cmd_ACE_GET_ENDLESS_SPOOL_MODE(gcmd):
    """Query endless spool match mode (EXACT, MATERIAL, or NEXT READY)."""
    try:
        manager = ace_get_manager(0)
        mode = manager.state.get("ace_endless_spool_match_mode", "exact")
        mode_display = {"exact": "EXACT", "material": "MATERIAL", "next": "NEXT READY"}.get(mode, "EXACT")

        gcmd.respond_info(tr('ACE: Endless spool mode: {0}', mode_display))

    except Exception as e:
        gcmd.respond_info(tr('ACE_GET_ENDLESS_SPOOL_MODE error: {0}', e))


def cmd_ACE_CHANGE_TOOL_WRAPPER(gcmd):
    """Change tool or unload. TOOL=<index> to change tool, or TOOL=-1 to unload."""
    try:
        tool_index = gcmd.get_int("TOOL")
        manager = ace_get_manager(0)
        cmd_ACE_CHANGE_TOOL(manager, gcmd, tool_index)
    except Exception as e:
        # The caller (a T<n> macro, a printer-side tool changer, the start
        # sequence) has to see the failure; converted, as any other
        # exception escaping a G-code command shuts Klipper down.
        raise gcmd.error(tr('ACE_CHANGE_TOOL error: {0}', e))


def cmd_ACE_FULL_UNLOAD(gcmd):
    """Full unload - retract until slot empty. TOOL=<index> or TOOL=ALL or [no TOOL=current].

    ace_current_index is owned by full_unload_slot, which clears it only when
    the loaded tool itself was unloaded. This command never writes it.
    """
    try:
        manager = ace_get_manager(0)

        # Check if TOOL=ALL was specified
        tool_param = gcmd.get("TOOL", None)

        if tool_param and str(tool_param).upper() == "ALL":
            # Get current state
            current_tool_index = manager.state.get("ace_current_index", -1)
            filament_pos = manager.state.get("ace_filament_pos", FILAMENT_STATE_BOWDEN)

            # Full unload all non-empty slots across all instances
            gcmd.respond_info(tr('ACE: Full unload ALL - processing all non-empty slots'))
            gcmd.respond_info(tr('ACE: Current tool: T{0}, Position: {1}', current_tool_index, filament_pos))

            total_slots = 0
            success_count = 0
            failed_slots = []
            skipped_slots = []

            def unload_instance_slots(instance_num, mgr, instance):
                nonlocal total_slots, success_count

                gcmd.respond_info(tr('\nACE[{0}]: Checking slots...', instance_num))

                for local_slot in range(instance.SLOT_COUNT):
                    slot_status = instance.inventory[local_slot].get("status", "empty")
                    tool_num = instance.tool_offset + local_slot

                    # Skip if slot is empty
                    if slot_status == "empty":
                        gcmd.respond_info(
                            tr('  T{0} (slot {1}): Empty, skipping', tool_num, local_slot)
                        )
                        continue

                    # Skip if this is the current loaded tool at nozzle
                    if tool_num == current_tool_index and filament_pos == FILAMENT_STATE_NOZZLE:
                        skipped_slots.append(f"T{tool_num}")
                        gcmd.respond_info(
                            tr('  T{0} (slot {1}): Currently loaded at nozzle, skipping', tool_num, local_slot)
                        )
                        continue

                    total_slots += 1
                    gcmd.respond_info(
                        tr("  T{0} (slot {1}): Status '{2}', unloading...", tool_num, local_slot, slot_status)
                    )

                    try:
                        success = manager.full_unload_slot(tool_num)

                        if success:
                            success_count += 1
                            gcmd.respond_info(
                                tr('  T{0} (slot {1}): ✓ Successfully unloaded', tool_num, local_slot)
                            )
                        else:
                            failed_slots.append(f"T{tool_num}")
                            gcmd.respond_info(
                                tr('  T{0} (slot {1}): ✗ Unload failed or incomplete', tool_num, local_slot)
                            )

                    except Exception as e:
                        failed_slots.append(f"T{tool_num}")
                        gcmd.respond_info(
                            tr('  T{0} (slot {1}): ✗ Error: {2}', tool_num, local_slot, e)
                        )

            for_each_instance(unload_instance_slots)

            gcmd.respond_info(tr('\n=== Full Unload ALL Summary ==='))
            gcmd.respond_info(tr('Total slots processed: {0}', total_slots))
            gcmd.respond_info(tr('Successfully unloaded: {0}', success_count))

            if skipped_slots:
                gcmd.respond_info(tr('Skipped (loaded at nozzle): {0} ({1})', f'{len(skipped_slots)}', f"{', '.join(skipped_slots)}"))

            if failed_slots:
                gcmd.respond_info(tr('Failed: {0} ({1})', f'{len(failed_slots)}', f"{', '.join(failed_slots)}"))
            else:
                gcmd.respond_info(tr('Failed: 0'))

            manager.state.flush()
            return

        tool = gcmd.get_int('TOOL', -1)

        if tool < 0:
            tool = manager.state.get("ace_current_index", -1)

        if tool < 0:
            raise gcmd.error(tr('No tool specified and no current tool set. Use TOOL=<index> or TOOL=ALL'))

        success = manager.full_unload_slot(tool)
        manager.state.flush()

        if success:
            gcmd.respond_info(tr('ACE: Tool {0} fully unloaded', tool))
        else:
            gcmd.respond_info(tr('ACE: Tool {0} full unload failed or incomplete', tool))

    except Exception as e:
        gcmd.respond_info(tr('ACE_FULL_UNLOAD error: {0}', e))


def cmd_ACE_SHOW_INSTANCE_CONFIG(gcmd):
    """Show resolved config for ACE instance(s). [INSTANCE=<num>] - omit to compare all instances."""
    try:
        instance_num = gcmd.get_int("INSTANCE", None)

        if instance_num is not None:
            # Show config for specific instance
            if instance_num not in INSTANCE_MANAGERS:
                gcmd.respond_info(tr('ERROR: Instance {0} not found', instance_num))
                return

            manager = INSTANCE_MANAGERS[instance_num]
            instance = manager.instances[instance_num]

            gcmd.respond_info(tr('=== ACE[{0}] Configuration ===', instance_num))
            gcmd.respond_info(tr('Tool Range: T{0}-T{1}', instance.tool_offset, f'{instance.tool_offset + 3}'))
            gcmd.respond_info(tr('\nOverridable Parameters:'))

            missing_params = []
            for param in OVERRIDABLE_PARAMS:
                if hasattr(instance, param):
                    value = getattr(instance, param)

                    # Format value based on type
                    if isinstance(value, float):
                        value_str = f"{value:.2f}"
                    else:
                        value_str = str(value)

                    # Add units for known parameters
                    if "length" in param or "feeding_length" in param:
                        unit = "mm"
                    elif "speed" in param and "multiplier" not in param:
                        unit = "mm/s" if "retract" in param or "feed" in param else "mm/min"
                    elif "temperature" in param or "temp" in param:
                        unit = "°C"
                    elif "heartbeat" in param:
                        unit = "s"
                    else:
                        unit = ""

                    unit_str = f" {unit}" if unit else ""
                    gcmd.respond_info(f"  {param:40s}: {value_str}{unit_str}")
                else:
                    missing_params.append(param)
                    gcmd.respond_info(tr('  {0}: ⚠ NOT SET (missing from instance)', f'{param:40s}'))

            if missing_params:
                gcmd.respond_info(tr('\n⚠ WARNING: {0} parameters missing from instance:', f'{len(missing_params)}'))
                gcmd.respond_info(f"  {', '.join(missing_params)}")
                gcmd.respond_info(tr('  These should be added to AceInstance.__init__()'))

            # Show non-overridable settings
            gcmd.respond_info(tr('\nNon-Overridable Settings:'))
            gcmd.respond_info(f"  {'baud':40s}: {instance.baud}")
            gcmd.respond_info(
                f"  {'filament_runout_sensor_name_rdm':40s}: {instance.filament_runout_sensor_name_rdm}"
            )
            gcmd.respond_info(
                f"  {'filament_runout_sensor_name_nozzle':40s}: {instance.filament_runout_sensor_name_nozzle}"
            )
            gcmd.respond_info(
                f"  {'feed_assist_active_after_ace_connect':40s}: {instance.feed_assist_active_after_ace_connect}"
            )
            gcmd.respond_info(
                f"  {'rfid_inventory_sync_enabled':40s}: {instance.rfid_inventory_sync_enabled}"
            )

        else:
            # Show config for all instances (compare values)
            gcmd.respond_info(tr('=== ACE Configuration Comparison (All Instances) ==='))

            missing_all = []
            for param in OVERRIDABLE_PARAMS:
                # Collect values from all instances
                values_by_instance = {}
                missing_count = 0

                def collect_param_value(inst_num, manager, instance):
                    nonlocal missing_count
                    if hasattr(instance, param):
                        value = getattr(instance, param)
                        values_by_instance[inst_num] = value
                    else:
                        missing_count += 1

                for_each_instance(collect_param_value)

                # Skip if ALL instances are missing it
                if missing_count == len(INSTANCE_MANAGERS):
                    missing_all.append(param)
                    continue

                # Check if all instances have same value
                unique_values = set(values_by_instance.values())

                if len(unique_values) == 1:
                    # All same - show once
                    value = list(unique_values)[0]

                    if isinstance(value, float):
                        value_str = f"{value:.2f}"
                    else:
                        value_str = str(value)

                    # Add units
                    if "length" in param or "feeding_length" in param:
                        unit = "mm"
                    elif "speed" in param and "multiplier" not in param:
                        unit = "mm/s" if "retract" in param or "feed" in param else "mm/min"
                    elif "temperature" in param or "temp" in param:
                        unit = "°C"
                    elif "heartbeat" in param:
                        unit = "s"
                    else:
                        unit = ""

                    unit_str = f" {unit}" if unit else ""
                    gcmd.respond_info(tr('{0}: {1}{2} (all instances)', f'{param:40s}', value_str, unit_str))

                else:
                    # Different values - show per instance
                    gcmd.respond_info(f"{param}:")

                    def show_instance_value(inst_num, manager, instance):
                        if inst_num in values_by_instance:
                            value = values_by_instance[inst_num]

                            if isinstance(value, float):
                                value_str = f"{value:.2f}"
                            else:
                                value_str = str(value)

                            # Add units
                            if "length" in param or "feeding_length" in param:
                                unit = "mm"
                            elif "speed" in param and "multiplier" not in param:
                                unit = "mm/s" if "retract" in param or "feed" in param else "mm/min"
                            elif "temperature" in param or "temp" in param:
                                unit = "°C"
                            elif "heartbeat" in param:
                                unit = "s"
                            else:
                                unit = ""

                            unit_str = f" {unit}" if unit else ""
                            gcmd.respond_info(tr('  Instance {0}: {1}{2}', inst_num, value_str, unit_str))
                        else:
                            gcmd.respond_info(tr('  Instance {0}: ⚠ NOT SET', inst_num))

                    for_each_instance(show_instance_value)

            if missing_all:
                gcmd.respond_info(tr('\n⚠ WARNING: {0} parameters missing from ALL instances:', f'{len(missing_all)}'))
                for param in missing_all:
                    gcmd.respond_info(tr('  {0}: ⚠ NOT SET (add to AceInstance.__init__)', f'{param:40s}'))

            gcmd.respond_info(tr('\n=== Non-Overridable Settings (Instance 0) ==='))
            manager = INSTANCE_MANAGERS[0]
            instance = manager.instances[0]
            gcmd.respond_info(f"  {'baud':40s}: {instance.baud}")
            gcmd.respond_info(
                f"  {'filament_runout_sensor_name_rdm':40s}: {instance.filament_runout_sensor_name_rdm}"
            )
            gcmd.respond_info(
                f"  {'filament_runout_sensor_name_nozzle':40s}: {instance.filament_runout_sensor_name_nozzle}"
            )
            gcmd.respond_info(
                f"  {'feed_assist_active_after_ace_connect':40s}: {instance.feed_assist_active_after_ace_connect}"
            )
            gcmd.respond_info(f"  {'rfid_inventory_sync_enabled':40s}: {instance.rfid_inventory_sync_enabled}")

    except Exception as e:
        import traceback
        traceback.print_exc()
        gcmd.respond_info(tr('ACE_SHOW_INSTANCE_CONFIG error: {0}', e))


def cmd_ACE_FLUSH(gcmd):
    """Persist any pending variable changes to disk immediately."""
    manager = ace_get_manager(0)
    if manager.state.has_pending:
        manager.state.flush()
        gcmd.respond_info(tr('ACE: Pending state flushed to disk'))
    else:
        gcmd.respond_info(tr('ACE: No pending state to flush'))


def resolve_firmware_path(file_param, config_file):
    """FILE= as given, with ~ expanded; relative paths are next to printer.cfg.

    Mainsail uploads into the config directory, so a bare file name works.
    """
    path = os.path.expanduser(file_param)
    if not os.path.isabs(path):
        path = os.path.join(os.path.dirname(config_file), path)
    return path


def cmd_ACE_FIRMWARE_UPDATE(gcmd):
    """Flash an ACE2 box. INSTANCE= FILE=ACE2_V<x.y.z>_<date>.bin, CONFIRM=1 to flash."""
    if "INSTANCE" not in gcmd.get_command_parameters():
        raise gcmd.error(tr('ACE_FIRMWARE_UPDATE needs INSTANCE=<n>: it never picks a box itself'))
    ace = ace_get_instance(gcmd)
    config_file = get_printer().get_start_args().get("config_file", "")
    path = resolve_firmware_path(gcmd.get("FILE"), config_file)
    try:
        image = ace2_ota.load_firmware_image(path)
    except (OSError, ace2_ota.FirmwareImageError) as exc:
        raise gcmd.error(f"ACE_FIRMWARE_UPDATE: {exc}")

    refusal = ace2_ota.update_refusal(ace)
    if refusal:
        raise gcmd.error(f"ACE_FIRMWARE_UPDATE: ACE[{ace.instance_num}]: {refusal}")
    running = ace2_ota.Ace2FirmwareUpdater.active()
    if running is not None:
        raise gcmd.error(tr('ACE_FIRMWARE_UPDATE: already flashing ({0})', running.image.version))

    device_info = getattr(ace.serial_mgr, "device_info", None) or {}
    current = device_info.get("version") or "unknown"
    gcmd.respond_info(
        tr('ACE[{0}]: firmware {1} -> {2} (built {3}, {4} bytes, crc16 0x{5}, {6})', ace.instance_num, current, image.version, image.build_date, image.size, f'{image.crc:04X}', path)
    )
    if not gcmd.get_int("CONFIRM", 0):
        gcmd.respond_info(
            tr('Dry run: nothing sent. Repeat with CONFIRM=1 to flash; do not power off the box until the update reports its result.')
        )
        return

    reactor = ace.reactor

    def call_later(delay_s, fn):
        reactor.register_callback(lambda eventtime: fn(), reactor.monotonic() + delay_s)

    updater = ace2_ota.Ace2FirmwareUpdater(
        image,
        protocol=ace.protocol,
        send=ace.send_high_prio_request,
        call_later=call_later,
        report=ace.gcode.respond_info,
        set_polling_suspended=ace.set_firmware_update_active,
        on_finished=lambda result: logging.info(
            "ACE[%s]: firmware update %s: %s", ace.instance_num,
            result.outcome.value, result.message),
        label=f"ACE[{ace.instance_num}]",
    )
    updater.start()


def cmd_ACE_SET_TOOL_MAP(gcmd):
    """Map G-code tools to physical slots for the next/current print. MAP=0:5,1:2 [FILE=]"""
    from .tool_map import parse_map_string
    manager = ace_get_manager(0)
    raw = gcmd.get("MAP", "")
    file_name = gcmd.get("FILE", "")
    # KEEP_EXISTING=1 (written into G-code by the OrcaSlicer ACE Spool Mapper plugin): a choice
    # already made for this file in Fluidd's spool picker wins over the one embedded at slice time.
    if gcmd.get_int("KEEP_EXISTING", 0) and manager.tool_map.has_selection_for(file_name):
        gcmd.respond_info(tr('ACE: Keeping the spool choice already made for this file'))
        gcmd.respond_info(manager.tool_map.describe())
        return
    try:
        tool_map = parse_map_string(raw)
        cleaned = manager.tool_map.set(tool_map, file_name)
    except ValueError as e:
        raise gcmd.error(f"ACE_SET_TOOL_MAP: {e}")
    if not cleaned:
        gcmd.respond_info(tr('ACE: Tool map is identity - tools print as sliced'))
    gcmd.respond_info(manager.tool_map.describe())


def cmd_ACE_CLEAR_TOOL_MAP(gcmd):
    """Remove the tool map; tools print as sliced."""
    manager = ace_get_manager(0)
    manager.tool_map.clear()
    gcmd.respond_info(tr('ACE: Tool map cleared'))


def cmd_ACE_GET_TOOL_MAP(gcmd):
    """Show the current tool map."""
    gcmd.respond_info(ace_get_manager(0).tool_map.describe())


def _parse_tool_list(text):
    tools = []
    for part in re.split(r"[,\s]+", (text or "").upper().replace("T", "")):
        if part == "":
            continue
        tools.append(int(part))
    return tools


def cmd_ACE_SET_ENDLESS_CHAIN(gcmd):
    """Endless spool takeover order for one tool. TOOL=<n> NEXT=4,5 (empty NEXT removes it)."""
    try:
        manager = ace_get_manager(0)
        tool = gcmd.get_int("TOOL", minval=0)
        nxt = _parse_tool_list(gcmd.get("NEXT", ""))
        stored = manager.endless_spool.set_chain(tool, nxt)
        if stored:
            gcmd.respond_info(
                tr('ACE: Endless spool chain T{0} -> ', tool) + ", ".join(f"T{t}" for t in stored))
        else:
            gcmd.respond_info(tr('ACE: Endless spool chain for T{0} removed (match mode applies)', tool))
    except Exception as e:
        gcmd.respond_info(tr('ACE_SET_ENDLESS_CHAIN error: {0}', e))


def cmd_ACE_CLEAR_ENDLESS_CHAIN(gcmd):
    """Remove all endless spool chains, or one with TOOL=<n>."""
    try:
        manager = ace_get_manager(0)
        tool = gcmd.get_int("TOOL", None, minval=0)
        manager.endless_spool.clear_chains(tool)
        gcmd.respond_info(tr('ACE: Endless spool chains cleared') if tool is None
                          else tr('ACE: Endless spool chain for T{0} removed', tool))
    except Exception as e:
        gcmd.respond_info(tr('ACE_CLEAR_ENDLESS_CHAIN error: {0}', e))


def cmd_ACE_GET_ENDLESS_CHAIN(gcmd):
    """Show the endless spool chains."""
    manager = ace_get_manager(0)
    chains = manager.endless_spool.get_chains()
    if not chains:
        gcmd.respond_info(tr('ACE: No endless spool chains (match mode applies)'))
        return
    for tool, nxt in sorted(chains.items()):
        gcmd.respond_info(f"ACE: T{tool} -> " + ", ".join(f"T{t}" for t in nxt))


def cmd_ACE_COUNT_CUT(gcmd):
    """Count one filament cut (called by CUT_TIP) for the maintenance counters."""
    ace_get_manager(0).record_stat("cuts", 1)


def cmd_ACE_SET_PHASE(gcmd):
    """Tell the panel which tool-change step is running (used by the macros)."""
    manager = ace_get_manager(0)
    manager.set_phase(gcmd.get("PHASE", "").lower(), drop=(gcmd.get("DROP", "") or "").lower())


def cmd_ACE_RESET_STATS(gcmd):
    """Reset the usage counters (cuts, tool changes, purge). [WHAT=cuts|tool_changes|purge_mm]"""
    manager = ace_get_manager(0)
    what = (gcmd.get("WHAT", "") or "").lower()
    names = [what] if what else list(manager.STAT_NAMES)
    for name in names:
        if name not in manager.STAT_NAMES:
            gcmd.respond_info(tr("ACE: Unknown counter '{0}'. Use one of: {1}", name, f"{', '.join(manager.STAT_NAMES)}"))
            return
    for name in names:
        manager.state.set_and_save(f"ace_stat_{name}", 0)
    gcmd.respond_info(tr('ACE: Counters reset: ') + ", ".join(names))


ACE_COMMANDS = [
    ("ACE_GET_STATUS", cmd_ACE_GET_STATUS, "Query ACE status. [INSTANCE=] (omit for all), VERBOSE=1 for detailed output"),
    ("ACE_GET_CONNECTION_STATUS", cmd_ACE_GET_CONNECTION_STATUS,
     "Get connection status for all ACE instances (connected, stable, retry info)"),
    ("ACE_RECONNECT", cmd_ACE_RECONNECT, "Reconnect ACE serial. INSTANCE= DELAY=5"),
    ("ACE_REDETECT", cmd_ACE_REDETECT,
     "Re-detect an instance mis-typed at startup (e.g. late ACE2 adapter). Discovery-gated, safe."),
    ("ACE_GET_CURRENT_INDEX", cmd_ACE_GET_CURRENT_INDEX, "Query currently loaded tool index"),
    ("ACE_FEED", cmd_ACE_FEED, "Feed filament. T=<tool> or INSTANCE= INDEX=, LENGTH=, [SPEED=]"),
    ("ACE_STOP_FEED", cmd_ACE_STOP_FEED, "Stop feeding. T=<tool> or INSTANCE= INDEX="),
    ("ACE_RETRACT", cmd_ACE_RETRACT, "Retract filament. T=<tool> or INSTANCE= INDEX=, LENGTH=, [SPEED=]"),
    ("ACE_STOP_RETRACT", cmd_ACE_STOP_RETRACT, "Stop retraction. T=<tool> or INSTANCE= INDEX="),
    ("ACE_SMART_UNLOAD", cmd_ACE_SMART_UNLOAD,
     "Unload filament, trys also other filament slots if sensor still triggers after unload of current tool [TOOL=]"),
    ("ACE_SMART_LOAD", cmd_ACE_SMART_LOAD, "Load all non-empty slots to verification sensor."),
    ("ACE_CHECK_PRINT_TOOLS", cmd_ACE_CHECK_PRINT_TOOLS,
     "Refuse the print when a tool its file uses has no usable ACE spool"),
    (monitor_events.EVENT_COMMAND, cmd__ACE_MONITOR_EVENT, "Internal: a runout monitor event, queued by the monitor"),
    (connection_pause.PAUSE_COMMAND, cmd__ACE_CONNECTION_PAUSE, "Internal: the ACE connection monitor's queued pause"),
    ("ACE_CHECK_TOOL", cmd_ACE_CHECK_TOOL, "One tool's spool to the toolhead sensor and back to its park: TOOL=<n>"),
    ("_ACE_HANDLE_PRINT_END", cmd_ACE_HANDLE_PRINT_END, "Execute print end sequence (retract, cut, store)"),
    ("ACE_SET_SLOT", cmd_ACE_SET_SLOT,
     "Set slot: T=<tool> or INSTANCE= INDEX=, COLOR=<name>|R,G,B MATERIAL= TEMP= or EMPTY=1"),
    ("ACE_SAVE_INVENTORY", cmd_ACE_SAVE_INVENTORY, "Save inventory. INSTANCE="),
    ("ACE_START_DRYING", cmd_ACE_START_DRYING, "Start dryer. [INSTANCE=] TEMP= [DURATION=240]"),
    ("ACE_STOP_DRYING", cmd_ACE_STOP_DRYING, "Stop dryer. [INSTANCE=]"),
    ("ACE_ENABLE_FEED_ASSIST", cmd_ACE_ENABLE_FEED_ASSIST, "Enable feed assist. T=<tool> or INSTANCE= INDEX="),
    ("ACE_DISABLE_FEED_ASSIST", cmd_ACE_DISABLE_FEED_ASSIST, "Disable feed assist. T=<tool> or INSTANCE= INDEX="),
    ("ACE_SET_PURGE_AMOUNT", cmd_ACE_SET_PURGE_AMOUNT, "Set purge parameters. PURGELENGTH= PURGESPEED= [INSTANCE=]"),
    ("ACE_QUERY_SLOTS", cmd_ACE_QUERY_SLOTS, "Query slots. INSTANCE= (omit to query all)"),
    ("ACE_ENABLE_ENDLESS_SPOOL", cmd_ACE_ENABLE_ENDLESS_SPOOL, "Enable endless spool"),
    ("ACE_DISABLE_ENDLESS_SPOOL", cmd_ACE_DISABLE_ENDLESS_SPOOL, "Disable endless spool"),
    ("ACE_ENDLESS_SPOOL_STATUS", cmd_ACE_ENDLESS_SPOOL_STATUS, "Query endless spool status."),
    ("ACE_ENABLE_RFID_SYNC", cmd_ACE_ENABLE_RFID_SYNC, "Enable RFID inventory sync. [INSTANCE=] optional"),
    ("ACE_DISABLE_RFID_SYNC", cmd_ACE_DISABLE_RFID_SYNC, "Disable RFID inventory sync. [INSTANCE=] optional"),
    ("ACE_DEBUG", cmd_ACE_DEBUG, "Send debug request to device. INSTANCE= METHOD= [PARAMS=]"),
    ("ACE_DEBUG_SENSORS", cmd_ACE_DEBUG_SENSORS, "Print all sensor states (toolhead, RDM, path-free)"),
    ("ACE_DEBUG_STATE", cmd_ACE_DEBUG_STATE, "Print manager and instance state information"),
    ("ACE_RESET_PERSISTENT_INVENTORY", cmd_ACE_RESET_PERSISTENT_INVENTORY, "Reset inventory to empty. [INSTANCE=] (omit for all)"),
    ("ACE_RESET_SHARED_BUS_BINDINGS", cmd_ACE_RESET_SHARED_BUS_BINDINGS,
     "Clear persisted ACE2 shared-bus bindings. [RECONNECT=1|0] [DELAY=2.0]"),
    ("ACE_CLEANUP_STALE_VARS", cmd_ACE_CLEANUP_STALE_VARS,
     "List stale ACE saved variables; CONFIRM=1 deletes them (incl. old inventories)"),
    ("ACE_RESET_ACTIVE_TOOLHEAD", cmd_ACE_RESET_ACTIVE_TOOLHEAD, "Reset feed assist on all instances, clear current and target tool, filament position to bowden"),
    ("ACE_DEBUG_SET_CURRENT_INDEX", cmd_ACE_DEBUG_SET_CURRENT_INDEX,
     "Override saved tool index. TOOL=<n> (0-based) or TOOL=-1 for no tool loaded"),
    ("ACE_DEBUG_SET_TARGET_INDEX", cmd_ACE_DEBUG_SET_TARGET_INDEX,
     "Override saved in-flight toolchange target. TOOL=<n> (0-based) or TOOL=-1 for none"),
    ("ACE_DEBUG_SET_FILAMENT_STATE", cmd_ACE_DEBUG_SET_FILAMENT_STATE,
     "Override saved filament position. STATE=bowden|splitter|toolhead|nozzle (omit STATE= to query)"),
    ("ACE_RFID_SYNC_STATUS", cmd_ACE_RFID_SYNC_STATUS, "Query RFID sync status. [INSTANCE=]"),
    ("ACE_DEBUG_INJECT_SENSOR_STATE", cmd_ACE_DEBUG_INJECT_SENSOR_STATE,
     "Inject sensor state for testing. TOOLHEAD=0/1 RDM=0/1 or RESET=1"),
    ("ACE_SET_ENDLESS_CHAIN", cmd_ACE_SET_ENDLESS_CHAIN,
     "Endless spool takeover order: TOOL=<n> NEXT=<t>,<t> (empty NEXT removes it)"),
    ("ACE_CLEAR_ENDLESS_CHAIN", cmd_ACE_CLEAR_ENDLESS_CHAIN, "Remove all endless spool chains, or one: TOOL=<n>"),
    ("ACE_GET_ENDLESS_CHAIN", cmd_ACE_GET_ENDLESS_CHAIN, "Show the endless spool chains"),
    ("ACE_COUNT_CUT", cmd_ACE_COUNT_CUT, "Count one filament cut (used by CUT_TIP)"),
    ("ACE_SET_PHASE", cmd_ACE_SET_PHASE, "Set the shown tool-change step: PHASE=heat|cut|retract|load|purge|wipe [DROP=<step>]"),
    ("ACE_RESET_STATS", cmd_ACE_RESET_STATS, "Reset usage counters [WHAT=cuts|tool_changes|purge_mm]"),
    ("ACE_SET_ENDLESS_SPOOL_MODE", cmd_ACE_SET_ENDLESS_SPOOL_MODE,
     "Set endless spool match mode. MODE=exact|material|next"),
    ("ACE_GET_ENDLESS_SPOOL_MODE", cmd_ACE_GET_ENDLESS_SPOOL_MODE, "Query current match mode"),
    ("ACE_CHANGE_TOOL", cmd_ACE_CHANGE_TOOL_WRAPPER, "Change tool or unload. TOOL=<index> or TOOL=-1"),
    ("ACE_SET_RETRACT_SPEED", cmd_ACE_SET_RETRACT_SPEED,
     "Command to update retract speed. T=<tool> or INSTANCE= INDEX=, SPEED="),
    ("ACE_SET_FEED_SPEED", cmd_ACE_SET_FEED_SPEED,
     "Command to update feed speed. T=<tool> or INSTANCE= INDEX=, SPEED="),
    ("ACE_FULL_UNLOAD", cmd_ACE_FULL_UNLOAD,
     "Full unload until slot empty. TOOL=<index> or TOOL=ALL or [no TOOL=current]"),
    ("ACE_SHOW_INSTANCE_CONFIG", cmd_ACE_SHOW_INSTANCE_CONFIG,
     "Show resolved config for ACE instance(s). [INSTANCE=<num>]"),
    ("ACE_FLUSH", cmd_ACE_FLUSH,
     "Persist any pending variable changes to disk immediately"),
    ("ACE_FIRMWARE_UPDATE", cmd_ACE_FIRMWARE_UPDATE,
     "Flash an ACE2 box. INSTANCE= FILE=ACE2_V<x.y.z>_<date>.bin (relative to the config dir); "
     "CONFIRM=1 to flash, else dry run"),
    ("ACE_TANGLE_DETECTION", cmd_ACE_TANGLE_DETECTION,
     "Toggle tangle detection live.  ENABLE=0/1 (no arg → query state)"),
    ("_ACE_TANGLE_DISABLE_AND_RESUME", cmd__ACE_TANGLE_DISABLE_AND_RESUME,
     "Internal: prompt button — disable tangle detection and resume"),
    ("ACE_SET_TOOL_MAP", cmd_ACE_SET_TOOL_MAP,
     "Map G-code tools to ACE slots for a print. MAP=0:5,1:2 [FILE=<gcode file>] [KEEP_EXISTING=1]"),
    ("ACE_CLEAR_TOOL_MAP", cmd_ACE_CLEAR_TOOL_MAP, "Clear the tool map (print tools as sliced)"),
    ("ACE_GET_TOOL_MAP", cmd_ACE_GET_TOOL_MAP, "Show the current tool map"),
]


def register_all_commands(printer):
    """Register all ACE gcode commands with Klipper."""
    gcode = printer.lookup_object("gcode")

    for cmd_name, cmd_handler, cmd_desc in list(ACE_COMMANDS) + setup_tools.make_commands(lambda: printer):
        gcode.register_command(cmd_name, safe_gcode_command(cmd_handler), desc=tr(cmd_desc))
