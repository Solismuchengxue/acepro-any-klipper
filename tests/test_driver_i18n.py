"""Driver localization contracts, without loading a printer or opening serial ports."""
import ast
import json
from pathlib import Path
import re
from string import Formatter
from unittest.mock import Mock

import pytest

from ace import ace2_ota, commands, connection_pause, i18n
from ace.manager import AceManager
from ace.runout_monitor import RunoutMonitor
from extras import temperature_ace, virtual_pins


@pytest.fixture(autouse=True)
def reset_language(monkeypatch):
    monkeypatch.setattr(i18n, "_language", "en")


def test_status_only_translates_human_output(monkeypatch):
    result = {"status": "ready", "temp": 37.5, "dryer_status": {"status": "stop"},
              "raw_fields": b"\x00\xff", "custom": "原始 {0}"}
    unit = Mock(instance_num=2)
    request = {"id": 1, "method": "get_status"}
    unit.protocol.build_get_status_request.return_value = request
    monkeypatch.setattr(commands, "ace_get_instance", lambda gcmd: unit)
    rendered = []
    for lang in ("en", "zh-CN"):
        monkeypatch.setattr(i18n, "_language", lang)
        for verbose in (0, 1):
            gcmd = Mock()
            gcmd.get_int.side_effect = {"INSTANCE": 2, "VERBOSE": verbose}.get
            unit.send_request.reset_mock()
            commands.cmd_ACE_GET_STATUS(gcmd)
            unit.send_request.assert_called_once()
            sent, callback = unit.send_request.call_args.args
            assert sent == request
            callback({"code": 0, "result": result})
            text = gcmd.respond_info.call_args.args[0]
            if verbose:
                assert ("温度" in text) == (lang == "zh-CN")
                assert "ready" in text and "原始 {0}" in text and "raw_fields" not in text
            else:
                assert text.startswith("// ")
                assert json.loads(text[3:]) == {
                    "instance": 2, "status": "ready", "temp": 37.5, "dryer_status": {"status": "stop"}}
                rendered.append(text)
            callback({"code": 1, "msg": "raw {error} 50%"})
            assert "raw {error} 50%" in gcmd.respond_info.call_args.args[0]
    assert rendered[0] == rendered[1]


@pytest.mark.parametrize("language", [None, "en", "zh-CN"])
def test_standalone_pin_help_and_errors(language):
    config = Mock()
    config.has_section.return_value = language is not None
    config.getsection.return_value.get.return_value = language
    printer = config.get_printer.return_value
    pins, gcode = Mock(), Mock()
    pins.error = ValueError
    printer.lookup_object.side_effect = {"gcode": gcode, "pins": pins, "mcu": Mock()}.__getitem__
    chip = virtual_pins.load_config(config)
    pin = chip.setup_pin("digital_out", {"pin": "test", "pullup": False, "invert": False})
    call = gcode.register_mux_command.call_args
    assert call.args[:3] == ("SET_VIRTUAL_PIN", "PIN", "test")
    assert call.kwargs["desc"] == ("设置输出引脚的值" if language == "zh-CN" else "Set the value of an output pin")
    gcmd = Mock()
    gcmd.get_float.return_value = 1.
    call.args[3](gcmd)
    assert pin.get_status(0) == {"value": 1., "type": "digital_out"}
    with pytest.raises(ValueError) as err:
        chip.setup_pin("unknown", {"pin": "unknown"})
    assert "unknown" in str(err.value)
    assert ("虚拟引脚" in str(err.value)) == (language == "zh-CN")


