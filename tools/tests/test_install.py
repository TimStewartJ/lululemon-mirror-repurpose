import argparse
import base64
import contextlib
import hashlib
import http.client
import io
import json
import os
import pathlib
import shlex
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import time
import unittest
import unittest.mock
import zipfile

TOOLS = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))

import identify  # noqa: E402
import install  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_ext4image  # noqa: E402

SERIAL = "bebf077"
COMPATIBLE = b"qcom,msm-thermal\0".hex()


def thermal(properties=None, enabled="Y", cpus="0-3", unreadable=(), listed=True, nodes=None):
    node = {"properties": {"compatible": COMPATIBLE, **(properties or {})}, "children": {}, "listed": True}
    return {
        "schema": "mirror-thermal/1",
        "cpusPossible": cpus,
        "deviceTreeListed": listed,
        "msmThermalParameters": {"enabled": enabled},
        "deviceTreeNodes": nodes if nodes is not None else {"soc/qcom,msm-thermal": node},
        "zones": [{"name": "thermal_zone0", "type": "tsens_tz_sensor0", "temp": "41", "mode": "enabled",
                   "trips": [{"index": 0, "type": "critical", "temp": "120"}]}],
        "unreadable": list(unreadable),
    }


PROBE = {"qcom,sensor-id": "00000005", "qcom,poll-ms": "000000fa", "qcom,limit-temp": "0000003c",
         "qcom,temp-hysteresis": "0000000a", "qcom,freq-step": "00000002"}
THROTTLING = {**PROBE, "qcom,freq-control-mask": "0000000f"}
LOG = ["[    1.2] msm_thermal:msm_thermal_dev_init Registered limits", "[    1.3] tsens: probe ok"]


def verdict(section, log=LOG):
    return install.evaluate_thermal(section, log)["verdict"]


class ThermalGate(unittest.TestCase):
    def test_throttling_of_every_cpu_with_a_clean_log_passes(self):
        result = install.evaluate_thermal(thermal(THROTTLING), LOG)
        self.assertEqual(result["verdict"], install.VERIFIED, result)
        self.assertEqual(result["values"]["qcom,limit-temp"], 60)
        self.assertEqual(result["kernelLines"], [line.strip() for line in LOG])

    def test_a_chip_reset_alone_is_enough(self):
        self.assertEqual(verdict(thermal({**PROBE, "qcom,therm-reset-temp": "00000078"})), install.VERIFIED)

    def test_the_driver_must_have_what_its_probe_needs(self):
        for name in PROBE:
            with self.subTest(missing=name):
                without = {key: value for key, value in THROTTLING.items() if key != name}
                self.assertEqual(verdict(thermal({**without, "qcom,therm-reset-temp": "00000078"})), install.STOP)

    def test_over_wifi_without_the_kernel_log_it_passes(self):
        self.assertEqual(verdict(thermal(THROTTLING), None), install.VERIFIED)

    def test_a_tree_read_by_name_passes(self):
        refused = [{"path": "/proc/device-tree", "reason": "folder cannot be listed"},
                   {"path": "/proc/device-tree/soc/qcom,msm-thermal",
                    "reason": "folder cannot be listed; known properties read by name"}]
        section = thermal(THROTTLING, listed=False, unreadable=refused)
        section["deviceTreeNodes"]["soc/qcom,msm-thermal"]["listed"] = False
        result = install.evaluate_thermal(section, LOG)
        self.assertEqual(result["verdict"], install.VERIFIED, result)
        self.assertEqual(verdict(thermal(THROTTLING, listed=False)), install.VERIFIED)
        unlisted = thermal(THROTTLING)
        unlisted["deviceTreeNodes"]["soc/qcom,msm-thermal"]["listed"] = False
        self.assertEqual(verdict(unlisted), install.VERIFIED)

    def test_the_driver_being_enabled_is_enough_without_a_device_tree(self):
        # The project's unit: neither tree can be listed, and its boot log lines are long overwritten.
        refused = [{"path": "/proc/device-tree", "reason": "folder cannot be listed"},
                   {"path": "/sys/firmware/devicetree/base", "reason": "folder cannot be listed"}]
        for log in (None, [], LOG):
            with self.subTest(log=log):
                result = install.evaluate_thermal(thermal(listed=False, nodes={}, unreadable=refused), log)
                self.assertEqual(result["verdict"], install.VERIFIED, result)
        self.assertEqual(verdict(thermal(nodes={})), install.VERIFIED)
        self.assertEqual(verdict(thermal(enabled="N", listed=False, nodes={}), None), install.STOP)

    def test_polling_must_be_frequent_enough(self):
        self.assertEqual(verdict(thermal({**THROTTLING, "qcom,poll-ms": "05265c00"})), install.STOP)
        no_poll = {key: value for key, value in THROTTLING.items() if key != "qcom,poll-ms"}
        self.assertEqual(verdict(thermal(no_poll)), install.STOP)
        self.assertEqual(verdict(thermal({"qcom,therm-reset-temp": "00000078"})), install.STOP)

    def test_a_status_that_is_not_one_string_is_a_stop(self):
        self.assertEqual(verdict(thermal({**THROTTLING, "status": b"okay\0\0".hex()})), install.STOP)
        self.assertEqual(verdict(thermal({**THROTTLING, "status": b"okay\0".hex()})), install.VERIFIED)

    def test_a_mask_missing_a_cpu_is_a_stop(self):
        self.assertEqual(verdict(thermal({**THROTTLING, "qcom,freq-control-mask": "00000007"})), install.STOP)

    def test_throttling_without_a_step_is_a_stop(self):
        self.assertEqual(verdict(thermal({**THROTTLING, "qcom,freq-step": "00000000"})), install.STOP)

    def test_temperatures_that_could_never_act_are_not_credited(self):
        self.assertEqual(verdict(thermal({"qcom,therm-reset-temp": "0000ea60", "qcom,poll-ms": "000000fa"})), install.STOP)
        self.assertEqual(verdict(thermal({**THROTTLING, "qcom,limit-temp": "0000ea60"})), install.STOP)

    def test_driver_not_enabled_is_a_stop(self):
        self.assertEqual(verdict(thermal(THROTTLING, enabled="N")), install.STOP)

    def test_an_unreadable_device_tree_property_is_a_stop_and_a_zone_is_not(self):
        zone = {"path": "/sys/class/thermal/thermal_zone3/temp", "reason": "EACCES"}
        self.assertEqual(verdict(thermal(THROTTLING, unreadable=[zone])), install.VERIFIED)
        node = {"path": "/proc/device-tree/soc/qcom,msm-thermal/qcom,limit-temp", "reason": "EACCES"}
        result = install.evaluate_thermal(thermal(THROTTLING, unreadable=[node]), LOG)
        self.assertEqual(result["verdict"], install.STOP)
        self.assertIn("EACCES", " ".join(result["stops"]))

    def test_a_kernel_log_without_the_driver_passes_and_one_showing_trouble_stops(self):
        for log in (["[ 1.0] unrelated"], ["[ 1.3] tsens: probe ok"]):
            with self.subTest(log=log):
                self.assertEqual(verdict(thermal(THROTTLING), log), install.VERIFIED)
        for log in (
            LOG + ["[ 1.4] msm_thermal: could not register frequency limits"],
            LOG + ["[ 1.4] msm-thermal: Failed to get regulator"],
            LOG + ["[ 2.0] msm_thermal:interrupt_mode_init Interrupt mode init"],
        ):
            with self.subTest(log=log):
                self.assertEqual(verdict(thermal(THROTTLING), log), install.STOP)

    def test_a_kernel_line_that_may_identify_the_unit_is_left_out(self):
        log = LOG + ["[ 0.0] msm_thermal: cmdline androidboot.serialno=bebf077"]
        result = install.evaluate_thermal(thermal(THROTTLING), log)
        self.assertEqual(result["verdict"], install.VERIFIED)
        self.assertNotIn(SERIAL, repr(result))
        shown = install.evaluate_thermal(thermal(THROTTLING), LOG + ["[ 2.0] msm_thermal: peer 02:11:22:33:44:55",
                                                                     "[ 2.1] msm_thermal: id 0x021122334455"])
        self.assertNotIn("02:11:22:33:44:55", repr(shown))
        self.assertNotIn("021122334455", repr(shown))

    def test_evidence_is_judged_before_it_is_trimmed_for_the_report(self):
        long_status = thermal({**THROTTLING, "status": (b"disabled\0" + b"x" * 1023 + b"\0").hex()})
        self.assertEqual(verdict(long_status), install.STOP)
        long_name = "soc/qcom,msm-thermal" + "x" * 117
        twice = thermal(THROTTLING)
        twice["deviceTreeNodes"][long_name] = twice["deviceTreeNodes"]["soc/qcom,msm-thermal"]
        result = install.evaluate_thermal(twice, LOG)
        self.assertEqual(result["verdict"], install.STOP)
        self.assertNotIn("x" * 117, repr(result))

    def test_a_failed_property_read_counts_whatever_its_reason_says(self):
        unlisted = thermal(THROTTLING, unreadable=[
            {"path": "/proc/device-tree/soc/qcom,msm-thermal", "reason": "folder cannot be listed; known "
                                                                          "properties read by name"},
            {"path": "/proc/device-tree/soc/qcom,msm-thermal/status",
             "reason": "Permission denied; known properties read by name"}])
        unlisted["deviceTreeNodes"]["soc/qcom,msm-thermal"]["listed"] = False
        self.assertEqual(verdict(unlisted), install.STOP)

    def test_every_candidate_must_have_a_record_and_the_ledger_must_be_a_list(self):
        extra = thermal(THROTTLING)
        extra["deviceTreeNodes"]["soc/qcom,msm-thermal@1"] = None
        self.assertEqual(verdict(extra), install.STOP)
        no_ledger = thermal(THROTTLING)
        no_ledger["unreadable"] = None
        self.assertEqual(verdict(no_ledger), install.STOP)

    def test_node_names_and_values_that_may_identify_the_unit_are_not_shown(self):
        named = thermal(nodes={"soc/qcom,msm-thermal-serial-UNIT-7K4M": {"properties": {
            "compatible": COMPATIBLE, **THROTTLING}, "listed": True}})
        shown = repr(install.evaluate_thermal(named, LOG)) + repr(install.exported(named))
        self.assertNotIn("UNIT-7K4M", shown)
        self.assertEqual(verdict(named), install.STOP)
        odd = thermal({**THROTTLING, "qcom,sensor-id": "021122334455"})
        self.assertNotIn("021122334455", repr(install.exported(odd)))
        self.assertEqual(verdict(odd), install.STOP)
        dotted = install.evaluate_thermal(thermal(THROTTLING), LOG + ["[ 2.0] msm_thermal: peer 0211.2233.4455"])
        self.assertNotIn("0211.2233.4455", repr(dotted))

    def test_labelled_identifiers_in_diagnostics_are_withheld(self):
        broken = {"schema": "mirror-thermal/1", "deviceTreeNodes": ["bad"], "zones": {"x": 1}, "unreadable": "x"}
        self.assertEqual(verdict(broken), install.STOP)
        self.assertEqual(install.exported(broken)["deviceTreeNodes"], {})
        section = thermal(THROTTLING, unreadable=[{"path": "/sys/module/msm_thermal/parameters/enabled",
                                                   "reason": "serial=UNIT-7K4M"}])
        shown = repr(install.exported(section)) + repr(install.evaluate_thermal(section, LOG))
        self.assertNotIn("UNIT-7K4M", shown)
        self.assertEqual(install.evaluate_thermal({"schema": "mirror-thermal/1", "unreadable": [
            {"path": None, "reason": None}]}, LOG)["verdict"], install.STOP)

    def test_a_property_that_is_not_one_cell_is_a_stop(self):
        self.assertEqual(verdict(thermal({**THROTTLING, "qcom,limit-temp": "0000003c00000001"})), install.STOP)

    def test_the_node_must_be_the_drivers_and_the_only_one(self):
        self.assertEqual(verdict(None), install.STOP)
        self.assertEqual(verdict(thermal(THROTTLING, nodes={})), install.VERIFIED)
        no_compatible = {"soc/qcom,msm-thermal": {"properties": {"qcom,therm-reset-temp": "00000078"}}}
        self.assertEqual(verdict(thermal(nodes=no_compatible)), install.STOP)
        disabled = {"soc/qcom,msm-thermal": {"properties": {
            "compatible": COMPATIBLE, "status": b"disabled\0".hex(), "qcom,therm-reset-temp": "00000078"}}}
        self.assertEqual(verdict(thermal(nodes=disabled)), install.STOP)
        enabled = {"properties": {"compatible": COMPATIBLE, "qcom,therm-reset-temp": "00000078"}}
        two = {"soc/qcom,msm-thermal": enabled, "soc/qcom,msm-thermal@0": enabled}
        self.assertEqual(verdict(thermal(nodes=two)), install.STOP)
        shouting = {"properties": {"compatible": b"QCOM,MSM-THERMAL\0".hex(), "qcom,therm-reset-temp": "00000078"}}
        with_case = thermal(THROTTLING)
        with_case["deviceTreeNodes"]["qcom,msm-thermal@1"] = shouting
        self.assertEqual(verdict(with_case), install.STOP)

    def test_what_leaves_this_computer_is_only_what_the_gate_reads(self):
        old = thermal({**THROTTLING, "qcom,wlan-addr": "021122334455"})
        old["msmThermalParameters"]["sensor_serial"] = SERIAL
        old["unreadable"] = [{"path": "/sys/x", "reason": "peer 02:11:22:33:44:55 id 0x021122334455"}]
        shown = repr(install.exported(old)) + repr(install.evaluate_thermal(old, LOG))
        for secret in (SERIAL, "021122334455", "02:11:22:33:44:55"):
            self.assertNotIn(secret, shown)
        self.assertEqual(install.exported(old)["msmThermalParameters"], {"enabled": "Y"})

    def test_a_node_reported_wholly_unreadable_is_absent_evidence(self):
        section = thermal(listed=False, nodes={"soc/qcom,msm-thermal": {"properties": {}, "listed": False}},
                          unreadable=[{"path": "/proc/device-tree/soc/qcom,msm-thermal",
                                       "reason": "folder cannot be listed; known properties read by name"}])
        self.assertEqual(verdict(section, None), install.VERIFIED)
        section["unreadable"].append({"path": "/proc/device-tree/soc/qcom,msm-thermal/compatible",
                                      "reason": "value not valid; left out"})
        self.assertEqual(verdict(section, None), install.STOP)

    def test_absent_evidence_outside_any_node_read_is_no_stop(self):
        refused = [{"path": "/proc/device-tree/soc", "reason": "Permission denied"},
                   {"path": "/sys/devices/system/cpu/possible", "reason": "Permission denied"}]
        self.assertEqual(verdict(thermal(nodes={}, unreadable=refused, cpus=None)), install.VERIFIED)
        self.assertEqual(verdict(thermal(THROTTLING, cpus=None)), install.STOP)

    def test_a_failure_line_that_may_identify_the_unit_still_stops(self):
        result = install.evaluate_thermal(thermal(THROTTLING), LOG + [
            "[ 1.4] msm_thermal: failed to register limits for serial=UNIT-7K4M"])
        self.assertEqual(result["verdict"], install.STOP)
        self.assertNotIn("UNIT-7K4M", repr(result))

    def test_cpu_lists(self):
        self.assertEqual(install.parse_cpu_list("0-3"), {0, 1, 2, 3})
        self.assertEqual(install.parse_cpu_list("0,2-3\n"), {0, 2, 3})
        for bad in ("", "0,3-1", "0-40", "0-"):
            self.assertIsNone(install.parse_cpu_list(bad), bad)
        self.assertEqual(verdict(thermal({**THROTTLING, "qcom,freq-control-mask": "00000001"}, cpus="0,3-1")),
                         install.STOP)


class OverAdb(unittest.TestCase):
    NODE = "/proc/device-tree/soc/qcom,msm-thermal"

    def unit(self, overrides=None, listings_extra=None):
        node = self.NODE
        files = {
            "/sys/module/msm_thermal/parameters/enabled": "Y\n",
            "/sys/devices/system/cpu/possible": "0-3\n",
            "/sys/class/thermal/thermal_zone0/type": "tsens_tz_sensor0\n",
            "/sys/class/thermal/thermal_zone0/temp": "40\n",
            "/sys/class/thermal/thermal_zone0/mode": "enabled\n",
            "/sys/class/thermal/thermal_zone0/trip_point_0_temp": "120\n",
            "/sys/class/thermal/thermal_zone0/trip_point_0_type": "critical\n",
        }
        folders = {"/sys/module/msm_thermal/parameters"}
        listings = {
            "/proc/device-tree": "#address-cells\n#size-cells\nsoc\n",
            "/proc/device-tree/soc": "#address-cells\n#size-cells\nqcom,msm-thermal\nqcom,other\n",
            node: "compatible\nqcom,limit-temp\nqcom,freq-step\nqcom,freq-control-mask\nqcom,poll-ms\n"
                  "qcom,sensor-id\nqcom,temp-hysteresis\n"
                  "qcom,wlan-addr\nqcom,vdd-dig-rstr\n",
            "/sys/class/thermal": "cooling_device0\nthermal_zone0\n",
            "/sys/class/thermal/thermal_zone0": "mode\ntemp\ntrip_point_0_temp\ntrip_point_0_type\ntype\n",
            **(listings_extra or {}),
        }
        dumps = {"compatible": " ".join(COMPATIBLE[i:i + 2] for i in range(0, len(COMPATIBLE), 2)),
                 "qcom,limit-temp": "00 00 00 3c", "qcom,freq-step": "00 00 00 02",
                 "qcom,freq-control-mask": "00 00 00 0f", "qcom,poll-ms": "00 00 00 fa",
                 "qcom,sensor-id": "00 00 00 05", "qcom,temp-hysteresis": "00 00 00 0a",
                 "qcom,wlan-addr": "02 11 22 33 44 55"}
        overrides = overrides or {}
        asked = []
        ok, failed = f"{install.STATUS_MARKER}0\n", f"{install.STATUS_MARKER}1\n"

        def runner(arguments):
            self.assertEqual(arguments[:4], ["adb", "-s", SERIAL, "shell"])
            command, _, tail = arguments[4].rpartition(" 2>&1; echo ")
            self.assertEqual(tail, f"{install.STATUS_MARKER}$?")
            asked.append(command)
            if command in overrides:
                return overrides[command]
            words = shlex.split(command)
            if words[0] == "cat":
                return (0, files[words[1]] + ok, "") if words[1] in files else \
                    (0, f"{words[1]}: No such file or directory\n" + failed, "")
            if words[0] == "[":
                there = words[2] in files or words[2] in folders or words[2] in listings
                return 0, ok if there else failed, ""
            if words[0] == "ls":
                self.assertTrue(words[1].endswith("/"), "a folder is listed with a trailing slash")
                return 0, listings[words[1].rstrip("/")] + ok, ""
            if words[:3] == ["od", "-An", "-tx1"]:
                return 0, " " + dumps[words[3].rsplit("/", 1)[1]] + "\n" + ok, ""
            if words == ["dmesg"]:
                return 0, "\n".join(LOG) + "\n" + ok, ""
            self.fail(f"unexpected command {command}")

        return identify.Tools("adb", "fastboot", runner), asked

    def test_reads_the_same_shape_mirror_home_reports(self):
        tools, asked = self.unit()
        read, log = install.read_thermal_over_adb(tools, SERIAL)
        node = read["deviceTreeNodes"]["soc/qcom,msm-thermal"]
        self.assertEqual(node["properties"]["qcom,limit-temp"], "0000003c")
        self.assertEqual(install.strings(node["properties"]["compatible"]), ["qcom,msm-thermal"])
        self.assertNotIn("qcom,wlan-addr", node["properties"])
        self.assertNotIn("021122334455", repr(read))
        self.assertTrue(node["listed"])
        self.assertTrue(read["deviceTreeListed"])
        self.assertEqual(read["msmThermalParameters"], {"enabled": "Y"})
        self.assertEqual([zone["name"] for zone in read["zones"]], ["thermal_zone0"])
        self.assertEqual(read["zones"][0]["trips"], [{"index": 0, "type": "critical", "temp": "120"}])
        self.assertEqual(read["unreadable"], [])
        self.assertFalse(any(command.startswith(("echo", "rm", "setprop", "reboot")) for command in asked))
        self.assertEqual(install.evaluate_thermal(read, log)["verdict"], install.VERIFIED)

    def test_a_failure_adb_does_not_report_is_still_caught(self):
        tools, _ = self.unit({"ls /proc/device-tree/": (0, f"ls: {SERIAL}: Input/output error\n"
                                                          f"{install.STATUS_MARKER}1\n", "")})
        read, log = install.read_thermal_over_adb(tools, SERIAL)
        self.assertFalse(read["deviceTreeListed"])
        self.assertNotIn(SERIAL, repr(read))
        self.assertIn("<unit>", read["unreadable"][0]["reason"])
        self.assertIn("could not be listed", " ".join(install.evaluate_thermal(read, log)["notes"]))

    def test_a_command_without_its_status_counts_as_failed(self):
        tools, _ = self.unit({"cat /sys/module/msm_thermal/parameters/enabled": (0, "Y\n", "")})
        read, log = install.read_thermal_over_adb(tools, SERIAL)
        self.assertEqual(read["msmThermalParameters"], {})
        self.assertEqual(install.evaluate_thermal(read, log)["verdict"], install.STOP)

    def test_a_trip_point_that_cannot_be_read_is_recorded(self):
        path = "/sys/class/thermal/thermal_zone0/trip_point_0_temp"
        tools, _ = self.unit({f"cat {path}": (0, f"cat: {path}: Permission denied 02:11:22:33:44:55\n"
                                                 f"{install.STATUS_MARKER}1\n", "")})
        read, _ = install.read_thermal_over_adb(tools, SERIAL)
        self.assertEqual(read["zones"][0]["trips"][0]["temp"], None)
        self.assertIn(path, [entry["path"] for entry in read["unreadable"]])
        self.assertNotIn("02:11:22:33:44:55", repr(read))

    def test_names_that_are_not_plain_are_never_put_in_a_command(self):
        tools, asked = self.unit(listings_extra={"/proc/device-tree/soc": "qcom,msm-thermal'; reboot; '\n"
                                                                          "qcom,msm-thermal\n"})
        read, _ = install.read_thermal_over_adb(tools, SERIAL)
        self.assertFalse(any("reboot" in command for command in asked))
        self.assertIn("/proc/device-tree/soc", [entry["path"] for entry in read["unreadable"]])

    def test_each_listed_line_is_one_name(self):
        tools, _ = self.unit(listings_extra={"/proc/device-tree/soc": "qcom,msm-thermal\nqcom,msm-thermal \n"})
        read, log = install.read_thermal_over_adb(tools, SERIAL)
        self.assertEqual(install.evaluate_thermal(read, log)["verdict"], install.STOP)
        tools, _ = self.unit(listings_extra={"/proc/device-tree/soc": "qcom,msm-thermal\r\nqcom,other\r\n"})
        read, log = install.read_thermal_over_adb(tools, SERIAL)
        self.assertEqual(install.evaluate_thermal(read, log)["verdict"], install.VERIFIED)
        tools, asked = self.unit(listings_extra={"/proc/device-tree/soc": "qcom,msm-thermal\n"
                                                                          "qcom,msm-thermal alternate\n"})
        read, log = install.read_thermal_over_adb(tools, SERIAL)
        self.assertIn("/proc/device-tree/soc", [entry["path"] for entry in read["unreadable"]])
        self.assertEqual(install.evaluate_thermal(read, log)["verdict"], install.STOP)

    def test_address_shaped_names_are_never_shown(self):
        tools, _ = self.unit(listings_extra={"/proc/device-tree/soc": "qcom,msm-thermal\n"
                                                                      "qcom,msm-thermal@0211.2233.4455\n"})
        read, log = install.read_thermal_over_adb(tools, SERIAL)
        result = install.evaluate_thermal(read, log)
        self.assertEqual(result["verdict"], install.STOP)
        self.assertNotIn("0211.2233.4455", repr(result) + repr(install.exported(read)))
        mac_compatible = thermal({**THROTTLING, "compatible": b"qcom,msm-thermal\0peer.0211.2233.4455\0".hex()})
        self.assertNotIn(b"0211.2233.4455".hex(), repr(install.exported(mac_compatible)))
        for text in ("qcom,msm-thermal_0211.2233.4455", "x_02:11:22:33:44:55", "id_0x021122334455"):
            self.assertNotEqual(install.redact(text), text, text)
        underscore = thermal(nodes={"soc/qcom,msm-thermal_0211.2233.4455": {"properties": {
            "compatible": COMPATIBLE, **THROTTLING}, "listed": True}})
        self.assertEqual(verdict(underscore), install.STOP)
        self.assertNotIn("0211.2233.4455", repr(install.exported(underscore)))
        numbers = thermal({**THROTTLING, "compatible": 7, "qcom,poll-ms": 250})
        self.assertEqual(verdict(numbers), install.STOP)
        install.exported(numbers)

    def test_a_kernel_log_that_cannot_be_read_is_absent_evidence_and_not_repeated(self):
        for answer in ((0, "[ 0.0] androidboot.serialno=UNIT-7K4M\n", ""),
                       (0, f"dmesg: klogctl: Permission denied\n{install.STATUS_MARKER}1\n", "")):
            with self.subTest(answer=answer):
                tools, _ = self.unit({"dmesg": answer})
                read, log = install.read_thermal_over_adb(tools, SERIAL)
                self.assertIsNone(log)
                self.assertNotIn("UNIT-7K4M", repr(read))
                self.assertEqual(install.evaluate_thermal(read, log)["verdict"], install.VERIFIED)

    def test_a_node_that_cannot_be_read_at_all_is_absent_evidence(self):
        denied = (0, f"ls: {self.NODE}/: Permission denied\n{install.STATUS_MARKER}1\n", "")
        overrides = {f"ls {self.NODE}/": denied}
        for entry in install.KNOWN_PROPERTIES:
            overrides[f"[ -e {shlex.quote(self.NODE + '/' + entry)} ]"] = (0, f"{install.STATUS_MARKER}1\n", "")
        tools, _ = self.unit(overrides)
        read, log = install.read_thermal_over_adb(tools, SERIAL)
        self.assertEqual(read["deviceTreeNodes"], {})
        self.assertEqual(install.evaluate_thermal(read, log)["verdict"], install.VERIFIED)

    def test_od_output_that_is_not_byte_pairs_is_refused(self):
        for dump in (" 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00\n*\n", " 0 0000078\n"):
            with self.subTest(dump=dump):
                tools, _ = self.unit({f"od -An -tx1 {self.NODE}/qcom,limit-temp":
                                      (0, dump + f"{install.STATUS_MARKER}0\n", "")})
                read, _ = install.read_thermal_over_adb(tools, SERIAL)
                self.assertNotIn("qcom,limit-temp", read["deviceTreeNodes"]["soc/qcom,msm-thermal"]["properties"])
                self.assertIn(f"{self.NODE}/qcom,limit-temp", [e["path"] for e in read["unreadable"]])

    def test_a_missing_probe_input_does_not_blame_poll_ms(self):
        without = {key: value for key, value in THROTTLING.items() if key != "qcom,sensor-id"}
        stops = install.evaluate_thermal(thermal(without), LOG)["stops"]
        self.assertTrue(any("qcom,sensor-id" in stop for stop in stops), stops)
        self.assertFalse(any("poll-ms is" in stop for stop in stops), stops)
        slow = install.evaluate_thermal(thermal({**THROTTLING, "qcom,poll-ms": "00002710"}), LOG)["stops"]
        self.assertTrue(any("poll-ms is 10000" in stop for stop in slow), slow)


BLOCK = 4096
# 1 GiB, as CAF's bootloader sends it (hex without 0x), and the file system userdata.sh makes for it.
USERDATA_PARTITION = 1 << 30
USERDATA_BLOCKS = (USERDATA_PARTITION - install.CRYPT_FOOTER) // BLOCK


