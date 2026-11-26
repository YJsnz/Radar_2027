#!/usr/bin/env python3
"""Discover PlutoSDR (IIO) and RTL-SDR (Soapy) devices for the launcher."""

import argparse
import ipaddress
import json
import os
import re
import shutil
import subprocess
from pathlib import Path


IIO_URI_PATTERN = re.compile(r"\b(?:ip|usb):[A-Za-z0-9_.:-]+")
RTL_USB_IDS = {
    ("0bda", "2832"),
    ("0bda", "2838"),
    ("0bda", "2833"),
    ("0bda", "2831"),
}
PLUTO_USB_ID = ("0456", "b673")
PLUTO_IIO_USB_INTERFACE = "5"


def _command_path(name):
    found = shutil.which(name)
    if found:
        return found
    local = Path.home() / ".local" / "bin" / name
    return str(local) if local.is_file() else None


def _run(args, timeout, env=None):
    try:
        result = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return "", str(error)
    return result.stdout, "" if result.returncode == 0 else result.stdout.strip()


def _private_pluto_candidates():
    ip_command = _command_path("ip")
    if not ip_command:
        return []
    output, _warning = _run([ip_command, "-o", "-4", "addr", "show"], 2.0)
    candidates = []
    for line in output.splitlines():
        for value in re.findall(r"\binet\s+([0-9.]+/\d+)", line):
            try:
                interface = ipaddress.ip_interface(value)
            except ValueError:
                continue
            network = interface.network
            if network.is_private and 16 <= network.prefixlen <= 30:
                target = str(network.network_address + 1)
                if target != str(interface.ip):
                    candidates.append(f"ip:{target}")
    return candidates


def _pluto_usb_devices():
    """Return directly-addressable Pluto USB IIO URIs and physical identities."""
    devices = []
    for usb_path in sorted(Path("/sys/bus/usb/devices").glob("*")):
        try:
            vendor = (usb_path / "idVendor").read_text(encoding="ascii").strip().lower()
            product_id = (usb_path / "idProduct").read_text(encoding="ascii").strip().lower()
        except OSError:
            continue
        if (vendor, product_id) != PLUTO_USB_ID:
            continue
        try:
            bus = (usb_path / "busnum").read_text(encoding="ascii").strip()
            address = (usb_path / "devnum").read_text(encoding="ascii").strip()
            serial = (usb_path / "serial").read_text(encoding="utf-8").strip()
            product = (usb_path / "product").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if not bus.isdigit() or not address.isdigit() or not serial:
            continue
        devices.append({
            "uri": f"usb:{int(bus)}.{int(address)}.{PLUTO_IIO_USB_INTERFACE}",
            "serial": serial,
            "product": product or "PlutoSDR",
        })
    return devices


def _iio_devices(current_uris, warnings):
    iio_info = _command_path("iio_info")
    if not iio_info:
        warnings.append("找不到 iio_info，无法扫描 PlutoSDR")
        return []

    scan_output, scan_warning = _run([iio_info, "-s"], 5.0)
    if scan_warning:
        warnings.append(f"IIO 设备枚举提示: {scan_warning[:240]}")

    usb_devices = _pluto_usb_devices()
    candidates = [device["uri"] for device in usb_devices]
    for uri in current_uris:
        if uri.startswith(("ip:", "usb:")):
            candidates.append(uri)
    candidates.extend(IIO_URI_PATTERN.findall(scan_output))
    candidates.extend(_private_pluto_candidates())
    unique_candidates = list(dict.fromkeys(candidates))[:8]

    devices = []
    serial_to_index = {}
    for uri in unique_candidates:
        output, warning = _run([iio_info, "-u", uri], 1.5)
        if warning and not output:
            continue
        lower_output = output.lower()
        if "pluto" not in lower_output and "ad9361" not in lower_output:
            continue
        model_match = re.search(r"^\s*hw_model\s*:\s*(.+?)\s*$", output, re.MULTILINE | re.IGNORECASE)
        serial_match = re.search(r"^\s*hw_serial\s*:\s*(.+?)\s*$", output, re.MULTILINE | re.IGNORECASE)
        model = model_match.group(1).strip() if model_match else "PlutoSDR"
        serial = serial_match.group(1).strip() if serial_match else ""
        label_parts = [model]
        if serial:
            label_parts.append(f"SN {serial}")
        label_parts.append(uri)
        item = {
            "kind": "pluto",
            "uri": uri,
            "label": " · ".join(label_parts),
            "available": True,
            "serial": serial,
        }
        if serial and serial in serial_to_index:
            index = serial_to_index[serial]
            previous = devices[index]
            item_priority = (uri in current_uris, uri.startswith("usb:"))
            previous_priority = (
                previous["uri"] in current_uris,
                previous["uri"].startswith("usb:"),
            )
            if item_priority > previous_priority:
                devices[index] = item
            continue
        if serial:
            serial_to_index[serial] = len(devices)
        devices.append(item)

    for physical in usb_devices:
        serial = physical["serial"]
        if serial in serial_to_index:
            continue
        serial_to_index[serial] = len(devices)
        devices.append({
            "kind": "pluto",
            "uri": physical["uri"],
            "label": (
                f"{physical['product']} · SN {serial} · USB已连接，IIO不可用"
            ),
            "available": False,
            "serial": serial,
        })

    inaccessible = sum(
        device["kind"] == "pluto" and not device["available"] for device in devices
    )
    if inaccessible:
        warnings.append(
            f"USB 已发现 {inaccessible} 台 Pluto，但当前用户无法通过 IIO 打开；"
            "检查 USB 设备权限后重新插拔并刷新"
        )
    return devices