@pytest.mark.parametrize("language", ["en", "zh-CN"])
@pytest.mark.parametrize("count", [1, 2, 3])
def test_installed_thermal_channels_and_shutdown(tmp_path, language, count):
    """Exercise the actual driver with staged sections and simulated readings."""
    import configparser
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    cfg = tmp_path / "acepro_setting.cfg"
    template = (root / "config" / cfg.name).read_text(encoding="utf-8")
    cfg.write_bytes(template.replace("ace_count: 1", f"ace_count: {count}").encode())
    for script, args in (("ace_cfg_tool.py", ["temps", cfg, str(count), "-", "legacy"]),
                         ("localize_config.py", ["--lang", language, "--in-place", cfg])):
        subprocess.run([sys.executable, "-I", "-B", root / "tools" / script, *args], check=True)
    settings = configparser.RawConfigParser(inline_comment_prefixes=("#", ";"))
    settings.read(cfg, encoding="utf-8")
    sections = [name for name in settings if name.startswith("temperature_sensor acepro_temp_")]
    assert len(sections) == settings.getint("ace", "ace_count") == count
    config, printer, manager = Mock(), Mock(), Mock()
    config.has_section.side_effect = settings.has_section
    config.getsection.side_effect = settings.__getitem__
    config.get_printer.return_value = printer
    printer.get_start_args.return_value = {}
    printer.lookup_object.return_value = manager
    manager.instances = [Mock(_info={"temp": 22.5 + i}) for i in range(count)]
    for index, section in enumerate(sections):
        config.get_name.return_value = section
        config.getint.side_effect = lambda key, default: settings.getint(section, key, fallback=default)
        sensor = temperature_ace.TemperatureACE(config)
        sensor.setup_minmax(settings.getfloat(section, "min_temp"), settings.getfloat(section, "max_temp"))
        sensor.handle_ready()
        sensor._sample_ace_temperature(0)
        assert sensor.get_status(0)["ace_instance"] == index
        assert sensor.get_temp(0) == (22.5 + index, 0.0)
        sensor.setup_minmax(10., 70.)
        for temp in (0., 10., 70., 9.9, 70.1):
            printer.invoke_shutdown.reset_mock()
            manager.instances[index]._info["temp"] = temp
            sensor._sample_ace_temperature(1)
            if temp in (0., 10., 70.):
                printer.invoke_shutdown.assert_not_called()
                continue
            printer.invoke_shutdown.assert_called_once()
            message = printer.invoke_shutdown.call_args.args[0]
            assert str(temp) in message and ("10.0" if temp < 10 else "70.0") in message
            assert ("温度" in message) == (language == "zh-CN")
            low, high = ("低于", "高于") if language == "zh-CN" else ("below minimum", "above maximum")
            assert (low if temp < 10 else high) in message


@pytest.mark.parametrize("state", ["printing", "paused", "cancelled", ""])
def test_queued_pause_rechecks_state_and_keeps_dismiss_action(state, monkeypatch):
    for language in ("zh-CN", "en"):
        monkeypatch.setattr(i18n, "_language", language)
        manager = AceManager.__new__(AceManager)
        manager.printer, manager.gcode, manager.reactor = Mock(), Mock(), Mock()
        stats = manager.printer.lookup_object.return_value
        stats.get_status.return_value = {"state": "printing"}
        connection_pause.queue(manager, [{"instance": 0, "connected": False}])
        manager.reactor.register_callback.call_args.args[0](0)
        manager.gcode.run_script.assert_called_once_with("_ACE_CONNECTION_PAUSE")
        stats.get_status.return_value = {"state": state}
        connection_pause.run_pause(manager)
        assert manager._pending_connection_issue is None
        scripts = [call.args[0] for call in manager.gcode.run_script_from_command.call_args_list]
        if state not in {"printing", "paused"}:
            assert scripts == []
            if not state:
                expected = "未运行" if language == "zh-CN" else "not running"
                assert expected in manager.gcode.respond_info.call_args.args[0]
            continue
        assert scripts.count("PAUSE") == int(state == "printing")
        assert scripts[-2].endswith('|RESPOND TYPE=command MSG=action:prompt_end|secondary"')
        assert bool(re.search("[一-鿿]", scripts[-3])) == (language == "zh-CN")
        assert scripts[-1] == 'RESPOND TYPE=command MSG="action:prompt_show"'