def superblock(blocks, magic=install.EXT4_MAGIC, inodes_per_group=16, blocks_per_group=8 * BLOCK, inodes=None):
    """An ext4 superblock with 4096-byte blocks and a geometry a kernel would mount."""
    groups = -(-blocks // blocks_per_group) if blocks_per_group else 0
    block = bytearray(1024)
    for offset, value in ((0x00, groups * inodes_per_group if inodes is None else inodes), (0x04, blocks),
                          (0x18, 2), (0x20, blocks_per_group), (0x28, inodes_per_group), (0x4C, 1)):
        struct.pack_into("<I", block, offset, value)
    struct.pack_into("<H", block, 0x38, magic)
    struct.pack_into("<H", block, 0x58, 256)
    return bytes(block)


def sparse(blocks, file_system_blocks=None, magic=install.EXT4_MAGIC, header_blocks=None, cut=0, extra=b"",
           tail=None, first=None, crc=False, checksum=0):
    """A sparse ext4 image of ``blocks`` blocks; ``tail`` is the first block after a smaller file system."""
    file_system_blocks = blocks if file_system_blocks is None else file_system_blocks
    first = bytes(1024) + superblock(file_system_blocks, magic) if first is None else first
    chunks = [struct.pack("<HHII", install.CHUNK_RAW, 0, 1, 12 + BLOCK) + first + bytes(BLOCK - len(first)),
              struct.pack("<HHII", install.CHUNK_FILL, 0, 2, 16) + b"\xff\0\0\0"]
    if crc:
        chunks.append(struct.pack("<HHII", install.CHUNK_CRC32, 0, 0, 16) + bytes(4))
    if tail is None:
        chunks.append(struct.pack("<HHII", install.CHUNK_DONT_CARE, 0, blocks - 3, 12))
    else:
        chunks += [struct.pack("<HHII", install.CHUNK_DONT_CARE, 0, file_system_blocks - 3, 12),
                   struct.pack("<HHII", install.CHUNK_RAW, 0, 1, 12 + BLOCK) + tail + bytes(BLOCK - len(tail)),
                   struct.pack("<HHII", install.CHUNK_DONT_CARE, 0, blocks - file_system_blocks - 1, 12)]
    header = struct.pack("<IHHHHIIII", install.SPARSE_MAGIC, 1, 0, 28, 12, BLOCK,
                         blocks if header_blocks is None else header_blocks, len(chunks), checksum)
    image = header + b"".join(chunks) + extra
    return image[:len(image) - cut]


def encode_sparse(raw, block_size):
    """``raw`` as a sparse image of one chunk per block: a fill chunk where the block repeats one word."""
    chunks = []
    for offset in range(0, len(raw), block_size):
        data = raw[offset:offset + block_size]
        if data == data[:4] * (block_size // 4):
            chunks.append(struct.pack("<HHII", install.CHUNK_FILL, 0, 1, 16) + data[:4])
        else:
            chunks.append(struct.pack("<HHII", install.CHUNK_RAW, 0, 1, 12 + block_size) + data)
    header = struct.pack("<IHHHHIIII", install.SPARSE_MAGIC, 1, 0, 28, 12, block_size, len(raw) // block_size,
                         len(chunks), 0)
    return header + b"".join(chunks)


KERNEL = "3.10.49-perf-gtest"
VERMAGIC = f"{KERNEL} SMP preempt mod_unload modversions aarch64"
WLAN_TARGET = "/system/lib/modules/pronto/pronto_wlan.ko"


def module(vermagic=VERMAGIC, elf_class=2, modinfo=1, vermagics=1, machine=None, kind=1, terminated=True) -> bytes:
    """A little-endian ELF kernel module as a kernel build leaves it: ``modinfo`` .modinfo sections, each
    with ``vermagics`` vermagic strings (the last one without its NUL unless ``terminated``)."""
    info = b"license=GPL v2\0name=wlan\0" + f"vermagic={vermagic}\0".encode() * vermagics
    info = info if terminated else info[:-1]
    names = b"\0.shstrtab\0.modinfo\0"
    header, entry = (64, "<IIQQQQIIQQ") if elf_class == 2 else (52, "<10I")
    headers_at = header + len(info) + len(names)
    sections = [(0, 0, 0, 0), (1, 3, header + len(info), len(names))] + [(11, 1, header, len(info))] * modinfo
    table = b"".join(struct.pack(entry, name, section, 0, 0, offset, size, 0, 0, 1, 0)
                     for name, section, offset, size in sections)
    layout = "<HHIQQQIHHHHHH" if elf_class == 2 else "<HHIIIIIHHHHHH"
    machine = (183 if elf_class == 2 else 40) if machine is None else machine
    elf = b"\x7fELF" + bytes([elf_class, 1, 1]) + bytes(9) + struct.pack(
        layout, kind, machine, 1, 0, 0, headers_at, 0, header, 0, 0, struct.calcsize(entry), len(sections), 1)
    return elf + info + names + table


def system_image(content=None, target=WLAN_TARGET, blocks=32, file_system_blocks=None, tail=None) -> bytes:
    """A sparse system.img as make_ext4fs lays it out: /lib/modules/pronto/pronto_wlan.ko holding ``content``,
    and /lib/modules/wlan.ko a link to ``target`` (none if None); ``tail`` is the first block after a file
    system of ``file_system_blocks`` blocks."""
    file_system_blocks = blocks if file_system_blocks is None else file_system_blocks
    image = test_ext4image.Builder(blocks=file_system_blocks)
    image.directory(2, 2, 2, [("build.prop", 12), ("lib", 13), ("lost+found", 11)])
    image.directory(11, 11, 2, [], mode=0o40700)
    image.file(12, test_ext4image.PROPERTIES)
    image.directory(13, 13, 2, [("modules", 14)])
    image.directory(14, 14, 13, [("pronto", 15)] + ([("wlan.ko", 17)] if target is not None else []))
    image.directory(15, 15, 14, [("pronto_wlan.ko", 16)])
    image.file(16, module() if content is None else content)
    if target is not None:
        first, _ = image.allocate(target.encode())
        image.inode(17, 0o120777, len(target), struct.pack("<I", first), flags=0, sectors=8)
    raw = image.image()
    if file_system_blocks < blocks:
        raw += (tail or b"").ljust(BLOCK, b"\0") + bytes((blocks - file_system_blocks - 1) * BLOCK)
    return encode_sparse(raw, BLOCK)


SYSTEM = system_image()
USERDATA = sparse(USERDATA_BLOCKS)
VERITY = struct.pack("<II", install.VERITY_MAGIC, 0)
PROFILE = {"schema": "mirror-board-profile/1", "id": "msm8916-gtest", "title": "test", "evidence": "observed",
           "sources": ["test"], "board": {"labels": [], "soc": "test"},
           "match": {"kernelRelease": KERNEL, "platform": "msm8916", "moduleMachine": "aarch64"}, "mirrorOsVersions": [],
           "install": {"acceptedOn": "2026-12-15", "firstFlash": "2026-12-11", "recipe": "0123456789abcdef" * 2 + "01234567",
                       "evidence": ["test"], "notProven": ["audio"], "knownIssues": ["dim backlight"]}, "notes": ""}
REAL_BOARD_PROFILES = install.board_profiles
REAL_DEFAULT_JOURNAL = install.default_journal
REAL_JOURNAL_UNIT = install.journal_unit
SEEN = {"kernelRelease": KERNEL, "platform": "msm8916"}


def use_profiles(test: unittest.TestCase, *profiles: dict) -> None:
    patcher = unittest.mock.patch.object(install, "board_profiles", return_value=list(profiles))
    patcher.start()
    test.addCleanup(patcher.stop)


def seen_in_journal(journal: pathlib.Path, finished=True, **seen) -> None:
    """Adds a reading of the unit in Android to its journal, as `plan` keeps it: by default the test
    kernel on msm8916; not ``finished``, only that it began."""
    lines = [{"at": "2026-11-29T17:00:00+00:00", "event": install.UNIT_READING}]
    if finished:
        lines.append({"at": "2026-11-29T17:00:01+00:00", "event": install.UNIT_SEEN, **SEEN, **seen})
    with journal.open("a", encoding="utf-8") as stream:
        stream.write("".join(json.dumps(line) + "\n" for line in lines))


class Plan(unittest.TestCase):
    def setUp(self):
        use_profiles(self, PROFILE)
        self.journals = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.journals)
        patcher = unittest.mock.patch.object(install, "default_journal",
                                             lambda serial: self.journals / f"flash-{serial}.jsonl")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.journal = install.default_journal(SERIAL)
        seen_in_journal(self.journal)

    def folder(self, files, hashes=True):
        directory = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory)
        for name, data in files.items():
            (directory / name).write_bytes(data)
            if hashes and name.endswith(".img"):
                (directory / f"{name}.sha256").write_text(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
        return directory

    def unit(self, sizes=None, version=install.FASTBOOT_VERSION, adb="", fastboot=f"{SERIAL}\tfastboot\n",
             kernel=(0, f"{KERNEL}\r\n"), platform=(0, "msm8916\r\n")):
        sizes = {"system": "0x0000000000040000", "userdata": f"{USERDATA_PARTITION:x}"} if sizes is None else sizes
        asked = []

        def runner(arguments):
            asked.append(arguments)
            tool, *rest = arguments
            if tool == "adb":
                if rest == ["-s", SERIAL, "shell", "uname", "-r"]:
                    return kernel[0], kernel[1], ""
                if rest == ["-s", SERIAL, "shell", "getprop", "ro.board.platform"]:
                    return platform[0], platform[1], ""
                self.assertEqual(rest, ["devices"])
                return 0, "List of devices attached\n" + adb, ""
            self.assertTrue(tool.endswith(("fastboot", "fastboot.exe")), tool)
            if rest == ["--version"]:
                return 0, f"fastboot version {version}\nInstalled as /opt/platform-tools/fastboot\n", ""
            if rest == ["devices"]:
                return 0, fastboot, ""
            self.assertEqual(rest[:3], ["-s", SERIAL, "getvar"])
            self.assertEqual(len(rest), 4)
            partition = rest[3].removeprefix("partition-size:")
            if partition not in sizes:
                return 1, "", f"getvar:{rest[3]} FAILED (remote: 'GetVar Variable Not found')\nFinished.\n"
            return 0, "", f"{rest[3]}: {sizes[partition]}\nFinished. Total time: 0.001s\n"

        return identify.Tools("adb", "fastboot", runner), asked

    def plan(self, files=None, first_flash=None, **unit):
        tools, asked = self.unit(**unit)
        folder = self.folder({"system.img": SYSTEM, "userdata.img": USERDATA} if files is None else files)
        result = install.make_plan(tools, folder, None, first_flash)
        for arguments in asked:
            # Nothing but questions reaches the unit.
            self.assertTrue(arguments[1:] in (["devices"], ["--version"], ["-s", SERIAL, "shell", "uname", "-r"],
                                              ["-s", SERIAL, "shell", "getprop", "ro.board.platform"])
                            or arguments[3] == "getvar", arguments)
        return result

    def test_ready_lists_only_system_then_userdata(self):
        result = self.plan()
        self.assertEqual(result["verdict"], install.READY, result)
        self.assertEqual(result["writes"], [["fastboot", "-s", "<serial>", "flash", "system", "system.img"],
                                            ["fastboot", "-s", "<serial>", "flash", "userdata", "userdata.img"]])
        self.assertEqual(result["images"]["system"]["unpackedBytes"], 32 * BLOCK)
        self.assertEqual(result["images"]["system"]["sha256"], hashlib.sha256(SYSTEM).hexdigest())
        self.assertEqual(result["partitionBytes"], {"system": 0x40000, "userdata": USERDATA_PARTITION})
        self.assertNotIn(SERIAL, json.dumps(result))
        self.assertEqual(install.EXIT_CODES[result["verdict"]], 0)

    def test_no_other_partition_or_image_can_be_written(self):
        for partition in ("boot", "aboot", "recovery", "modem", "System", "system ", ""):
            with self.subTest(partition=partition), self.assertRaises(ValueError):
                install.flash_arguments(SERIAL, partition, f"{partition}.img")
        for image in ("boot.img", "system.img", "../userdata.img", "userdata.img.sha256"):
            with self.subTest(image=image), self.assertRaises(ValueError):
                install.flash_arguments(SERIAL, "userdata", image)
        self.assertEqual(install.flash_arguments(SERIAL, "system", "system.img"),
                         ["-s", SERIAL, "flash", "system", "system.img"])

    def test_another_fastboot_is_a_stop(self):
        result = self.plan(version="34.0.5-10900879")
        self.assertEqual(result["verdict"], install.STOP)
        self.assertEqual(result["writes"], [])

    def test_anything_else_in_the_folder_is_a_stop(self):
        result = self.plan({"system.img": SYSTEM, "userdata.img": USERDATA, "boot.img": b"ANDROID!"})
        self.assertEqual(result["verdict"], install.STOP)
        self.assertIn("boot.img", result["stops"][0])

    def test_each_image_must_match_its_hash(self):
        tools, _ = self.unit()
        folder = self.folder({"system.img": SYSTEM, "userdata.img": USERDATA})
        for text in (f"{'0' * 64}  system.img\n", f"{hashlib.sha256(SYSTEM).hexdigest()}  other.img\n",
                     f"{hashlib.sha256(SYSTEM).hexdigest()}  system.img\n{'0' * 64}  system.img\n"):
            with self.subTest(text=text):
                (folder / "system.img.sha256").write_text(text)
                self.assertEqual(install.make_plan(tools, folder, None)["verdict"], install.STOP)
        (folder / "system.img.sha256").unlink()
        self.assertEqual(install.make_plan(tools, folder, None)["verdict"], install.STOP)

    def test_only_whole_ext4_images_are_read(self):
        bad = {"an Android boot image": b"ANDROID!" + bytes(4096),
               "a cut-off sparse image": sparse(32, cut=2),
               "a sparse image with bytes after its last chunk": sparse(32, extra=b"\0"),
               "a header that disagrees with its chunks": sparse(32, header_blocks=33),
               "a file system other than ext4": sparse(32, magic=0x1234)}
        folder = self.folder({}, hashes=False)
        for what, data in bad.items():
            with self.subTest(what):
                (folder / "x.img").write_bytes(data)
                with self.assertRaises(ValueError):
                    install.image_layout(folder / "x.img")
        result = self.plan({"system.img": sparse(32, file_system_blocks=40), "userdata.img": USERDATA})
        self.assertEqual(result["verdict"], install.STOP)
        raw = bytes(1024) + superblock(4) + bytes(4 * BLOCK - 2048)
        (folder / "raw.img").write_bytes(raw)
        self.assertEqual(install.image_layout(folder / "raw.img"),
                         {"format": "raw", "unpackedBytes": 4 * BLOCK, "fileSystemBytes": 4 * BLOCK,
                          "afterFileSystem": None})

    def test_only_dm_verity_may_follow_the_system_file_system(self):
        result = self.plan({"system.img": system_image(file_system_blocks=30, tail=VERITY), "userdata.img": USERDATA})
        self.assertEqual(result["verdict"], install.READY, result)
        self.assertEqual(result["images"]["system"]["afterFileSystem"], "verity")
        self.assertTrue(any(f"{2 * BLOCK} bytes of dm-verity" in note for note in result["notes"]), result)
        for tail in (b"ANDROID!", None):
            with self.subTest(tail=tail):
                image = system_image(file_system_blocks=30, tail=tail)
                result = self.plan({"system.img": image, "userdata.img": USERDATA})
                self.assertEqual(result["verdict"], install.STOP, result)
        result = self.plan({"system.img": SYSTEM,
                            "userdata.img": sparse(USERDATA_BLOCKS + 2, USERDATA_BLOCKS, tail=VERITY)})
        self.assertEqual(result["verdict"], install.STOP)
        self.assertIn("userdata.sh never writes", result["stops"][0])

    def test_system_must_fit_its_partition(self):
        result = self.plan(sizes={"system": "0x1f000", "userdata": f"{USERDATA_PARTITION:x}"})
        self.assertEqual(result["verdict"], install.STOP)
        self.assertIn("system partition", result["stops"][0])

    def test_userdata_is_built_for_this_partition_with_the_footer_left_free(self):
        result = self.plan(sizes={"system": "0x40000", "userdata": f"{2 * USERDATA_PARTITION:#x}"})
        self.assertEqual(result["verdict"], install.STOP)
        self.assertIn("another partition", result["stops"][0])
        whole = self.plan({"system.img": SYSTEM, "userdata.img": sparse(USERDATA_PARTITION // BLOCK)})
        self.assertEqual(whole["verdict"], install.STOP)

    def test_without_userdata_it_gives_the_size_to_build_it_in_hex(self):
        result = self.plan({"system.img": SYSTEM})
        self.assertEqual(result["verdict"], install.INCOMPLETE)
        self.assertEqual(result["writes"], [])
        command = result["userdataCommand"]
        self.assertIn(" userdata --host BUILD_HOST --images ", command)
        self.assertTrue(command.endswith(" --size 0x40000000"), command)
        self.assertIn(result["folder"], command)

    def test_without_the_unit_in_fastboot_only_the_images_are_checked(self):
        for unit in ({"fastboot": ""}, {"fastboot": "", "adb": f"{SERIAL}\tdevice\n"}):
            with self.subTest(unit=unit):
                result = self.plan(**unit)
                self.assertEqual(result["verdict"], install.INCOMPLETE, result)
                self.assertEqual(result["writes"], [])
                self.assertEqual(set(result["images"]), {"system", "userdata"})

    def test_a_size_the_bootloader_does_not_give_is_a_stop(self):
        result = self.plan(sizes={"system": "0x40000"})
        self.assertEqual(result["verdict"], install.STOP)
        self.assertEqual(result["writes"], [])

    def test_only_one_whole_size_line_is_read(self):
        for answer in ("\n40000", "0x40000\npartition-size:system: 0x80000", "0x40000 0x80000"):
            with self.subTest(answer=answer):
                result = self.plan(sizes={"system": answer, "userdata": f"{USERDATA_PARTITION:x}"})
                self.assertEqual(result["verdict"], install.STOP, result)

    def test_superblocks_no_kernel_would_mount_are_refused(self):
        bad = {"no inodes": superblock(32, inodes_per_group=0, inodes=0),
               "no blocks per group": superblock(32, blocks_per_group=0),
               "inodes that do not add up": superblock(32, inodes=17)}
        for what, block in bad.items():
            with self.subTest(what):
                result = self.plan({"system.img": sparse(32, first=bytes(1024) + block), "userdata.img": USERDATA})
                self.assertEqual(result["verdict"], install.STOP, result)
                self.assertIn("not consistent", result["stops"][0])
        sixty_four = bytearray(superblock(32))
        struct.pack_into("<I", sixty_four, 0x60, 0x80)
        result = self.plan({"system.img": sparse(32, first=bytes(1024) + bytes(sixty_four)), "userdata.img": USERDATA})
        self.assertIn("64-bit", result["stops"][0])

    def test_sparse_checksums_are_refused_not_skipped(self):
        for image in (sparse(32, crc=True), sparse(32, checksum=0x1B3463E3)):
            result = self.plan({"system.img": image, "userdata.img": USERDATA})
            self.assertEqual(result["verdict"], install.STOP, result)
            self.assertIn("checksum", result["stops"][0])

    def test_a_superblock_across_chunks_and_fills_is_read(self):
        raw = bytes(1024) + superblock(4) + bytes(4 * BLOCK - 2048)
        folder = self.folder({}, hashes=False)
        (folder / "small-blocks.img").write_bytes(encode_sparse(raw, 512))
        self.assertEqual(install.image_layout(folder / "small-blocks.img"),
                         {"format": "sparse", "unpackedBytes": 4 * BLOCK, "fileSystemBytes": 4 * BLOCK,
                          "afterFileSystem": None})

    def test_the_writes_name_the_fastboot_whose_version_was_checked(self):
        tools, _ = self.unit()
        tools.fastboot_path = r"C:\Program Files\platform-tools\fastboot.exe"
        folder = self.folder({"system.img": SYSTEM, "userdata.img": USERDATA})
        result = install.make_plan(tools, folder, None)
        self.assertEqual(result["verdict"], install.READY, result)
        self.assertEqual(result["writes"][0], [tools.fastboot_path, "-s", "<serial>", "flash", "system", "system.img"])
        self.assertTrue(pathlib.Path(install.absolute_tool(r"platform-tools\fastboot.exe")).is_absolute())

    def test_the_writes_are_rendered_for_the_shell_they_are_run_in(self):
        write = ["/opt/platform tools/fastboot", "-s", "<serial>", "flash", "system", "system.img"]
        self.assertEqual(shlex.split(install.render(write, "posix")),
                         ["/opt/platform tools/fastboot", "-s", "$SERIAL", "flash", "system", "system.img"])
        rendered = install.render([r"C:\Program Files\it's\fastboot.exe", *write[1:]], "powershell")
        self.assertEqual(rendered, "& 'C:\\Program Files\\it''s\\fastboot.exe' -s $serial flash system system.img")
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        if not powershell:
            self.skipTest("no PowerShell to parse the command with")
        # PowerShell parses the line and compares what it would run with the path given (exit 0 when equal).
        script = ("$e = $null; $t = $null; $a = [System.Management.Automation.Language.Parser]::ParseInput("
                  "$env:RENDERED, [ref]$t, [ref]$e); if ($e.Count) { exit 3 }; "
                  "$c = $a.EndBlock.Statements[0].PipelineElements[0]; $x = $c.CommandElements; "
                  "if ($c.InvocationOperator -ne 'Ampersand' -or $x.Count -ne 6 -or $x[0].Value -cne $env:EXPECTED "
                  "-or (($x[1..5] | ForEach-Object { $_.Extent.Text }) -join ' ') -cne "
                  "'-s $serial flash system system.img') { exit 4 }")
        for path in (r"C:\Program Files\it's\fastboot.exe", "C:\\Users\\O\u2019Brien \u2018x\u201b\\fastboot.exe"):
            with self.subTest(path=path):
                rendered = install.render([path, *write[1:]], "powershell")
                parsed = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script], text=True,
                                        capture_output=True, env={**os.environ, "RENDERED": rendered, "EXPECTED": path},
                                        timeout=60)
                self.assertEqual(parsed.returncode, 0, parsed.stderr)

    def test_a_folder_that_changes_before_ready_is_a_stop(self):
        tools, _ = self.unit()
        folder = self.folder({"system.img": SYSTEM, "userdata.img": USERDATA})
        answer = tools.runner

        def runner(arguments):
            if arguments[3:4] == ["getvar"]:
                (folder / "boot.img").write_bytes(b"ANDROID!")
            return answer(arguments)

        tools.runner = runner
        result = install.make_plan(tools, folder, None)
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("changed", result["stops"][0])
        self.assertEqual(result["writes"], [])

    def test_two_units_are_refused_without_naming_them(self):
        tools, _ = self.unit(fastboot=f"{SERIAL}\tfastboot\nother42\tfastboot\n")
        with self.assertRaises(RuntimeError) as raised:
            install.make_plan(tools, self.folder({"system.img": SYSTEM}), None)
        self.assertNotIn(SERIAL, str(raised.exception))
        self.assertNotIn("other42", str(raised.exception))

    def test_a_hash_file_that_is_not_one_line_is_not_read_whole(self):
        result = self.plan({"system.img": SYSTEM, "userdata.img": USERDATA,
                            "system.img.sha256": hashlib.sha256(SYSTEM).hexdigest().encode() + b"  system.img"
                            + b" " * 2000 + b"\n"})
        self.assertEqual(result["verdict"], install.STOP, result)

    def test_an_image_that_changes_while_it_is_checked_is_refused(self):
        folder = self.folder({"system.img": SYSTEM})
        original = install.read_layout

        def changing(stream, size):
            with (folder / "system.img").open("ab") as image:
                image.write(b"\0")
            return original(stream, size)

        install.read_layout = changing
        self.addCleanup(setattr, install, "read_layout", original)
        with self.assertRaises(ValueError) as raised:
            install.check_image(folder / "system.img", folder / "system.img.sha256")
        self.assertIn("changed", str(raised.exception))

    def test_the_image_is_made_for_the_kernel_its_wifi_module_names(self):
        result = self.plan()
        self.assertEqual(result["verdict"], install.READY, result)
        self.assertEqual(result["profile"], {"id": "msm8916-gtest", "kernelRelease": KERNEL, "platform": "msm8916",
                                             "evidence": "observed", "installable": True, "firstFlash": False})
        self.assertIn("recipe commit 0123456789ab was accepted for profile msm8916-gtest on 2026-12-15", result["notes"][1])
        self.assertIn("Not yet shown on such a unit: audio. Known issues: dim backlight.", result["notes"][1])
        system = result["images"]["system"]
        self.assertEqual((system["kernelRelease"], system["vermagic"], system["module"], system["moduleMachine"]),
                         (KERNEL, VERMAGIC, "/system/lib/modules/pronto/pronto_wlan.ko", "aarch64"))
        for what, image in {"a relative link": system_image(target="pronto/pronto_wlan.ko"),
                            "a link back up and down": system_image(target="../modules/./pronto/pronto_wlan.ko"),
                            "doubled slashes": system_image(target="//system//lib/modules/pronto//pronto_wlan.ko")
                            }.items():
            with self.subTest(what):
                result = self.plan({"system.img": image, "userdata.img": USERDATA})
                self.assertEqual(result["verdict"], install.READY, result)
                self.assertEqual(result["images"]["system"]["kernelRelease"], KERNEL)

    def test_the_module_must_be_built_for_the_machine_the_profile_loads(self):
        arm = system_image(module(elf_class=1))
        result = self.plan({"system.img": arm, "userdata.img": USERDATA})
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("built for arm, but profile msm8916-gtest loads aarch64 modules", result["stops"][0])
        for profile, verdict in (({**PROFILE, "match": {**PROFILE["match"], "moduleMachine": "arm"}}, install.READY),
                                 ({**PROFILE, "match": {"kernelRelease": KERNEL, "platform": "msm8916"}}, install.STOP)):
            with self.subTest(profile=profile["match"]), \
                    unittest.mock.patch.object(install, "board_profiles", return_value=[profile]):
                result = self.plan({"system.img": arm, "userdata.img": USERDATA})
                self.assertEqual(result["verdict"], verdict, result)
                self.assertEqual(result["images"]["system"]["moduleMachine"], "arm")
        self.assertIn("does not say which modules", result["stops"][0])

    def test_an_image_whose_kernel_cannot_be_told_is_a_stop(self):
        bad = {"no wlan.ko": (system_image(target=None), "holds no /system/lib/modules/wlan.ko"),
               "a link out of /system": (system_image(target="/vendor/lib/modules/wlan.ko"), "links outside"),
               "a link to /systemx": (system_image(target="/systemx/lib/modules/pronto/pronto_wlan.ko"),
                                      "links outside"),
               "a link above the root": (system_image(target="../../../../wlan.ko"), "leads above /system"),
               "a link to itself": (system_image(target="wlan.ko"), "more than 8 links"),
               "a link to a folder": (system_image(target="pronto"), "is a folder"),
               "a file with a slash after it": (system_image(target=WLAN_TARGET + "/"), "is not a folder"),
               "a file with .. after it": (system_image(target="pronto/pronto_wlan.ko/../pronto_wlan.ko"),
                                           "is not a folder"),
               "no ELF file": (system_image(b"not a module" * 8), "not an ELF file"),
               "a module for another machine": (system_image(module(machine=62)), "not a relocatable ARM module"),
               "a 64-bit file marked ARM": (system_image(module(machine=40)), "not a relocatable ARM module"),
               "a shared object": (system_image(module(kind=3)), "not a relocatable ARM module"),
               "no .modinfo": (system_image(module(modinfo=0)), "0 .modinfo sections"),
               "two .modinfo": (system_image(module(modinfo=2)), "2 .modinfo sections"),
               "two vermagics": (system_image(module(vermagics=2)), "2 vermagic strings"),
               "a vermagic not ended in its section": (system_image(module(terminated=False)), "0 vermagic strings"),
               "no release": (system_image(module(vermagic=" SMP preempt")), "does not begin with a kernel release")}
        for what, (image, reason) in bad.items():
            with self.subTest(what):
                result = self.plan({"system.img": image, "userdata.img": USERDATA}, first_flash="msm8916-gtest")
                self.assertEqual(result["verdict"], install.STOP, result)
                self.assertTrue(result["stops"][0].startswith("system.img cannot be written: "), result["stops"])
                self.assertIn(reason, result["stops"][0])
                self.assertIsNone(result["profile"])
                self.assertEqual(result["writes"], [])

    def test_only_a_profile_seen_here_with_an_accepted_image_is_written_but_for_its_first_flash(self):
        first = {**PROFILE, "install": None}
        cases = [("no profile", [], None, "no board profile names"),
                 ("another kernel's profile", [{**PROFILE, "match": {**PROFILE["match"], "kernelRelease": "3.10.49"}}],
                  None, "no board profile names"),
                 ("a reported profile", [{**PROFILE, "evidence": "reported"}], None, "owner's report"),
                 ("a reported profile's first flash", [{**first, "evidence": "reported"}], "msm8916-gtest",
                  "owner's report"),
                 ("no accepted image", [first], None, "with --first-flash msm8916-gtest"),
                 ("another profile's first flash", [first], "msm8916-gother", "--first-flash names msm8916-gother"),
                 ("a first flash of a profile with an image", [PROFILE], "msm8916-gtest",
                  "only for a profile no image has been accepted for yet")]
        for what, profiles, first_flash, reason in cases:
            with self.subTest(what), unittest.mock.patch.object(install, "board_profiles", return_value=profiles):
                result = self.plan(first_flash=first_flash)
                self.assertEqual(result["verdict"], install.STOP, result)
                self.assertEqual(len(result["stops"]), 1, result["stops"])
                self.assertIn(reason, result["stops"][0])
                self.assertEqual(result["writes"], [])
        with unittest.mock.patch.object(install, "board_profiles", return_value=[{**PROFILE, "evidence": "reported"}]):
            self.assertFalse(self.plan()["profile"]["installable"])
        with unittest.mock.patch.object(install, "board_profiles", return_value=[first]):
            result = self.plan(first_flash="msm8916-gtest")
        self.assertEqual(result["verdict"], install.READY, result)
        self.assertTrue(result["profile"]["firstFlash"])
        self.assertIn("FIRST FLASH", result["notes"][0])

    def test_a_unit_running_android_must_run_the_kernel_the_image_was_made_for_and_is_kept_in_its_journal(self):
        self.journal.unlink()
        running = {"fastboot": "", "adb": f"{SERIAL}\tdevice\n"}
        result = self.plan(**running)
        self.assertEqual(result["verdict"], install.INCOMPLETE, result)
        self.assertEqual(result["unit"], SEEN)
        self.assertIn(f"This unit runs kernel {KERNEL} on platform msm8916, the kernel system.img was made for",
                      result["notes"])
        entries = [json.loads(line) for line in self.journal.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([entry["event"] for entry in entries], [install.UNIT_READING, install.UNIT_SEEN])
        self.assertNotIn(SERIAL, self.journal.read_text(encoding="utf-8"))
        self.assertEqual(install.journal_unit(self.journal)[0]["kernelRelease"], KERNEL)
        cases = (("another kernel", {"kernel": (0, "3.10.49-perf-g52cbf28\n")}, "another board's"),
                 ("another kernel, its platform unread", {"kernel": (0, "3.10.0+\n"), "platform": (0, "\n")},
                  "another board's"),
                 ("another platform", {"platform": (0, "msm8996\n")}, "is for platform msm8916"),
                 ("another platform, its kernel unread", {"kernel": (1, ""), "platform": (0, "msm8996\n")},
                  "is for platform msm8916"))
        for what, unit, reason in cases:
            with self.subTest(what):
                result = self.plan(**unit, **running)
                self.assertEqual(result["verdict"], install.STOP, result)
                self.assertIn(reason, result["stops"][0])
        for answer in ({"kernel": (1, "")}, {"kernel": (0, "uname: not found\n")}, {"platform": (0, "\n\n")}):
            with self.subTest(answer=answer):
                seen_in_journal(self.journal)
                result = self.plan(**answer, **running)
                self.assertEqual(result["verdict"], install.INCOMPLETE, result)
                self.assertTrue(any("uname -r" in item for item in result["unresolved"]), result)
                # The earlier, whole reading no longer stands for the unit in fastboot.
                self.assertIn("could not be read", install.journal_unit(self.journal)[1])
                self.assertEqual(self.plan()["verdict"], install.INCOMPLETE)
        tools, asked = self.unit(fastboot="", adb=f"{SERIAL}\tunauthorized\n")
        install.make_plan(tools, self.folder({"system.img": SYSTEM}), None)
        self.assertNotIn("shell", [word for arguments in asked for word in arguments])

    def test_a_reading_that_cannot_be_kept_is_a_stop_and_leaves_the_unit_unknown(self):
        running = {"fastboot": "", "adb": f"{SERIAL}\tdevice\n"}
        record = install.Journal.record

        def failing(journal, event, **fields):
            if event == install.UNIT_SEEN:
                raise OSError("disk full")
            record(journal, event, **fields)

        with unittest.mock.patch.object(install.Journal, "record", failing):
            result = self.plan(**running)
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("could not be kept in its journal", result["stops"][0])
        self.assertFalse(any("This unit runs kernel" in note for note in result["notes"]), result)
        self.assertIn("did not finish", install.journal_unit(self.journal)[1])
        self.assertEqual(self.plan()["verdict"], install.INCOMPLETE)
        with unittest.mock.patch.object(install, "Journal", side_effect=install.UnitHeld()):
            result = self.plan(**running)
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("holds this unit's journal", result["stops"][0])

    def test_in_fastboot_only_a_unit_whose_latest_reading_ran_the_images_kernel_is_ready(self):
        result = self.plan()
        self.assertEqual(result["verdict"], install.READY, result)
        self.assertEqual(result["unit"], {**SEEN, "seenAt": "2026-11-29T17:00:01+00:00"})
        self.assertTrue(any(note.startswith("This unit ran Android (2026-11-29T17:00:01+00:00) with kernel "
                                            f"{KERNEL} on platform msm8916") for note in result["notes"]), result)
        seen_in_journal(self.journal, kernelRelease="3.10.49-perf-g52cbf28")
        result = self.plan()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("another board's files", result["stops"][0])
        self.assertEqual(result["writes"], [])
        def cut_off():
            with self.journal.open("a", encoding="utf-8") as stream:
                stream.write("{cut off\n")

        android, stay = "run this stage once with the unit running Android", "do not start Android"
        later = [("a reading that did not finish", lambda: seen_in_journal(self.journal, finished=False), android),
                 ("a platform not read", lambda: seen_in_journal(self.journal, platform=None), android),
                 ("a number for a kernel", lambda: seen_in_journal(self.journal, kernelRelease=3), android),
                 # A line that cannot be read may have been a write of system: the unit stays in fastboot.
                 ("a line that cannot be read", cut_off, stay),
                 ("no journal", self.journal.unlink, android)]
        for what, after, advice in later:
            with self.subTest(what):
                seen_in_journal(self.journal)
                after()
                result = self.plan()
                self.assertEqual(result["verdict"], install.INCOMPLETE, result)
                self.assertEqual(result["writes"], [])
                self.assertTrue(any(item.startswith("In fastboot this unit's kernel cannot be read") and advice in item
                                    for item in result["unresolved"]), result)
        seen_in_journal(self.journal, platform=None)
        seen_in_journal(self.journal)
        self.assertEqual(self.plan()["verdict"], install.READY)
        cut_off()
        seen_in_journal(self.journal)
        self.assertEqual(self.plan()["verdict"], install.READY, "a later whole reading counts")

    def test_a_damaged_or_unknown_line_after_a_reading_and_a_time_without_its_offset_leave_the_unit_unknown(self):
        for what, after in (("bytes that are not UTF-8", b'{"at": "x", "event": "unit s\xffen"}\n'),
                            ("an event no journal holds", b'{"at": "x", "event": "unit seeX"}\n'),
                            ("a known event with bytes that are not UTF-8", b'{"at": "x", "event": "read", "output": "\xff"}\n'),
                            ("a list", b"[]\n"), ("an event that is a list", b'{"event": []}\n')):
            with self.subTest(what):
                seen_in_journal(self.journal)
                with self.journal.open("ab") as stream:
                    stream.write(after)
                self.assertIsNone(install.journal_unit(self.journal)[0])
                self.assertEqual(self.plan()["verdict"], install.INCOMPLETE)
        for at in ("", "2026-11-29T17:00:01", 5):
            with self.subTest(at=at):
                with self.journal.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"at": at, "event": install.UNIT_SEEN, **SEEN}) + "\n")
                self.assertIn("not one this installer writes", install.journal_unit(self.journal)[1])
        seen_in_journal(self.journal)
        self.assertEqual(self.plan()["verdict"], install.READY)

    def test_the_android_reading_never_writes_into_the_images_or_keeps_the_serial(self):
        running = {"fastboot": "", "adb": f"{SERIAL}\tdevice\n"}
        tools, _ = self.unit(**running)
        folder = self.folder({"system.img": SYSTEM})
        checksum = (folder / "system.img.sha256").read_bytes()
        outside = self.journals / "alias.jsonl"
        os.link(folder / "system.img.sha256", outside)
        for journal in (folder / "system.img.sha256", outside):
            with self.subTest(journal=journal.name), \
                    unittest.mock.patch.object(install, "default_journal", lambda serial: journal):
                result = install.make_plan(tools, folder, None)
                self.assertEqual(result["verdict"], install.STOP, result)
                self.assertIn("reading cannot be kept", result["stops"][0])
                self.assertEqual((folder / "system.img.sha256").read_bytes(), checksum)
        result = self.plan(kernel=(0, f"3.10.49-{SERIAL}\n"), **running)
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertTrue(any("serial appears" in stop for stop in result["stops"]), result)
        self.assertNotIn(SERIAL, self.journal.read_text(encoding="utf-8"))
        self.assertIn("did not finish", install.journal_unit(self.journal)[1])

    def test_a_reading_whose_line_was_written_but_not_synced_does_not_count(self):
        running = {"fastboot": "", "adb": f"{SERIAL}\tdevice\n"}
        calls = []

        def fsync(descriptor):
            calls.append(descriptor)
            if len(calls) == 2:
                raise OSError("sync failed")

        with unittest.mock.patch("os.fsync", fsync):
            result = self.plan(**running)
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertEqual(len(calls), 3)
        lines = self.journal.read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(line)["event"] for line in lines[-3:]],
                         [install.UNIT_READING, install.UNIT_SEEN, install.UNIT_READING])
        self.assertIn("did not finish", install.journal_unit(self.journal)[1])

    def test_without_a_reading_a_unit_mid_write_is_never_sent_to_android(self):
        self.journal.unlink()
        self.assertTrue(any("run this stage once with the unit running Android" in item
                            for item in self.plan()["unresolved"]))
        images = {name: {"sha256": "a" * 64} for name in install.WRITABLE}
        for what, lines in (("a write not answered", [{"event": "flash stage"}, {"event": "plan", "images": images},
                                                      {"event": "write", "partition": "system"}]),
                            ("a write without its stage", [{"event": "write", "partition": "system"}]),
                            ("only userdata written", [{"event": "write", "partition": "userdata"},
                                                       {"event": "answer", "partition": "userdata",
                                                        "outcome": install.WRITTEN}]),
                            ("a write naming no partition", [{"event": "write"}]),
                            ("a write naming a list", [{"event": "write", "partition": ["system"]}]),
                            ("a write whose event name was damaged", [{"event": "flash stage"},
                                                                      {"event": "plan", "images": images},
                                                                      {"event": "writd", "partition": "system"}]),
                            ("an event that is a list", [{"event": []}]),
                            ("a line that cannot be read", ["{cut"])):
            with self.subTest(what):
                self.journal.write_text("".join((line if isinstance(line, str) else json.dumps(line)) + "\n"
                                                for line in lines))
                result = self.plan()
                self.assertEqual(result["verdict"], install.INCOMPLETE, result)
                self.assertTrue(any("do not start Android" in item for item in result["unresolved"]), result)
                self.assertFalse(any("run this stage once with the unit running Android" in item
                                     for item in result["unresolved"]), result)
        with unittest.mock.patch.object(pathlib.Path, "read_bytes", side_effect=PermissionError("denied")):
            advice = install.without_android(self.journal)
        self.assertIn("do not start Android", advice)

    def test_profiles_that_do_not_fit_their_schema_are_a_stop(self):
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        for what, content in (("install false", json.dumps({**PROFILE, "install": False})),
                              ("no match", json.dumps({key: value for key, value in PROFILE.items() if key != "match"})),
                              ("not JSON", "{")):
            with self.subTest(what), unittest.mock.patch.object(install, "board_profiles", REAL_BOARD_PROFILES), \
                    unittest.mock.patch.object(identify, "PROFILES", folder):
                (folder / "msm8916-gtest.json").write_text(content, encoding="utf-8")
                result = self.plan(first_flash="msm8916-gtest")
                self.assertEqual(result["verdict"], install.STOP, result)
                self.assertTrue(any("board profiles cannot be used" in stop for stop in result["stops"]), result)
                self.assertIsNone(result["profile"])
        profiles = {profile["id"]: profile for profile in REAL_BOARD_PROFILES()}
        self.assertEqual(profiles["msm8916-g52cbf28"]["evidence"], "observed")
        self.assertEqual(profiles["msm8916-g52cbf28"]["install"]["recipe"], "150a7fe1cca28d28b98ce6bffe96c1f5640306ae")
        self.assertEqual([profile_id for profile_id, profile in profiles.items() if profile["install"] is not None],
                         ["msm8916-g52cbf28"])


def step(message, answer):
    """One step as fastboot 35.0.1 prints it: the message padded to 50 columns, then its answer."""
    return f"{message:<50} {answer}\n"


FINISHED = "Finished. Total time: 53.004s\n"
COMMAND_FAILED = "fastboot: error: Command failed\n"
SYSTEM_IN_PIECES = "".join(step(f"Sending sparse 'system' {piece}/2 (524284 KB)", "OKAY [ 16.512s]")
                           + step("Writing 'system'", "OKAY [ 10.201s]") for piece in (1, 2)) + FINISHED
USERDATA_WHOLE = step("Sending 'userdata' (10652 KB)", "OKAY [  0.402s]") + step("Writing 'userdata'",
                                                                               "OKAY [  1.020s]") + FINISHED
REFUSED = (step("Sending sparse 'system' 1/2 (524284 KB)", "OKAY [ 16.512s]")
           + step("Writing 'system'", "FAILED (remote: 'Partition flashing is not allowed')") + COMMAND_FAILED)
CUT_OFF = (step("Sending sparse 'system' 1/2 (524284 KB)", "OKAY [ 16.512s]") + step("Writing 'system'", "OKAY [ 10.201s]")
           + step("Sending sparse 'system' 2/2 (524284 KB)", "FAILED (Write to device failed (No such device))")
           + COMMAND_FAILED)
RESTARTED = step("Rebooting", "OKAY [  0.003s]") + "Finished. Total time: 0.054s\n"