def _parse_soapy_devices(output):
    devices = []
    sections = re.split(r"(?=^[ \t]*Found device\b)", output, flags=re.MULTILINE)
    for section in sections:
        fields = {}
        for key, value in re.findall(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*?)\s*$", section, re.MULTILINE):
            fields[key.lower()] = value.strip().strip("\"'")
        if fields.get("driver", "").lower() != "rtlsdr":
            continue
        serial = fields.get("serial", "")
        if not serial:
            label_match = re.search(r"::\s*([A-Za-z0-9_-]+)\s*$", fields.get("label", ""))
            serial = label_match.group(1) if label_match else ""
        if not serial:
            continue
        product = fields.get("product") or fields.get("label") or "RTL-SDR"
        devices.append({
            "kind": "rtlsdr",
            "uri": f"rtlsdr:{serial}",
            "label": f"{product} · SN {serial}",
            "available": True,
        })
    return devices


def _rtl_sysfs_devices():
    devices = []
    for usb_path in Path("/sys/bus/usb/devices").glob("*"):
        try:
            vendor = (usb_path / "idVendor").read_text(encoding="ascii").strip().lower()
            product_id = (usb_path / "idProduct").read_text(encoding="ascii").strip().lower()
        except OSError:
            continue
        if (vendor, product_id) not in RTL_USB_IDS:
            continue
        try:
            serial = (usb_path / "serial").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if not serial:
            continue
        try:
            product = (usb_path / "product").read_text(encoding="utf-8").strip()
        except OSError:
            product = "RTL-SDR"
        devices.append({
            "kind": "rtlsdr",
            "uri": f"rtlsdr:{serial}",
            "label": f"{product or 'RTL-SDR'} · SN {serial}",
            "available": True,
        })
    return devices


def _rtl_devices(warnings, rtl_library_dir=""):
    env = None
    if rtl_library_dir:
        driver_dir = Path(rtl_library_dir).expanduser()
        if not (driver_dir / "librtlsdr.so.0").is_file():
            warnings.append(f"配置的 RTL-SDR 驱动不存在: {driver_dir / 'librtlsdr.so.0'}")
            return []
        env = dict(os.environ)
        current_path = env.get("LD_LIBRARY_PATH", "")
        if str(driver_dir) not in current_path.split(os.pathsep):
            env["LD_LIBRARY_PATH"] = (
                f"{driver_dir}{os.pathsep}{current_path}" if current_path else str(driver_dir)
            )
    soapy_util = _command_path("SoapySDRUtil")
    devices = []
    if soapy_util:
        output, warning = _run([soapy_util, "--find=driver=rtlsdr"], 5.0, env=env)
        devices = _parse_soapy_devices(output)
        if warning and not devices:
            warnings.append(f"Soapy RTL-SDR 枚举提示: {warning[:240]}")
    else:
        warnings.append("找不到 SoapySDRUtil，尝试从 USB sysfs 读取 RTL-SDR 序列号")
    if not devices:
        devices = _rtl_sysfs_devices()
    if not devices:
        warnings.append("未枚举到带可用序列号的 RTL-SDR")
    return devices


def discover(current_uris, rtl_library_dir=""):
    warnings = []
    devices = _iio_devices(current_uris, warnings) + _rtl_devices(warnings, rtl_library_dir)
    unique = []
    seen = set()
    for device in devices:
        if device["uri"] not in seen:
            seen.add(device["uri"])
            unique.append(device)
    return {"devices": unique, "warnings": warnings}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--current-uri", action="append", default=[])
    parser.add_argument("--rtl-library-dir", default="")
    args = parser.parse_args()
    print(json.dumps(discover(args.current_uri, args.rtl_library_dir), ensure_ascii=False))


if __name__ == "__main__":
    main()