@pytest.mark.parametrize("language", [None, "en", "zh-CN"])
def test_driver_language_and_command_help(language):
    config = Mock()
    config.getchoice.side_effect = lambda key, choices, default: choices[language or default]
    i18n.configure(config)
    config.getchoice.assert_called_once_with("language", {"zh-CN": "zh-CN", "en": "en"}, "en")
    for command, _, help_text in commands.ACE_COMMANDS:
        translated = i18n.tr(help_text)
        if language == "zh-CN":
            assert re.search("[一-鿿]", translated), command
            assert set(re.findall(r"[A-Z_]+=", help_text)) == set(re.findall(r"[A-Z_]+=", translated)), command
        else:
            assert translated == help_text


def test_translation_templates_and_coverage():
    for source, translation in i18n.MESSAGES.items():
        def fields(s):
            return sorted((field, spec, conv) for _, field, spec, conv in Formatter().parse(s) if field is not None)
        assert translation.strip(), source
        assert fields(source) == fields(translation), source
        assert re.findall(r"%[-.\d]*[sdf]", source) == re.findall(r"%[-.\d]*[sdf]", translation), source
    for path in Path(i18n.__file__).parent.glob("*.py"):
        for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "tr":
                if isinstance(call.args[0], ast.Constant):
                    assert call.args[0].value in i18n.MESSAGES, (path, call.lineno)


def test_missing_empty_or_invalid_translation_preserves_raw_error(monkeypatch):
    monkeypatch.setattr(i18n, "_language", "zh-CN")
    raw = '未响应 20% {T3} "port"'
    source = "Firmware: {0}"
    for broken in (None, "", "{1}"):
        monkeypatch.setitem(i18n.MESSAGES, source, broken)
        assert i18n.tr(source, raw) == "Firmware: " + raw


def test_button_actions_are_independent_of_language(monkeypatch):
    monitor = RunoutMonitor.__new__(RunoutMonitor)
    monitor._pause_for_runout = Mock()
    actions = []
    for language in ("en", "zh-CN"):
        monkeypatch.setattr(i18n, "_language", language)
        monitor.gcode = Mock()
        monitor._handle_resume_without_filament(3)
        scripts = [call[0][0] for call in monitor.gcode.run_script_from_command.call_args_list]
        assert len(scripts) == 6
        assert bool(re.search("[一-鿿]", scripts[0])) == (language == "zh-CN")
        actions.append([s.split("|")[1:] for s in scripts if "|" in s])
    assert actions[0] == actions[1] == [
        ["ACE_CHANGE_TOOL TOOL=3", 'primary"'], ["RESUME", 'secondary"'], ["CANCEL_PRINT", 'error"']
    ]


@pytest.mark.parametrize("refused", ["announce", "transfer", "commit", None])
def test_simulated_update_preserves_protocol_and_log_result(monkeypatch, refused):
    def simulate(language):
        monkeypatch.setattr(i18n, "_language", language)
        protocol = Mock()
        protocol.build_iap_upgrade_request.return_value = "announce"
        protocol.build_iap_firmware_request.return_value = "transfer"
        protocol.build_iap_finish_request.return_value = "commit"
        protocol.build_get_info_request.return_value = "verify"
        console, results, polling = [], [], []

        def send(request, reply):
            if request == refused:
                reply({"code": 4, "msg": "raw {source}"})
            else:
                reply({"code": 0, "result": {"version": "V1.1.2"}})

        image = ace2_ota.Ace2FirmwareImage(b"test", "V1.1.2", "20261213", 123)
        updater = ace2_ota.Ace2FirmwareUpdater(
            image, protocol=protocol, send=send, call_later=lambda _, callback: callback(),
            report=console.append, set_polling_suspended=polling.append, on_finished=results.append,
        )
        updater.start()
        assert polling == [True, False]
        assert len(results) == 1
        assert results[0].outcome.value == ("failed" if refused in ("announce", "transfer") else "verified")
        assert bool(re.search("[一-鿿]", console[-1])) == (language == "zh-CN")
        if refused:
            assert "raw {source}" in console[-1]
        return protocol.mock_calls, results

    assert simulate("en") == simulate("zh-CN")