class Flash(unittest.TestCase):
    folder = Plan.folder
    unit = Plan.unit
    STAY = "Keep the unit in fastboot"

    def setUp(self):
        # Nothing here may touch the real per-unit journal in the home folder.
        self.default_journal = install.default_journal
        install.SILENCED.clear()
        use_profiles(self, PROFILE)
        seen = unittest.mock.patch.object(install, "journal_unit", return_value=({**SEEN, "seenAt": "2026-11-29T17:00:01+00:00"}, None))
        seen.start()
        self.addCleanup(seen.stop)
        patcher = unittest.mock.patch.object(install, "default_journal",
                                             side_effect=AssertionError("the home journal was used"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.running = False
        self.fastboot_running = install.fastboot_running
        running = unittest.mock.patch.object(install, "fastboot_running", side_effect=lambda: self.running)
        running.start()
        self.addCleanup(running.stop)
        self.images = self.folder({"system.img": SYSTEM, "userdata.img": USERDATA})
        self.journal = self.images.parent / f"{self.images.name}-journal.jsonl"
        self.addCleanup(lambda: [path.unlink(missing_ok=True)
                                 for path in self.images.parent.glob(f"{self.images.name}-journal*")])
        self.tools, _ = self.unit()
        self.listing = f"{SERIAL}\t fastboot\n"
        answer = self.tools.runner
        self.tools.runner = lambda arguments: (0, self.listing, "") \
            if arguments[0] == "fastboot" and arguments[1:] == ["devices"] else answer(arguments)
        self.sent, self.folders = [], []
        self.answers = {"system": (0, SYSTEM_IN_PIECES, ""), "userdata": (0, USERDATA_WHOLE, ""),
                        "reboot": (0, RESTARTED, "")}
        self.during_write = {}

    def writer(self, arguments, folder):
        self.sent.append(arguments)
        self.folders.append(folder)
        # fastboot writes from private copies of the checked images, never from the images folder.
        self.assertNotEqual(folder, self.images.resolve())
        self.assertEqual(sorted(entry.name for entry in folder.iterdir()), ["system.img", "userdata.img"])
        self.assertEqual((folder / "system.img").read_bytes(), SYSTEM)
        name = arguments[4] if arguments[3] == "flash" else arguments[3]
        self.during_write.pop(name, lambda: None)()
        return self.answers[name]

    def flash(self, before_writes=None, first_flash=None):
        """Runs the stage; BEFORE_WRITES runs once the plan is ready, just before the writes begin. Returns the
        exit code, what was printed and the write summaries shown."""
        summaries, summary = [], install.write_summary

        def shown(result):
            summaries.append(summary(result))
            if before_writes:
                before_writes()
            return summaries[-1]

        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed), \
                unittest.mock.patch.object(install, "write_summary", shown):
            code = install.flash(self.tools, self.writer, self.images, SERIAL, self.journal, first_flash)
        return code, printed.getvalue(), summaries

    def entries(self):
        return [json.loads(line) for line in self.journal.read_text(encoding="utf-8").splitlines()] \
            if self.journal.exists() else []

    def fresh_journal(self):
        """A journal of a unit never flashed, so a scenario is judged on its own run."""
        self.journal = self.images.parent / f"{self.images.name}-journal-{len(self.entries())}-{id(object())}.jsonl"
        self.sent.clear()

    def replay(self, text):
        path = self.images.parent / f"{self.images.name}-journal-replay.jsonl"
        path.write_text(text, encoding="utf-8")
        journal = install.Journal(path, SERIAL)
        journal.release()
        return journal.state.partitions, journal.state.restarted, journal.damaged

    def interrupt_when_recording(self, event, partition=None):
        """Ctrl-C right after the journal records ``event``."""
        record = install.Journal.record

        def recording_then_interrupted(journal, name, **fields):
            record(journal, name, **fields)
            if name == event and fields.get("partition") == partition:
                signal.raise_signal(signal.SIGINT)

        patcher = unittest.mock.patch.object(install.Journal, "record", recording_then_interrupted)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_system_then_userdata_then_a_restart(self):
        code, printed, prompts = self.flash()
        self.assertEqual(code, 0, printed)
        self.assertEqual(self.sent, [["fastboot", "-s", SERIAL, "flash", "system", "system.img"],
                                     ["fastboot", "-s", SERIAL, "flash", "userdata", "userdata.img"],
                                     ["fastboot", "-s", SERIAL, "reboot"]])
        self.assertIn(hashlib.sha256(SYSTEM).hexdigest(), prompts[0])
        self.assertIn("Nothing else is written", prompts[0])
        events = [entry["event"] for entry in self.entries() if entry["event"] != "read"]
        self.assertEqual(events, ["flash stage", "plan", "writing", "write", "answer", "write", "answer", "restart",
                                  "answer"])
        journal = self.journal.read_text(encoding="utf-8")
        self.assertNotIn(SERIAL, journal)
        self.assertIn("Writing 'userdata'", journal)
        reads = [entry["command"][1:] for entry in self.entries() if entry["event"] == "read"]
        self.assertIn(["-s", "<unit>", "getvar", "partition-size:userdata"], reads)
        self.assertIn("<unit> fastboot", journal)
        self.assertFalse(self.folders[0].exists(), "the private copies are removed afterwards")
        self.assertEqual(sorted(entry.name for entry in self.images.iterdir()),
                         ["system.img", "system.img.sha256", "userdata.img", "userdata.img.sha256"])
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def test_a_first_flash_writes_only_with_the_flag_and_says_so(self):
        with unittest.mock.patch.object(install, "board_profiles", return_value=[{**PROFILE, "install": None}]):
            code, printed, prompts = self.flash()
            self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)
            self.assertEqual((self.sent, prompts), ([], []))
            self.assertIn("--first-flash msm8916-gtest", printed)
            self.fresh_journal()
            code, printed, prompts = self.flash(first_flash="msm8916-gtest")
        self.assertEqual(code, 0, printed)
        self.assertEqual(len(self.sent), 3)
        self.assertIn(f"made for kernel {KERNEL}, board profile msm8916-gtest. This is the profile's FIRST FLASH",
                      prompts[0])
        plan = [entry for entry in self.entries() if entry["event"] == "plan"][0]
        self.assertEqual(plan["profile"]["firstFlash"], True)
        self.assertEqual((plan["unit"]["kernelRelease"], plan["unit"]["platform"]), (KERNEL, "msm8916"))

    def test_the_flash_goes_by_the_latest_reading_in_its_own_journal(self):
        with unittest.mock.patch.object(install, "journal_unit", REAL_JOURNAL_UNIT):
            seen_in_journal(self.journal, kernelRelease="3.10.49-perf-g52cbf28")
            code, printed, prompts = self.flash()
            self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)
            self.assertEqual((self.sent, prompts), ([], []))
            self.assertIn("another board's files", printed)
            self.fresh_journal()
            seen_in_journal(self.journal)
            code, printed, prompts = self.flash()
        self.assertEqual(code, 0, printed)
        self.assertIn("This unit was seen running that kernel in Android over USB (2026-11-29T17:00:01+00:00)",
                      prompts[0])

    def test_the_copy_fastboot_sends_must_name_the_kernel_the_gate_passed(self):
        real, calls = install.image_kernel, []

        def changed_after_the_check(file_system):
            found = real(file_system)
            calls.append(found)
            return found if len(calls) == 1 else {**found, "kernelRelease": "3.10.49-perf-gother"}

        with unittest.mock.patch.object(install, "image_kernel", changed_after_the_check):
            code, printed, prompts = self.flash()
        self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.sent, [])
        self.assertIn("was made for kernel 3.10.49-perf-gother (aarch64), not", printed)

    def test_a_ready_plan_is_written_without_asking(self):
        with unittest.mock.patch("builtins.input", side_effect=AssertionError("asked")), \
                unittest.mock.patch("sys.stdin", io.StringIO("")):
            code, printed, summaries = self.flash()
        self.assertEqual(code, 0, printed)
        self.assertEqual(len(summaries), 1)
        self.assertEqual([arguments[4] for arguments in self.sent if arguments[3] == "flash"],
                         ["system", "userdata"])

    def test_nothing_is_asked_or_written_unless_the_plan_is_ready(self):
        (self.images / "userdata.img").unlink()
        (self.images / "userdata.img.sha256").unlink()
        code, printed, prompts = self.flash()
        self.assertEqual(code, install.EXIT_CODES[install.STOP])
        self.assertEqual((prompts, self.sent), ([], []))
        self.assertNotIn("flash system", printed)

    def test_without_fastboot_it_stops_and_still_says_how_to_restart(self):
        self.tools.fastboot_path = None
        code, printed, prompts = self.flash()
        self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)
        self.assertEqual((prompts, self.sent), ([], []))

    def test_another_fastboot_unit_stops_it_before_the_question_and_before_each_write(self):
        self.listing = f"{SERIAL}\t fastboot\nother42\t fastboot\n"
        code, printed, prompts = self.flash()
        self.assertEqual(code, install.EXIT_CODES[install.STOP])
        self.assertEqual((prompts, self.sent), ([], []))
        self.assertNotIn("other42", self.journal.read_text(encoding="utf-8"))

        self.fresh_journal()
        self.listing = f"{SERIAL}\t fastboot\n"
        self.during_write["system"] = lambda: setattr(self, "listing", f"{SERIAL}\t fastboot\nother42\t fastboot\n")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)
        self.assertEqual([arguments[4] for arguments in self.sent], ["system"])

    def test_any_other_row_in_fastboots_list_counts_as_another_device(self):
        for extra in ("no permissions (missing udev rules? user is in the plugdev group); see "
                      "[http://developer.android.com/tools/device.html]\t fastboot",
                      "other42\t Android Bootloader Interface"):
            with self.subTest(extra=extra):
                self.listing = f"{SERIAL}\t fastboot\n{extra}\n"
                code, printed, prompts = self.flash()
                self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)
                self.assertEqual((prompts, self.sent), ([], []))

    def test_a_refused_first_write_leaves_the_unit_unchanged_and_is_not_restarted(self):
        self.answers["system"] = (1, REFUSED, "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.EXIT_CODES[install.STOP])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Nothing was written", printed)
        self.assertIn("Partition flashing is not allowed", printed)
        self.assertIn("restart it with", printed)
        self.assertEqual(self.entries()[-1]["outcome"], install.UNCHANGED)

    def test_a_system_write_cut_off_after_a_piece_stays_in_fastboot(self):
        self.answers["system"] = (1, CUT_OFF, "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED)
        self.assertEqual([arguments[3:5] for arguments in self.sent], [["flash", "system"]])
        self.assertIn(self.STAY, printed)
        self.assertNotIn("restart it with", printed)

    def test_a_failed_userdata_write_is_not_followed_by_a_restart(self):
        for answer in ((1, step("Sending 'userdata' (10652 KB)", "OKAY [  0.402s]")
                        + step("Writing 'userdata'", "FAILED (remote: 'flash write failure')") + COMMAND_FAILED, ""),
                       (1, step("Sending 'userdata' (10652 KB)", "FAILED (remote: 'data too large')")
                        + COMMAND_FAILED, "")):
            with self.subTest(answer=answer[1]):
                self.fresh_journal()
                self.answers["userdata"] = answer
                code, printed, _ = self.flash()
                self.assertEqual(code, install.WRITE_FAILED, printed)
                self.assertEqual([arguments[4] for arguments in self.sent], ["system", "userdata"])
                self.assertIn(self.STAY, printed)

    def test_after_an_unfinished_write_a_later_refusal_does_not_say_restart(self):
        self.answers["system"] = (1, CUT_OFF, "")
        self.assertEqual(self.flash()[0], install.WRITE_FAILED)
        self.answers["system"] = (1, REFUSED, "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)
        self.assertIn(self.STAY, printed)
        self.assertNotIn("restart it with", printed)

    def test_a_retry_from_another_folder_or_without_a_terminal_still_knows_the_unfinished_write(self):
        self.answers["system"] = (1, CUT_OFF, "")
        self.assertEqual(self.flash()[0], install.WRITE_FAILED)
        self.images = self.folder({"system.img": SYSTEM, "userdata.img": USERDATA})
        self.answers["system"] = (1, REFUSED, "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)
        self.assertNotIn("restart it with", printed)
        (self.images / "userdata.img").unlink()
        (self.images / "userdata.img.sha256").unlink()
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)
        self.assertIn(self.STAY, printed)

    def test_the_userdata_of_an_earlier_installation_does_not_count_for_a_new_one(self):
        self.assertEqual(self.flash()[0], 0)
        self.answers["userdata"] = (1, step("Sending 'userdata' (10652 KB)", "FAILED (remote: 'data too large')")
                                    + COMMAND_FAILED, "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)
        self.assertIn("userdata is not", printed)

    def test_a_retry_that_changes_nothing_keeps_what_the_last_installation_did(self):
        self.assertEqual(self.flash()[0], 0)
        self.answers["system"] = (1, REFUSED, "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)
        self.assertIn("restarted the unit", printed)

    def test_the_bytes_written_are_the_bytes_checked(self):
        def change_after_the_check():
            (self.images / "userdata.img").write_bytes(USERDATA + b"\0")

        code, printed, _ = self.flash(change_after_the_check)
        self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)
        self.assertEqual(self.sent, [])

        (self.images / "userdata.img").write_bytes(USERDATA)
        self.during_write["system"] = lambda: (self.images / "userdata.img").write_bytes(b"replaced")
        code, printed, _ = self.flash()
        self.assertEqual(code, 0, printed)  # the images folder no longer matters: the copies were checked

        (self.images / "userdata.img").write_bytes(USERDATA)

        def change_the_copy():
            copy = self.folders[-1] / "userdata.img"
            copy.chmod(0o600)
            copy.write_bytes(b"replaced")

        self.fresh_journal()
        self.during_write["system"] = change_the_copy
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)
        self.assertEqual([arguments[4] for arguments in self.sent], ["system"])

    def test_a_copy_that_does_not_read_back_as_written_is_never_sent(self):
        chmod = pathlib.Path.chmod

        def corrupting(path, mode, **options):
            if path.name == "system.img" and path.parent != self.images:
                with path.open("r+b") as image:
                    image.write(b"\xff")
            return chmod(path, mode, **options)

        with unittest.mock.patch.object(pathlib.Path, "chmod", corrupting):
            code, printed, prompts = self.flash()
        self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)
        self.assertEqual(self.sent, [])
        self.assertIn("read back", printed)
        self.assertEqual(list(self.images.parent.glob(f".{self.images.name}-flashing-*")), [])

    def test_ctrl_c_lets_the_step_under_way_finish_and_stops_before_the_next(self):
        self.during_write["system"] = lambda: signal.raise_signal(signal.SIGINT)
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)
        self.assertEqual([arguments[4] for arguments in self.sent], ["system"])
        self.assertIn("system is written and userdata is not (Ctrl-C)", printed)

        self.fresh_journal()
        self.answers["system"] = (1, REFUSED, "")
        self.during_write["system"] = lambda: signal.raise_signal(signal.SIGINT)
        code, printed, _ = self.flash()
        self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)  # a whole refusal stays a refusal

        self.fresh_journal()
        self.answers["system"] = (0, SYSTEM_IN_PIECES, "")
        self.during_write["userdata"] = lambda: signal.raise_signal(signal.SIGINT)
        code, printed, _ = self.flash()
        self.assertEqual(code, install.NOT_RESTARTED, printed)
        self.assertEqual([arguments[4] for arguments in self.sent], ["system", "userdata"])
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def test_ctrl_c_once_a_command_is_announced_lets_it_run_and_stops_after_it(self):
        self.interrupt_when_recording("write", "userdata")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.NOT_RESTARTED, printed)
        self.assertEqual([arguments[3:5] for arguments in self.sent], [["flash", "system"], ["flash", "userdata"]])

    def test_fastboot_never_sees_ctrl_c(self):
        popen = unittest.mock.MagicMock()
        popen.return_value.stdout.read1.return_value = b""
        popen.return_value.wait.return_value = 0
        with unittest.mock.patch.object(install.subprocess, "Popen", popen):
            install.stream_tool(["fastboot", "devices"], self.images)
        options = popen.call_args.kwargs
        if os.name == "nt":
            self.assertTrue(options["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            self.assertTrue(options["start_new_session"])

    def test_whatever_goes_wrong_the_advice_follows_what_is_known(self):
        def fail():
            raise OSError("pipe broke")

        cases = [("system", install.WRITE_FAILED), ("userdata", install.WRITE_FAILED),
                 ("reboot", install.NOT_RESTARTED)]
        for broken, expected in cases:
            with self.subTest(broken=broken):
                self.fresh_journal()
                self.during_write = {broken: fail}
                code, printed, _ = self.flash()
                self.assertEqual(code, expected, printed)
                self.assertNotIn("Nothing was written", printed)

    def test_a_failed_restart_says_both_partitions_are_written(self):
        self.answers["reboot"] = (1, step("Rebooting", "FAILED (Write to device failed)") + COMMAND_FAILED, "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.NOT_RESTARTED)
        self.assertIn("written", printed)

    def test_an_acknowledged_restart_is_checked_before_any_power_action(self):
        self.answers["reboot"] = (1, step("Rebooting", "OKAY [  0.003s]") + "interrupted\n", "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.NOT_RESTARTED, printed)
        self.assertIn("accepted the restart", printed)
        self.assertIn("adb devices", printed)
        self.assertEqual(install.restart_outcome(*self.answers["reboot"][:2]), install.ACKNOWLEDGED)

    def test_a_unit_gone_from_fastboot_is_not_called_restarted(self):
        self.during_write["userdata"] = lambda: setattr(self, "listing", "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.NOT_RESTARTED, printed)
        self.assertEqual([arguments[3] for arguments in self.sent], ["flash", "flash"])
        self.assertIn("Check the cable", printed)
        self.assertNotIn("is already starting", printed)

    def test_another_run_on_the_same_unit_is_refused(self):
        held = install.Journal(self.journal, SERIAL)
        try:
            code, printed, prompts = self.flash()
        finally:
            held.release()
        self.assertEqual(code, install.UNIT_HELD, printed)
        self.assertEqual((prompts, self.sent), ([], []))
        self.assertEqual(self.flash()[0], 0)

    def test_the_journal_never_goes_in_the_images_folder_or_on_an_input(self):
        kept = self.journal
        os.link(self.images / "system.img.sha256", kept)
        before = (self.images / "system.img.sha256").read_bytes()
        for journal in (self.images / "journal.jsonl", self.images, kept):
            with self.subTest(journal=journal):
                self.journal = journal
                code, printed, prompts = self.flash()
                self.assertEqual(code, install.UNIT_HELD)
                self.assertEqual((prompts, self.sent), ([], []))
                self.assertFalse((self.images / "journal.jsonl").exists())
        self.assertEqual((self.images / "system.img.sha256").read_bytes(), before)
        self.journal = kept

    def test_a_journal_cut_off_mid_line_still_shows_the_unfinished_write(self):
        self.journal.write_text(json.dumps({"event": "write", "partition": "system"}) + '\n{"event": "ans',
                                encoding="utf-8")
        self.answers["system"] = (1, REFUSED, "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)
        self.assertIn("could not be read", printed)
        lines = self.journal.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[1], '{"event": "ans')
        self.assertTrue(all(json.loads(line) for line in lines[2:]))

    def test_what_earlier_runs_left_is_read_from_the_journal(self):
        def lines(*events):
            return "\n".join(json.dumps(event) for event in events) + "\n"

        write = {"event": "write", "partition": "system"}
        written = [write, {"event": "answer", "partition": "system", "outcome": "written"},
                   {"event": "write", "partition": "userdata"},
                   {"event": "answer", "partition": "userdata", "outcome": "written"}]
        restarted = [{"event": "restart"}, {"event": "answer", "outcome": "restarted"}]
        cases = [
            (lines(), {"system": None, "userdata": None}, False),
            (lines(write), {"system": install.UNKNOWN, "userdata": None}, False),
            (lines(write, {"event": "answer", "partition": "system", "outcome": "unchanged"}),
             {"system": None, "userdata": None}, False),
            (lines(write, {"event": "answer", "partition": "system", "outcome": "unknown"}, write,
                   {"event": "answer", "partition": "system", "outcome": "unchanged"}),
             {"system": install.UNKNOWN, "userdata": None}, False),
            (lines(*written, *restarted), {"system": install.WRITTEN, "userdata": install.WRITTEN}, True),
            (lines(*written, *restarted, write, {"event": "answer", "partition": "system", "outcome": "unchanged"}),
             {"system": install.WRITTEN, "userdata": install.WRITTEN}, True),
            (lines(*written, *restarted, write, {"event": "answer", "partition": "system", "outcome": "written"}),
             {"system": install.WRITTEN, "userdata": None}, False),
            (lines(*written, {"event": "restart"}, {"event": "answer", "outcome": "acknowledged"}),
             {"system": install.WRITTEN, "userdata": install.WRITTEN}, False),
        ]
        for text, states, was_restarted in cases:
            with self.subTest(text=text):
                self.assertEqual(self.replay(text), (states, was_restarted, 0))
        self.assertEqual(self.replay("[1, 2]\n" + lines(write))[1:], (False, 1))
        # Damage voids what came before it, and a later complete installation supersedes it.
        self.assertEqual(self.replay(lines(*written) + "torn\n")[0],
                         {"system": install.UNKNOWN, "userdata": None})
        self.assertEqual(self.replay(lines(*written, *restarted) + "torn\n")[:2],
                         ({"system": install.UNKNOWN, "userdata": None}, False))
        self.assertEqual(self.replay("torn\n" + lines(*written, *restarted)),
                         ({"system": install.WRITTEN, "userdata": install.WRITTEN}, True, 1))

    def test_only_a_lister_that_ran_and_found_none_says_no_fastboot_is_running(self):
        def run(result):
            def fake(command, **options):
                if isinstance(result, BaseException):
                    raise result
                return subprocess.CompletedProcess(command, result[0], result[1], "")
            return unittest.mock.patch.object(install.subprocess, "run", fake)

        cases = [(True, FileNotFoundError("pgrep"), None), (True, subprocess.TimeoutExpired("pgrep", 60), None),
                 (True, (2, ""), None), (True, (1, ""), False), (True, (0, "4242\n"), True),
                 (False, OSError("tasklist"), None), (False, (1, ""), None),
                 (False, (0, "INFO: No tasks are running which match the specified criteria.\n"), False),
                 (False, (0, '"fastboot.exe","4242","Console","1","9,000 K"\n'), True)]
        for posix, result, expected in cases:
            with self.subTest(posix=posix, result=result), run(result):
                self.assertIs(self.fastboot_running(posix), expected)

    def test_the_default_journal_is_one_per_unit_and_does_not_show_its_serial(self):
        path = self.default_journal(SERIAL)
        self.assertNotIn(SERIAL, str(path))
        self.assertEqual(path, self.default_journal(SERIAL))
        self.assertNotEqual(path, self.default_journal("other42"))

    def test_the_advice_is_given_even_when_the_window_cannot_show_it(self):
        self.answers["system"] = (1, CUT_OFF, "")

        class Closing(io.StringIO):
            closed_now = False

            def write(self, text):
                if self.closed_now:
                    raise BrokenPipeError("closed")
                return super().write(text)

        window, fallback = Closing(), io.StringIO()
        self.during_write["system"] = lambda: setattr(window, "closed_now", True)
        with contextlib.redirect_stdout(window), contextlib.redirect_stderr(fallback):
            code = install.flash(self.tools, self.writer, self.images, SERIAL, self.journal)
        self.assertEqual(code, install.WRITE_FAILED)
        self.assertIn(self.STAY, fallback.getvalue())

    def test_a_closed_output_pipe_does_not_change_the_exit_code(self):
        script = ("import sys, time; sys.path.insert(0, sys.argv[1]); import install; time.sleep(0.5); "
                  "install.say('x' * 100000); install.say('advice'); sys.exit(6)")
        child = subprocess.Popen([sys.executable, "-c", script, str(TOOLS)], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE)
        child.stdout.close()
        error = child.stderr.read()
        child.stderr.close()
        self.assertEqual(child.wait(timeout=60), 6, error)
        self.assertIn(b"advice", error)

    def test_a_journal_that_cannot_record_the_last_answer_is_not_a_clean_success(self):
        fsync = os.fsync

        def failing(descriptor):
            if self.entries() and self.entries()[-1].get("outcome") == install.RESTARTED:
                raise OSError("disk full")
            return fsync(descriptor)

        with unittest.mock.patch.object(install.os, "fsync", failing):
            code, printed, _ = self.flash()
        self.assertEqual(code, install.JOURNAL_INCOMPLETE, printed)
        self.assertIn("could not be completed", printed)

    def test_what_each_flash_did_is_read_from_fastboots_own_words(self):
        whole = step("Sending 'system' (4 KB)", "OKAY [  0.001s]") + step("Writing 'system'", "OKAY [  0.002s]")
        with_info = (step("Sending 'system' (4 KB)", "OKAY [  0.001s]")
                     + f"{'Writing ' + repr('system'):<50} (bootloader) Erasing...\nOKAY [  0.002s]\n" + FINISHED)
        cases = [
            ((0, SYSTEM_IN_PIECES), install.WRITTEN),
            ((0, SYSTEM_IN_PIECES.replace("\n", "\r\n")), install.WRITTEN),
            ((0, whole + FINISHED), install.WRITTEN),
            ((0, with_info), install.WRITTEN),
            ((0, "(bootloader) Previous update: FAILED\n" + whole + FINISHED), install.WRITTEN),
            ((0, whole), install.UNKNOWN),  # no Finished
            ((0, SYSTEM_IN_PIECES.replace("2/2", "3/3")), install.UNKNOWN),
            ((0, step("Sending 'userdata' (4 KB)", "OKAY [  0.001s]") + step("Writing 'userdata'", "OKAY [  0.002s]")
              + FINISHED), install.UNKNOWN),
            ((0, step("Sending 'system' (4 KB)", "OKAY [  0.001s]") + FINISHED), install.UNKNOWN),
            ((0, "OKAY [  0.001s]\n" + whole + FINISHED), install.UNKNOWN),
            ((1, "fastboot: error: cannot load 'system.img': No such file or directory\n"), install.UNCHANGED),
            ((1, step("Sending sparse 'system' 1/2 (524284 KB)", "FAILED (remote: 'data too large')")
              + COMMAND_FAILED), install.UNCHANGED),
            ((1, REFUSED), install.UNCHANGED),
            ((1, REFUSED.replace("not allowed", "failed")), install.UNKNOWN),
            ((1, REFUSED.replace("Partition flashing is not allowed", "write failed; retry not allowed")),
             install.UNKNOWN),
            ((1, REFUSED.replace("Partition flashing", "Critical partition flashing")), install.UNCHANGED),
            ((1, REFUSED.replace("remote: 'Partition flashing is not allowed'",
                                 "Device sent unknown status code: not allowed")), install.UNKNOWN),
            ((1, CUT_OFF), install.UNKNOWN),
            ((1, step("Sending sparse 'system' 1/2 (524284 KB)", "OKAY [ 16.512s]")
              + step("Writing 'system'", "OKAY [  1.000s]")
              + step("Sending sparse 'system' 2/2 (524284 KB)", "OKAY [ 16.512s]")
              + step("Writing 'system'", "FAILED (remote: 'Partition flashing is not allowed')") + COMMAND_FAILED),
             install.UNKNOWN),
            ((130, step("Sending sparse 'system' 1/2 (524284 KB)", "OKAY [ 16.512s]") + "Writing 'system' "),
             install.UNKNOWN),
        ]
        for (code, output), expected in cases:
            with self.subTest(output=output):
                self.assertEqual(install.classify_write("system", code, output)[0], expected)
        self.assertEqual(install.restart_outcome(0, RESTARTED), install.RESTARTED)
        self.assertEqual(install.restart_outcome(0, "(bootloader) last boot: FAILED\n" + RESTARTED), install.RESTARTED)
        self.assertEqual(install.restart_outcome(0, step("Rebooting", "OKAY [  0.003s]")), install.ACKNOWLEDGED)
        self.assertEqual(install.restart_outcome(0, "Finished. Total time: 0.001s\n"), install.NOT_RESTARTED_YET)
        self.assertEqual(install.restart_outcome(1, step("Rebooting", "FAILED (Write to device failed)")
                                                 + COMMAND_FAILED), install.NOT_RESTARTED_YET)

    def test_fastboot_runs_from_the_given_folder_and_what_it_prints_is_shown_and_kept(self):
        script = ("import os, sys, time; sys.stderr.write('Writing ' + repr(os.getcwd()) + ' '); sys.stderr.flush(); "
                  "time.sleep(0.2); sys.stderr.write('OKAY [  0.200s]\\n'); sys.exit(3)")
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            code, output, note = install.stream_tool([sys.executable, "-c", script], self.images)
        self.assertEqual(code, 3)
        self.assertIn(repr(str(self.images)), output)
        self.assertTrue(output.endswith("OKAY [  0.200s]\n") or output.endswith("OKAY [  0.200s]\r\n"), output)
        self.assertEqual(printed.getvalue(), output)

    def test_fastboot_is_waited_for_even_when_its_words_cannot_be_shown(self):
        script = "import sys, time; sys.stderr.write('Sending '); sys.stderr.flush(); time.sleep(0.5); sys.exit(4)"

        class Closed(io.StringIO):
            def write(self, text):
                raise BrokenPipeError("closed")

        with contextlib.redirect_stdout(Closed()):
            code, output, _ = install.stream_tool([sys.executable, "-c", script], self.images)
        self.assertEqual((code, output), (4, "Sending "))

    def test_hiding_the_serial_never_changes_what_the_replay_reads(self):
        for serial in ("e", "system", "unknown"):
            with self.subTest(serial=serial):
                path = self.images.parent / f"{self.images.name}-journal-serial-{serial}.jsonl"
                journal = install.Journal(path, serial)
                journal.record("write", partition="system", command=["fastboot", "-s", serial, "flash", "system"])
                journal.record("answer", partition="system", outcome=install.UNKNOWN, output=f"{serial} failed")
                journal.release()
                self.assertEqual(journal.state.partitions["system"], install.UNKNOWN)
                self.assertEqual(self.replay(path.read_text(encoding="utf-8"))[0]["system"], install.UNKNOWN)
                self.assertNotIn(f'"-s", "{serial}"', path.read_text(encoding="utf-8"))

    def test_an_answer_whose_write_line_was_lost_still_counts(self):
        unknown = json.dumps({"event": "answer", "partition": "system", "outcome": "unknown"})
        self.assertEqual(self.replay('{"event": "wri\n' + unknown + "\n")[0]["system"], install.UNKNOWN)
        self.journal.write_text('{"event": "wri\n' + unknown + "\n", encoding="utf-8")
        self.answers["system"] = (1, REFUSED, "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)

    def test_a_damaged_journal_never_calls_the_unit_unchanged(self):
        self.journal.write_text("not a journal line\n", encoding="utf-8")
        self.answers["system"] = (1, REFUSED, "")
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)
        self.assertIn("could not be read", printed)
        self.assertIn("system may hold part of an image", printed)
        self.assertNotIn("restart it with", printed)
        self.assertNotIn("move it aside", printed)

    def test_another_fastboot_program_keeps_the_stage_from_starting_or_going_on(self):
        for running in (True, None):
            with self.subTest(running=running):
                self.fresh_journal()
                self.running = running
                code, printed, prompts = self.flash()
                self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)
                self.assertEqual((prompts, self.sent), ([], []))
                self.assertIn("fastboot program", printed)
        self.fresh_journal()
        self.running = False
        self.during_write["system"] = lambda: setattr(self, "running", True)
        code, printed, _ = self.flash()
        self.assertEqual(code, install.WRITE_FAILED, printed)
        self.assertEqual([arguments[4] for arguments in self.sent], ["system"])

    def test_ctrl_c_during_the_checks_before_a_step_keeps_it_from_being_sent(self):
        answer = self.tools.runner
        armed = []

        def runner(arguments):
            if armed and arguments[1:] == ["devices"]:
                armed.clear()
                signal.raise_signal(signal.SIGINT)
            return answer(arguments)

        self.tools.runner = runner
        code, printed, _ = self.flash(lambda: armed.append(True))
        self.assertEqual(code, install.EXIT_CODES[install.STOP], printed)
        self.assertEqual(self.sent, [])

    def test_a_new_journal_is_synced_into_its_folder(self):
        folder = self.images.parent / f"{self.images.name}-journal-new"
        self.addCleanup(shutil.rmtree, folder, True)
        with unittest.mock.patch.object(install, "sync_folder") as sync:
            install.Journal(folder / "unit.jsonl", SERIAL).release()
        self.assertEqual([call.args[0] for call in sync.call_args_list], [folder, folder.parent])
        with unittest.mock.patch.object(install, "sync_folder") as sync:
            install.Journal(folder / "unit.jsonl", SERIAL).release()
        self.assertEqual(sync.call_args_list, [])

    def test_under_sudo_the_journal_is_the_invoking_persons(self):
        owner = unittest.mock.Mock(pw_dir="/home/owner")
        self.assertEqual(install.invoking_home({"SUDO_USER": "owner"}, 0, lambda name: owner),
                         pathlib.Path("/home/owner"))
        self.assertEqual(install.invoking_home({"SUDO_USER": "owner"}, 1000, lambda name: owner), pathlib.Path.home())
        self.assertEqual(install.invoking_home({}, 0, lambda name: owner), pathlib.Path.home())


class Verify(unittest.TestCase):
    """The unit is a stand-in that answers each pass as the API 23 emulator's toybox, toolbox and mksh do
    through `adb exec-out`."""

    def setUp(self):
        image, _ = test_ext4image.sample()
        self.use_image(image.image())
        self.denied, self.unopened, self.unhashed = set(), set(), set()
        self.reasons: dict[str, str] = {}
        self.read_failures: set[str] = set()
        self.read_status = 1
        self.statuses: dict[str, int] = {}
        self.kernel_history = ["[    1.02] EXT4-fs (vda): mounted filesystem with ordered data mode. Opts: (null)"]
        self.kernel_new: list[str] = []
        self.kernel_status = self.kernel_before_status = 0
        self.kernel_status_by_reading: dict[int, int] = {}
        self.drop_errors: set[str] = set()
        self.per_reading: dict[int, dict] = {}
        self.state, self.readings, self.calls = "device", 0, []
        self.journal_path = self.folder / "journal.jsonl"
        patcher = unittest.mock.patch.object(install, "default_journal", return_value=self.journal_path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def use_image(self, raw: bytes) -> None:
        if not hasattr(self, "folder"):
            self.folder = pathlib.Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, self.folder)
        (self.folder / "system.img").write_bytes(raw)
        self.image_hash = hashlib.sha256(raw).hexdigest()
        (self.folder / "system.img.sha256").write_text(f"{self.image_hash}  system.img\n")
        self.expected = test_ext4image.entries(raw)
        self.unit = {entry["path"]: dict(entry) for entry in self.expected}

    def visible(self, path: str) -> bool:
        ancestors = [path[:index] for index in range(1, len(path)) if path[index] == "/"]
        return path not in self.denied and not any(a in self.denied or a in self.unopened for a in ancestors)

    def answer(self, name: str) -> list[str]:
        if name == "names":
            self.readings += 1
        unit = {path: {**entry, **self.per_reading.get(self.readings, {}).get(path, {})}
                for path, entry in self.unit.items()}
        shown = sorted(path for path in unit if self.visible(path))
        if name == "names":
            return shown
        if name == "errors":
            return [f"find: {path}: {self.reasons.get(path, 'Permission denied')}" for path in sorted(self.denied)
                    if path in unit and self.visible(path.rpartition("/")[0]) and path not in self.drop_errors] + \
                [f"find: No {path}: {self.reasons.get(path, 'Permission denied')}" for path in sorted(self.unopened)]
        if name == "listing":
            lines = []
            for folder in shown:
                if stat.S_ISDIR(unit[folder]["mode"]):
                    lines.append(f"@@ {folder}")
                    if folder in self.unopened:
                        lines += [f"opendir failed, {self.reasons.get(folder, 'Permission denied')}", "## 1"]
                    else:
                        lines += sorted(path.rpartition("/")[2] for path in unit if path.rpartition("/")[0] == folder)
                        lines.append("## 0")
            return lines
        if name == "stat":
            return [f"{e['inode']} {e['mode']:x} {e['uid']} {e['gid']} {e['links']} {e['size']} "
                    f"{e['mtime'] % (1 << 64)} {path}" for path, e in ((path, unit[path]) for path in shown)]
        if name == "hashes":
            return [f"{unit[path]['sha1']}  {path}" for path in shown
                    if stat.S_ISREG(unit[path]["mode"]) and path not in self.unhashed]
        if name == "kernel":
            return ["fd00h", "major minor  #blocks  name", "", " 253        0    1572864 vda", "@@",
                    *self.kernel_history, *self.kernel_new]

        def line(path: str, name: str) -> str:
            entry = unit[path]
            target = entry.get("target")
            if target is not None and len(target) > 255:
                target = target[:252] + "..."
            return (f"{stat.filemode(entry['mode'])} root     root              {entry['label']} {name}"
                    + (f" -> {target}" if target is not None else ""))

        lines = ["@@ /", line(install.SYSTEM_MOUNT, "system")]
        for folder in shown:
            if stat.S_ISDIR(unit[folder]["mode"]) and folder not in self.unopened:
                lines.append(f"@@ {folder}")
                lines += [line(path, path.rpartition("/")[2]) for path in shown
                          if path.rpartition("/")[0] == folder]
        return lines

    def status(self, name: str) -> int:
        if name == "kernel":
            return self.kernel_status_by_reading.get(self.readings, self.kernel_status)
        return self.statuses.get(name, 1 if self.denied or self.unopened else 0)

    def runner(self, arguments):
        self.calls.append(arguments)
        tool, *rest = arguments
        if rest == ["devices"]:
            if tool == "fastboot":
                return 0, f"{SERIAL}\tfastboot\n" if self.state == "fastboot" else "", ""
            listed = f"{SERIAL}\t{self.state}\n" if self.state in ("device", "unauthorized") else ""
            return 0, "List of devices attached\n" + listed, ""
        self.assertEqual(rest[:3], ["-s", SERIAL, "exec-out"])
        command, end = rest[3], install.VERIFY_MARKER
        if command == "getprop ro.build.fingerprint":
            return 0, "test/silvering:6.0.1/MMB29M/1:userdebug/dev-keys\n", ""
        if command == install.KERNEL_BEFORE:
            return 0, "".join(f"{line}\n" for line in self.kernel_history) + f"{end}{self.kernel_before_status}\n", ""
        if command.startswith("for f in "):
            paths = shlex.split(command[len("for f in "):command.index("; do ")])
            lines = []
            for path in paths:
                if "sha1sum \"$f\" 2>&1" in command:
                    lines.append(f"sha1sum: {path}: {self.reasons.get(path, 'Permission denied')}")
                else:
                    # toybox cat stops on a read error without a word; sha1sum hashes what it got.
                    failed = path in self.read_failures
                    digest = {**self.unit[path], **self.per_reading.get(self.readings, {}).get(path, {})}["sha1"]
                    lines += [f"@@ {path}", f"{'d' * 40 if failed else digest}  -",
                              f"## {self.read_status if failed else 0}"]
            return 0, "".join(f"{line}\n" for line in lines) + f"{end}0\n", ""
        for name, text in install.VERIFY_PASSES.items():
            if command == text:
                if name == "names":
                    body = "".join(f"{path}\0" for path in self.answer(name))
                else:
                    body = "".join(f"{line}\n" for line in self.answer(name))
                return 0, f"{body}{end}{self.status(name)}\n", ""
        self.fail(f"not a read this stage makes: {command}")

    def verify(self):
        return install.verify(identify.Tools("adb", "fastboot", self.runner), self.folder, None)

    def passes(self) -> int:
        return sum(1 for arguments in self.calls if arguments[1:2] == ["-s"] and "getprop" not in arguments[-1])

    def write_journal(self, *attempts) -> None:
        lines = []
        for attempt in attempts:
            lines.append({"event": "flash stage"})
            if attempt is not None:
                lines.append({"event": "plan", "images": {name: {"sha256": digest} for name, digest in attempt.items()}})
            for partition in ("system", "userdata"):
                lines += [{"event": "write", "partition": partition},
                          {"event": "answer", "partition": partition, "outcome": install.WRITTEN}]
        self.journal_path.write_text("".join(json.dumps(line) + "\n" for line in lines))

    def test_every_entry_as_written_is_verified_apart_from_what_no_tool_reads(self):
        result, code = self.verify()
        self.assertEqual((result["verdict"], code), (install.REVIEW, 5), result)
        self.assertEqual(result["differences"], [])
        # The only entry not read in full carries a file capability, which no tool on the unit prints, and
        # so, for every entry, attributes stay a limit of the check.
        self.assertEqual(result["unread"], [{"path": "/system/other", "label": test_ext4image.SYSTEM_LABEL,
                                             "size": 6, "reason": "security.capability not read"}])
        self.assertEqual(result["limits"], [install.ATTRIBUTES_LIMIT, install.FOLDERS_LIMIT])
        self.assertEqual(result["fullyChecked"], len(self.expected) - 1)
        self.assertEqual(result["hashedBytes"], result["fileBytes"])
        self.assertEqual(result["fingerprint"], result["unitFingerprint"])
        self.assertEqual(self.passes(), len(install.VERIFY_PASSES) + 1)
        self.assertNotIn(SERIAL, json.dumps(result))
        self.assertNotIn("evidence", result)
        seen = install.read_system_over_adb(identify.Tools("adb", "fastboot", self.runner), SERIAL, {})
        plain = [{key: value for key, value in entry.items() if key != "attributes"} for entry in self.expected]
        # A limit alone keeps the verdict at review; with nothing left unread anywhere, verified.
        self.assertEqual(install.compare_system(plain, seen)["verdict"], install.REVIEW)
        seen["limits"] = []
        self.assertEqual(install.compare_system(plain, seen)["verdict"], install.VERIFIED)

    def test_entries_the_shell_may_not_read_are_listed_for_review(self):
        self.denied, self.unopened = {"/system/build.prop"}, {"/system/bin", "/system/lost+found"}
        self.unhashed = {"/system/holey"}
        result, code = self.verify()
        self.assertEqual((result["verdict"], code), (install.REVIEW, 5), result)
        self.assertEqual(result["differences"], [])
        reasons = {item["path"]: item["reason"] for item in result["unread"]}
        self.assertEqual(reasons, {"/system/build.prop": "find: Permission denied",
                                   "/system/bin": "its listing (Permission denied) not read",
                                   "/system/bin/ls": "in a folder adb's shell may not open",
                                   "/system/bin/sh": "in a folder adb's shell may not open",
                                   # An empty folder still counts as unread when it cannot be listed.
                                   "/system/lost+found": "its listing (Permission denied) not read",
                                   "/system/holey": "content (Permission denied) not read",
                                   "/system/other": "security.capability not read"})
        self.assertLess(result["hashedBytes"], result["fileBytes"])

    def test_a_folder_the_shell_may_not_lstat_hides_its_entries_without_losing_them(self):
        self.denied = {"/system/bin"}
        result, code = self.verify()
        self.assertEqual((result["differences"], code), ([], 5), result)
        reasons = {item["path"]: item["reason"] for item in result["unread"]}
        self.assertEqual({path: reasons[path] for path in ("/system/bin", "/system/bin/sh", "/system/bin/ls")},
                         {"/system/bin": "find: Permission denied",
                          "/system/bin/sh": "in a folder adb's shell may not open",
                          "/system/bin/ls": "in a folder adb's shell may not open"})

    def test_a_read_that_fails_because_the_file_system_is_damaged_is_a_difference(self):
        self.unopened, self.unhashed = {"/system/bin"}, {"/system/build.prop"}
        self.reasons = {"/system/bin": "Structure needs cleaning", "/system/build.prop": "I/O error"}
        result, code = self.verify()
        self.assertEqual((result["verdict"], code), (install.STOP, 3), result)
        self.assertEqual({item["path"]: item["what"] for item in result["differences"]},
                         {"/system/bin": "find could not open it: Structure needs cleaning",
                          "/system/build.prop": "sha1sum could not read it: I/O error"})
        self.assertEqual({item["path"]: item["reason"] for item in result["unread"]
                          if item["path"].startswith("/system/bin/")},
                         {"/system/bin/ls": "in a folder find could not read (Structure needs cleaning)",
                          "/system/bin/sh": "in a folder find could not read (Structure needs cleaning)"})
        # A file whose sha1 differs is read to its end again through cat: when cat stops on a read error, the
        # difference is a read that stops, and alone it does not call for a rewrite.
        self.unopened, self.unhashed, self.reasons = set(), set(), {}
        self.unit["/system/holey"]["sha1"] = "c" * 40
        self.read_failures = {"/system/holey"}
        self.write_journal({"system": self.image_hash, "userdata": "1" * 64})
        (self.folder / "userdata.img.sha256").write_text(f"{'1' * 64}  userdata.img\n")
        result, code = self.verify()
        self.assertEqual(code, 3, result)
        self.assertEqual(result["differences"], [{"path": "/system/holey", "what": "reading it stops with an error "
                                                  "of unknown cause (toybox cat exit 1)"}])
        self.assertIn("storage", " ".join(result["advice"]))
        self.assertNotIn("reboot bootloader", " ".join(result["advice"]))
        # A named I/O error alone is no more a reason to write again: failing storage gives it too.
        self.read_failures, self.unit["/system/holey"]["sha1"] = set(), self.expected[5]["sha1"]
        for setting in ({"denied": {"/system/build.prop"}}, {"unhashed": {"/system/build.prop"}}):
            with self.subTest(setting):
                self.denied, self.unhashed = setting.get("denied", set()), setting.get("unhashed", set())
                self.reasons = {"/system/build.prop": "I/O error"}
                result, code = self.verify()
                self.assertEqual(code, 3, result)
                self.assertIn("storage", " ".join(result["advice"]))
                self.assertNotIn("reboot bootloader", " ".join(result["advice"]))
        # A reader that was killed says nothing about the partition.
        self.denied, self.unhashed, self.reasons = set(), set(), {}
        self.unit["/system/holey"]["sha1"], self.read_failures, self.read_status = "c" * 40, {"/system/holey"}, 137
        result, code = self.verify()
        self.assertEqual(code, 1, result)
        self.read_failures, self.read_status = set(), 1
        self.unit["/system/holey"]["sha1"] = self.expected[5]["sha1"]
        # bionic's EBADMSG names damage too.
        self.read_failures, self.unhashed = set(), {"/system/build.prop"}
        self.unit["/system/holey"]["sha1"] = self.expected[5]["sha1"]
        self.reasons = {"/system/build.prop": "Not a data message"}
        result, code = self.verify()
        self.assertEqual(code, 3, result)

    def test_a_failure_that_says_nothing_about_the_partition_concludes_nothing(self):
        for setting in ({"unhashed": {"/system/build.prop"}, "reasons": {"/system/build.prop": "Too many open files"}},
                        {"denied": {"/system/holey"}, "reasons": {"/system/holey": "Out of memory"}}):
            with self.subTest(setting):
                self.denied, self.unhashed = setting.get("denied", set()), setting.get("unhashed", set())
                self.reasons = setting.get("reasons", {})
                result, code = self.verify()
                self.assertEqual(code, 1, result)
                self.assertIn("says nothing about the partition", result["error"])
        # A file that gives another sha1 when read again in full concludes nothing either.
        self.denied, self.unhashed, self.reasons = set(), set(), {}
        self.unit["/system/holey"]["sha1"] = "c" * 40
        original = self.runner
        self.runner = lambda arguments: (lambda answer: (answer[0], answer[1].replace("c" * 40 + "  -", "e" * 40 + "  -"),
                                                         answer[2]))(original(arguments))
        result, code = self.verify()
        self.runner = original
        self.assertEqual(code, 1, result)
        self.assertIn("two different sha1s", result["error"])

    def test_a_difference_seen_in_two_readings_stops(self):
        self.unit["/system/build.prop"]["sha1"] = "f" * 40
        self.unit["/system/bin/sh"]["label"] = "u:object_r:system_file:s0"
        self.unit["/system/bin/ls"]["target"] = "toybox"
        self.unit["/system/lost+found"]["mode"] = 0o40755
        self.unit["/system/extra"] = {**self.unit["/system/build.prop"], "path": "/system/extra"}
        del self.unit["/system/holey"]
        result, code = self.verify()
        self.assertEqual((result["verdict"], code), (install.STOP, 3), result)
        self.assertEqual(sorted(item["path"] for item in result["differences"]),
                         ["/system/bin/ls", "/system/bin/sh", "/system/build.prop", "/system/extra", "/system/holey",
                          "/system/lost+found"])
        self.assertIn("the file read to its end", str(result["differences"]))
        self.assertIn("missing on the unit", str(result["differences"]))
        # Every pass and the kernel log before them, and the file whose sha1 differed read once more, twice.
        self.assertEqual(self.passes(), 2 * (len(install.VERIFY_PASSES) + 2))
        # No record that this folder was written to the unit: never advise another write.
        self.assertIn("Write nothing yet", " ".join(result["advice"]))
        self.assertEqual(result["journal"], {"installation": None, "state": "no journal"})

    def test_the_kernel_log_shows_read_errors_that_tools_take_for_the_end(self):
        fault = "EXT4-fs error (device vda): ext4_readdir:211: inode #11: comm {}: directory contains a hole at offset 0"
        self.kernel_new = [f"[   40.1] {fault.format('ls')}",
                           "[   41.0] EXT4-fs error (device vdb): ext4_lookup: deleted inode referenced"]
        self.kernel_history.append("[    2.0] booted")
        # The same fault met again by the second reading, at another time and by another program, is the same.
        original_answer = self.answer
        self.answer = lambda name: original_answer(name) + (
            [f"[   90.3] {fault.format('find')}"] if name == "kernel" and self.readings == 2 else [])
        result, code = self.verify()
        self.answer = original_answer
        self.assertEqual(code, 3, result)
        self.assertEqual([item["path"] for item in result["differences"]], ["/system"])
        self.assertIn("ext4_readdir", result["differences"][0]["what"])
        self.assertNotIn("vdb", result["differences"][0]["what"])
        # An error logged before the check began is shown for review, not taken for a difference, even when it
        # has left the log by the time the walks end; a log ending in a blank line changes nothing.
        self.kernel_history, self.kernel_new = [f"[    5.0] {fault.format('init')}", "", "[    6.0] booted", ""], []
        original_answer = self.answer
        self.answer = lambda name: [line for line in original_answer(name) if "[    5.0]" not in line] \
            if name == "kernel" else original_answer(name)
        result, code = self.verify()
        self.answer = original_answer
        self.assertEqual((result["differences"], code), ([], 5), result)
        self.assertEqual(result["kernelHistory"], [f"[    5.0] {fault.format('init')}"])
        self.assertEqual(len(result["limits"]), 2, result)
        # The last line before the walks found twice later: which period a message belongs to is not known.
        self.kernel_history = ["[    6.0] booted"]
        self.kernel_new = ["[    6.0] booted", f"[   40.1] {fault.format('ls')}"]
        result, code = self.verify()
        self.assertEqual((result["differences"], code), ([], 5), result)
        self.assertIn("turned over", result["limits"][2])
        self.kernel_new = []
        # A log that turned over during the walks is a limit, and its ext4 messages are listed unplaced.
        self.kernel_history = ["[    6.0] booted"]
        self.answer = lambda name: original_answer(name)[:5] + [f"[   99.0] {fault.format('ls')}"] \
            if name == "kernel" else original_answer(name)
        result, code = self.verify()
        self.answer = original_answer
        self.assertEqual((result["differences"], code), ([], 5), result)
        self.assertIn("turned over", result["limits"][2])
        self.assertEqual(result["kernelUnplaced"], [f"[   99.0] {fault.format('ls')}"])
        self.kernel_history, self.kernel_status = ["dmesg: klogctl: Operation not permitted"], 1
        self.kernel_before_status = 1
        result, code = self.verify()
        self.assertEqual(code, 5, result)
        self.assertEqual(len(result["limits"]), 3)
        self.assertIn("kernel log", result["limits"][2])
        # Each snapshot that was read counts on its own: an error in either is shown for review.
        self.kernel_history, self.kernel_before_status = [f"[    5.0] {fault.format('init')}", "[    6.0] booted"], 0
        result, code = self.verify()
        self.assertEqual((code, result["kernelHistory"]), (5, [f"[    5.0] {fault.format('init')}"]), result)
        self.kernel_history, self.kernel_before_status, self.kernel_status = ["[    6.0] booted"], 1, 0
        self.kernel_new = [f"[   40.1] {fault.format('ls')}"]
        result, code = self.verify()
        self.assertEqual((code, result["kernelUnplaced"]), (5, [f"[   40.1] {fault.format('ls')}"]), result)
        self.assertIn("cannot establish", " ".join(result["advice"]))
        # An error the later log holds before the anchor, which the earlier snapshot did not, cannot be placed.
        self.kernel_before_status, self.kernel_new = 0, []
        self.answer = lambda name: original_answer(name)[:5] + [f"[    5.5] {fault.format('ls')}", "[    6.0] booted"] \
            if name == "kernel" else original_answer(name)
        result, code = self.verify()
        self.answer = original_answer
        self.assertEqual((code, result["kernelUnplaced"]), (5, [f"[    5.5] {fault.format('ls')}"]), result)
        # When /system's device cannot be told, every ext4 message the later log adds is shown.
        self.answer = lambda name: [line for line in original_answer(name) if "vda" not in line or "EXT4" in line] \
            if name == "kernel" else original_answer(name)
        self.kernel_new = [f"[   40.1] {fault.format('ls')}"]
        result, code = self.verify()
        self.answer, self.kernel_new = original_answer, []
        self.assertEqual((code, result["kernelUnplaced"]), (5, [f"[   40.1] {fault.format('ls')}"]), result)

    def test_a_stop_that_rests_on_failed_reads_alone_advises_no_write(self):
        userdata = "1" * 64
        (self.folder / "userdata.img.sha256").write_text(f"{userdata}  userdata.img\n")
        self.write_journal({"system": self.image_hash, "userdata": userdata})
        # An I/O error and the kernel's own message about the same failed read: still only storage evidence.
        self.denied, self.reasons = {"/system/build.prop"}, {"/system/build.prop": "I/O error"}
        self.kernel_new = ["[   40.1] EXT4-fs error (device vda): __ext4_get_inode_loc:4027: inode #15: block 4: "
                           "comm find: unable to read itable block"]
        result, code = self.verify()
        self.assertEqual(code, 3, result)
        self.assertIn("storage", " ".join(result["advice"]))
        self.assertNotIn("reboot bootloader", " ".join(result["advice"]))
        # With content seen to differ, the journal's binding allows writing again.
        self.unit["/system/holey"]["sha1"] = "c" * 40
        result, code = self.verify()
        self.assertEqual(code, 3, result)
        self.assertIn("reboot bootloader", " ".join(result["advice"]))

    def test_entries_a_folder_block_may_hide_are_no_reason_to_write(self):
        userdata = "1" * 64
        (self.folder / "userdata.img.sha256").write_text(f"{userdata}  userdata.img\n")
        self.write_journal({"system": self.image_hash, "userdata": userdata})
        # ext4 skips a folder block it cannot read: find and ls both miss the names in it. No kernel log proves
        # it did not (dmesg skips records overwritten while it copies), so an absence alone never asks for a
        # write, whatever the log shows.
        del self.unit["/system/bin/sh"], self.unit["/system/bin/ls"]
        readdir = ("[   40.1] EXT4-fs error (device vda): ext4_readdir:177: inode #12: comm find: directory contains "
                   "a hole at lblock 0")
        for kernel_new, kernel_status in (([readdir], 0), ([readdir], 1), ([], 0)):
            with self.subTest(kernel_new=kernel_new, kernel_status=kernel_status):
                self.kernel_new, self.kernel_status = kernel_new, kernel_status
                self.kernel_before_status = kernel_status
                result, code = self.verify()
                self.assertEqual(code, 3, result)
                self.assertIn({"path": "/system/bin/sh", "what": install.MISSING}, result["differences"])
                self.assertIn("storage", " ".join(result["advice"]))
                self.assertNotIn("reboot bootloader", " ".join(result["advice"]))
        # A log readable in one reading and not in the other changes nothing about the judgement.
        self.kernel_new, self.kernel_status, self.kernel_before_status = [], 0, 0
        self.kernel_status_by_reading, self.readings = {1: 0, 2: 1}, 0
        result, code = self.verify()
        self.assertEqual(code, 3, result)
        self.kernel_status_by_reading = {}
        # With content seen to differ as well, the journal's binding allows writing again.
        self.unit["/system/holey"]["sha1"] = "c" * 40
        result, code = self.verify()
        self.assertEqual(code, 3, result)
        self.assertIn("reboot bootloader", " ".join(result["advice"]))

    def test_a_kernel_log_that_held_nothing_before_the_walks_gives_them_every_message(self):
        self.kernel_history = []
        self.kernel_new = ["[   40.1] EXT4-fs error (device vda): ext4_lookup:1590: inode #2: comm find: deleted inode "
                           "referenced: 99"]
        result, code = self.verify()
        self.assertEqual(code, 3, result)
        self.assertEqual([item["path"] for item in result["differences"]], ["/system"])

    def test_a_folder_whose_listing_matches_still_leaves_a_skipped_block_possible(self):
        # A sound empty folder and one whose only block ext4 skipped (its error lost from the log) look the same.
        result, code = self.verify()
        self.assertEqual(code, 5, result)
        self.assertIn(install.FOLDERS_LIMIT, result["limits"])
        self.assertNotIn("Every entry of system.img is on the unit as written", " ".join(result["advice"]))

    def test_a_stop_on_entries_not_seen_claims_no_failed_read(self):
        del self.unit["/system/holey"]
        result, code = self.verify()
        self.assertEqual(code, 3, result)
        self.assertIn("an entry not seen on the unit or a read that fails", " ".join(result["advice"]))

    def test_a_stop_advises_another_write_only_for_both_images_the_journal_binds(self):
        self.unit["/system/build.prop"]["sha1"] = "f" * 40
        userdata = "1" * 64
        (self.folder / "userdata.img.sha256").write_text(f"{userdata}  userdata.img\n")
        this = {"system": self.image_hash, "userdata": userdata}
        for attempts, advice in (
                ([this], "run `install.py flash` again"),
                ([{**this, "userdata": "2" * 64}], "another userdata.img"),
                ([{**this, "system": "0" * 64}], "another system.img"),
                # A later attempt without a readable plan is not credited to the earlier one.
                ([this, None], "cannot be fully read")):
            with self.subTest(advice):
                self.write_journal(*attempts)
                result, code = self.verify()
                self.assertEqual(code, 3)
                self.assertIn(advice, " ".join(result["advice"]))
                self.assertEqual("-s <serial>" in " ".join(result["advice"]), attempts == [this])
        # Answers must match the write they answer: a later write of system that is answered for userdata,
        # or answers with no write before them, make the journal unusable.
        for lines in ([{"event": "flash stage"}, {"event": "plan", "images": {"system": {"sha256": "a" * 64},
                                                                              "userdata": {"sha256": "b" * 64}}},
                       {"event": "write", "partition": "system"},
                       {"event": "answer", "partition": "userdata", "outcome": install.UNCHANGED}],
                      [{"event": "answer", "partition": "system", "outcome": install.WRITTEN},
                       {"event": "answer", "partition": "userdata", "outcome": install.WRITTEN}],
                      [None]):
            with self.subTest(lines=lines):
                self.write_journal(this)
                with self.journal_path.open("a") as stream:
                    stream.write("".join(json.dumps(line) + "\n" for line in lines))
                self.assertEqual(install.journal_installation(SERIAL), (None, "damaged"))
        # A plan that changes inside an attempt cannot relabel writes already sent.
        self.journal_path.write_text("".join(json.dumps(line) + "\n" for line in (
            {"event": "flash stage"}, {"event": "plan", "images": {"system": {"sha256": "a" * 64},
                                                                   "userdata": {"sha256": "b" * 64}}},
            {"event": "write", "partition": "system"},
            {"event": "answer", "partition": "system", "outcome": install.WRITTEN},
            {"event": "write", "partition": "userdata"},
            {"event": "plan", "images": {"system": {"sha256": "c" * 64}, "userdata": {"sha256": "d" * 64}}},
            {"event": "answer", "partition": "userdata", "outcome": install.WRITTEN})))
        self.assertEqual(install.journal_installation(SERIAL), (None, "damaged"))
        # An attempt cut off with a write unanswered, then one that completes on its own, is complete.
        self.write_journal(this)
        complete = self.journal_path.read_text()
        cut_off = "".join(json.dumps(line) + "\n" for line in (
            {"event": "flash stage"},
            {"event": "plan", "images": {"system": {"sha256": "e" * 64}, "userdata": {"sha256": "f" * 64}}},
            {"event": "write", "partition": "system"}))
        self.journal_path.write_text(complete + cut_off)
        self.assertEqual(install.journal_installation(SERIAL), (None, "unfinished"))
        # A later attempt that writes nothing leaves it unfinished, not damaged.
        self.journal_path.write_text(complete + cut_off + json.dumps({"event": "flash stage"}) + "\n")
        self.assertEqual(install.journal_installation(SERIAL), (None, "unfinished"))
        self.journal_path.write_text(complete + cut_off + complete)
        self.assertEqual(install.journal_installation(SERIAL), (this, "complete"))

    def test_a_name_that_only_looks_the_same_is_a_difference(self):
        for odd in ("/system/build.prop\r", "/system/build prop", "/system/build.prop -> x"):
            with self.subTest(name=odd):
                self.unit = {entry["path"]: dict(entry) for entry in self.expected}
                self.unit[odd] = {**self.unit.pop("/system/build.prop"), "path": odd}
                result, code = self.verify()
                self.assertEqual(code, 3, result)
                self.assertIn({"path": "/system/build.prop", "what": install.MISSING}, result["differences"])
                self.assertIn({"path": install.shown_text(odd), "what": "on the unit, not in system.img"},
                              result["differences"])
        self.unit = {entry["path"]: dict(entry) for entry in self.expected}
        self.unit["/system/build.prop\n"] = {**self.unit.pop("/system/build.prop"), "path": "/system/build.prop\n"}
        result, code = self.verify()
        self.assertEqual(code, 3, result)
        self.assertEqual([item["path"] for item in result["differences"]], ["/system/build.prop\\n"])

    def test_bytes_the_unit_prints_are_kept_as_they_are(self):
        code, out, _ = install.verify_runner([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'a\\xffb')"])
        self.assertEqual((code, out), (0, b"a\xffb".decode("utf-8", "surrogateescape")))

    def test_a_difference_seen_in_one_reading_concludes_nothing(self):
        cases = {"the unit's sha1": {1: {"/system/build.prop": {"sha1": "0" * 40}}},
                 # Two different targets whose shown form (cut at 200 characters) is the same.
                 "the unit's target": {1: {"/system/long-link": {"target": "/" + "x" * 240 + "a"}},
                                       2: {"/system/long-link": {"target": "/" + "x" * 240 + "b"}}}}
        for name, per_reading in cases.items():
            with self.subTest(name):
                self.per_reading, self.readings = per_reading, 0
                result, code = self.verify()
                self.assertEqual(code, 1, result)
                self.assertIn("same evidence", result["error"])
        # The same when this computer reads the image differently the first time.
        self.per_reading, self.calls = {}, []
        first = test_ext4image.entries((self.folder / "system.img").read_bytes())
        first[4] = {**first[4], "sha1": "e" * 40}
        clean = install.expected_system(self.folder)
        with unittest.mock.patch.object(install, "expected_system", side_effect=[(first, *clean[1:]), clean]):
            result, code = self.verify()
        self.assertEqual(code, 1, result)
        # And when the folder holds another image the second time.
        self.unit["/system/build.prop"]["sha1"] = "f" * 40
        with unittest.mock.patch.object(install, "expected_system", side_effect=[clean, (clean[0], "9" * 64, clean[2])]):
            result, code = self.verify()
        self.assertEqual(code, 1, result)

    def test_an_image_that_does_not_match_its_hash_is_never_compared(self):
        with (self.folder / "system.img").open("r+b") as stream:
            stream.seek(9 * test_ext4image.BS)
            stream.write(b"\xff")
        result, code = self.verify()
        self.assertEqual(code, 1, result)
        self.assertEqual(self.calls, [])

    def test_answers_it_cannot_account_for_conclude_nothing(self):
        original_runner = self.runner

        def edit(pass_name, change):
            return lambda arguments, answer: (answer[0], change(answer[1]), answer[2]) \
                if arguments[-1] == install.VERIFY_PASSES[pass_name] else answer

        cases = {
            "a pass cut off": ({}, edit("hashes", lambda out: out.replace(install.VERIFY_MARKER, ""))),
            "find killed": ({"errors": 137}, None),
            "passes walking differently": ({"hashes": 1}, None),
            "a strange line": ({}, edit("stat", lambda out: out.replace(
                install.VERIFY_MARKER, "stat: '/system/x': Permission denied\n" + install.VERIFY_MARKER, 1))),
            "a row missing": ({}, edit("stat", lambda out: "\n".join(
                line for line in out.split("\n") if not line.endswith(" /system/bin/ls")))),
            "a name ls lists and find does not": ({}, edit("listing", lambda out: out.replace(
                "@@ /system/bin\n", "@@ /system/bin\nghost\n"))),
            "a folder ls could not open and find could": ({}, edit("listing", lambda out: out.replace(
                "@@ /system/bin\n", "@@ /system/bin\nopendir failed, Permission denied\n"))),
            "no /system": ({}, edit("names", lambda out: out.replace("/system\0", "", 1))),
            "adb's own error": ({}, lambda arguments, answer: (answer[0], answer[1], "error: device offline")
                                if arguments[-1] == install.VERIFY_PASSES["hashes"] else answer),
        }
        for name, (statuses, change) in cases.items():
            with self.subTest(name):
                self.calls, self.statuses = [], statuses
                self.runner = original_runner if change is None else (
                    lambda arguments, change=change: change(arguments, original_runner(arguments)))
                result, code = self.verify()
                self.runner = original_runner
                self.assertEqual(code, 1, result)
                self.assertNotIn(SERIAL, result["error"])

    def test_a_missing_error_row_for_an_entry_the_image_lacks_concludes_nothing(self):
        self.unit["/system/ghost"] = {**self.unit["/system/build.prop"], "path": "/system/ghost"}
        self.denied, self.drop_errors = {"/system/ghost", "/system/holey"}, {"/system/ghost"}
        result, code = self.verify()
        self.assertEqual(code, 1, result)
        self.assertIn("unaccounted", result["error"])

    def test_a_folder_ls_could_not_open_holds_no_names(self):
        self.unopened = {"/system/lost+found"}
        original = self.runner
        self.runner = lambda arguments: (lambda answer: (answer[0], answer[1].replace(
            "opendir failed, Permission denied\n", "opendir failed, Permission denied\nunexpected\n")
            if arguments[-1] == install.VERIFY_PASSES["listing"] else answer[1], answer[2]))(original(arguments))
        result, code = self.verify()
        self.runner = original
        self.assertEqual(code, 1, result)
        # A name that reads like ls's diagnostic is still a name when ls ends well.
        self.unopened = set()
        self.unit["/system/opendir failed, Permission denied"] = {**self.unit["/system/build.prop"],
                                                                  "path": "/system/opendir failed, Permission denied"}
        result, code = self.verify()
        self.assertEqual(code, 3, result)
        self.assertEqual([item["path"] for item in result["differences"]],
                         ["/system/opendir failed, Permission denied"])

    def test_without_android_and_adb_nothing_is_read(self):
        for state, advice in (("unauthorized", "adbkey.pub"), ("fastboot", "Do not restart it"), ("none", "cable")):
            with self.subTest(state):
                self.state, self.calls = state, []
                result, code = self.verify()
                self.assertEqual((result["verdict"], code), (install.INCOMPLETE, 4))
                self.assertIn("Nothing was compared", result["advice"][0])
                self.assertIn(advice, result["advice"][0])
                self.assertNotIn("fastboot reboot", result["advice"][0])
                self.assertEqual(self.passes(), 0)

    def test_each_field_counts_on_its_own(self):
        entry = {"path": "/system/link", "inode": 20, "mode": 0o120777, "uid": 0, "gid": 0, "links": 1, "size": 300,
                 "mtime": 0, "label": test_ext4image.SYSTEM_LABEL, "target": "/system/" + "y" * 292}
        seen = {"names": {"/system/link"}, "broken": [], "lstatErrors": {}, "openErrors": {},
                "stat": {"/system/link": {key: entry[key] for key in install.STAT_FIELDS}},
                "labels": {"/system/link": {"label": entry["label"], "target": entry["target"][:252] + "..."}},
                "hashes": {}, "hashErrors": {}, "readErrors": {}, "kernelErrors": [], "kernelHistory": [],
                "kernelUnplaced": [], "limits": []}
        result = install.compare_system([entry], seen)
        self.assertEqual(result["verdict"], install.REVIEW)
        self.assertEqual(result["unread"][0]["reason"], "the link target's end not read")
        seen["labels"]["/system/link"]["target"] = entry["target"][:251] + "z..."
        self.assertEqual(install.compare_system([entry], seen)["verdict"], install.STOP)
        # A target with a space is compared like any other, and so is the owner beside it.
        spaced = {**entry, "target": "/system/a b", "size": 11}
        seen["labels"]["/system/link"]["target"] = "/system/a c"
        seen["stat"]["/system/link"] = {**{key: spaced[key] for key in install.STAT_FIELDS}, "uid": 7}
        what = install.compare_system([spaced], seen)["differences"][0]["what"]
        self.assertIn("uid 0 in the image, 7 on the unit", what)
        self.assertIn("'/system/a c' on the unit", what)
        # toolbox ls cuts a target at its 252nd byte, which may fall inside a character.
        wide = {**entry, "target": "/" + "é" * 128, "size": 257}
        cut = ("/" + "é" * 128).encode("utf-8")[:252] + b"..."
        seen["stat"]["/system/link"] = {key: wide[key] for key in install.STAT_FIELDS}
        seen["labels"]["/system/link"]["target"] = cut.decode("utf-8", "surrogateescape")
        result = install.compare_system([wide], seen)
        self.assertEqual((result["verdict"], result["unread"][0]["reason"]),
                         (install.REVIEW, "the link target's end not read"))

    def test_a_file_the_unit_shows_as_another_type_stops(self):
        self.unit["/system/build.prop"] = {**self.unit["/system/build.prop"], "mode": 0o120777, "target": "x"}
        del self.unit["/system/build.prop"]["sha1"]
        result, code = self.verify()
        self.assertEqual(code, 3, result)
        self.assertIn("mode 33188 in the image, 41471 on the unit", str(result["differences"]))

    def test_entries_inside_a_folder_find_could_not_enter_conclude_nothing(self):
        self.statuses = {name: 1 for name in install.WALKS}
        original = self.runner
        self.runner = lambda arguments: (lambda answer: (answer[0], answer[1].replace(
            install.VERIFY_MARKER, "find: No /system/bin: Permission denied\n" + install.VERIFY_MARKER, 1)
            if arguments[-1] == install.VERIFY_PASSES["errors"] else answer[1], answer[2]))(original(arguments))
        result, code = self.verify()
        self.runner = original
        self.assertEqual(code, 1, result)
        self.assertIn("could not enter", result["error"])

    def test_a_time_before_1970_reads_the_same(self):
        image, _ = test_ext4image.sample()
        image.file(15, test_ext4image.PROPERTIES, mtime=-5)
        self.use_image(image.image())
        self.assertEqual(self.unit["/system/build.prop"]["mtime"], -5)
        result, code = self.verify()
        self.assertEqual((result["differences"], code), ([], 5), result)

    def test_the_passes_avoid_what_the_units_toybox_gets_wrong(self):
        for name, command in install.VERIFY_PASSES.items():
            with self.subTest(name):
                # Its find never runs `-exec ... {} +`; its stat %N prints link targets unterminated.
                self.assertNotIn("{} +", command)
                self.assertNotIn("%N", command)
                self.assertTrue(command.endswith(f"echo {install.VERIFY_MARKER}$?")
                                or command.endswith(f"echo {install.VERIFY_MARKER}${{PIPESTATUS[0]}}"))


def mirror_copy(root, files, links=(), skipped=(), padded=(), counts=None, end=b"\0" * 1024, extra=(),
                late_folders=()):
    """A device-files transfer of ROOT as Mirror Home writes it: folders, files and links, then
    MIRROR-FILES.json counting them, then END (two empty blocks)."""
    prefix = "" if root == "/" else root.strip("/") + "/"
    names = [prefix + name for name in (*files, *(name for name, _ in links))]
    folders = sorted({"/".join(name.split("/")[:depth]) for name in names for depth in range(1, name.count("/") + 1)}
                     | ({root.strip("/")} if prefix else set()))
    stream = io.BytesIO()
    tar = tarfile.open(fileobj=stream, mode="w", format=tarfile.GNU_FORMAT)

    def add(name, kind, data=b"", target=""):
        info = tarfile.TarInfo(name)
        info.type, info.size, info.linkname = kind, len(data), target
        tar.addfile(info, io.BytesIO(data) if data else None)

    for folder in folders:
        if folder not in late_folders:
            add(folder, tarfile.DIRTYPE)
    for name, data in files.items():
        add(prefix + name, tarfile.REGTYPE, b"\0" * len(data) if name in padded else data)
    for name, target in links:
        add(prefix + name, tarfile.SYMTYPE, target=target)
    for name in extra:
        add(name, tarfile.REGTYPE, b"x")
    for folder in late_folders:
        add(folder, tarfile.DIRTYPE)
    whole = {name: data for name, data in files.items() if name not in padded}
    report = {"schema": "mirror-files/1", "root": root, "files": len(whole), "folders": len(folders),
              "links": len(links), "bytes": sum(map(len, whole.values())), **(counts or {}),
              "skipped": [{"path": path, "reason": reason} for path, reason in skipped]
              + [{"path": f"/{prefix}{name}", "reason": "read ended early; padded with zeros"} for name in padded]}
    add("MIRROR-FILES.json", tarfile.REGTYPE, json.dumps(report).encode())
    return stream.getvalue() + end


UNIT_RAMDISK = {"file_contexts": b"/system(/.*)? u:object_r:system_file:s0\n", "init.rc": b"on boot\n"}
UNIT_SYSTEM = {"lib/modules/wlan.ko": b"module", "bin/qseecomd": b"daemon", "build.prop": b"ro.build.id=MMB29M\n"}
UNIT_RAMDISK_SKIPPED = [("/system", "another file system"), ("/adb_keys", "never sent")]


class Copy(unittest.TestCase):
    def setUp(self):
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())) / "unit"
        self.folder.mkdir(mode=0o700)
        self.progress = unittest.mock.Mock()

    def copy(self, *streams):
        calls = []

        def open_root(root):
            calls.append(root)
            return io.BytesIO(streams[len(calls) - 1])

        result = install.copy_files(open_root, self.folder, self.progress)
        return result, calls

    def whole(self):
        return mirror_copy("/", UNIT_RAMDISK, skipped=UNIT_RAMDISK_SKIPPED), mirror_copy("/system", UNIT_SYSTEM)

    def test_two_whole_copies_are_put_in_place_and_listed_for_sha256sum(self):
        ramdisk, system = self.whole()
        result, calls = self.copy(ramdisk, system)
        self.assertEqual(result["verdict"], install.COPIED, result)
        self.assertEqual(calls, ["/", "/system"])
        self.assertEqual((self.folder / "ramdisk.tar").read_bytes(), ramdisk)
        self.assertEqual((self.folder / "system.tar").read_bytes(), system)
        self.assertEqual((self.folder / "SHA256SUMS").read_bytes().decode(),
                         f"{hashlib.sha256(ramdisk).hexdigest()}  ramdisk.tar\n"
                         f"{hashlib.sha256(system).hexdigest()}  system.tar\n")
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["SHA256SUMS", "ramdisk.tar", "system.tar"])
        self.assertEqual(result["copies"][0]["unread"], [])  # the ramdisk's mounts and /adb_keys are left out by design
        self.assertEqual(result["copies"][1]["files"], 3)

    def test_a_cut_off_system_copy_keeps_the_earlier_pair_and_its_sums(self):
        ramdisk, system = self.whole()
        earlier = {"ramdisk.tar": b"earlier ramdisk", "system.tar": b"earlier system", "SHA256SUMS": b"earlier"}
        for name, data in earlier.items():
            (self.folder / name).write_bytes(data)
        for cut in (len(system) // 2, len(system) - 1024, len(system) - 512, len(system) - 1):
            with self.subTest(cut=cut):
                result, _ = self.copy(ramdisk, system[:cut])
                self.assertEqual(result["verdict"], install.AGAIN, result)
                self.assertEqual({path.name: path.read_bytes() for path in self.folder.iterdir()}, earlier)
        result, _ = self.copy(ramdisk, system + b"\0")
        self.assertEqual(result["verdict"], install.AGAIN, result)

    def test_while_the_new_pair_is_put_in_place_no_sums_list_a_mixed_pair(self):
        (self.folder / "SHA256SUMS").write_text("earlier")
        replace = os.replace

        def failing(source, target):
            if pathlib.Path(target).name == "system.tar":
                raise PermissionError("in use")
            replace(source, target)

        with unittest.mock.patch.object(install.os, "replace", side_effect=failing):
            with self.assertRaises(PermissionError):
                self.copy(*self.whole())
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["ramdisk.tar"])

    def test_a_copy_that_is_not_as_mirror_home_writes_one_is_copied_again(self):
        total = sum(map(len, UNIT_SYSTEM.values()))
        cases = {
            "appears twice": mirror_copy("/system", UNIT_SYSTEM, extra=["system/build.prop"],
                                         counts={"files": 4, "bytes": total + 1}),
            "'system/nowhere/x' comes before its folder": mirror_copy(
                "/system", UNIT_SYSTEM, extra=["system/nowhere/x"], counts={"files": 4, "bytes": total + 1}),
            "'system/lib/modules/wlan.ko' comes before its folder": mirror_copy(
                "/system", UNIT_SYSTEM, late_folders=["system/lib/modules"]),
            "does not match what it holds": mirror_copy("/system", UNIT_SYSTEM,
                                                        skipped=[("/system/bin/qseecomd", "Permission denied")]),
            "not a plain path under /system": mirror_copy(
                "/system", UNIT_SYSTEM, skipped=[("/system/lib/./modules/extra.ko", "Permission denied")]),
            "reports a path twice": mirror_copy(
                "/system", UNIT_SYSTEM, skipped=[("/system/bin/x", "Permission denied"),
                                                 ("/system/bin/x", "read ended early; padded with zeros")]),
        }
        for why, system in cases.items():
            with self.subTest(why):
                result, _ = self.copy(self.whole()[0], system)
                self.assertEqual(result["verdict"], install.AGAIN, result)
                self.assertIn(why, result["copies"][1]["problem"])
        not_entered = mirror_copy("/system", UNIT_SYSTEM, skipped=[("/system/lib", "folder cannot be listed")])
        result, _ = self.copy(self.whole()[0], not_entered)
        self.assertEqual(result["verdict"], install.AGAIN, result)
        unlisted_root = mirror_copy("/", UNIT_RAMDISK, skipped=[("/", "folder cannot be listed")])
        result, calls = self.copy(unlisted_root, self.whole()[1])
        self.assertEqual((result["verdict"], calls), (install.AGAIN, ["/"]), result)
        padded_but_absent = mirror_copy("/system", UNIT_SYSTEM,
                                        skipped=[("/system/gone", "read ended early; padded with zeros")])
        result, _ = self.copy(self.whole()[0], padded_but_absent)
        self.assertEqual(result["verdict"], install.AGAIN, result)
        denied_but_there = mirror_copy("/", UNIT_RAMDISK, skipped=[("/file_contexts", "Permission denied")])
        result, calls = self.copy(denied_but_there, self.whole()[1])
        self.assertEqual((result["verdict"], calls), (install.AGAIN, ["/"]), result)

    def test_a_copy_that_does_not_hold_what_mirror_home_counted_is_copied_again(self):
        for counts in ({"files": 4}, {"bytes": 1}, {"folders": 0}, {"links": 1}):
            with self.subTest(counts):
                result, _ = self.copy(self.whole()[0], mirror_copy("/system", UNIT_SYSTEM, counts=counts))
                self.assertEqual(result["verdict"], install.AGAIN, result)
                self.assertIn("counted", result["copies"][1]["problem"])

    def test_the_ramdisk_needs_file_contexts_in_full_before_system_is_copied(self):
        cases = {
            install.STOP: mirror_copy("/", {"init.rc": b"on boot\n"},
                                      skipped=[("/file_contexts", "Permission denied")]),
            install.AGAIN: mirror_copy("/", UNIT_RAMDISK, padded=["file_contexts"]),
        }
        for verdict, ramdisk in cases.items():
            with self.subTest(verdict):
                result, calls = self.copy(ramdisk, self.whole()[1])
                self.assertEqual(result["verdict"], verdict, result)
                self.assertEqual(calls, ["/"])
                self.assertIn("file_contexts", result["copies"][0]["problem"])

    def test_system_must_pass_the_builds_own_refusal_of_unread_kernel_modules(self):
        denied = mirror_copy("/system", UNIT_SYSTEM, skipped=[("/system/lib/modules/pronto", "Permission denied")])
        partial = mirror_copy("/system", UNIT_SYSTEM, padded=["lib/modules/wlan.ko"])
        for verdict, system in ((install.STOP, denied), (install.AGAIN, partial)):
            with self.subTest(verdict):
                result, _ = self.copy(self.whole()[0], system)
                self.assertEqual(result["verdict"], verdict, result)
                self.assertIn("kernel modules were not all read", result["copies"][1]["problem"])
        listed = mirror_copy("/system", UNIT_SYSTEM, skipped=[("/system/bin/time_daemon", "Permission denied")])
        result, _ = self.copy(self.whole()[0], listed)
        self.assertEqual(result["verdict"], install.COPIED, result)
        self.assertEqual(result["copies"][1]["unread"], [["/system/bin/time_daemon", "Permission denied"]])
        without = {name: data for name, data in UNIT_SYSTEM.items() if not name.endswith(".ko")}
        result, _ = self.copy(self.whole()[0], mirror_copy("/system", without))
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("no kernel modules", result["copies"][1]["problem"])

    def test_names_the_build_host_must_not_unpack_are_a_stop(self):
        for name in ("etc/passwd", "system/../x", "/system/x"):
            with self.subTest(name):
                result, _ = self.copy(self.whole()[0], mirror_copy("/system", UNIT_SYSTEM, extra=[name]))
                self.assertEqual(result["verdict"], install.STOP, result)
        result, calls = self.copy(mirror_copy("/", UNIT_RAMDISK, extra=["."]), self.whole()[1])
        self.assertEqual((result["verdict"], calls), (install.STOP, ["/"]), result)

    def test_a_manifest_of_another_root_is_a_stop(self):
        result, calls = self.copy(mirror_copy("/system", UNIT_SYSTEM), self.whole()[1])
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertEqual(calls, ["/"])

    def test_a_copy_that_changed_on_disk_is_refused(self):
        with unittest.mock.patch.object(install, "file_sha256", return_value="0" * 64):
            with self.assertRaisesRegex(RuntimeError, "differs from what was received"):
                self.copy(*self.whole())
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_the_folder_may_not_be_inside_a_git_checkout(self):
        (self.folder / ".git").mkdir()
        with self.assertRaisesRegex(RuntimeError, "inside a git checkout"):
            install.prepare_folder(self.folder / "board")
        self.assertFalse((self.folder / "board").exists())

    def test_git_named_elsewhere_by_its_environment_is_refused(self):
        for key in ("GIT_DIR", "GIT_WORK_TREE"):
            with self.subTest(key), unittest.mock.patch.dict(os.environ, {key: str(self.folder / "elsewhere")}):
                with self.assertRaisesRegex(RuntimeError, f"{key} is set"):
                    install.prepare_folder(self.folder.parent / "new")
                self.assertFalse((self.folder.parent / "new").exists())

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_the_copies_are_private_from_their_first_byte(self):
        os.chmod(self.folder, 0o755)
        with self.assertRaisesRegex(RuntimeError, "make it private"):
            install.prepare_folder(self.folder)
        made = install.prepare_folder(self.folder.parent / "new")
        self.assertEqual(made.stat().st_mode & 0o777, 0o700)
        os.chmod(self.folder, 0o700)
        modes = []
        names = dict(install.COPIES)
        self.progress.side_effect = lambda root, received: received and modes.append(
            (self.folder / f"{names[root]}.part").stat().st_mode & 0o777)
        old_umask = os.umask(0)
        try:
            (self.folder / "SHA256SUMS.part").symlink_to(self.folder / "system.tar")
            result, _ = self.copy(*self.whole())
        finally:
            os.umask(old_umask)
        self.assertEqual(result["verdict"], install.COPIED, result)
        self.assertEqual(modes, [0o600, 0o600])
        for name in ("ramdisk.tar", "system.tar", "SHA256SUMS"):
            self.assertEqual((self.folder / name).stat().st_mode & 0o777, 0o600, name)
        self.assertEqual((self.folder / "system.tar").read_bytes(), self.whole()[1])

    def test_the_token_goes_to_the_unit_only_never_through_a_proxy_or_a_redirect(self):
        import http.server
        import threading
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.server.server_port, self.headers.get("Authorization")))
                if self.server is unit:
                    self.send_response(302)
                    self.send_header("Location", f"http://127.0.0.1:{elsewhere.server_port}/files")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()

            def log_message(self, *arguments):
                pass

        unit = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        elsewhere = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        for server in (unit, elsewhere):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        proxies = {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "no_proxy": "",
                   "NO_PROXY": ""}
        with unittest.mock.patch.dict(os.environ, proxies):
            open_root = install.files_opener({"host": "127.0.0.1", "port": unit.server_port, "token": "secret"})
            with self.assertRaisesRegex(RuntimeError, "answered 302"):
                open_root("/system")
        self.assertEqual(seen, [(unit.server_port, "Bearer secret")])

    def test_mirror_homes_refusals_are_named(self):
        import urllib.error
        refusal = urllib.error.HTTPError("http://mirror", 409, "Conflict", {}, None)
        with unittest.mock.patch("urllib.request.OpenerDirector.open", side_effect=refusal):
            open_root = install.files_opener({"host": "10.0.0.2", "token": "t"})
            with self.assertRaisesRegex(RuntimeError, "already sending a copy"):
                open_root("/system")

    def test_the_stage_answers_with_its_exit_codes(self):
        config = self.folder.parent / "mirror.json"
        config.write_text(json.dumps({"host": "10.0.0.2", "token": "t"}))
        ramdisk, system = self.whole()
        stop = mirror_copy("/", {"init.rc": b"x"})
        for code, streams in ((0, (ramdisk, system)), (1, (ramdisk, system[:100])), (3, (stop,))):
            with self.subTest(code):
                feed = iter(streams)
                with unittest.mock.patch.object(install, "files_opener",
                                                return_value=lambda root: io.BytesIO(next(feed))), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(install.main(["copy", "--mirror", str(config), "--to", str(self.folder)]), code)


