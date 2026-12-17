"""One pinned, local ESP32-C5 image. Executed in the esptool environment by Qt."""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

IMAGE = Path(__file__).resolve().parent / "assets" / "ESP32C5_2.12.9_0X0.bin"
DIGEST = "a9b2eaec9428ba37fc4aec23f16908462215eecef230e61ffab8b44f81c39a73"
IMAGE_LENGTH = 1384640
MIB = 1024 * 1024
BAUD = 460800


def backup_root():
    return Path.home() / "SpringSnow" / "C5-Backups"


def validate(data):
    if len(data) != IMAGE_LENGTH or hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("内置固件长度或 SHA-256 不符，请恢复厂家原始合并包。")


def checked_image(path):
    data = Path(path).read_bytes()
    validate(data)
    return data


def check_device(rom):
    if rom.chip != "ESP32-C5":
        raise ValueError(f"实际目标为 {rom.chip}，只允许烧录 ESP32-C5。")
    # Both the bootloader at 0x2000 and the app at 0x20000 specify 100..199.
    if not 100 <= rom.revision <= 199:
        raise ValueError(f"芯片版本 v{rom.revision//100}.{rom.revision%100} 与该固件的 v1.x 范围不符。")
    if not 4*MIB <= rom.flash_size <= 64*MIB:
        raise ValueError("Flash 容量未知或不足 4 MB，已停止。")
    if rom.secure_boot or rom.encrypted:
        raise ValueError("检测到安全启动或 Flash 加密，禁止写入此通用镜像。")


def install(rom, image, backup_dir, report):
    """Fail closed. The same open connection is used for backup, write and readback."""
    validate(image)
    check_device(rom)
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = backup_dir / f"C5-{stamp}.bin"
    partial = dest.with_suffix(".partial")
    report("backup", 4, f"正在备份完整 Flash（{rom.flash_size//MIB} MB）")
    old = rom.read(0, rom.flash_size)
    if len(old) != rom.flash_size:
        raise IOError("备份长度不完整，未写入。")
    with partial.open("xb") as f:
        f.write(old)
        f.flush()
        os.fsync(f.fileno())
    if partial.read_bytes() != old:
        raise IOError("备份文件核对失败，未写入。")
    partial.rename(dest)
    report("backup", 55, f"原始 Flash 已备份到 {dest}")
    if old[:len(image)] == image:
        report("done", 100, "Flash 内容已与内置固件完全相同，跳过写入。")
        return dest
    report("write", 57, "写入 ESP-Hosted 2.12.9，起始地址 0x0，请勿断电。")
    rom.write(0, image)
    report("verify", 82, "正在读回整个固件并逐字节比较。")
    actual = rom.read(0, len(image))
    if actual != image:
        raise IOError(f"读回内容不一致，请保持供电，原始备份在 {dest}")
    report("done", 100, "写入成功，全部固件已读回并校验一致。")
    return dest


class EspRom:
    def __init__(self, esp, tool, report):
        self.tool = tool
        self.esp = esp
        self.report = report
        self.chip = esp.CHIP_NAME
        if self.chip != "ESP32-C5":
            raise ValueError(f"检测到 {self.chip}，不允许写入 C5 固件。")
        if esp.secure_download_mode:
            raise ValueError("芯片处于安全下载模式，已停止。")
        self.revision = esp.get_chip_revision()
        self.secure_boot = esp.get_secure_boot_enabled()
        self.encrypted = esp.get_flash_encryption_enabled()
        if self.secure_boot or self.encrypted:
            raise ValueError("检测到安全启动或 Flash 加密，已停止。")
        tool.attach_flash(esp)
        capacity = tool.detect_flash_size(esp)
        match = re.fullmatch(r"(\d+)\s*MB", capacity or "", re.I)
        self.flash_size = int(match[1])*MIB if match else 0
        check_device(self)
        self.mac = bytes(esp.read_mac())
        report("check", 2, f"确认 ESP32-C5 v{self.revision//100}.{self.revision%100}，Flash {capacity}，下载模式。")
        self.esp = tool.run_stub(esp)
        if not self.esp.IS_STUB:
            raise RuntimeError("无法加载临时 RAM 烧录助手，已停止。")
        self.esp.change_baud(BAUD)
        tool.attach_flash(self.esp)
        if bytes(self.esp.read_mac()) != self.mac:
            raise RuntimeError("芯片身份变化，取消写入。")

    def read(self, offset, length):
        backup = length == self.flash_size
        start, span, key = (4, 49, "backup") if backup else (82, 17, "verify")
        last = -1

        def progress(done, total, *args):
            nonlocal last
            pct = min(start+span, start + done*span//length)
            if pct > last:
                last = pct
                self.report(key, pct, "")

        return self.esp.read_flash(offset, length, progress)

    def write(self, offset, data):
        if offset != 0 or bytes(self.esp.read_mac()) != self.mac:
            raise RuntimeError("地址或芯片身份不一致，取消写入。")
        validate(data)
        # Never resume a write on a freshly enumerated device.
        self.esp.WRITE_FLASH_ATTEMPTS = 1
        self.tool.write_flash(self.esp, [(0, data)], flash_size="keep",
                              erase_all=False, force=False, compress=True, no_progress=True)


def emit(stage, percent, message):
    print("SPRING_C5 " + json.dumps([stage, percent, message], ensure_ascii=False),
          file=sys.__stdout__, flush=True)


def main():
    from contextlib import redirect_stdout
    parser = argparse.ArgumentParser()
    parser.add_argument("--install-c5", required=True, metavar="COM_PORT")
    parser.add_argument("--trace-handshake", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"COM[1-9]\d*|/dev/[\w.-]+", args.install_c5, re.I):
        emit("error", 0, "串口名无效。")
        return 1
    esp = None
    try:
        image = checked_image(IMAGE)
        emit("check", 1, "内置文件 SHA-256 一致，正在重新核对串口上的芯片。")
        with redirect_stdout(sys.stderr):
            import esptool
            if not esptool.__version__.startswith("5."):
                raise ValueError("需要 esptool 5.x。")
            trace = {"trace_enabled": True} if args.trace_handshake else {}
            esp = esptool.detect_chip(port=args.install_c5, baud=115200,
                                       connect_mode="no-reset", connect_attempts=3, **trace)
            if args.trace_handshake:
                # Trace the ROM handshake only. Do not turn the original flash
                # contents or the incoming firmware into a diagnostic hexdump.
                esp._trace_enabled = False
            rom = EspRom(esp, esptool, emit)
            install(rom, image, backup_root(), emit)
        return 0
    except Exception as exc:
        detail = str(exc).strip()[:420] or type(exc).__name__
        emit("error", 0, detail)
        return 1
    finally:
        if esp is not None:
            esp._port.close()


if __name__ == "__main__":
    raise SystemExit(main())
