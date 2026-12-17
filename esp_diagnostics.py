"""Incremental ESP boot diagnostics from received text and esptool output."""

import re


_MAX_LINE_CHARS = 2048
# A chunk may end halfway through the trailing color reset.
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]?|$)")
# A reset may interrupt the previous line before CR/LF. Restrict the prefix
# to ROM fragments so an application line quoting a banner is not a new boot.
_ROM = re.compile(r"ESP-ROM:\s*esp32-?([chps]\d{1,2})(?=$|\W|ESP-ROM:)", re.I)
_ROM_FRAGMENT = re.compile(r"(?:rst:.*|boot:.*|Build:.*|waiting for down.*|B|Bu|Bui|Buil|Build|r|rs|rst|.*\ufffd)", re.I)
_PROBE = re.compile(r"Chip (?:type\s*:|is)\s*ESP32(?:-?([chps]\d{1,2}))?(?=\s|$)", re.I)
_REVISION = re.compile(r"\(revision\s+(v?\d+(?:\.\d+)*)\)", re.I)
_RESET = re.compile(r"rst:\s*0x[\da-f]+\s*\(([\w -]+)\)", re.I)
_BOOT = re.compile(r"boot:\s*0x[\da-f]+\s*\((\w+)(?:\([\w /,+-]+\))?\)", re.I)
_IDF_BOOT = re.compile(r"^I\s*\(\d+\)\s+boot(?:\.esp32\w+)?:\s*", re.I)
_IDF_REVISION = re.compile(r"chip revision:\s*(v?\d+(?:\.\d+)*)", re.I)
_FLASH = re.compile(r"(?:(?:Detected|SPI)\s+)?flash size\s*:\s*(\d+)\s*(MB|KB)", re.I)
_MODES = {
    "DOWNLOAD": "下载模式",
    "DOWNLOAD_BOOT": "下载模式",
    "UART_DOWNLOAD_BOOT": "下载模式",
    "SPI_FLASH_BOOT": "Flash 启动",
    "SPI_FAST_FLASH_BOOT": "Flash 启动",
}


class BootInfo:
    """Keep one instance per connection. Count watchdog resets, not log mentions."""

    def __init__(self):
        self.chip = ""
        self.revision = ""
        self.flash = ""
        self.mode = ""
        self.reset = ""
        self.boots = 0
        self.watchdogs = 0
        self._awaiting_reset = False
        self._tail = ""
        self._before_tail = None

    def feed(self, text: str) -> None:
        """Show even an unterminated line, replacing its effects as more text arrives."""
        if not text:
            return
        if self._tail:
            (self.chip, self.revision, self.flash, self.mode, self.reset,
             self.boots, self.watchdogs, self._awaiting_reset) = self._before_tail

        lines = re.split(r"[\r\n]", self._tail + text)
        self._tail = lines.pop()
        for line in lines:
            if line:
                self._parse(line)
        if len(self._tail) > _MAX_LINE_CHARS:
            self._compact_tail()
        if self._tail:
            self._before_tail = (
                self.chip, self.revision, self.flash, self.mode, self.reset,
                self.boots, self.watchdogs, self._awaiting_reset,
            )
            self._parse(self._tail)

    def _compact_tail(self) -> None:
        # A reboot can interrupt the banner before CR/LF. Commit earlier boots
        # and keep the last banner provisional in case the chip name continues.
        line = _ANSI.sub("", self._tail).lstrip()
        rom = self._commit_earlier_banners(line)
        if rom:
            line = line[rom.start():]
        if len(line) > _MAX_LINE_CHARS:
            # Keep the original line context and any split banner at the end.
            # Mark the gap so two fragments can't form a download prompt.
            half = _MAX_LINE_CHARS // 2
            line = line[:half] + "\x00" + line[1 - half:]
        self._tail = line

    def _set_chip(self, family: str) -> None:
        chip = "ESP32-" + family.upper() if family else "ESP32"
        if self.chip and chip != self.chip:
            self.revision = self.flash = self.mode = self.reset = ""
            self._awaiting_reset = False
        self.chip = chip

    def _record_boot(self, family: str) -> None:
        self.boots += 1
        self._set_chip(family)
        self._awaiting_reset = True
        self.mode = self.reset = ""

    def _commit_earlier_banners(self, line: str):
        """Count all but the final banner and return its match, if any."""
        rom = _ROM.search(line)
        if not rom:
            return None
        prefix = line[:rom.start()].strip()
        if prefix and not _ROM_FRAGMENT.fullmatch(prefix):
            # Opening a streaming port can land mid-banner. Require another
            # banner to resync after a short, unlabelled fragment.
            if not re.fullmatch(r"[^\s:]{1,32}", prefix) or not _ROM.search(line, rom.end()):
                return None
        for newer in _ROM.finditer(line, rom.end()):
            self._record_boot(rom[1])
            rom = newer
        return rom

    def _parse(self, line: str) -> None:
        line = _ANSI.sub("", line).strip()
        rom = self._commit_earlier_banners(line)
        if rom:
            self._record_boot(rom[1])
            return

        probe = _PROBE.match(line)
        if probe:
            self._set_chip(probe[1] or "")
            revision = _REVISION.search(line)
            if revision:
                self.revision = revision[1]
            return

        # Partial boot records must clear any earlier download indication.
        if line.lower().startswith(("rst:", "boot:", "esp-rom:")):
            self.mode = ""
        reset = _RESET.match(line)
        if reset:
            # Normally the banner and rst line describe the same boot.
            if not self._awaiting_reset:
                self.boots += 1
            self._awaiting_reset = False
            self.mode = ""
            self.reset = reset[1]
            if "WDT" in self.reset.upper() or "WATCHDOG" in self.reset.upper():
                self.watchdogs += 1
                self.reset = f"看门狗复位 ({self.reset})"
            line = line[reset.end():].lstrip(" ,\t")

        boot = _BOOT.fullmatch(line)
        if boot:
            self.mode = _MODES.get(boot[1].upper(), "")
            self._awaiting_reset = False
            return
        if line.lower() == "waiting for download":
            self.mode = "下载模式"
            self._awaiting_reset = False
            return

        line = _IDF_BOOT.sub("", line)
        revision = _IDF_REVISION.fullmatch(line)
        if revision:
            self.revision = revision[1]
        flash = _FLASH.fullmatch(line)
        if flash:
            self.flash = f"{flash[1]} {flash[2].upper()}"