BUILD_TOKEN = b"x" * 43
BUILD_DIGEST = hashlib.sha256(BUILD_TOKEN).hexdigest()
BOOTSTRAP_CHECK = f"""\
0078a8:                      |[0078a8] dev.mirror.repurpose.updater.OtaAuthenticator.requireBootstrapToken:(Ljava/lang/String;)V
0078b8: 1a00 3e00            |0000: const-string v0, "{BUILD_DIGEST}" // string@003e
0078bc: 7120 a800 0100       |0002: invoke-static {{v1, v0}}, Ldev/mirror/repurpose/updater/OtaAuthenticator;.bootstrapTokenMatches:(Ljava/lang/String;Ljava/lang/String;)Z // method@00a8
"""


def apk(name="app") -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(zipfile.ZipInfo("AndroidManifest.xml", date_time=(2026, 1, 1, 0, 0, 0)), name)
        if name == "MirrorUpdater.apk":
            archive.writestr(zipfile.ZipInfo("classes.dex"), b"test code")
    return stream.getvalue()


RELEASE_KEY = ("ab" * 32,)
APP_IDENTITIES = {apk("MirrorHome.apk"): ("dev.mirror.repurpose", "2.3.0-dev.32", RELEASE_KEY),
                  apk("MirrorUpdater.apk"): ("dev.mirror.repurpose.updater", "1.4.1", RELEASE_KEY)}
INCOMING = "/home/o/silvering/units/msm8916-gtest/.incoming/run.Ab3dE5g7"
BUILT_RESULT = {"image": "silvering-userdebug-20261201-100000", "folder": "/home/mac/silvering/images/"
                "silvering-userdebug-20261201-100000", "sha256": ["ab" * 32, "system.img"],
                "unread": ["/system/etc/wifi/macaddr.conf", "/system/bin/qseecomd"]}


def unit_copies(folder, system_files=None, links=(("lib/modules/wlan.ko", "pronto/pronto_wlan.ko"),)):
    """The two copies and SHA256SUMS as `copy` leaves them, /system holding the test kernel's Wi-Fi module."""
    system = mirror_copy("/system", system_files or {"lib/modules/pronto/pronto_wlan.ko": module(),
                                                     "build.prop": b"ro.build.id=MMB29M\n"}, links=links)
    ramdisk = mirror_copy("/", UNIT_RAMDISK, skipped=UNIT_RAMDISK_SKIPPED)
    (folder / "ramdisk.tar").write_bytes(ramdisk)
    (folder / "system.tar").write_bytes(system)
    (folder / "SHA256SUMS").write_bytes(f"{hashlib.sha256(ramdisk).hexdigest()}  ramdisk.tar\n"
                                        f"{hashlib.sha256(system).hexdigest()}  system.tar\n".encode())


def use_apps(test: unittest.TestCase) -> dict:
    """Mirror Home and the supervisor as two small apps, which aapt is made to read as the real ones."""
    base = pathlib.Path(test.enterContext(tempfile.TemporaryDirectory()))
    apps = {}
    for name in ("MirrorHome.apk", "MirrorUpdater.apk"):
        apps[name] = base / f"{name}-release.apk"
        apps[name].write_bytes(apk(name))
    identity = unittest.mock.patch.object(install, "app_identity",
                                          side_effect=lambda path: APP_IDENTITIES[pathlib.Path(path).read_bytes()])
    identity.start()
    test.addCleanup(identity.stop)
    test.bootstrap = base / "bootstrap.txt"
    test.bootstrap.write_bytes(BUILD_TOKEN + b"\r\n")
    test.disassemble = test.enterContext(unittest.mock.patch("dex_guard.disassemble", return_value=BOOTSTRAP_CHECK))
    return apps


class Build(unittest.TestCase):
    def setUp(self):
        base = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = base / "unit"
        self.folder.mkdir(mode=0o700)
        unit_copies(self.folder)
        self.apps = use_apps(self)
        use_profiles(self, PROFILE)
        commit = unittest.mock.patch.object(install, "local_commit", return_value="c" * 40)
        commit.start()
        self.addCleanup(commit.stop)
        self.held = {}
        self.sent = []
        self.runs = []
        self.answer = (0, [("result", json.dumps(BUILT_RESULT)), ("keys", "/home/o/silvering/keys")])

    def run_script(self, script, arguments):
        self.runs.append((script, arguments))
        if script is install.BUILD_PREPARE:
            return 0, [("have", f"{name} {digest}") for name, digest in self.held.items()] + [("ready", INCOMING)]
        return self.answer

    def send(self, paths, target):
        self.sent.append(([(path.name, path.read_bytes()) for path in paths], target))
        return 0

    def build(self, approved=None):
        return install.build_image(self.folder, self.run_script, self.send, "~/silvering", "~/mirror-repurpose",
                                   self.apps, self.bootstrap, approved, lambda line: None)

    def test_only_the_digests_use_in_the_staged_supervisor_counts(self):
        approved = self.folder / install.APPROVED
        approved.write_text("/system/bin/qseecomd\n/system/etc/wifi/macaddr.conf\n")
        placeholder = BOOTSTRAP_CHECK.replace(BUILD_DIGEST, "a" * 64) + BUILD_DIGEST
        for mode in (None, approved):
            for code in (placeholder, BOOTSTRAP_CHECK.replace("requireBootstrapToken", "unused"),
                         BOOTSTRAP_CHECK.replace("{v1, v0}", "{v0, v1}"), BOOTSTRAP_CHECK * 2, ""):
                with self.subTest(approved=bool(mode), code=code):
                    self.disassemble.return_value = code
                    result = self.build(mode)
                    self.assertEqual((result["verdict"], self.runs, self.sent), (install.STOP, [], []))
                    self.assertIn("build-supervisor", result["problem"])
                    self.assertNotIn(BUILD_DIGEST, json.dumps(result))
                    self.assertNotIn(BUILD_TOKEN.decode(), json.dumps(result))
        path, = self.disassemble.call_args.args
        self.assertEqual((path.parent.parent, path.name), (self.folder, "MirrorUpdater.apk"))
        self.disassemble.side_effect = RuntimeError(BUILD_DIGEST)
        problem = self.build()["problem"]
        self.assertIn("dexdump", problem)
        self.assertNotIn(BUILD_DIGEST, problem)
        self.assertEqual(self.runs, [])

    def test_secret_must_already_exist_and_be_usable_by_pair(self):
        self.bootstrap.unlink()
        self.assertEqual(self.build()["verdict"], install.STOP)
        self.assertFalse(self.bootstrap.exists())
        for data in (b"", b"?" * 39, b"?" * 129, b"\xff", BUILD_TOKEN + b"\nsecond", b"y" * 43):
            with self.subTest(data=data):
                self.bootstrap.write_bytes(data)
                self.assertEqual(self.build()["verdict"], install.STOP)
                self.assertEqual(self.bootstrap.read_bytes(), data)
        self.bootstrap = self.folder / install.PROPOSED
        self.bootstrap.write_bytes(BUILD_TOKEN)
        self.assertEqual(self.build()["verdict"], install.STOP)
        self.assertEqual((self.runs, self.sent), ([], []))

    def test_a_changed_bootstrap_file_stops_the_build_before_naming_an_image(self):
        def send(paths, target):
            self.bootstrap.write_bytes(b"y" * 43)
            return 0

        with unittest.mock.patch.object(self, "send", side_effect=send):
            result = self.build()
        self.assertEqual((result["verdict"], result["image"]), (install.STOP, None))
        self.assertIn("changed during", result["problem"])

    def test_a_test_build_sends_everything_under_the_names_the_build_takes_and_names_its_image(self):
        result = self.build()
        self.assertEqual(result["verdict"], install.BUILT, result)
        self.assertEqual((result["profile"], result["kernelRelease"], result["mode"]), ("msm8916-gtest", KERNEL, "test"))
        self.assertEqual(result["unread"], ["/system/bin/qseecomd", "/system/etc/wifi/macaddr.conf"])
        self.assertEqual((result["sha256"], result["keys"]), ("ab" * 32, "/home/o/silvering/keys"))
        (sent, target), = self.sent
        self.assertEqual(target, INCOMING)
        self.assertEqual(dict(sent), {
            "ramdisk.tar": (self.folder / "ramdisk.tar").read_bytes(), "system.tar": (self.folder / "system.tar").read_bytes(),
            "SHA256SUMS": (self.folder / "SHA256SUMS").read_bytes(),
            "MirrorHome.apk": apk("MirrorHome.apk"), "MirrorUpdater.apk": apk("MirrorUpdater.apk")})
        (prepare, checked), (run, arguments) = self.runs
        self.assertIs(prepare, install.BUILD_PREPARE)
        self.assertEqual(checked, ["~/silvering", "~/mirror-repurpose", "msm8916-gtest", "c" * 40])
        self.assertIs(run, install.BUILD_RUN)
        self.assertEqual(arguments[:6], ["~/silvering", "~/mirror-repurpose", "msm8916-gtest", "test", "c" * 40, INCOMING])
        self.assertEqual(dict(pair.split("=") for pair in arguments[6:]),
                         {name: hashlib.sha256(data).hexdigest() for name, data in sent})
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()),
                         [".copy.lock", "SHA256SUMS", "ramdisk.tar", "system.tar"])

    def test_only_what_the_build_host_lacks_is_sent(self):
        self.held = {"system.tar": install.file_sha256(self.folder / "system.tar"),
                     "MirrorHome.apk": hashlib.sha256(apk("MirrorHome.apk")).hexdigest(),
                     "ramdisk.tar": "0" * 64}
        result = self.build()
        self.assertEqual(result["verdict"], install.BUILT, result)
        self.assertEqual(result["sent"], ["ramdisk.tar", "SHA256SUMS", "MirrorUpdater.apk"])
        self.held = {name: install.file_sha256(path) for name, path in
                     (("ramdisk.tar", self.folder / "ramdisk.tar"), ("system.tar", self.folder / "system.tar"),
                      ("SHA256SUMS", self.folder / "SHA256SUMS"), *self.apps.items())}
        self.sent.clear()
        self.assertEqual(self.build()["sent"], [])
        self.assertEqual(self.sent, [])

    def test_copies_that_differ_from_their_sums_are_copied_again_and_nothing_is_sent(self):
        cases = {
            "differs from SHA256SUMS": lambda: (self.folder / "system.tar").write_bytes(b"changed"),
            "not as `copy` writes it": lambda: (self.folder / "SHA256SUMS").write_bytes(
                (self.folder / "SHA256SUMS").read_bytes() + b"extra\n"),
            "holds no SHA256SUMS": lambda: (self.folder / "SHA256SUMS").unlink(),
        }
        for why, damage in cases.items():
            with self.subTest(why):
                unit_copies(self.folder)
                damage()
                result = self.build()
                self.assertEqual(result["verdict"], install.AGAIN, result)
                self.assertIn(why, result["problem"])
                self.assertEqual((self.runs, self.sent), ([], []))

    def test_a_copy_running_into_the_folder_holds_the_build_back(self):
        with unittest.mock.patch.object(install, "lock", side_effect=OSError("held")):
            result = self.build()
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertIn("a copy into this folder is running", result["problem"])
        self.assertEqual(self.runs, [])

    @unittest.skipIf(os.name == "nt", "folder modes are POSIX")
    def test_a_folder_others_may_read_is_a_stop(self):
        self.folder.chmod(0o755)
        result = self.build()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("others may read", result["problem"])

    def test_the_profile_is_the_one_naming_the_copys_own_wifi_module(self):
        other = module(vermagic="3.10.49-perf-gother SMP preempt mod_unload modversions aarch64")
        cases = {
            "no board profile names": dict(system_files={"lib/modules/pronto/pronto_wlan.ko": other}),
            "holds no /system/lib/modules/wlan.ko": dict(links=()),
            "links outside /system": dict(links=(("lib/modules/wlan.ko", "../../../vendor/wlan.ko"),)),
            "loads aarch64 modules": dict(system_files={"lib/modules/pronto/pronto_wlan.ko": module(elf_class=1)}),
        }
        for why, copies in cases.items():
            with self.subTest(why):
                unit_copies(self.folder, **copies)
                result = self.build()
                self.assertEqual(result["verdict"], install.STOP, result)
                self.assertIn(why, result["problem"])
                self.assertEqual(self.runs, [])

    def test_the_wifi_module_is_found_through_a_linked_folder(self):
        for target in ("prima", "/system/lib/modules/prima", "../modules/prima"):
            with self.subTest(target):
                unit_copies(self.folder, system_files={"lib/modules/prima/wlan_real.ko": module()},
                            links=(("lib/modules/pronto", target), ("lib/modules/wlan.ko", "pronto/wlan_real.ko")))
                self.assertEqual(install.check_copy(self.folder / "system.tar", "/system")["verdict"], install.COPIED)
                result = self.build()
                self.assertEqual((result["verdict"], result["profile"]), (install.BUILT, "msm8916-gtest"), result)

    def test_an_app_that_is_missing_or_not_the_one_the_image_needs_is_a_stop(self):
        apps = {"old": ("dev.mirror.repurpose.updater", "1.4.0", RELEASE_KEY),
                "candidate": ("dev.mirror.repurpose.updater", "1.4.1-rc.1", RELEASE_KEY),
                "unsigned": ("dev.mirror.repurpose.updater", "1.4.1", ()),
                "other key": ("dev.mirror.repurpose.updater", "1.5.0", ("cd" * 32,))}
        for label, identity in apps.items():
            APP_IDENTITIES[apk(label)] = identity
            self.addCleanup(APP_IDENTITIES.pop, apk(label))
        cases = (("does not exist", "MirrorUpdater.apk", None),
                 ("is not an Android app", "MirrorUpdater.apk", b"not a zip"),
                 ("is dev.mirror.repurpose, not dev.mirror.repurpose.updater", "MirrorUpdater.apk",
                  apk("MirrorHome.apk")),
                 ("needs a release 1.4.1 or later", "MirrorUpdater.apk", apk("old")),
                 ("needs a release 1.4.1 or later", "MirrorUpdater.apk", apk("candidate")),
                 ("is not signed", "MirrorUpdater.apk", apk("unsigned")),
                 ("signed with different keys", "MirrorUpdater.apk", apk("other key")),
                 ("not dev.mirror.repurpose,", "MirrorHome.apk", apk("MirrorUpdater.apk")))
        for why, name, content in cases:
            with self.subTest(why):
                self.apps = use_apps(self) if content is not None else self.apps
                path = self.apps[name]
                path.unlink(missing_ok=True)
                if content is not None:
                    path.write_bytes(content)
                result = self.build()
                self.assertEqual(result["verdict"], install.STOP, result)
                self.assertIn(why, result["problem"])
                if why != "signed with different keys":
                    self.assertIn(str(path), result["problem"])
                self.assertEqual(self.runs, [])

    def test_the_build_hosts_refusals_and_failures_keep_their_meaning(self):
        cases = [((3, [("stop", "the build host's checkout is at x")]), install.STOP, "checkout is at x"),
                 ((1, [("again", "another build is running")]), install.AGAIN, "another build"),
                 ((255, []), install.AGAIN, "ssh exit 255"),
                 ((0, []), install.AGAIN, "did not say which"),
                 ((0, [("result", json.dumps({**BUILT_RESULT, "sha256": ["x", "system.img"]}))]), install.AGAIN,
                  "did not say which"),
                 ((0, [("result", json.dumps({**BUILT_RESULT, "image": "../x"}))]), install.AGAIN, "did not say which"),
                 ((0, [("result", json.dumps({**BUILT_RESULT, "folder": "/elsewhere/x"}))]), install.AGAIN,
                  "did not say which"),
                 ((3, [("log", "/l/build.log"), ("stop", "the build failed (exit 2)")]), install.STOP, "exit 2")]
        for answer, verdict, why in cases:
            with self.subTest(why=why, answer=answer):
                self.answer = answer
                result = self.build()
                self.assertEqual(result["verdict"], verdict, result)
                self.assertIn(why, result["problem"])
        self.assertEqual(result["log"], "/l/build.log")

    def test_the_build_host_must_name_this_runs_own_folder_for_the_files(self):
        for ready in ("/home/o/silvering/units/x/incoming", "/home/o/../.incoming/run.Ab3dE5g7",
                      "relative/.incoming/run.Ab3dE5g7", "/home/o/x/incoming.Ab3dE5g7"):
            with self.subTest(ready):
                with unittest.mock.patch.object(self, "run_script", return_value=(0, [("ready", ready)])):
                    result = self.build()
                self.assertEqual(result["verdict"], install.AGAIN, result)
                self.assertEqual(self.sent, [])

    def test_the_image_to_write_must_lack_exactly_the_approved_files(self):
        approved = self.folder.parent / "approved.txt"
        approved.write_text("# decided 2026-12-01\n/system/bin/qseecomd\n\n/system/etc/wifi/macaddr.conf\n")
        result = self.build(approved)
        self.assertEqual(result["verdict"], install.BUILT, result)
        self.assertEqual(result["mode"], "approved")
        self.assertEqual(self.runs[-1][1][3], "approved")
        self.assertEqual(dict(self.sent[0][0])["unread-approved.txt"], approved.read_bytes())
        approved.write_text("/system/bin/qseecomd\n")
        result = self.build(approved)
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("do not write it", result["problem"])
        approved.write_text("bin/qseecomd\n")
        result = self.build(approved)
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("not an absolute path", result["problem"])

    def test_the_stage_saves_the_test_builds_list_and_answers_with_its_exit_codes(self):
        self.enterContext(unittest.mock.patch.object(install, "DEFAULT_BOOTSTRAP", self.bootstrap))
        arguments = ["build", "--host", "builder", "--unit", str(self.folder),
                     "--mirror-home", str(self.apps["MirrorHome.apk"]), "--updater", str(self.apps["MirrorUpdater.apk"])]
        with unittest.mock.patch.object(install, "ssh_runner", return_value=self.run_script), \
                unittest.mock.patch.object(install, "scp_sender", return_value=self.send), \
                unittest.mock.patch.object(install.shutil, "which", return_value="/usr/bin/ssh"), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(install.main(arguments), 0)
            self.assertIn("Never write it", out.getvalue())
            self.assertIn("ab" * 32, out.getvalue())
            self.assertIn("back up its keys now (/home/o/silvering/keys)", out.getvalue())
            self.assertEqual((self.folder / install.PROPOSED).read_text(),
                             "/system/bin/qseecomd\n/system/etc/wifi/macaddr.conf\n")
            self.answer = (3, [("stop", "no")])
            self.assertEqual(install.main(arguments), 3)
            self.answer = (1, [("again", "busy")])
            self.assertEqual(install.main(arguments), 1)
            runs = len(self.runs)
            for refused in (["--host=-oProxyCommand=x"], ["--host", "b"], ["--host", "b", "--root", "~/a b"],
                            ["--host", "b1", "--checkout", "~/../x"]):
                with self.subTest(refused):
                    self.assertEqual(install.main(["build", "--unit", str(self.folder), *refused]), 1)
            self.assertEqual(len(self.runs), runs)

    def test_an_approved_build_names_its_image_for_fetch_and_a_test_build_keeps_that_name(self):
        approved = self.folder / install.APPROVED
        approved.write_text("/system/bin/qseecomd\n/system/etc/wifi/macaddr.conf\n")
        arguments = ["build", "--host", "builder", "--unit", str(self.folder),
                     "--bootstrap-file", str(self.bootstrap),
                     "--mirror-home", str(self.apps["MirrorHome.apk"]), "--updater", str(self.apps["MirrorUpdater.apk"])]
        with unittest.mock.patch.object(install, "ssh_runner", return_value=self.run_script), \
                unittest.mock.patch.object(install, "scp_sender", return_value=self.send), \
                unittest.mock.patch.object(install.shutil, "which", return_value="/usr/bin/ssh"), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(install.main(arguments + ["--approved", str(approved)]), 0)
            self.assertIn("Next: fetch", out.getvalue())
            record = install.read_image_record(self.folder)
            self.assertEqual(record, {"schema": install.IMAGE_RECORD_SCHEMA, "profile": "msm8916-gtest",
                                      "image": BUILT_RESULT["image"], "folder": BUILT_RESULT["folder"],
                                      "sha256": "ab" * 32, "approvedSha256": hashlib.sha256(approved.read_bytes()).hexdigest(),
                                      "copiesSha256": hashlib.sha256((self.folder / "SHA256SUMS").read_bytes()).hexdigest(),
                                      "unread": ["/system/bin/qseecomd", "/system/etc/wifi/macaddr.conf"]})
            self.assertEqual(install.main(arguments), 0)
            self.assertEqual(install.read_image_record(self.folder), record)
        self.assertFalse((self.folder / (install.IMAGE_RECORD + ".part")).exists())


@unittest.skipUnless(os.name != "nt" and all(map(shutil.which, ("bash", "git", "flock", "sha256sum", "tar", "python3"))),
                     "the build host's scripts run with bash")
class BuildHost(unittest.TestCase):
    """The build host's scripts, run by bash through stand-ins for ssh and scp, with a stand-in build.sh committed
    to a checkout."""

    FAKE_BUILD = textwrap.dedent("""\
        set -eu
        echo "building silvering-userdebug (systemimage) with 6 CPUs / 24g; log: $SILVERING_ROOT/logs/build-1.log"
        [ -n "${FAIL:-}" ] && { echo "make: *** [systemimage] Error 2"; exit 2; }
        if flock -n "$SILVERING_ROOT/build.lock" true; then lock=free; else lock=held; fi
        {
            echo "system=$SYSTEM_TAR"
            echo "allow=$ALLOW_UNREAD"
            [ "$ALLOW_UNREAD" = 1 ] || echo "list=$(tr '\\n' ',' < "$ALLOW_UNREAD")"
            echo "home=$(sha256sum < "$SILVERING_ROOT/apps/MirrorHome.apk" | cut -d' ' -f1)"
            echo "lock=$lock fd=${SILVERING_LOCK_FD:-}"
            echo "here=$(pwd -P) head=$(git rev-parse HEAD) recipe=committed"
            echo "keys=$SILVERING_KEYS"
        } > "$SILVERING_ROOT/seen"
        image=$SILVERING_ROOT/images/silvering-userdebug-20261201-100000
        [ -n "${KEEP_IMAGE:-}" ] || rm -rf "$image"
        mkdir -p "$image"
        echo '{"unread": [["/system/bin/qseecomd", "denied"]], "unreadBuildCopy": [["/system/etc/x", "denied"]]}' > "$image/unit.json"
        echo "$(printf 'ab%.0s' $(seq 32))  system.img" > "$image/system.img.sha256"
        echo "system.img: /images/silvering-userdebug-20261201-100000 (1.2G); contents, owners and modes checked"
        """)

    def setUp(self):
        self.base = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.base / "silvering"
        (self.root / "src" / ".repo").mkdir(parents=True)
        self.checkout = self.base / "checkout"
        (self.checkout / "silvering").mkdir(parents=True)
        (self.checkout / "silvering" / "build.sh").write_text(self.FAKE_BUILD)
        git = ["git", "-C", str(self.checkout), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q", str(self.checkout)], check=True)
        subprocess.run(git + ["add", "."], check=True)
        subprocess.run(git + ["commit", "-qm", "recipe"], check=True)
        self.commit = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        bin_folder = self.base / "bin"
        bin_folder.mkdir()
        tools = {
            # ssh [options] -- HOST COMMAND: runs COMMAND here
            "ssh": 'while [ "$1" != "--" ]; do shift; done; shift 2; exec sh -c "$1"',
            # scp -q [options] -- FILES... HOST:FOLDER/
            "scp": 'while [ "$1" != "--" ]; do shift; done; shift\n'
                   'for last; do :; done\n'
                   'while [ "$#" -gt 1 ]; do cp "$1" "${last#*:}"; shift; done',
            "docker": "exit 0",
        }
        for name, body in tools.items():
            (bin_folder / name).write_text("#!/bin/sh\n" + body + "\n")
            (bin_folder / name).chmod(0o755)
        environment = unittest.mock.patch.dict(os.environ, {"PATH": f"{bin_folder}:{os.environ['PATH']}"})
        environment.start()
        self.addCleanup(environment.stop)
        self.unit = self.base / "unit"
        self.unit.mkdir(mode=0o700)
        unit_copies(self.unit)
        self.apps = use_apps(self)
        use_profiles(self, PROFILE)
        commit = unittest.mock.patch.object(install, "local_commit", side_effect=lambda: self.commit)
        commit.start()
        self.addCleanup(commit.stop)
        self.shown = []

    def build(self, approved=None, send=None):
        return install.build_image(self.unit, install.ssh_runner("ssh", "host", self.shown.append),
                                   send or install.scp_sender("scp", "host"), str(self.root), str(self.checkout),
                                   self.apps, self.bootstrap, approved, lambda line: None)

    def seen(self):
        return dict(line.split("=", 1) for line in (self.root / "seen").read_text().splitlines()
                    for line in line.split(" "))

    def test_the_files_arrive_checked_the_ramdisk_is_unpacked_and_the_image_is_named(self):
        result = self.build()
        self.assertEqual(result["verdict"], install.BUILT, (result, self.shown))
        self.assertEqual(result["unread"], ["/system/bin/qseecomd", "/system/etc/x"])
        self.assertEqual((result["log"], result["keys"]), (f"{self.root}/logs/build-1.log", f"{self.root.resolve()}/keys"))
        self.assertEqual(self.seen()["keys"], f"{self.root.resolve()}/keys")
        unit = self.root / "units" / "msm8916-gtest"
        seen = self.seen()
        self.assertEqual((seen["system"], seen["allow"], seen["home"]),
                         (f"{unit}/system.tar", "1", hashlib.sha256(apk("MirrorHome.apk")).hexdigest()))
        self.assertEqual((unit / "system.tar").read_bytes(), (self.unit / "system.tar").read_bytes())
        self.assertEqual((self.root / "apps" / "MirrorUpdater.apk").read_bytes(), apk("MirrorUpdater.apk"))
        self.assertEqual((unit / "ramdisk" / "file_contexts").read_bytes(), UNIT_RAMDISK["file_contexts"])
        image = self.root / "images" / "silvering-userdebug-20261201-100000"
        self.assertEqual((image / "file_contexts").read_bytes(), UNIT_RAMDISK["file_contexts"])
        self.assertFalse((image / install.APPROVED).exists())  # a test image is never fetched
        self.assertEqual(list((unit / ".incoming").iterdir()), [])
        for folder in (self.root, self.root / "units", unit):
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700, folder)
        for name in ("ramdisk.tar", "system.tar", "SHA256SUMS", "ramdisk/file_contexts"):
            self.assertEqual(stat.S_IMODE((unit / name).stat().st_mode) & 0o077, 0, name)
        (unit / "system.tar").chmod(0o664)  # as an earlier scp left it
        self.assertEqual(self.build()["sent"], [])  # a second run sends nothing
        self.assertEqual(stat.S_IMODE((unit / "system.tar").stat().st_mode), 0o600)

    def test_the_build_runs_from_a_new_work_tree_of_the_commit_under_the_lock_the_files_were_checked_under(self):
        (self.checkout / "silvering" / "build.sh").write_text("echo changed in the checkout; exit 9\n")
        (self.checkout / "silvering" / "extra.mk").write_text("not committed")
        result = self.build()
        self.assertEqual(result["verdict"], install.BUILT, (result, self.shown))
        seen = self.seen()
        self.assertEqual((seen["head"], seen["recipe"], seen["lock"], seen["fd"]), (self.commit, "committed", "held", "9"))
        self.assertTrue(seen["here"].startswith(f"{self.root.resolve()}/worktrees/build."), seen)
        self.assertFalse(pathlib.Path(seen["here"]).exists())
        self.assertEqual(list((self.root / "worktrees").iterdir()), [])
        worktrees = subprocess.run(["git", "-C", str(self.checkout), "worktree", "list"], capture_output=True,
                                   text=True).stdout.splitlines()
        self.assertEqual(len(worktrees), 1, worktrees)

    def test_the_approved_build_takes_the_list_that_was_sent(self):
        approved = self.base / "approved.txt"
        approved.write_text("/system/bin/qseecomd\n/system/etc/x\n")
        result = self.build(approved)
        self.assertEqual(result["verdict"], install.BUILT, (result, self.shown))
        unit = self.root / "units" / "msm8916-gtest"
        seen = self.seen()
        self.assertEqual((seen["allow"], seen["list"]), (f"{unit}/unread-approved.txt", "/system/bin/qseecomd,/system/etc/x,"))
        self.assertEqual((unit / "unread-approved.txt").read_bytes(), approved.read_bytes())
        image = self.root / "images" / "silvering-userdebug-20261201-100000"
        self.assertEqual((image / install.APPROVED).read_bytes(), approved.read_bytes())
        self.assertEqual(result["approvedSha256"], hashlib.sha256(approved.read_bytes()).hexdigest())

    def test_an_image_folder_holding_the_marker_already_or_a_link_to_elsewhere_is_a_stop(self):
        approved = self.base / "approved.txt"
        approved.write_text("/system/bin/qseecomd\n/system/etc/x\n")
        image = self.root / "images" / "silvering-userdebug-20261201-100000"
        image.mkdir(parents=True)
        elsewhere = self.base / "elsewhere"
        elsewhere.write_text("keep")
        (image / install.APPROVED).symlink_to(elsewhere)
        with unittest.mock.patch.dict(os.environ, {"KEEP_IMAGE": "1"}):
            result = self.build(approved)
        self.assertEqual(result["verdict"], install.STOP, (result, self.shown))
        self.assertIn("an image folder is never reused", result["problem"])
        self.assertEqual(elsewhere.read_text(), "keep")
        self.assertFalse((image / "file_contexts").exists())
        shutil.rmtree(self.root / "images")
        (self.base / "other-images").mkdir()
        (self.root / "images").symlink_to(self.base / "other-images")
        (self.root / "seen").unlink(missing_ok=True)
        result = self.build(approved)
        self.assertEqual(result["verdict"], install.STOP, (result, self.shown))
        self.assertIn("images must not be a link", result["problem"])
        self.assertFalse((self.root / "seen").exists())
        self.assertEqual(list((self.base / "other-images").iterdir()), [])

    def test_a_file_changed_on_the_way_is_sent_again(self):
        send = install.scp_sender("scp", "host")

        def changing(paths, target):
            code = send(paths, target)
            pathlib.Path(target, "system.tar").write_bytes(b"changed")
            return code

        result = self.build(send=changing)
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertIn("system.tar arrived changed", result["problem"])
        self.assertFalse((self.root / "units" / "msm8916-gtest" / "system.tar").exists())

    def test_the_build_host_must_be_at_this_commit_with_the_units_folder_in_no_work_tree(self):
        self.commit = "0" * 40
        result = self.build()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("check out " + "0" * 40, result["problem"])
        self.commit = subprocess.run(["git", "-C", str(self.checkout), "rev-parse", "HEAD"], capture_output=True,
                                     text=True).stdout.strip()
        (self.root / ".git").mkdir()
        result = self.build()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("inside a git work tree", result["problem"])
        (self.root / ".git").rmdir()
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        shutil.rmtree(self.root / "units" / "msm8916-gtest")
        (self.root / "units" / "msm8916-gtest").symlink_to(elsewhere)
        result = self.build()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("must not be a link", result["problem"])
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_a_failed_build_is_a_stop_with_its_log_and_a_held_lock_runs_again(self):
        with unittest.mock.patch.dict(os.environ, {"FAIL": "1"}):
            result = self.build()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("the build failed (exit 2)", result["problem"])
        self.assertEqual(result["log"], f"{self.root}/logs/build-1.log")
        self.assertIn("make: *** [systemimage] Error 2", self.shown)
        locker = subprocess.Popen(["flock", str(self.root / "build.lock"), "sleep", "30"])
        self.addCleanup(locker.wait)
        self.addCleanup(locker.kill)
        time.sleep(0.5)
        result = self.build()
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertIn("another build is running", result["problem"])
        self.assertEqual(list((self.root / "units" / "msm8916-gtest" / ".incoming").iterdir()), [])

    def test_keys_and_images_stay_out_of_work_trees_and_the_checkouts_own_scripts_as_committed(self):
        with unittest.mock.patch.dict(os.environ, {"SILVERING_KEYS": "../keys"}):
            result = self.build()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("name the keys' folder by its full path", result["problem"])
        with unittest.mock.patch.dict(os.environ, {"SILVERING_KEYS": str(self.checkout / "keys")}):
            result = self.build()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("inside a git work tree", result["problem"])
        self.assertFalse((self.checkout / "keys").exists())
        (self.root / "images").symlink_to(self.checkout)
        result = self.build()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("inside a git work tree", result["problem"])
        (self.root / "images").unlink()
        (self.checkout / "silvering" / "manifest").mkdir()
        (self.checkout / "silvering" / "manifest" / "default.xml").write_text("<manifest/>")
        result = self.build()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("differ from the commit", result["problem"])


def adb_key(name="owner@pc", low=0x5DEECE66D) -> bytes:
    """An adbkey.pub as adb writes one: base64 of a 2048-bit RSAPublicKey whose fields agree, then a name."""
    n = (1 << 2047) | low | 1
    blob = (struct.pack("<II", 64, -pow(n, -1, 1 << 32) % (1 << 32)) + n.to_bytes(256, "little")
            + pow(2, 4096, n).to_bytes(256, "little") + struct.pack("<I", 65537))
    return (base64.b64encode(blob).decode() + " " + name + "\n").encode()


USERDATA_TEST_BLOCKS = 64
# The partition a 64-block file system is made for: 16 KiB more for the encryption footer.
USERDATA_TEST_SIZE = USERDATA_TEST_BLOCKS * BLOCK + install.CRYPT_FOOTER


def userdata_image(key=None, usb=install.USB_CONFIG, key_mode=0o640, blocks=USERDATA_TEST_BLOCKS, key_label=None,
                   extra=False, twice=False) -> bytes:
    """A sparse userdata.img as userdata.sh makes it: /misc/adb/adb_keys and /property/persist.sys.usb.config,
    owned and labelled as the board makes them; ``extra`` adds a file userdata.sh never writes, ``twice`` a
    second folder named misc (holding nothing) after the first."""
    data, adb, prop = ("u:object_r:system_data_file:s0", "u:object_r:adb_keys_file:s0",
                       "u:object_r:property_data_file:s0")
    image = test_ext4image.Builder(blocks=blocks)
    image.directory(2, 2, 2, [("lost+found", 11), ("misc", 12), ("property", 15)] + ([("x", 17)] if extra else [])
                    + ([("misc", 18)] if twice else []), label=data)
    if twice:
        image.directory(18, 18, 2, [], mode=0o41771, uid=1000, gid=9998, label=data)
    image.directory(11, 11, 2, [], mode=0o40700, label=data)
    image.directory(12, 12, 2, [("adb", 13)], mode=0o41771, uid=1000, gid=9998, label=data)
    image.directory(13, 13, 12, [("adb_keys", 14)], mode=0o42750, uid=1000, gid=2000, label=adb)
    image.file(14, install.adb_key_line_text(adb_key()) if key is None else key, mode=0o100000 | key_mode,
               uid=1000, gid=2000, label=key_label or adb)
    image.directory(15, 15, 2, [("persist.sys.usb.config", 16)], mode=0o40700, label=prop)
    image.file(16, usb, mode=0o100600, label=prop)
    if extra:
        image.file(17, b"x", label=data)
    return encode_sparse(image.image(), BLOCK)


def userdata_range(test: unittest.TestCase) -> None:
    patcher = unittest.mock.patch.object(install, "USERDATA_RANGE", (1, 64 << 30))
    patcher.start()
    test.addCleanup(patcher.stop)


class Userdata(unittest.TestCase):
    REMOTE = "/home/owner/silvering/userdata/run.Ab12Cd34"

    def setUp(self):
        self.base = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.images = self.base / "images"
        self.images.mkdir()
        (self.images / "system.img").write_bytes(SYSTEM)
        (self.images / "system.img.sha256").write_text(f"{hashlib.sha256(SYSTEM).hexdigest()}  system.img\n")
        self.key = self.base / "adbkey.pub"
        self.key.write_bytes(adb_key())
        userdata_range(self)
        commit = unittest.mock.patch.object(install, "local_commit", return_value="c" * 40)
        commit.start()
        self.addCleanup(commit.stop)
        self.calls = []
        self.made = userdata_image()
        self.recorded = None

    def run_script(self, script, arguments):
        self.calls.append((script, arguments))
        if script == install.USERDATA_CLEAN:
            return 0, []
        sha256 = self.recorded or hashlib.sha256(self.made).hexdigest()
        return 0, [("image", "/home/owner/silvering/images/silvering-userdebug-1"), ("sha256", sha256),
                   ("result", self.REMOTE)]

    def fetch(self, paths, target):
        self.assertEqual(paths, [f"{self.REMOTE}/userdata.img", f"{self.REMOTE}/userdata.img.sha256"])
        (target / "userdata.img").write_bytes(self.made)
        (target / "userdata.img.sha256").write_text(f"{hashlib.sha256(self.made).hexdigest()}  userdata.img\n")
        return 0

    def make(self, size=f"{USERDATA_TEST_SIZE:#x}"):
        return install.make_userdata(self.images, self.run_script, self.fetch, "~/silvering", "~/mirror-repurpose",
                                     size, self.key, lambda line: None)

    def test_the_image_arrives_checked_with_this_computers_key_and_the_build_hosts_copy_is_removed(self):
        result = self.make()
        self.assertEqual(result["verdict"], install.MADE, result)
        self.assertEqual((self.images / "userdata.img").read_bytes(), self.made)
        self.assertEqual(result["sha256"], hashlib.sha256(self.made).hexdigest())
        self.assertEqual(sorted(entry.name for entry in self.images.iterdir()), sorted(install.IMAGE_FILES))
        (script, arguments), (clean, cleaned) = self.calls
        self.assertEqual(script, install.USERDATA_RUN)
        self.assertEqual(arguments, ["~/silvering", "~/mirror-repurpose", "c" * 40, hashlib.sha256(SYSTEM).hexdigest(),
                                     f"{USERDATA_TEST_SIZE:#x}", base64.b64encode(adb_key()).decode()])
        self.assertEqual((clean, cleaned), (install.USERDATA_CLEAN, ["~/silvering", self.REMOTE]))

    def test_an_image_that_is_not_the_one_userdata_sh_makes_for_this_partition_and_key_is_not_kept(self):
        cases = (
            ("another key", userdata_image(key=install.adb_key_line_text(adb_key(low=0x12345679))), None,
             install.STOP, "not this computer's ADB key"),
            ("another mode", userdata_image(key_mode=0o644), None, install.STOP, "not 1000:2000 100640"),
            ("another label", userdata_image(key_label="u:object_r:system_data_file:s0"), None, install.STOP,
             "labelled u:object_r:system_data_file:s0, not u:object_r:adb_keys_file:s0"),
            ("another file", userdata_image(extra=True), None, install.STOP, "not hold exactly what"),
            ("a name twice", userdata_image(twice=True), None, install.STOP, "names an entry twice"),
            ("another USB setting", userdata_image(usb=b"adb"), None, install.STOP, "not mtp,adb"),
            ("another partition", userdata_image(blocks=USERDATA_TEST_BLOCKS - 1), None, install.STOP,
             "not the 262144 bytes"),
            ("changed on the way", userdata_image(), "0" * 64, install.AGAIN, "the build host 000"),
        )
        for name, made, recorded, verdict, problem in cases:
            with self.subTest(name):
                self.calls, self.made, self.recorded = [], made, recorded
                result = self.make()
                self.assertEqual(result["verdict"], verdict, result)
                self.assertIn(problem, result["problem"])
                self.assertEqual(sorted(entry.name for entry in self.images.iterdir()),
                                 ["system.img", "system.img.sha256"])
                self.assertEqual(self.calls[-1][0], install.USERDATA_CLEAN)

    def test_only_a_run_folder_it_named_is_fetched_or_removed_and_nothing_replaces_a_userdata_img(self):
        self.REMOTE = "/home/owner/silvering/userdata/run.Ab/../.."
        result = self.make()
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertEqual([script for script, _ in self.calls], [install.USERDATA_RUN])
        self.REMOTE = Userdata.REMOTE
        fetch = self.fetch

        def another_run_first(paths, target):
            (self.images / "userdata.img").write_bytes(b"another run's")
            return fetch(paths, target)

        self.fetch = another_run_first
        result = self.make()
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertIn("gained a userdata.img", result["problem"])
        self.assertEqual((self.images / "userdata.img").read_bytes(), b"another run's")
        self.assertFalse((self.images / "userdata.img.sha256").exists())
        (self.images / "userdata.img").unlink()
        self.fetch, real_place = fetch, install.place_new

        def second_fails(source, target):
            if target.name.endswith(".sha256"):
                raise OSError("disk full")
            real_place(source, target)

        with unittest.mock.patch.object(install, "place_new", side_effect=second_fails):
            result = self.make()
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertEqual(sorted(entry.name for entry in self.images.iterdir()), ["system.img", "system.img.sha256"])

    def test_a_system_img_replaced_while_userdata_is_made_for_it_keeps_nothing(self):
        run_script = self.run_script

        def replacing(script, arguments):
            if script == install.USERDATA_RUN:
                other = system_image(blocks=33)
                (self.images / "system.img").write_bytes(other)
                (self.images / "system.img.sha256").write_text(f"{hashlib.sha256(other).hexdigest()}  system.img\n")
            return run_script(script, arguments)

        self.run_script = replacing
        result = self.make()
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertIn("system.img in", result["problem"])
        self.assertFalse((self.images / "userdata.img").exists())

    def test_nothing_reaches_the_build_host_without_a_size_a_key_and_a_checked_system_img(self):
        not_a_key = self.base / "not-a-key.pub"
        not_a_key.write_text("ssh-rsa AAAA owner\n")
        cases = (
            ("hex without 0x", lambda: self.make("4a000"), "with 0x"),
            ("not a key", lambda: install.make_userdata(self.images, self.run_script, self.fetch, "~/s", "~/c",
                                                        f"{USERDATA_TEST_SIZE:#x}", not_a_key, lambda line: None),
             "not an ADB public key"),
            ("no key", lambda: install.make_userdata(self.images, self.run_script, self.fetch, "~/s", "~/c",
                                                     f"{USERDATA_TEST_SIZE:#x}", self.base / "none.pub",
                                                     lambda line: None), "adb devices"),
        )
        with unittest.mock.patch.object(install, "USERDATA_RANGE", (1 << 30, 64 << 30)):
            result = self.make()
        self.assertIn("not between 1 and 64 GiB", result["problem"])
        for name, make, problem in cases:
            with self.subTest(name):
                result = make()
                self.assertEqual(result["verdict"], install.STOP, result)
                self.assertIn(problem, result["problem"])
        (self.images / "userdata.img").write_bytes(b"old")
        self.assertIn("already holds userdata.img", self.make()["problem"])
        (self.images / "userdata.img").unlink()
        (self.images / "system.img").write_bytes(SYSTEM[:-1])
        self.assertIn("no checked system.img", self.make()["problem"])
        self.assertEqual(self.calls, [])


@unittest.skipUnless(os.name != "nt" and all(map(shutil.which, ("bash", "git", "flock", "sha256sum", "base64"))),
                     "the build host's scripts need bash, git, flock, sha256sum and base64")
class UserdataHost(unittest.TestCase):
    """USERDATA_RUN and USERDATA_CLEAN run by bash through stand-ins for ssh and scp, with a stand-in
    userdata.sh committed to a checkout."""

    FAKE_USERDATA = textwrap.dedent("""\
        set -eu
        if flock -n "$SILVERING_ROOT/build.lock" true; then lock=free; else lock=held; fi
        echo "size=$1 contexts=$FILE_CONTEXTS lock=$lock here=$(pwd -P) head=$(git rev-parse HEAD)" \\
            "key=$(sha256sum < "$2" | cut -d' ' -f1)" > "$SILVERING_ROOT/seen"
        [ -n "${FAIL:-}" ] && { echo "e2fsck: bad"; exit 1; }
        cp "$TEST_USERDATA" "$3"
        ( cd "$(dirname "$3")" && sha256sum userdata.img > userdata.img.sha256 )
        echo "userdata: $3"
        """)

    def setUp(self):
        self.base = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.base / "silvering"
        (self.root / "src" / ".repo").mkdir(parents=True)
        self.image = self.root / "images" / "silvering-userdebug-1"
        self.image.mkdir(parents=True)
        (self.image / "system.img").write_bytes(SYSTEM)
        (self.image / "system.img.sha256").write_text(f"{hashlib.sha256(SYSTEM).hexdigest()}  system.img\n")
        (self.image / "file_contexts").write_bytes(UNIT_RAMDISK["file_contexts"])
        self.checkout = self.base / "checkout"
        (self.checkout / "silvering").mkdir(parents=True)
        (self.checkout / "silvering" / "userdata.sh").write_text(self.FAKE_USERDATA)
        git = ["git", "-C", str(self.checkout), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q", str(self.checkout)], check=True)
        subprocess.run(git + ["add", "."], check=True)
        subprocess.run(git + ["commit", "-qm", "recipe"], check=True)
        self.commit = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        bin_folder = self.base / "bin"
        bin_folder.mkdir()
        tools = {
            "ssh": 'while [ "$1" != "--" ]; do shift; done; shift 2; exec sh -c "$1"',
            # scp -q [options] -- HOST:FILES... FOLDER
            "scp": 'while [ "$1" != "--" ]; do shift; done; shift\n'
                   'for last; do :; done\n'
                   'while [ "$#" -gt 1 ]; do cp "${1#*:}" "$last"; shift; done',
            "docker": "exit 0",
        }
        for name, body in tools.items():
            (bin_folder / name).write_text("#!/bin/sh\n" + body + "\n")
            (bin_folder / name).chmod(0o755)
        self.made = self.base / "made.img"
        self.made.write_bytes(userdata_image())
        environment = unittest.mock.patch.dict(os.environ, {"PATH": f"{bin_folder}:{os.environ['PATH']}",
                                                            "TEST_USERDATA": str(self.made)})
        environment.start()
        self.addCleanup(environment.stop)
        self.images = self.base / "images"
        self.images.mkdir()
        shutil.copy(self.image / "system.img", self.images)
        shutil.copy(self.image / "system.img.sha256", self.images)
        self.key = self.base / "adbkey.pub"
        self.key.write_bytes(adb_key())
        userdata_range(self)
        commit = unittest.mock.patch.object(install, "local_commit", side_effect=lambda: self.commit)
        commit.start()
        self.addCleanup(commit.stop)
        self.shown = []

    def make(self):
        return install.make_userdata(self.images, install.ssh_runner("ssh", "host", self.shown.append),
                                     install.scp_fetcher("scp", "host"), str(self.root), str(self.checkout),
                                     f"{USERDATA_TEST_SIZE:#x}", self.key, lambda line: None)

    def seen(self):
        return dict(field.split("=", 1) for field in (self.root / "seen").read_text().split())

    def test_it_runs_from_a_work_tree_of_this_commit_under_the_lock_with_the_images_labels_and_leaves_nothing(self):
        (self.checkout / "silvering" / "userdata.sh").write_text("echo changed in the checkout; exit 9\n")
        result = self.make()
        self.assertEqual(result["verdict"], install.MADE, (result, self.shown))
        self.assertEqual(result["image"], str(self.image))
        self.assertEqual((self.images / "userdata.img").read_bytes(), self.made.read_bytes())
        seen = self.seen()
        self.assertEqual((seen["size"], seen["contexts"], seen["lock"], seen["head"], seen["key"]),
                         (f"{USERDATA_TEST_SIZE:#x}", f"{self.image}/file_contexts", "held", self.commit,
                          hashlib.sha256(adb_key()).hexdigest()))
        self.assertTrue(seen["here"].startswith(f"{self.root.resolve()}/worktrees/userdata."), seen)
        self.assertEqual(list((self.root / "userdata").iterdir()), [])
        self.assertEqual(list((self.root / "worktrees").iterdir()), [])
        self.assertEqual(stat.S_IMODE((self.root / "userdata").stat().st_mode), 0o700)

    def test_the_build_host_must_hold_the_image_with_its_labels_this_commit_and_a_free_lock(self):
        (self.image / "file_contexts").unlink()
        result = self.make()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("holds no file_contexts beside system.img", result["problem"])
        (self.image / "file_contexts").write_bytes(UNIT_RAMDISK["file_contexts"])
        self.commit = "0" * 40
        result = self.make()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("lacks this computer's commit", result["problem"])
        self.commit = subprocess.run(["git", "-C", str(self.checkout), "rev-parse", "HEAD"], capture_output=True,
                                     text=True).stdout.strip()
        (self.image / "system.img.sha256").write_text(f"{'0' * 64}  system.img\n")
        result = self.make()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("no folder in", result["problem"])
        (self.image / "system.img.sha256").write_text(f"{hashlib.sha256(SYSTEM).hexdigest()}  system.img\n")
        with unittest.mock.patch.dict(os.environ, {"FAIL": "1"}):
            result = self.make()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("userdata.sh failed (exit 1)", result["problem"])
        self.assertIn("e2fsck: bad", self.shown)
        locker = subprocess.Popen(["flock", str(self.root / "build.lock"), "sleep", "30"])
        self.addCleanup(locker.wait)
        self.addCleanup(locker.kill)
        time.sleep(0.5)
        result = self.make()
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertIn("a build is running", result["problem"])
        self.assertEqual(list((self.root / "userdata").iterdir()), [])
        self.assertEqual(sorted(entry.name for entry in self.images.iterdir()), ["system.img", "system.img.sha256"])

    def test_the_cleanup_removes_only_a_run_folder_and_a_linked_lock_is_refused(self):
        runner = install.ssh_runner("ssh", "host", self.shown.append)
        keep = self.root / "userdata" / "keep"
        keep.mkdir(parents=True)
        for crafted in (f"{self.root}/userdata/run.ab/../keep", f"{self.root}/userdata/run.Abcd1234/..",
                        f"{self.root}/userdata/../userdata/keep", f"{self.root}/other/run.Abcd1234"):
            code, marks = runner(install.USERDATA_CLEAN, [str(self.root), crafted])
            self.assertEqual((code, marks[0][0]), (3, "stop"), crafted)
        self.assertTrue(keep.is_dir())
        run = self.root / "userdata" / "run.Abcd1234"
        run.mkdir()
        self.assertEqual(runner(install.USERDATA_CLEAN, [str(self.root), str(run)]), (0, []))
        self.assertFalse(run.exists())
        (self.root / "build.lock").symlink_to(self.base / "elsewhere.lock")
        result = self.make()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("build.lock must not be a link", result["problem"])
        self.assertFalse((self.base / "elsewhere.lock").exists())


FETCH_FOLDER = "/home/owner/silvering/images/silvering-userdebug-20261204-090000"
FETCH_UNREAD = ["/system/bin/qseecomd", "/system/etc/x"]


def image_record(unit: pathlib.Path, folder=FETCH_FOLDER, sha256=None, profile="msm8916-gtest",
                 approved=b"/system/bin/qseecomd\n/system/etc/x\n") -> None:
    sums = unit / install.COPY_SUMS
    if not sums.exists():
        unit_copies(unit)
    install.save_image_record(unit, {"profile": profile, "image": folder.rsplit("/", 1)[1], "folder": folder,
                                     "sha256": sha256 or hashlib.sha256(SYSTEM).hexdigest(),
                                     "approvedSha256": hashlib.sha256(approved).hexdigest(),
                                     "copiesSha256": hashlib.sha256(sums.read_bytes()).hexdigest(),
                                     "unread": FETCH_UNREAD})


class Fetch(unittest.TestCase):
    def setUp(self):
        self.base = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.unit = self.base / "unit"
        self.unit.mkdir()
        image_record(self.unit)
        self.images = self.base / "images"
        use_profiles(self, PROFILE)
        self.calls = []
        self.unread = FETCH_UNREAD
        self.system = self.hashed = SYSTEM

    def run_script(self, script, arguments):
        self.calls.append((script, arguments))
        return 0, [("result", json.dumps(self.unread))]

    def fetch(self, paths, target):
        self.calls.append(("scp", paths))
        (target / "system.img").write_bytes(self.system)
        (target / "system.img.sha256").write_text(f"{hashlib.sha256(self.hashed).hexdigest()}  system.img\n")
        return 0

    def get(self):
        return install.fetch_image(self.unit, self.images, self.run_script, self.fetch, "~/silvering", lambda line: None)

    def assert_nothing_kept(self):
        self.assertEqual(list(self.images.iterdir()) if self.images.exists() else [], [])

    def test_the_approved_image_arrives_checked_into_a_new_folder(self):
        result = self.get()
        self.assertEqual(result["verdict"], install.FETCHED, result)
        self.assertEqual((result["sha256"], result["profile"], result["kernelRelease"], result["unread"]),
                         (hashlib.sha256(SYSTEM).hexdigest(), "msm8916-gtest", KERNEL, FETCH_UNREAD))
        self.assertEqual(sorted(entry.name for entry in self.images.iterdir()), ["system.img", "system.img.sha256"])
        self.assertEqual((self.images / "system.img").read_bytes(), SYSTEM)
        (check, arguments), (scp, paths) = self.calls
        self.assertIs(check, install.FETCH_CHECK)
        self.assertEqual(arguments, ["~/silvering", FETCH_FOLDER, hashlib.sha256(SYSTEM).hexdigest(),
                                     hashlib.sha256(b"/system/bin/qseecomd\n/system/etc/x\n").hexdigest()])
        self.assertEqual(paths, [f"{FETCH_FOLDER}/system.img", f"{FETCH_FOLDER}/system.img.sha256"])
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.images.stat().st_mode), 0o700)
        stops = []
        images, _ = install.check_images(self.images, stops, [])
        self.assertEqual((list(images), stops), (["system"], []))

    def test_only_an_image_an_approved_build_named_is_fetched_into_an_empty_folder_outside_a_checkout(self):
        (self.unit / install.IMAGE_RECORD).unlink()
        self.assertIn("a test image is never fetched", self.get()["problem"])
        image_record(self.unit, folder="/home/owner/silvering/images/../keys")
        self.assertIn("is not one build wrote", self.get()["problem"])
        image_record(self.unit)
        (self.unit / "system.tar").write_bytes(b"replaced")
        self.assertIn("differs from SHA256SUMS", self.get()["problem"])
        unit_copies(self.unit, system_files={"lib/modules/pronto/pronto_wlan.ko": module(),
                                             "build.prop": b"ro.build.id=ANOTHER\n"})
        self.assertIn("no longer holds the copies the image was built from", self.get()["problem"])
        (self.unit / install.COPY_SUMS).unlink()
        self.assertIn("holds no SHA256SUMS", self.get()["problem"])
        unit_copies(self.unit)
        image_record(self.unit)
        self.images.mkdir()
        (self.images / "userdata.img").write_bytes(b"old")
        self.assertIn("is not empty", self.get()["problem"])
        checkout = self.base / "checkout"
        (checkout / ".git").mkdir(parents=True)
        self.images = checkout / "images"
        self.assertIn("inside a git checkout", self.get()["problem"])
        self.assertEqual(self.calls, [])

    def test_an_image_that_is_not_the_one_build_named_is_not_kept(self):
        cases = (
            ("other unread files", lambda: setattr(self, "unread", ["/system/bin/qseecomd"]), install.STOP,
             "lacks other files than the approved build named"),
            ("changed on the way", lambda: setattr(self, "system", SYSTEM[:-1] + b"x"), install.AGAIN, "sha256 is"),
            ("another image", lambda: setattr(self, "system", system_image(blocks=33)), install.AGAIN, "sha256 is"),
            ("another profile", lambda: image_record(self.unit, profile="msm8916-other"), install.STOP,
             "made for profile msm8916-gtest, but the build named msm8916-other"),
            ("another kernel", lambda: (image_record(self.unit, sha256=hashlib.sha256(OTHER_KERNEL).hexdigest()),
                                        setattr(self, "system", OTHER_KERNEL), setattr(self, "hashed", OTHER_KERNEL)),
             install.STOP, "which no board profile names"),
        )
        for name, change, verdict, problem in cases:
            with self.subTest(name):
                self.calls, self.unread, self.system, self.hashed = [], FETCH_UNREAD, SYSTEM, SYSTEM
                image_record(self.unit)
                shutil.rmtree(self.images, ignore_errors=True)
                change()
                result = self.get()
                self.assertEqual(result["verdict"], verdict, result)
                self.assertIn(problem, result["problem"])
                self.assert_nothing_kept()

    def test_an_image_that_reads_differently_the_second_time_is_not_kept(self):
        real_check, reads = install.check_image, []

        def flipping(image, hash_file, kernel=False):
            reads.append(image)
            if len(reads) == 2:
                raise ValueError("system.img's sha256 is 00, but system.img.sha256 records ab")
            return real_check(image, hash_file, kernel)

        with unittest.mock.patch.object(install, "check_image", side_effect=flipping):
            result = self.get()
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertIn("test its memory", result["problem"])
        self.assertEqual(len(reads), 2)
        self.assert_nothing_kept()
        shutil.rmtree(self.images)
        reads.clear()
        with unittest.mock.patch.object(install, "check_image", side_effect=flipping), \
                unittest.mock.patch.object(pathlib.Path, "unlink", side_effect=PermissionError("in use")):
            result = self.get()
        self.assertEqual(result["verdict"], install.STOP, result)
        self.assertIn("system.img, system.img.sha256 could not be removed", result["problem"])
        shutil.rmtree(self.images)
        reads.clear()

        def interrupted(image, hash_file, kernel=False):
            reads.append(image)
            if len(reads) == 2:
                raise KeyboardInterrupt
            return real_check(image, hash_file, kernel)

        with unittest.mock.patch.object(install, "check_image", side_effect=interrupted), \
                self.assertRaises(KeyboardInterrupt):
            self.get()
        self.assert_nothing_kept()

    def test_an_interrupted_placement_keeps_nothing_it_placed_and_removes_nothing_else(self):
        real_place = install.place_new

        def interrupted_after(source, target):
            real_place(source, target)
            raise KeyboardInterrupt

        with unittest.mock.patch.object(install, "place_new", side_effect=interrupted_after), \
                self.assertRaises(KeyboardInterrupt):
            self.get()
        self.assert_nothing_kept()

        def another_first(source, target):
            if target.name.endswith(".sha256"):
                target.write_text("another run's")
            real_place(source, target)

        shutil.rmtree(self.images)
        with unittest.mock.patch.object(install, "place_new", side_effect=another_first):
            result = self.get()
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertEqual([entry.name for entry in self.images.iterdir()], ["system.img.sha256"])
        self.assertEqual((self.images / "system.img.sha256").read_text(), "another run's")

    def test_a_copy_running_into_the_unit_folder_holds_the_fetch_back(self):
        holder = (self.unit / install.COPY_LOCK).open("a+b")
        self.addCleanup(holder.close)
        install.lock(holder)  # another open file: flock and msvcrt refuse a second lock even in this process
        result = self.get()
        self.assertEqual(result["verdict"], install.AGAIN, result)
        self.assertIn("a copy into", result["problem"])
        self.assertEqual(self.calls, [])

    def test_the_stage_answers_with_its_exit_codes(self):
        arguments = ["fetch", "--host", "builder", "--unit", str(self.unit), "--images", str(self.images)]
        with unittest.mock.patch.object(install, "ssh_runner", return_value=self.run_script), \
                unittest.mock.patch.object(install, "scp_fetcher", return_value=self.fetch), \
                unittest.mock.patch.object(install.shutil, "which", return_value="/usr/bin/ssh"), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(install.main(arguments), 0)
            self.assertIn("plan --images", out.getvalue())
            self.assertEqual(install.main(arguments), 3)  # no longer empty
            self.assertEqual(install.main(["fetch", "--host", "b", "--unit", "u", "--images", "i"]), 1)


OTHER_KERNEL = system_image(content=module(vermagic="3.10.49-perf-gother SMP preempt mod_unload modversions aarch64"))


@unittest.skipUnless(os.name != "nt" and all(map(shutil.which, ("bash", "sha256sum", "python3"))),
                     "the build host's scripts need bash, sha256sum and python3")
class FetchHost(unittest.TestCase):
    """FETCH_CHECK run by bash through stand-ins for ssh and scp."""

    def setUp(self):
        self.base = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.base / "silvering"
        self.image = self.root / "images" / "silvering-userdebug-20261204-090000"
        self.image.mkdir(parents=True)
        (self.image / "system.img").write_bytes(SYSTEM)
        (self.image / "system.img.sha256").write_text(f"{hashlib.sha256(SYSTEM).hexdigest()}  system.img\n")
        (self.image / "unit.json").write_text(json.dumps({"unread": [["/system/bin/qseecomd", "denied"]],
                                                          "unreadBuildCopy": [["/system/etc/x", "denied"]]}))
        self.approved = b"/system/bin/qseecomd\n/system/etc/x\n"
        (self.image / install.APPROVED).write_bytes(self.approved)
        bin_folder = self.base / "bin"
        bin_folder.mkdir()
        tools = {
            "ssh": 'while [ "$1" != "--" ]; do shift; done; shift 2; exec sh -c "$1"',
            "scp": 'while [ "$1" != "--" ]; do shift; done; shift\n'
                   'for last; do :; done\n'
                   'while [ "$#" -gt 1 ]; do cp "${1#*:}" "$last"; shift; done',
        }
        for name, body in tools.items():
            (bin_folder / name).write_text("#!/bin/sh\n" + body + "\n")
            (bin_folder / name).chmod(0o755)
        environment = unittest.mock.patch.dict(os.environ, {"PATH": f"{bin_folder}:{os.environ['PATH']}"})
        environment.start()
        self.addCleanup(environment.stop)
        self.unit = self.base / "unit"
        self.unit.mkdir()
        image_record(self.unit, folder=str(self.image))
        self.images = self.base / "images"
        use_profiles(self, PROFILE)
        self.shown = []

    def get(self):
        shutil.rmtree(self.images, ignore_errors=True)
        return install.fetch_image(self.unit, self.images, install.ssh_runner("ssh", "host", self.shown.append),
                                   install.scp_fetcher("scp", "host"), str(self.root), lambda line: None)

    def test_the_build_host_shows_only_the_approved_image_it_still_holds_as_built(self):
        result = self.get()
        self.assertEqual(result["verdict"], install.FETCHED, (result, self.shown))
        self.assertEqual((self.images / "system.img").read_bytes(), SYSTEM)
        cases = (
            ("a test image", lambda: (self.image / install.APPROVED).unlink(), "no approved build made it"),
            ("another list", lambda: (self.image / install.APPROVED).write_bytes(b"/system/bin/qseecomd\n"),
             "another list of unread files"),
            ("a changed image", lambda: (self.image / "system.img").write_bytes(SYSTEM[:-1] + b"x"),
             "is not what its system.img.sha256 records"),
            ("another image", lambda: (self.image / "system.img.sha256").write_text(f"{'0' * 64}  system.img\n"),
             "does not record the sha256 build named"),
            ("a linked list", lambda: ((self.image / install.APPROVED).unlink(),
                                       (self.base / "list").write_bytes(self.approved),
                                       (self.image / install.APPROVED).symlink_to(self.base / "list")),
             "must not be a link"),
            ("elsewhere", lambda: image_record(self.unit, folder=str(self.base / "other" / "images" / "x")),
             "is not in"),
        )
        for name, change, problem in cases:
            with self.subTest(name):
                change()
                result = self.get()
                self.assertEqual(result["verdict"], install.STOP, result)
                self.assertIn(problem, result["problem"])
                self.assertEqual(list(self.images.iterdir()), [])
                self.setUp_image()

    def setUp_image(self):
        (self.image / install.APPROVED).unlink(missing_ok=True)
        (self.image / install.APPROVED).write_bytes(self.approved)
        (self.image / "system.img").write_bytes(SYSTEM)
        (self.image / "system.img.sha256").write_text(f"{hashlib.sha256(SYSTEM).hexdigest()}  system.img\n")
        image_record(self.unit, folder=str(self.image))


# As the API 23 emulator prints them (2026-12-05).
NO_OWNER = "Current Device Policy Manager state:\n  Enabled Device Admins (User 0):\n \n  mPasswordOwner=-1\n"
WITH_OWNER = ("Current Device Policy Manager state:\n  Device Owner: \n    admin=ComponentInfo{{{0}/}}\n    name=null\n\n"
              "  Enabled Device Admins (User 0):\n  {0}/.OtaDeviceAdminReceiver:\n    uid=10055\n\n"
              "  mPasswordOwner=-1\n")


def home_dump(user0: str = "", user10: str = "") -> str:
    return ("Activity Resolver Table:\n  Non-Data Actions:\n\nPermissions:\n"
            "  Permission [android.permission.ACCESS_FINE_LOCATION: granted=true] (1):\n\nPackages:\n"
            "  Package [dev.mirror.repurpose] (33fc2cd):\n    installPermissionsFixed=true installStatus=1\n"
            "    requested permissions:\n      android.permission.ACCESS_FINE_LOCATION\n"
            "    install permissions:\n      android.permission.INTERNET: granted=true\n"
            "    User 0:  installed=true hidden=false stopped=true notLaunched=true enabled=0\n"
            f"      runtime permissions:\n{user0}"
            + (f"    User 10:  installed=true\n      runtime permissions:\n{user10}" if user10 else "")
            + "\nDexopt state:\n  android.permission.ACCESS_FINE_LOCATION: granted=true\n")


GRANTED = "        android.permission.ACCESS_FINE_LOCATION: granted=true, flags=[ ]\n"


class Owner(unittest.TestCase):
    """Guide stage 12 against a stand-in unit that answers as the API 23 emulator does."""

    def setUp(self):
        self.owner, self.granted, self.state = None, False, "device"
        self.installed = {install.SUPERVISOR_PACKAGE: True, install.HOME_PACKAGE: True}
        self.refuse_owner = self.refuse_grant = False
        self.policy_dump = self.package_dump = None
        self.sent: list[str] = []

    def run_tool(self, arguments):
        if arguments == ["adb", "devices"]:
            return 0, f"List of devices attached\n{SERIAL}\t{self.state}\n", ""
        if arguments == ["fastboot", "devices"]:
            return 0, "", ""
        self.assertEqual(["-s", SERIAL, "exec-out"], arguments[1:4])
        command = arguments[4]
        if command.startswith("pm path "):
            package = command.split()[-1]
            return 0, f"package:/system/priv-app/{package}/{package}.apk\n" if self.installed[package] else "", ""
        if command == "dumpsys device_policy":
            if self.policy_dump is not None:
                return 0, self.policy_dump, ""
            return 0, WITH_OWNER.format(self.owner) if self.owner else NO_OWNER, ""
        if command == f"dumpsys package {install.HOME_PACKAGE}":
            if self.package_dump is not None:
                return 0, self.package_dump, ""
            return 0, home_dump(GRANTED if self.granted else "", user10=GRANTED), ""
        if command == "getprop ro.build.fingerprint":
            return 0, "mirror/silvering/msm8916_64:6.0.1/MMB29M/0123456789ab:userdebug/dev-keys\n", ""
        self.sent.append(command)
        if command == f"dpm set-device-owner {install.SUPERVISOR_ADMIN}":
            if self.refuse_owner:
                return 0, "", ("java.lang.IllegalStateException: Trying to set device owner but device is "
                               "already provisioned.\n")
            self.owner = install.SUPERVISOR_PACKAGE
            return 0, ("Success: Device owner set to package dev.mirror.repurpose.updater\nActive admin set to "
                       "component {dev.mirror.repurpose.updater/dev.mirror.repurpose.updater."
                       "OtaDeviceAdminReceiver}\n"), ""
        if command == f"pm grant {install.HOME_PACKAGE} {install.LOCATION}":
            if self.refuse_grant:
                return 0, "", "Operation not allowed: java.lang.SecurityException: not a changeable permission\n"
            self.granted = True
            return 0, "", ""
        raise AssertionError(f"unexpected command {command!r}")

    def stage(self, check=False):
        tools = identify.Tools("adb", "fastboot", runner=self.run_tool)
        return install.owner_stage(tools, None, check)

    def test_a_fresh_unit_gets_both_in_order_and_each_is_read_back(self):
        result, code = self.stage()
        self.assertEqual(0, code)
        self.assertEqual([f"dpm set-device-owner {install.SUPERVISOR_ADMIN}",
                          f"pm grant {install.HOME_PACKAGE} {install.LOCATION}"], self.sent)
        self.assertEqual(install.SUPERVISOR_PACKAGE, result["after"]["owner"])
        self.assertTrue(result["after"]["locationGranted"])

    def test_check_reads_only_and_names_what_is_left(self):
        self.owner = install.SUPERVISOR_PACKAGE
        result, code = self.stage(check=True)
        self.assertEqual(4, code)
        self.assertEqual({"owner": install.DONE, "location": install.TO_DO}, result["steps"])
        self.assertEqual([], self.sent)

    def test_what_is_in_place_is_not_sent_again(self):
        self.owner, self.granted = install.SUPERVISOR_PACKAGE, True
        self.assertEqual(0, self.stage()[1])
        self.assertEqual(0, self.stage(check=True)[1])
        self.assertEqual([], self.sent)

    def test_a_refused_owner_is_a_stop_and_the_permission_is_not_sent(self):
        self.refuse_owner = True
        result, code = self.stage()
        self.assertEqual(3, code)
        self.assertEqual([f"dpm set-device-owner {install.SUPERVISOR_ADMIN}"], self.sent)
        self.assertIn("already provisioned", " ".join(result["answers"]["owner"]))
        self.assertIsNone(result["after"]["owner"])

    def test_a_refused_permission_is_a_stop(self):
        self.refuse_grant = True
        result, code = self.stage()
        self.assertEqual(3, code)
        self.assertFalse(result["after"]["locationGranted"])

    def test_another_owner_or_a_missing_app_changes_nothing(self):
        self.owner = "com.example.other"
        self.assertEqual(3, self.stage()[1])
        self.owner = None
        self.installed[install.SUPERVISOR_PACKAGE] = False
        self.assertEqual(3, self.stage()[1])
        self.assertEqual([], self.sent)

    def test_only_user_0_in_the_package_block_counts(self):
        self.assertFalse(install.permission_granted(home_dump(user10=GRANTED), install.HOME_PACKAGE,
                                                    install.LOCATION))
        self.assertTrue(install.permission_granted(home_dump(GRANTED), install.HOME_PACKAGE, install.LOCATION))
        self.assertIsNone(install.permission_granted("Packages:\n", install.HOME_PACKAGE, install.LOCATION))

    def test_an_owner_dump_with_a_class_names_the_admin(self):
        dump = NO_OWNER.replace("  Enabled", "  Device Owner:\n    admin=ComponentInfo{p.q/.R}\n    package=p.q\n"
                                             "  Enabled")
        self.assertEqual(("p.q", "p.q/p.q.R"), install.device_owner(dump))

    def test_an_unreadable_policy_dump_concludes_nothing(self):
        self.policy_dump = "Can't find service: device_policy\n"
        result, code = self.stage()
        self.assertEqual(1, code)
        self.assertEqual([], self.sent)

    def test_a_dump_cut_short_concludes_nothing_and_sends_nothing(self):
        cut_package = home_dump(GRANTED).split("    User 0:")[0]
        cut_user = home_dump(GRANTED).split("      runtime permissions:")[0]
        for policy, package in ((NO_OWNER.split("  Enabled")[0], None), (NO_OWNER.split("  mPassword")[0], None),
                                (None, "Packages:\n"), (None, cut_package), (None, cut_user)):
            self.policy_dump, self.package_dump = policy, package
            self.assertEqual(1, self.stage()[1])
        self.assertEqual([], self.sent)

    def test_the_supervisors_package_through_another_receiver_is_a_stop(self):
        self.owner = install.SUPERVISOR_PACKAGE
        self.policy_dump = WITH_OWNER.format(self.owner).replace("ComponentInfo{dev.mirror.repurpose.updater/}",
                                                                 "ComponentInfo{dev.mirror.repurpose.updater/.Other}")
        self.assertEqual(3, self.stage()[1])
        self.policy_dump = WITH_OWNER.format(self.owner).replace("/.OtaDeviceAdminReceiver:", "/.Other:")
        self.assertEqual(3, self.stage()[1])
        self.assertEqual([], self.sent)

    def test_an_owner_without_its_receiver_enabled_after_dpm_is_a_stop_before_the_grant(self):
        self.refuse_owner = False
        original = self.run_tool

        def receiver_dropped(arguments):
            answer = original(arguments)
            if arguments[-1] == "dumpsys device_policy" and self.owner:
                return 0, answer[1].replace("/.OtaDeviceAdminReceiver:", "/.Other:"), ""
            return answer
        self.run_tool = receiver_dropped
        result, code = self.stage()
        self.assertEqual(3, code)
        self.assertEqual([f"dpm set-device-owner {install.SUPERVISOR_ADMIN}"], self.sent)

    def test_a_pm_error_is_not_a_missing_app(self):
        original = self.run_tool

        def failing(arguments):
            if arguments[-1].startswith("pm path "):
                return 0, "", "Error: Could not access the Package Manager.  Is the system running?\n"
            return original(arguments)
        self.run_tool = failing
        self.assertEqual(1, self.stage()[1])
        self.assertEqual([], self.sent)

    def test_a_permission_granted_by_the_time_the_owner_is_read_back_is_not_sent(self):
        original = self.run_tool

        def granting(arguments):
            answer = original(arguments)
            if arguments[-1].startswith("dpm set-device-owner"):
                self.granted = True
            return answer
        self.run_tool = granting
        self.assertEqual(0, self.stage()[1])
        self.assertEqual([f"dpm set-device-owner {install.SUPERVISOR_ADMIN}"], self.sent)

    def test_no_authorized_unit_is_incomplete(self):
        self.state = "unauthorized"
        self.assertEqual(4, self.stage()[1])
        self.assertEqual([], self.sent)


# CAF LA.BR.1.2.7-01010-8x16.0's device/qcom/msm8916_64/fstab.qcom, which the factory mounts match.
CAF_FSTAB = """# Android fstab file.
#<src>                                                <mnt_point>  <type>  <mnt_flags and options>  <fs_mgr_flags>
/dev/block/bootdevice/by-name/system         /system      ext4    ro,barrier=1,discard                                wait
/dev/block/bootdevice/by-name/userdata       /data        ext4    nosuid,nodev,barrier=1,noauto_da_alloc,discard      wait,check,encryptable=footer
/devices/soc.0/7864900.sdhci/mmc_host*      /storage/sdcard1   vfat    nosuid,nodev         wait,voldmanaged=sdcard1:auto,noemulatedsd,encryptable=footer
/dev/block/zram0             none         swap    defaults zramsize=536870912
/dev/block/bootdevice/by-name/config         /frp         emmc    defaults                                            defaults
"""
# The owner's Mirror's /proc/mounts, as Mirror Home reported it on 2026-12-06.
UNIT_MOUNTS = ("/dev/block/bootdevice/by-name/system /system ext4 ro,seclabel,relatime,discard,data=ordered 0 0\n"
               "/dev/block/bootdevice/by-name/userdata /data ext4 rw,seclabel,nosuid,nodev,relatime,discard,"
               "noauto_da_alloc,data=ordered 0 0\n"
               "/dev/block/bootdevice/by-name/cache /cache ext4 rw,seclabel,nosuid,nodev,relatime,data=ordered 0 0\n")


class Storage(unittest.TestCase):
    """Guide stage 8's storage check against a stand-in unit laid out as CAF's msm8916_64 ramdisk."""

    def setUp(self):
        self.mounts, self.state = UNIT_MOUNTS, "device"
        self.properties = {"ro.hardware": "qcom", "ro.vold.forceencryption": "", "ro.crypto.state": "unencrypted",
                           "ro.zygote": "zygote64_32"}
        self.files = {
            "/init.rc": "import /init.environ.rc\nimport /init.${ro.hardware}.rc\nimport /init.${ro.zygote}.rc\n"
                        "\non early-init\n    write /proc/1/oom_score_adj -1000\n",
            "/init.environ.rc": "on init\n    export ANDROID_ROOT /system\n",
            "/init.qcom.rc": "import init.qcom.usb.rc\nimport init.target.rc\n",
            "/init.qcom.usb.rc": "on boot\n",
            "/init.target.rc": "import init.carrier.rc\n\non fs\n    wait /dev/block/bootdevice\n"
                               "    mount_all fstab.qcom\n",
            "/init.zygote64_32.rc": "service zygote /system/bin/app_process64\n",
            # Never imported: init does not read it.
            "/init.qcom.factory.rc": "on fs\n    mount_all /fstab.factory\n",
            "/fstab.qcom": CAF_FSTAB,
        }
        self.refused: set[str] = set()
        self.links: set[str] = set()
        self.read: list[str] = []

    @property
    def fstab(self):
        return self.files["/fstab.qcom"]

    @fstab.setter
    def fstab(self, text):
        self.files["/fstab.qcom"] = text

    def run_tool(self, arguments):
        if arguments == ["adb", "devices"]:
            return 0, f"List of devices attached\n{SERIAL}\t{self.state}\n", ""
        if arguments == ["fastboot", "devices"]:
            return 0, "", ""
        self.assertEqual(["-s", SERIAL, "exec-out"], arguments[1:4])
        command, marked, _ = arguments[4].partition(f" 2>&1; echo {install.STATUS_MARKER}$?")
        self.assertTrue(marked, arguments[4])
        if command.startswith("getprop "):
            return 0, f"{self.properties.get(command.split()[1], '')}\n{install.STATUS_MARKER}0\n", ""
        if command == "cat /proc/mounts":
            return 0, f"{self.mounts}{install.STATUS_MARKER}0\n", ""
        if command.startswith("[ -L "):
            path = shlex.split(command)[2]
            self.assertEqual(f"[ -L {shlex.quote(path)} ]", command)
            return 0, f"{install.STATUS_MARKER}{0 if path in self.links else 1}\n", ""
        self.assertTrue(command.startswith("cat "), command)
        path = shlex.split(command)[1]
        self.read.append(path)
        if path in self.refused:
            return 0, f"cat: {path}: Permission denied\n{install.STATUS_MARKER}1\n", ""
        if path not in self.files:
            return 0, f"cat: {path}: No such file or directory\n{install.STATUS_MARKER}1\n", ""
        return 0, f"{self.files[path]}{install.STATUS_MARKER}0\n", ""

    def stage(self):
        return install.storage_stage(identify.Tools("adb", "fastboot", runner=self.run_tool), None)

    def assert_stop(self, words):
        result, code = self.stage()
        self.assertEqual(3, code, result)
        self.assertTrue(any(words in stop for stop in result["stops"]), result["stops"])

    def test_the_factory_layout_passes(self):
        result, code = self.stage()
        self.assertEqual(0, code, result)
        self.assertEqual([], result["stops"])

    def test_verify_in_any_form_is_a_stop(self):
        for flag in ("verify", "verifyatboot", "verify=/dev/block/bootdevice/by-name/metadata"):
            self.fstab = CAF_FSTAB.replace(" wait\n", f" wait,{flag}\n", 1)
            self.assert_stop("dm-verity")

    def test_data_must_keep_its_footer_and_stay_unencrypted(self):
        for flags, words in (("wait,check,forceencrypt=footer", "encrypts /data"),
                             ("wait,check,encryptable=/dev/block/bootdevice/by-name/metadata", "encryptable=footer"),
                             ("wait,check,encryptable=footer,length=-16384", "length"),
                             ("wait,check,encryptable=footer,fileencryption", "files")):
            self.fstab = CAF_FSTAB.replace("wait,check,encryptable=footer\n", flags + "\n", 1)
            self.assert_stop(words)

    def test_system_must_be_read_only_and_waited_for(self):
        self.fstab = CAF_FSTAB.replace("ro,barrier=1", "barrier=1", 1)
        self.assert_stop("read-only")
        self.fstab = CAF_FSTAB.replace(" wait\n", " notrim\n", 1)
        self.assert_stop("`wait`")
        self.fstab = CAF_FSTAB.replace(" wait\n", " wait,check\n", 1)
        self.assert_stop("accepts only")

    def test_an_unknown_flag_or_a_second_line_is_a_stop(self):
        self.fstab = CAF_FSTAB.replace(" wait\n", " wait,avb\n", 1)
        self.assert_stop("accepts only")
        for flag, words in (("recoveryonly", "only by recovery"), ("voldmanaged=data:auto", "left to vold"),
                            ("formattable", "format the partition"), ("nonremovable", "accepts only")):
            self.fstab = CAF_FSTAB.replace("wait,check,encryptable=footer\n", f"wait,check,encryptable=footer,{flag}\n")
            self.assert_stop(words)
        for text in (CAF_FSTAB.replace("by-name/system ", "by-name/system\r ", 1), CAF_FSTAB + "x /y ext4 ro\0 z\n"):
            self.fstab = text
            self.assert_stop("control characters")
        for extra in ("/dev/block/bootdevice/by-name/cache /system/ ext4 ro wait,verify\n",
                      "/dev/block/bootdevice/by-name/cache //data ext4 nosuid wait,forceencrypt=footer\n",
                      "/dev/block/bootdevice/by-name/userdata /data2 ext4 nosuid wait,forceencrypt=footer\n"):
            self.fstab = CAF_FSTAB + extra
            self.assert_stop("2 lines for")
        self.fstab = CAF_FSTAB.replace("/system      ext4", "/system2     ext4", 1)
        self.assert_stop("at /system2, not /system")
        self.fstab = CAF_FSTAB + "/dev/block/bootdevice/by-name/userdata /data f2fs nosuid wait,encryptable=footer\n"
        self.assert_stop("2 lines for /data")
        self.fstab = CAF_FSTAB + "/dev/block/bootdevice/by-name/system /system\n"
        self.assert_stop("fewer than five")

    def test_another_partition_or_file_system_is_a_stop(self):
        self.fstab = CAF_FSTAB.replace("by-name/system ", "by-name/system_b ", 1)
        self.assert_stop("not the system partition")
        self.fstab = CAF_FSTAB.replace("/data        ext4", "/data        f2fs", 1)
        self.assert_stop("not ext4")

    def test_what_android_reports_now_must_agree(self):
        self.properties["ro.vold.forceencryption"] = "1"
        self.assert_stop("ro.vold.forceencryption")
        self.properties["ro.vold.forceencryption"] = "0"
        self.assertEqual(0, self.stage()[1])
        self.properties["ro.crypto.state"] = "encrypted"
        self.assert_stop("ro.crypto.state")
        self.properties["ro.crypto.state"] = "unencrypted"
        self.mounts = UNIT_MOUNTS.replace("/dev/block/bootdevice/by-name/system /system", "/dev/block/dm-0 /system")
        self.assert_stop("dm-")
        self.mounts = UNIT_MOUNTS.replace("ro,seclabel", "rw,seclabel", 1)
        self.assert_stop("writable")

    def test_a_ramdisk_the_shell_may_not_read_is_judged_from_the_live_mounts(self):
        # The project's unit: a factory user build keeps /init.rc and the fstab from adb's shell.
        for refused in ({"/fstab.qcom"}, {"/init.target.rc"}, {"/init.rc"}):
            with self.subTest(refused=refused):
                self.refused = refused
                result, code = self.stage()
                self.assertEqual(0, code, result)
                if "/fstab.qcom" in refused:
                    self.assertIn("could not be read", result["values"]["fstab"])
        self.mounts = UNIT_MOUNTS.replace("/dev/block/bootdevice/by-name/system /system", "/dev/block/dm-0 /system")
        self.assert_stop("dm-")

    def test_what_can_be_read_is_still_judged_when_a_ramdisk_file_cannot_be(self):
        # A bad mount in an rc file read before an unreadable one.
        self.files["/init.qcom.rc"] += "on fs\n    mount ext4 /dev/block/bootdevice/by-name/system /system rw\n"
        self.refused = {"/init.target.rc"}
        self.assert_stop("/system writable")
        self.files["/init.qcom.rc"] = "import init.qcom.usb.rc\nimport init.target.rc\n"
        # Every rc file readable, only the fstab not.
        self.refused = {"/fstab.qcom"}
        self.files["/init.target.rc"] += "    mount ext4 /dev/block/bootdevice/by-name/system /system rw\n"
        self.assert_stop("/system writable")
        self.files["/init.target.rc"] = self.files["/init.target.rc"].replace(
            "    mount ext4 /dev/block/bootdevice/by-name/system /system rw\n", "")
        # A readable rc file after an unreadable one, and a mount_all read before it.
        self.refused = {"/init.environ.rc"}
        self.files["/init.zygote64_32.rc"] += "on fs\n    mount ext4 /dev/block/bootdevice/by-name/system /system rw\n"
        self.assert_stop("/system writable")
        self.files["/init.zygote64_32.rc"] = "service zygote /system/bin/app_process64\n"
        self.refused = {"/init.qcom.usb.rc"}
        self.files["/init.qcom.rc"] += "on fs\n    mount_all /fstab.other\n"
        self.assert_stop("not only /fstab.qcom")
        self.files["/init.qcom.rc"] = "import init.qcom.usb.rc\nimport init.target.rc\n"
        # The fstab vold reads, readable although /init.rc is not.
        self.refused = {"/init.rc"}
        self.fstab = CAF_FSTAB.replace("ro,barrier=1,discard                                wait",
                                       "ro,barrier=1,discard                                wait,verify")
        self.assert_stop("verify")
        self.fstab = CAF_FSTAB
        result, code = self.stage()
        self.assertEqual(0, code, result)

    def test_the_fstab_is_the_one_init_mounts_and_vold_reads(self):
        target = self.files["/init.target.rc"]
        for changed, words in ((target.replace("fstab.qcom", "fstab.other"), "not only /fstab.qcom"),
                               (target + "    mount_all /fstab.other\n", "not only /fstab.qcom"),
                               (target.replace("    mount_all fstab.qcom\n", ""), "names no fstab"),
                               (target.replace("mount_all fstab.qcom", "mount_all /system/etc/fstab.qcom"),
                                "not a file of the boot image"),
                               (target + "import /system/etc/init/extra.rc\n", "not a file of the boot image"),
                               (target + "import /init.$x.rc\n", "cannot expand")):
            self.files["/init.target.rc"] = changed
            self.assert_stop(words)
        self.files["/init.target.rc"] = target
        self.properties["ro.hardware"] = "other"
        self.assert_stop("names no fstab")

    def test_init_is_read_as_its_tokenizer_reads_it(self):
        target = self.files["/init.target.rc"]
        for changed, words in ((target + '    "mount_all" /fstab.other\n', "names /fstab.other"),
                               (target + "    mount_\\\nall /fstab.other\n", "names /fstab.other"),
                               (target + "    mount_\\\n        all /fstab.other\n", "names /fstab.other"),
                               (target + "service x /system/bin/x\n    onrestart mount_all /fstab.other\n",
                                "names /fstab.other"),
                               (target + "    mount ext4 /dev/block/bootdevice/by-name/cache /data nosuid\n",
                                "at /data itself"),
                               (target + "    mount ext4 /dev/block/bootdevice/by-name/./userdata /data nosuid\n",
                                "cannot judge"),
                               (target + "    mount ext4 /dev/block/bootdevice/by-name/cache data nosuid\n",
                                "cannot judge"),
                               (target + "    mount ext4 /dev/block/bootdevice/by-name/cache /datalink nosuid\n",
                                "/datalink, a link"),
                               (target + "    mount ext4 ${ro.x} /data nosuid\n", "cannot judge"),
                               (target + "import /init.${sys.variant}.rc\n", "another value"),
                               (target + "on property:sys.x=1\n    mount_all /fstab.other", "names /fstab.other"),
                               (target + "    mount ext4 /dev/block/bootdevice/by-name/system /system rw\n",
                                "/system writable"),
                               (target + "    mount ext4 /dev/block/bootdevice/by-name/system /system rw remount\n",
                                "/system writable"),
                               (target + "    mount tmpfs /cache /data bind\n", "binds another folder"),
                               (target + "    mount tmpfs /cache /data\n", "at /data itself"),
                               (target + "on charger\n    mount tmpfs tmpfs /system ro\n", "at /system itself"),
                               (target + "on charger\n    mount tmpfs /dev/block/bootdevice/by-name/system /system "
                                         "ro\n", "at /system itself"),
                               (target + "on post-fs-data\n    mount_all fstab.qcom\n", "2 times"),
                               (target + "import init.target.rc\n", "an import loop"),
                               (target.replace("on fs\n", "on early-fs\n"), "(on early-fs), not once on fs"),
                               (target.replace("mount_all fstab.qcom", "mount_all /alias/../fstab.qcom"),
                                "plain name"),
                               (target.replace("mount_all fstab.qcom", "mount_all ./fstab.qcom"), "plain name")):
            self.files["/init.target.rc"] = changed
            self.links = {"/datalink"}
            self.assert_stop(words)
        self.links = set()
        # CAF's own: charger mode mounts the system partition, factory test mode a tmpfs at /data; init reads a
        # quoted argument without its quotes, and an escaped backslash before a line end joins the next line.
        for changed in (target + "\non charger\n    mount ext4 /dev/block/bootdevice/by-name/system /system ro "
                                 "barrier=1\n",
                        target + "\non factory-fs\n    mount tmpfs tmpfs /data\n",
                        target + "    mount ext4 /dev/block/bootdevice/by-name/system /system ro remount\n",
                        target + "    mount ext4 ext4 /system ro remount\n",
                        target.replace("mount_all fstab.qcom", 'mount_all "fstab.qcom"'),
                        target + "    write /x y\\\\\n    mount_all /fstab.other\n"):
            self.files["/init.target.rc"] = changed
            self.assertEqual(0, self.stage()[1], changed)
        self.files["/init.target.rc"] = target
        self.files["/init.qcom.rc"] += "import init.target.rc\n"
        self.assert_stop("2 times")
        self.files["/init.qcom.rc"] = self.files["/init.qcom.rc"].replace("import init.target.rc\n", "", 1)
        self.links = {"/init.qcom.rc"}
        self.assert_stop("/init.qcom.rc is a link")
        self.links = {"/fstab.qcom"}
        self.assert_stop("/fstab.qcom is a link")

    def test_init_lines_follow_inits_tokenizer(self):
        # As init does, an escape writes its character and then reads the escaped letter again.
        self.assertEqual([["a", "b c", "d"], ["e\ttf", "g"]], install.init_lines('a "b c" d # x\n e\\tf g\n'))
        self.assertEqual([["mount_all", "x"]], install.init_lines("mount_\\\n   all x\n#y\nlast"))
        self.assertEqual([["w", "x\\mount_all", "y"]], install.init_lines("w x\\\\\nmount_all y\n"))
        self.assertEqual([["a"]], install.init_lines('a\nb "open\n'))
        self.assertEqual([["a"], ["b"]], install.init_lines("a\\\r\nb\n"))
        self.assertEqual([["a", "b"]], install.init_lines("a\\\r b\n"))
        self.assertEqual([], install.init_lines("a\0b\n"))

    def test_only_imported_rc_files_are_read(self):
        self.assertEqual(0, self.stage()[1])
        self.assertNotIn("/init.qcom.factory.rc", self.read)
        self.assertIn("/init.carrier.rc", self.read)

    def test_no_fstab_line_may_verify_or_encrypt_whatever_it_names(self):
        self.fstab = CAF_FSTAB + "/dev/block/bootdevice/by-name/cache /cache ext4 nosuid wait,check,formattable\n"
        self.assertEqual(0, self.stage()[1])
        for extra, words in (("cache data ext4 nosuid wait,forceencrypt=footer\n", "2 lines for /data"),
                             ("/dev/block/mmcblk0p25 /extra ext4 nosuid wait,forceencrypt=footer\n", "encrypts"),
                             ("/dev/block/mmcblk0p24 /extra ext4 ro wait,verify\n", "dm-verity"),
                             ("/dev/block/bootdevice/by-name/./userdata /extra ext4 nosuid wait\n", "cannot judge"),
                             ("/dev/block/bootdevice/by-name/cache cache ext4 nosuid wait\n", "relative path")):
            self.fstab = CAF_FSTAB + extra
            self.assert_stop(words)

    def test_every_answer_must_end_with_its_exit_status(self):
        original = self.run_tool
        for command, answer in (("getprop ro.crypto.state", f"\n{install.STATUS_MARKER}1\n"),
                                ("cat /proc/mounts", f"{UNIT_MOUNTS}cat: read error\n{install.STATUS_MARKER}1\n"),
                                ("cat /proc/mounts", UNIT_MOUNTS)):
            def answering(arguments, command=command, answer=answer):
                if len(arguments) > 4 and arguments[4].startswith(command + " 2>&1"):
                    return 0, answer, ""
                return original(arguments)
            self.run_tool = answering
            self.assertEqual(1, self.stage()[1], command)

    def test_the_mounts_must_come_from_the_devices_the_fstab_names(self):
        self.fstab = CAF_FSTAB.replace("/dev/block/bootdevice/by-name/system ",
                                       "/dev/block/platform/7824900.sdhci/by-name/system ", 1)
        self.assert_stop("another device than the fstab names")

    def test_no_authorized_unit_is_incomplete_and_a_failed_adb_concludes_nothing(self):
        self.state = "unauthorized"
        self.assertEqual(4, self.stage()[1])
        self.state = "device"
        self.run_tool = lambda arguments: (1, "", "error: closed") if "exec-out" in arguments else \
            Storage.run_tool(self, arguments)
        self.assertEqual(1, self.stage()[1])

    def test_over_wifi_everything_but_the_fstab_is_checked(self):
        mounts = install.proc_mounts(UNIT_MOUNTS)
        inventory = {"properties": {"ro.hardware": "qcom", "ro.crypto.state": "unencrypted"}, "mounts": mounts}
        result, code = install.storage_stage(None, None, lambda path: json.dumps(inventory))
        self.assertEqual(0, code, result)
        mounts[1]["device"] = "/dev/block/dm-1"
        result, code = install.storage_stage(None, None, lambda path: json.dumps(inventory))
        self.assertEqual(3, code, result)
        inventory["properties"]["ro.vold.forceencryption"] = "\ud800"
        result, code = install.storage_stage(None, None, lambda path: json.dumps(inventory))
        output = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with contextlib.redirect_stdout(output):
            install.print_storage(result)
            output.flush()


class FinalClock:
    def __init__(self, test):
        self.time, self.test = 0.0, test

    def now(self):
        return self.time

    def sleep(self, seconds):
        self.time += seconds
        self.test.tick(self.time, seconds)


FIRST_BOOT, SECOND_BOOT = "11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-aaaaaaaaaaaa"
SILVERING_PRINT = "mirror/silvering/msm8916_64:6.0.1/MMB29M/0123456789ab:userdebug/dev-keys"


class Final(unittest.TestCase):
    """Guide stage 13 against a stand-in unit (USB as the API 23 emulator answers, zones as the owner's Mirror
    lists them), Mirror Home's health and film, and the supervisor's status."""

    def setUp(self):
        self.boot, self.up, self.completed = FIRST_BOOT, True, "1"
        self.restart_at, self.down_for = 30, 40  # the person powers it off 30 s in, for 40 s
        self.zones = {"thermal_zone0": ("tsens_tz_sensor0", "42"), "thermal_zone5": ("pm8916_tz", "31951"),
                      "thermal_zone6": ("battery", "24700")}
        self.heat = None  # called with the time; may change the zones
        self.zone_failures = 0
        self.health = {"appVersion": "2.3.0-dev.33", "versionCode": 109,
                       "device": {"bootId": None, "fingerprint": SILVERING_PRINT},
                       "activity": {"selectedHome": True, "showing": True, "front": "dev.mirror.repurpose/.MainActivity"},
                       "wifi": {"connected": True}}
        self.wifi_boot = None  # Mirror Home's bootId, when it should differ from the unit's
        self.status = {"deviceOwner": True, "firmwareSupported": True, "deviceFingerprint": SILVERING_PRINT,
                       "state": "succeeded", "active": False, "homeVersionCode": 109, "message": "ok"}
        self.supervisor_from = 0
        self.playing, self.frames = True, 100
        self.said: list[str] = []

    def tick(self, now, seconds=0):
        if self.restart_at is not None and now >= self.restart_at and self.boot == FIRST_BOOT and self.up:
            self.up = False
        if not self.up and self.restart_at is not None and now >= self.restart_at + self.down_for:
            self.up, self.boot = True, SECOND_BOOT
        if self.playing:
            self.frames += round(30 * seconds)
        if self.heat:
            self.heat(now)

    def run_tool(self, arguments):
        if arguments == ["adb", "devices"]:
            return 0, f"List of devices attached\n{SERIAL}\tdevice\n" if self.up else "List of devices attached\n", ""
        if arguments == ["fastboot", "devices"]:
            return 0, "", ""
        self.assertEqual(["-s", SERIAL, "exec-out"], arguments[1:4])
        if not self.up:
            return 1, "", f"error: device '{SERIAL}' not found\n"
        command, marker = arguments[4].split(" 2>&1; echo ")
        if command == "cat /proc/sys/kernel/random/boot_id":
            out = self.boot + "\n"
        elif command == "getprop sys.boot_completed":
            out = self.completed + "\n"
        elif command == "getprop ro.build.fingerprint":
            out = SILVERING_PRINT + "\n"
        elif command == install.ZONES_COMMAND:
            if self.zone_failures:
                self.zone_failures -= 1
                return 1, "", "error: closed\n"
            out = "".join(f"{name} {kind} {temp}\n" for name, (kind, temp) in self.zones.items())
        else:
            raise AssertionError(f"unexpected command {command!r}")
        return 0, out + install.STATUS_MARKER + "0\n", ""

    def fetch(self, path):
        if not self.up:
            raise RuntimeError("Mirror Home at http://10.0.0.5:8787 could not be reached: timed out")
        if path == "/api/v1/health":
            health = json.loads(json.dumps(self.health))
            health["device"]["bootId"] = self.wifi_boot or self.boot
            return json.dumps(health).encode()
        if path == "/api/v1/dashboard/ambient-video":
            return json.dumps({"video": {"playing": self.playing, "renderedFrames": self.frames,
                                         "frameRate": 29.99}}).encode()
        if path == "/api/v1/device/inventory":
            return json.dumps({"thermal": {"zones": [{"name": name, "type": kind, "temp": temp}
                                                     for name, (kind, temp) in self.zones.items()]}}).encode()
        raise AssertionError(path)

    def supervisor(self):
        if not self.up or self.clock.time < self.supervisor_from:
            raise RuntimeError("Unable to reach OTA supervisor: timed out")
        return dict(self.status)

    def stage(self, usb=True, restart=True, minutes=1, film=True):
        self.clock = FinalClock(self)
        unit = install.FinalUsb(identify.Tools("adb", "fastboot", runner=self.run_tool), SERIAL) if usb else None
        if not restart:
            self.restart_at = None
        return install.final_stage(unit, None if usb else "no unit over USB", self.fetch, self.supervisor,
                                   restart, minutes, film, clock=self.clock, say=self.said.append)

    def test_a_power_cycle_back_to_mirror_home_with_a_film_passes(self):
        result, code = self.stage()
        self.assertEqual(0, code, result)
        self.assertEqual({install.PASSED}, set(result["checks"].values()))
        self.assertIn("Power the unit off", self.said[0])
        self.assertEqual(7, result["heat"]["samples"])
        self.assertEqual({"type": "pm8916_tz", "max": 31.951, "last": 31.951}, result["heat"]["zones"]["thermal_zone5"])
        self.assertEqual(SECOND_BOOT, result["values"]["bootId"])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            install.print_final(result)
        self.assertIn("Heat: passed", output.getvalue())

    def test_no_new_boot_is_incomplete_and_nothing_else_is_checked(self):
        self.restart_at = None
        self.clock = FinalClock(self)
        unit = install.FinalUsb(identify.Tools("adb", "fastboot", runner=self.run_tool), SERIAL)
        result, code = install.final_stage(unit, None, self.fetch, self.supervisor, True, 1, True,
                                           clock=self.clock, say=self.said.append)
        self.assertEqual(4, code)
        self.assertEqual({install.NOT_CHECKED}, set(result["checks"].values()))
        self.assertGreaterEqual(self.clock.time, install.BOOT_WAIT)

    def test_a_boot_that_cannot_be_read_before_the_restart_concludes_nothing(self):
        self.up = False
        result, code = self.stage()
        self.assertEqual(1, code)
        self.assertNotIn(SERIAL, result["error"])
        self.assertEqual([], self.said)

    def test_a_zone_past_the_limit_stops_at_once(self):
        def heat(now):
            if now > install.BOOT_WAIT / 10 + 200:
                self.zones["thermal_zone0"] = ("tsens_tz_sensor0", "91")
        self.heat = heat
        result, code = self.stage(minutes=10)
        self.assertEqual(3, code, result)
        self.assertEqual(install.STOP, result["checks"]["heat"])
        self.assertLess(result["heat"]["samples"], 60)
        self.assertEqual(91, result["heat"]["zones"]["thermal_zone0"]["max"])
        self.assertIn("Power the unit off now", result["stops"][-1])

    def test_a_reading_is_retried_once_and_two_failures_stop(self):
        self.zone_failures = 1
        result, code = self.stage(restart=False)
        self.assertEqual((4, install.PASSED), (code, result["checks"]["heat"]))
        self.zone_failures = 2
        result, code = self.stage(restart=False)
        self.assertEqual(3, code)
        self.assertIn("could not be taken", result["stops"][-1])

    def test_an_unread_or_vanished_zone_stops(self):
        self.zones["thermal_zone6"] = ("battery", "")
        result, code = self.stage(restart=False)
        self.assertEqual(3, code)
        self.assertIn("thermal_zone6 could not be read", result["stops"][-1])
        self.setUp()

        def vanish(now):
            if now > 20:
                self.zones.pop("thermal_zone6", None)
        self.heat = vanish
        result, code = self.stage(restart=False)
        self.assertEqual(3, code)
        self.assertIn("other thermal zones", result["stops"][-1])
        self.setUp()
        self.zones = {}
        self.assertEqual(3, self.stage(restart=False)[1])

    def test_mirror_home_wifi_and_the_paired_client_must_come_back(self):
        for change, check in ((lambda: setattr(self, "wifi_boot", FIRST_BOOT), "pairedClient"),
                              (lambda: self.health["activity"].update(showing=False), "mirrorHome"),
                              (lambda: self.health["activity"].update(selectedHome=False), "mirrorHome"),
                              (lambda: self.health["wifi"].update(connected=False), "wifi")):
            self.setUp()
            change()
            result, code = self.stage()
            self.assertEqual(3, code, check)
            self.assertEqual(install.STOP, result["checks"][check], check)
            self.assertEqual(install.NOT_CHECKED, result["checks"]["heat"])
            self.assertIsNone(result.get("heat"))
            self.assertGreaterEqual(self.clock.time, install.SETTLE_WAIT)

    def test_the_supervisor_must_answer_as_device_owner_with_no_failed_update(self):
        for change in ({"deviceOwner": False}, {"firmwareSupported": False}, {"state": "recovery_required"},
                       {"state": "failed"},
                       {"active": True}, {"homeVersionCode": 108}, {"deviceFingerprint": "mirror/other"}):
            self.setUp()
            self.status.update(change)
            result, code = self.stage(restart=False)
            self.assertEqual(3, code, change)
            self.assertEqual(install.STOP, result["checks"]["supervisor"], change)
        self.setUp()
        del self.status["firmwareSupported"]
        self.status["supportedFingerprint"] = SILVERING_PRINT
        self.assertEqual(4, self.stage(restart=False)[1])

    def test_a_supervisor_slow_to_start_is_waited_for(self):
        self.supervisor_from = 150
        result, code = self.stage()
        self.assertEqual(0, code, result)
        self.setUp()
        self.supervisor_from = 10 ** 6
        result, code = self.stage()
        self.assertEqual(3, code)
        self.assertIn("did not answer", result["stops"][0])

    def test_the_heat_waits_for_a_film_and_notes_one_that_stopped(self):
        self.playing = False
        result, code = self.stage(restart=False)
        self.assertEqual(4, code)
        self.assertTrue(any("Start a film" in line for line in self.said))
        self.assertIsNone(result.get("heat"))
        self.setUp()

        def stops(now):
            if now > 30:
                self.playing = False
        self.heat = stops
        result, code = self.stage(restart=False)
        self.assertEqual(4, code)  # --no-restart leaves the cold boot unchecked
        self.assertEqual(install.REVIEW, result["checks"]["heat"])
        self.setUp()
        self.playing = False
        result, code = self.stage(restart=False, film=False)
        self.assertEqual(install.REVIEW, result["checks"]["heat"])
        self.assertEqual(7, result["heat"]["samples"])

    def test_without_a_cable_the_boot_is_followed_over_wifi_and_the_heat_through_mirror_home(self):
        result, code = self.stage(usb=False)
        self.assertEqual(4, code, result)
        self.assertEqual(install.PASSED, result["checks"]["newBoot"])
        self.assertEqual(install.NOT_CHECKED, result["checks"]["adb"])
        self.assertEqual(install.PASSED, result["checks"]["heat"])
        self.assertEqual(42, result["heat"]["zones"]["thermal_zone0"]["max"])

    def test_the_watch_spans_the_minutes_asked(self):
        result, code = self.stage(restart=False, minutes=2)
        self.assertEqual(13, result["heat"]["samples"])
        self.assertGreaterEqual(self.clock.time, 120)

    def test_a_hot_zone_stops_even_beside_one_that_cannot_be_read(self):
        def heat(now):
            if 25 < now <= 31:  # the reading at 30 s; the retry at 32 s finds it cool again
                self.zones["thermal_zone0"] = ("tsens_tz_sensor0", "95")
                self.zones["thermal_zone6"] = ("battery", "")
            if now > 31:
                self.zones["thermal_zone0"] = ("tsens_tz_sensor0", "40")
                self.zones["thermal_zone6"] = ("battery", "24700")
        self.heat = heat
        result, code = self.stage(restart=False)
        self.assertEqual(3, code, result)
        self.assertIn("thermal_zone0 (tsens_tz_sensor0) at 95 C passed 90 C", result["stops"][-1])

    def test_a_film_paused_during_the_watch_is_a_review_even_if_it_plays_again(self):
        def pause(now):
            self.playing = not 70 < now < 560
        self.heat = pause
        result, code = self.stage(restart=False, minutes=10)
        self.assertTrue(self.playing)
        self.assertEqual(install.REVIEW, result["checks"]["heat"], result)
        self.assertEqual(2, result["heat"]["filmStopped"])

    def test_a_reply_cut_short_over_wifi_is_a_reading_not_taken(self):
        fetch = self.fetch
        cut = {"left": 0}

        def cutting(path):
            if path == "/api/v1/device/inventory" and cut["left"]:
                cut["left"] -= 1
                raise http.client.IncompleteRead(b"{")
            return fetch(path)
        self.fetch = cutting
        cut["left"] = 1
        result, code = self.stage(usb=False, restart=False)
        self.assertEqual(install.PASSED, result["checks"]["heat"], result)
        cut["left"] = 2
        result, code = self.stage(usb=False, restart=False)
        self.assertEqual(3, code)
        self.assertIn("could not be taken", result["stops"][-1])

    def test_adb_must_see_the_boot_completed_and_the_same_fingerprint(self):
        self.completed = "0"
        result, code = self.stage()
        self.assertEqual((3, install.STOP), (code, result["checks"]["adb"]))
        self.setUp()
        original = self.run_tool

        def other_print(arguments):
            if arguments[-1].startswith("getprop ro.build.fingerprint"):
                return 0, f"mirror/other\n{install.STATUS_MARKER}0\n", ""
            return original(arguments)
        self.run_tool = other_print
        result, code = self.stage()
        self.assertEqual((3, install.STOP), (code, result["checks"]["supervisor"]))

    def test_heat_without_a_film_is_a_review(self):
        result, code = self.stage(film=False)
        self.assertEqual(5, code, result)

    def test_a_film_that_plays_only_part_of_each_minute_is_a_review(self):
        def flicker(now):
            self.playing = now % 60 < 10
        self.heat = flicker
        result, code = self.stage(restart=False, minutes=3)
        self.assertEqual(install.REVIEW, result["checks"]["heat"], result)

    def test_slow_readings_keep_to_the_ten_second_schedule(self):
        self.restart_at = None
        unit = install.FinalUsb(identify.Tools("adb", "fastboot", runner=self.run_tool), SERIAL)
        self.clock = FinalClock(self)
        taken = []

        def slow():
            self.clock.time += 7
            taken.append(self.clock.time)
            return unit.zones()
        heat = install.watch_heat(slow, 7, self.clock, self.said.append)
        self.assertIsNone(heat["problem"])
        self.assertEqual([7, 17, 27, 37, 47, 57, 67], taken)

    def test_heat_reads_give_up_within_the_heat_timeout(self):
        with unittest.mock.patch.object(install.subprocess, "run",
                                        side_effect=subprocess.TimeoutExpired("adb", install.HEAT_TIMEOUT)) as run:
            self.assertEqual(1, install.heat_runner(["adb", "-s", SERIAL, "exec-out", "x"])[0])
        self.assertEqual(install.HEAT_TIMEOUT, run.call_args.kwargs["timeout"])
        quick = identify.Tools("adb", None, runner=lambda arguments: (1, "", "timed out"))
        unit = install.FinalUsb(identify.Tools("adb", "fastboot", runner=self.run_tool), SERIAL, quick)
        with self.assertRaises(RuntimeError):
            unit.zones()
        self.assertEqual(FIRST_BOOT, unit.boot_id())

    def test_a_slow_answer_over_wifi_ends_at_the_deadline(self):
        import http.server
        import threading

        class Slow(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                for _ in range(40):
                    self.wfile.write(b" ")
                    self.wfile.flush()
                    time.sleep(0.1)

            def log_message(self, *arguments):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            fetch = install.deadline_fetcher({"host": "127.0.0.1", "port": server.server_address[1], "token": "t"},
                                             seconds=0.5)
            began = time.monotonic()
            with self.assertRaises(RuntimeError):
                fetch("/api/v1/device/inventory")
            self.assertLess(time.monotonic() - began, 2)
        finally:
            server.shutdown()
            server.server_close()

    def test_a_token_file_that_cannot_be_used_ends_before_anything_is_read(self):
        with tempfile.TemporaryDirectory() as folder:
            mirror, token = pathlib.Path(folder, "mirror.json"), pathlib.Path(folder, "ota.json")
            mirror.write_text(json.dumps({"host": "10.0.0.5", "token": "t"}))
            for content in ('{"token": "x", "port": null}', "[]", '{"port": 8791}'):
                token.write_text(content)
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(1, install.main(["final", "--mirror", str(mirror), "--ota-token", str(token)]))

    def test_slow_headers_over_wifi_end_at_the_deadline(self):
        import http.server
        import threading

        class Silent(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                # Headers that trickle in, each well within a socket timeout, for longer than the deadline.
                self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                for index in range(15):
                    self.wfile.write(f"X-Slow-{index}: 1\r\n".encode())
                    self.wfile.flush()
                    time.sleep(0.2)
                self.wfile.write(b"\r\n")

            def log_message(self, *arguments):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Silent)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            fetch = install.deadline_fetcher({"host": "127.0.0.1", "port": server.server_address[1], "token": "t"},
                                             seconds=0.3)
            began = time.monotonic()
            with self.assertRaises((RuntimeError, OSError)):
                fetch("/api/v1/device/inventory")
            self.assertLess(time.monotonic() - began, 1.5)
        finally:
            server.shutdown()
            server.server_close()

    def test_a_film_check_that_hangs_does_not_hold_back_the_next_reading(self):
        self.restart_at = None
        unit = install.FinalUsb(identify.Tools("adb", "fastboot", runner=self.run_tool), SERIAL)
        self.clock = FinalClock(self)
        taken = []

        def slow():
            self.clock.time += 7  # each reading takes 7 s, so the film has 2 s before the next is due
            taken.append(self.clock.time)
            return unit.zones()
        began = time.monotonic()
        heat = install.watch_heat(slow, 8, self.clock, self.said.append, film=lambda: time.sleep(10) or True)
        self.assertLess(time.monotonic() - began, 4)
        self.assertEqual([7, 17, 27, 37, 47, 57, 67, 77], taken)
        self.assertEqual(1, heat["filmStopped"])

    def test_the_command_reads_heat_with_the_short_timeouts(self):
        seen = {}

        def stage(usb, note, fetch, supervisor, restart, minutes, film, say, heat_fetch):
            seen.update(usb=usb, heat_fetch=heat_fetch)
            return {"verdict": install.INCOMPLETE}, 4
        with tempfile.TemporaryDirectory() as folder:
            mirror, token = pathlib.Path(folder, "mirror.json"), pathlib.Path(folder, "ota.json")
            mirror.write_text(json.dumps({"host": "10.0.0.5", "token": "t"}))
            token.write_text(json.dumps({"token": "x", "port": 8791}))
            with unittest.mock.patch.object(install, "final_stage", stage), \
                    unittest.mock.patch.object(install, "find_one_unit", return_value=("android", SERIAL)), \
                    unittest.mock.patch.object(install, "deadline_fetcher", return_value="deadline") as made:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(4, install.main(["final", "--mirror", str(mirror), "--ota-token", str(token),
                                                      "--json"]))
            self.assertEqual("deadline", seen["heat_fetch"])
            self.assertEqual(install.HEAT_TIMEOUT, made.call_args.kwargs.get("seconds", install.HEAT_TIMEOUT))
            self.assertIs(install.heat_runner, seen["usb"].heat_tools.runner)
            mirror.write_text("[]")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(1, install.main(["final", "--mirror", str(mirror), "--ota-token", str(token)]))

    def test_zone_readings(self):
        self.assertEqual({"thermal_zone0": ("tsens_tz_sensor0", 42.0), "thermal_zone6": ("battery", None),
                          "thermal_zone7": ("?", -2.5)},
                         install.zone_lines("thermal_zone0 tsens_tz_sensor0 42\nthermal_zone6 battery \n"
                                            "thermal_zone7  -2500\r\nthermal_zone* \n"))
        self.assertIsNone(install.zone_celsius("4x"))
        self.assertIsNone(install.zone_celsius(True))
        self.assertEqual(31.951, install.zone_celsius(31951))
        self.assertEqual(0.999, install.zone_celsius("999", "battery"))
        self.assertEqual(1200.0, install.zone_celsius("1200", "tsens_tz_sensor3"))


class PairRefused(Exception):
    pass


class PairUnit:
    """A Silvering unit for the pair stage: adb forwards to Mirror Home (8787) and the supervisor (8791), each
    answering as ControlServer and OtaServer do, and the network at self.ip."""

    serial = SERIAL

    def __init__(self, folder: pathlib.Path):
        self.firmware_kind, self.boot, self.network_boot = "silvering", FIRST_BOOT, None
        self.code, self.tokens = "123456", set()
        self.ip, self.connected, self.wired, self.join_after, self.joining = "192.168.1.40", False, False, 2, None
        self.owner, self.provisioned, self.ota_token = True, False, None
        self.fingerprint, self.ota_fingerprint = SILVERING_PRINT, None
        self.forwards: dict[int, int] = {}
        self.calls: list[tuple] = []
        self.token_file = folder / "ota.json"
        self.bootstrap_file = folder / "bootstrap.txt"
        self.bootstrap_file.write_text("b" * 43 + "\n", encoding="utf-8")
        self.provisions = 0
        self.ota_boot, self.status_error, self.window_status, self.configure_lost = FIRST_BOOT, None, 200, False
        self.paired_elsewhere, self.network_ota_refuses, self.on_ota_bootstrap = False, False, None

    # USB
    def firmware(self):
        return self.firmware_kind

    def boot_id(self):
        return self.boot

    def prop(self, name):
        assert name == "ro.build.fingerprint"
        return self.fingerprint

    def forward(self, remote):
        local = 40000 + remote
        self.forwards[local] = remote
        return local

    def unforward(self, local):
        del self.forwards[local]

    # The network and the forwards
    def call(self, host, port, method, path, token=None, payload=None, timeout=None):
        self.calls.append((host, port, method, path, payload))
        if host == "127.0.0.1" and port in self.forwards:
            remote, loopback = self.forwards[port], True
        elif host == self.ip and (self.connected or self.wired):
            remote, loopback = port, False
        else:
            raise ConnectionRefusedError(f"nothing answers at {host}:{port}")
        if remote == install.HOME_PORT and (method, path) == ("GET", "/api/v1/bootstrap"):
            assert loopback
            paired = bool(self.tokens) or self.paired_elsewhere
            return 200, {"paired": paired, "pairingOpen": not paired}
        if remote == install.OTA_PORT:
            assert loopback and (method, path) == ("GET", "/api/v1/bootstrap")
            if self.on_ota_bootstrap:
                self.on_ota_bootstrap()
            return 200, {"deviceOwner": self.owner, "provisioned": self.provisioned}
        if (method, path) == ("POST", "/api/v1/pair"):
            if payload["code"] != self.code:
                return 401, {"reason": "wrong-code"}
            token = f"token{len(self.tokens)}" + "x" * 38
            self.tokens.add(token)
            return 200, {"token": token, "clientId": "c1", "clientName": payload["name"]}
        if (method, path) in {("GET", "/api/v1/status"), ("GET", "/api/v1/health")} and loopback:
            pass
        elif token not in self.tokens:
            return 401, {"error": "Authentication required"}
        if (method, path) == ("GET", "/api/v1/clients"):
            return 200, {"clients": []}
        if (method, path) == ("GET", "/api/v1/status"):
            if self.joining is not None and not self.connected:
                self.joining -= 1
                self.connected = self.joining <= 0
            wifi = {"connected": True, "ipAddress": self.ip, "ssid": "Home"} if self.connected else {"connected": False}
            return 200, {"wifi": wifi}
        if (method, path) == ("POST", "/api/v1/wifi/configure"):
            assert timeout and timeout > 15
            self.joining = self.join_after
            if self.configure_lost:
                raise TimeoutError("timed out")
            return 202, {"accepted": True, "message": "Saved", "ipAddress": None}
        if (method, path) == ("GET", "/api/v1/health"):
            return 200, {"device": {"bootId": self.network_boot or self.boot}}
        if (method, path) == ("POST", "/api/v1/pair/window"):
            return (200, {"code": "654321", "expiresInSeconds": 300}) if self.window_status == 200 else (503, {})
        raise AssertionError(f"unexpected {method} {path}")

    # The supervisor, as PairOta reaches it
    def provision(self, host):
        assert self.owner and not self.provisioned
        if self.bootstrap_file.read_text(encoding="utf-8").strip() != "b" * 43:
            raise PairRefused('OTA provisioning failed (401): {"error":"OTA bootstrap authentication is unavailable"}')
        self.provisions += 1
        self.provisioned, self.ota_token = True, "o" * 43
        self.token_file.write_text(json.dumps({"host": host, "port": 8791, "token": self.ota_token}), encoding="utf-8")
        return {"provisioned": True, "host": host}

    def status(self, host, port, token):
        if host != self.ip and host != "127.0.0.1":
            raise ConnectionRefusedError(host)
        if token != self.ota_token or (host == self.ip and self.network_ota_refuses):
            raise PairRefused("OTA request failed (401): Invalid OTA request signature")
        if self.status_error:
            raise self.status_error
        return {"deviceOwner": True, "firmwareSupported": True, "updaterVersion": "1.4.1", "state": "idle",
                "deviceFingerprint": self.ota_fingerprint or self.fingerprint,
                "health": {"device": {"bootId": self.ota_boot}}}

    @staticmethod
    def refused(error):
        return isinstance(error, PairRefused) and "signature" in str(error)

    @staticmethod
    def secret_refused(error):
        return isinstance(error, PairRefused) and "bootstrap" in str(error)


class Pair(unittest.TestCase):
    """Guide stage 12 after `owner`, against PairUnit."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        self.unit = PairUnit(self.folder)
        self.mirror = self.folder / "mirror.json"
        self.said: list[str] = []
        self.clock = FinalClock(self)

    def tick(self, now, seconds=0):
        pass

    def run_stage(self, **options):
        options.setdefault("code", self.unit.code)
        options.setdefault("network", ("Home", "secret passphrase", False))
        result, code = install.pair_stage(self.unit, self.unit.call, self.unit, self.mirror, clock=self.clock,
                                          say=self.said.append, stamp="20261209-090000", **options)
        self.assertEqual({}, self.unit.forwards, "every forward is removed")
        return result, code

    def sent(self, method, path):
        return [call for call in self.unit.calls if call[2:4] == (method, path)]

    def test_fresh_unit_is_paired_joined_and_provisioned_and_each_read_back(self):
        result, code = self.run_stage()
        self.assertEqual(0, code, result)
        self.assertEqual({step: install.DONE for step in install.PAIR_STEPS}, result["steps"])
        saved = json.loads(self.mirror.read_text(encoding="utf-8"))
        self.assertEqual(("192.168.1.40", 8787), (saved["host"], saved["port"]))
        self.assertIn(saved["token"], self.unit.tokens)
        self.assertEqual(1, self.unit.provisions)
        self.assertEqual({"url": "http://192.168.1.40:8787/", "code": "654321", "minutes": 5}, result["browser"])
        # The pairing and the network went through the USB forward; the checks after them over the network.
        self.assertEqual("127.0.0.1", self.sent("POST", "/api/v1/pair")[0][0])
        self.assertEqual("127.0.0.1", self.sent("POST", "/api/v1/wifi/configure")[0][0])
        self.assertEqual("192.168.1.40", self.sent("GET", "/api/v1/health")[0][0])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            install.print_pair(result)
        self.assertNotIn("secret passphrase", output.getvalue() + json.dumps(result) + "".join(self.said))

    def test_a_second_run_changes_nothing_and_check_only_reads(self):
        self.run_stage()
        self.unit.calls.clear()
        result, code = self.run_stage(code=None, network=None)
        self.assertEqual(0, code, result)
        self.assertEqual([], result["changes"])
        self.assertEqual([], self.sent("POST", "/api/v1/pair") + self.sent("POST", "/api/v1/wifi/configure"))
        self.assertEqual(1, self.unit.provisions)
        self.unit.calls.clear()
        result, code = self.run_stage(code=None, network=None, check=True)
        self.assertEqual(0, code, result)
        self.assertEqual([], [call for call in self.unit.calls if call[2] != "GET"])

    def test_a_client_file_the_unit_refuses_is_kept_aside_and_replaced(self):
        self.mirror.write_text(json.dumps({"host": "10.0.0.196", "port": 8787, "token": "old" * 15}), encoding="utf-8")
        result, code = self.run_stage()
        self.assertEqual(0, code, result)
        kept = self.folder / "mirror.json.replaced-20261209-090000"
        self.assertEqual([str(kept)], result["keptAside"])
        self.assertEqual("old" * 15, json.loads(kept.read_text(encoding="utf-8"))["token"])
        self.assertIn(json.loads(self.mirror.read_text(encoding="utf-8"))["token"], self.unit.tokens)

    def test_a_wrong_code_pairs_nothing_and_asks_again(self):
        result, code = self.run_stage(code="999999")
        self.assertEqual(4, code)
        self.assertFalse(self.mirror.exists())
        self.assertIn("not right", " ".join(result["advice"]))
        self.assertEqual(4, self.run_stage(code=None, ask_code=lambda: None)[1])

    def test_no_wifi_address_in_time_is_incomplete(self):
        self.unit.join_after = 10 ** 6
        result, code = self.run_stage()
        self.assertEqual(4, code)
        self.assertEqual(install.TO_DO, result["steps"]["wifi"])
        self.assertGreaterEqual(self.clock.time, install.WIFI_WAIT)
        self.assertEqual(0, self.unit.provisions)

    def test_an_address_answering_from_another_boot_stops_before_ota(self):
        self.unit.network_boot = SECOND_BOOT
        result, code = self.run_stage()
        self.assertEqual(3, code)
        self.assertEqual(install.STOP, result["steps"]["sameUnit"])
        self.assertEqual(0, self.unit.provisions)

    def test_a_supervisor_holding_a_token_this_computer_lacks_is_not_reprovisioned(self):
        self.unit.provisioned, self.unit.ota_token = True, "z" * 43
        result, code = self.run_stage()
        self.assertEqual(3, code)
        self.assertIn("recover-token", " ".join(result["advice"]))
        self.assertEqual(0, self.unit.provisions)
        self.assertFalse(self.unit.token_file.exists())

    def test_without_the_bootstrap_secret_nothing_is_provisioned(self):
        self.unit.bootstrap_file.unlink()
        result, code = self.run_stage()
        self.assertEqual(3, code)
        self.assertEqual(0, self.unit.provisions)

    def test_a_secret_the_supervisor_was_not_built_with_stops_rather_than_asking_to_run_again(self):
        self.unit.bootstrap_file.write_text("c" * 43, encoding="utf-8")
        result, code = self.run_stage()
        self.assertEqual(3, code, result)
        self.assertEqual(install.STOP, result["steps"]["ota"])
        self.assertIn("--bootstrap-file", " ".join(result["advice"]))

    def test_a_supervisor_naming_another_fingerprint_stops(self):
        self.unit.ota_fingerprint = SILVERING_PRINT.replace("0123456789ab", "ba9876543210")
        result, code = self.run_stage()
        self.assertEqual(3, code)
        self.assertEqual(install.STOP, result["steps"]["otaStatus"])

    def test_the_factory_image_is_refused_before_anything_is_sent(self):
        self.unit.firmware_kind = "factory"
        result, code = self.run_stage()
        self.assertEqual(3, code)
        self.assertEqual([], self.unit.calls)

    def test_a_given_address_leaves_wifi_unchecked(self):
        self.unit.wired = True  # reachable at its address, but Mirror Home reports no Wi-Fi
        result, code = self.run_stage(address=self.unit.ip, network=None)
        self.assertEqual(5, code, result)
        self.assertEqual(install.NOT_CHECKED, result["steps"]["wifi"])
        self.assertEqual(install.DONE, result["steps"]["otaStatus"])
        self.assertEqual([], self.sent("POST", "/api/v1/wifi/configure"))
        self.assertEqual(3, self.run_stage(address="8.8.8.8")[1])

    def test_check_reports_a_new_address_and_a_normal_run_saves_it_in_both_files(self):
        self.run_stage()
        self.unit.ip = "192.168.1.77"
        before = (self.mirror.read_bytes(), self.unit.token_file.read_bytes())
        result, code = self.run_stage(code=None, network=None, check=True)
        self.assertEqual(0, code, result)
        self.assertEqual(before, (self.mirror.read_bytes(), self.unit.token_file.read_bytes()))
        self.assertIn("run without --check", " ".join(result["advice"]))
        result, code = self.run_stage(code=None, network=None)
        self.assertEqual(0, code, result)
        for path in (self.mirror, self.unit.token_file):
            self.assertEqual("192.168.1.77", json.loads(path.read_text(encoding="utf-8"))["host"])

    def test_a_supervisor_naming_no_boot_stops(self):
        self.unit.ota_boot = None
        result, code = self.run_stage()
        self.assertEqual(3, code)
        self.assertEqual(install.STOP, result["steps"]["otaStatus"])

    def test_an_unreadable_status_for_a_saved_token_is_no_reason_to_replace_it(self):
        self.run_stage()
        token = self.unit.token_file.read_bytes()
        self.unit.status_error = ValueError("OTA supervisor returned invalid JSON")
        result, code = self.run_stage(code=None, network=None)
        self.assertEqual(1, code, result)
        self.assertNotIn("recover-token", json.dumps(result))
        self.assertEqual(token, self.unit.token_file.read_bytes())

    def test_secrets_files_must_be_three_different_files(self):
        self.unit.token_file = self.mirror
        result, code = self.run_stage()
        self.assertEqual(3, code)
        self.assertEqual([], self.unit.calls)

    def test_no_browser_code_is_incomplete(self):
        self.unit.window_status = 503
        result, code = self.run_stage()
        self.assertEqual(4, code, result)
        self.assertEqual(install.DONE, result["steps"]["otaStatus"])

    def test_a_lost_answer_to_the_network_is_settled_by_the_status(self):
        self.unit.configure_lost = True
        result, code = self.run_stage()
        self.assertEqual(0, code, result)
        self.assertIn("its answer was lost", " ".join(result["changes"]))

    def test_kept_files_never_replace_each_other(self):
        for content in ("first", "second"):
            self.mirror.write_text(content, encoding="utf-8")
            install.keep_aside(self.mirror, "20261209-090000")
        kept = sorted(path.read_text(encoding="utf-8") for path in self.folder.glob("mirror.json.replaced-*"))
        self.assertEqual(["first", "second"], kept)

    def test_no_code_while_paired_elsewhere_stops_with_recovery_for_this_unit(self):
        self.unit.paired_elsewhere = True
        result, code = self.run_stage(code=None, ask_code=lambda: None)
        self.assertEqual(3, code, result)
        self.assertIn(f"adb -s {SERIAL} shell pm clear", " ".join(result["advice"]))

    def test_a_counter_refusal_is_no_reason_to_recover_a_token(self):
        self.run_stage()
        self.unit.status_error = PairRefused("OTA request failed (401): OTA request counter is too old")
        result, code = self.run_stage(code=None, network=None)
        self.assertEqual(1, code, result)
        self.assertNotIn("recover-token", json.dumps(result))

    def test_the_ota_address_is_saved_only_once_the_supervisor_there_passes(self):
        self.run_stage()
        token_file = self.unit.token_file.read_bytes()
        self.unit.ip, self.unit.network_ota_refuses = "192.168.1.77", True
        result, code = self.run_stage(code=None, network=None)
        self.assertEqual(3, code, result)
        self.assertEqual(token_file, self.unit.token_file.read_bytes())

    def test_no_secrets_file_may_be_another_ones_temporary_file(self):
        self.unit.bootstrap_file = self.folder / "mirror.json.tmp"
        self.unit.bootstrap_file.write_text("b" * 43, encoding="utf-8")
        result, code = self.run_stage()
        self.assertEqual(3, code)
        self.assertEqual([], self.unit.calls)
        self.unit.bootstrap_file = self.folder / "bootstrap.txt"
        self.unit.token_file = self.folder / "mirror.json.lock"
        self.assertEqual(3, self.run_stage()[1])
        self.assertFalse(self.unit.token_file.exists())

    def test_a_token_saved_meanwhile_gets_no_advice_to_replace_it(self):
        self.run_stage()
        token = self.unit.token_file.read_bytes()
        self.unit.token_file.unlink()
        self.unit.on_ota_bootstrap = lambda: self.unit.token_file.write_bytes(token)
        result, code = self.run_stage(code=None, network=None, check=True)
        self.assertEqual(1, code, result)
        self.assertNotIn("recover-token", json.dumps(result))

    def test_sidecars_are_named_beside_the_paths_as_given(self):
        vault = self.folder / "vault"
        vault.mkdir()
        (vault / "client.json").write_text("{}", encoding="utf-8")
        try:
            (self.folder / "client.json").symlink_to(vault / "client.json")
        except OSError:
            self.skipTest("this account cannot make symbolic links")
        self.mirror = self.folder / "client.json"
        self.unit.bootstrap_file = self.folder / "client.json.tmp"
        self.unit.bootstrap_file.write_text("b" * 43, encoding="utf-8")
        self.assertEqual(3, self.run_stage()[1])
        self.assertEqual([], self.unit.calls)

    def test_check_creates_no_lock(self):
        self.run_stage()
        for lock_file in self.folder.glob("*.lock"):
            lock_file.unlink()
        self.assertEqual(0, self.run_stage(code=None, network=None, check=True)[1])
        self.assertEqual([], list(self.folder.glob("*.lock")))

    def test_a_file_another_installer_wrote_meanwhile_is_left_as_it_is(self):
        def other_installer():
            self.mirror.write_text('{"host": "192.168.1.9", "token": "theirs"}', encoding="utf-8")
            return self.unit.code
        result, code = self.run_stage(code=None, ask_code=other_installer)
        self.assertEqual(1, code, result)
        self.assertIn("theirs", self.mirror.read_text(encoding="utf-8"))

    def test_a_secrets_file_another_installer_holds_stops_before_anything_is_sent(self):
        with open(self.unit.token_file.with_name("ota.json.lock"), "a+") as handle:
            install.lock(handle)
            try:
                result, code = self.run_stage()
            finally:
                install.lock(handle, release=True)
        self.assertEqual(3, code, result)
        self.assertEqual([], self.unit.calls)
        self.assertEqual(0, self.run_stage()[1])

    def test_firmware_is_judged_as_mirrorctl_does(self):
        properties = {"ro.product.name": "silvering", "ro.product.device": "msm8916_64",
                      "ro.board.platform": "msm8916", "ro.build.version.release": "6.0.1", "ro.build.id": "MMB29M",
                      "ro.build.fingerprint": SILVERING_PRINT}
        usb = install.PairUsb(None, SERIAL)
        usb.prop = properties.__getitem__
        self.assertEqual("silvering", usb.firmware())
        properties["ro.board.platform"] = "imx8mm"
        self.assertIn("imx8mm", usb.firmware())


if __name__ == "__main__":
    unittest.main()
