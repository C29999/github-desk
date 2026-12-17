import unittest

from esp_diagnostics import BootInfo


P4_ROM = "ESP-ROM:esp32p4-eco7-20260109"
C5_ROM = "ESP-ROM:esp32c5-eco4-20250220"
WDT = "rst:0x7 (TG0WDT_SYS_RST),boot:0x8 (SPI_FAST_FLASH_BOOT)"
DOWNLOAD = "rst:0x1 (POWERON),boot:0x0 (DOWNLOAD(USB/UART0))"
PARTIAL_DOWNLOAD = "rst:0x1 (POWERON),boot:0x28 (DOWNLOAD(UART0/U"


class BootInfoTests(unittest.TestCase):
    def test_split_banner_and_reset_without_final_newline(self):
        info = BootInfo()
        info.feed("ESP-RO")
        self.assertEqual(info.chip, "")
        info.feed("M:esp32p4-eco7-20260109")
        self.assertEqual((info.chip, info.boots), ("ESP32-P4", 1))
        info.feed("\r\nBuild:Jan 9 2026\r\nrst:0x7 (TG0WDT_SYS_RST)")
        self.assertEqual((info.boots, info.watchdogs), (1, 1))
        self.assertIn("看门狗", info.reset)
        info.feed(",boot:0x8 (SPI_FAST_")
        info.feed("FLASH_BOOT)")
        self.assertEqual(info.mode, "Flash 启动")
        info.feed("")
        info.feed("\r")
        info.feed("\n")
        self.assertEqual((info.boots, info.watchdogs), (1, 1))

    def test_c5_download_and_wait_prompt(self):
        info = BootInfo()
        info.feed(C5_ROM + "\n" + DOWNLOAD)
        self.assertEqual((info.chip, info.mode), ("ESP32-C5", "下载模式"))
        self.assertEqual(info.reset, "POWERON")
        info.feed("\rwaiting for download")
        self.assertEqual((info.boots, info.watchdogs), (1, 0))
        prompt = BootInfo()
        prompt.feed("waiting for down")
        prompt.feed("load")
        self.assertEqual((prompt.chip, prompt.mode), ("", "下载模式"))

    def test_glued_c5_banner_clears_download_mode(self):
        for prefix in ("", "\nrst:0x1", "\nB", "\nBuild:Jul", "\nBuild:Jul  \ufffd"):
            with self.subTest(prefix=prefix):
                info = BootInfo()
                info.feed(C5_ROM + "\n" + DOWNLOAD)
                self.assertEqual(info.mode, "下载模式")
                info.feed(prefix + C5_ROM)
                self.assertEqual((info.chip, info.boots, info.mode, info.reset),
                                 ("ESP32-C5", 2, "", ""))

    def test_truncated_download_does_not_confirm_download_mode(self):
        info = BootInfo()
        info.feed(PARTIAL_DOWNLOAD)
        self.assertEqual(info.mode, "")
        info.feed("SB))")
        self.assertEqual(info.mode, "下载模式")

    def test_truncated_download_followed_by_banner_across_chunks(self):
        log = C5_ROM + "\r\n" + PARTIAL_DOWNLOAD + C5_ROM
        for chunks in [[log[:i], log[i:]] for i in range(len(log) + 1)] + [list(log)]:
            info = BootInfo()
            for chunk in chunks:
                info.feed(chunk)
                self.assertEqual(info.mode, "")
            self.assertEqual((info.chip, info.boots, info.reset), ("ESP32-C5", 2, ""))

    def test_debug_banner_does_not_clear_download_mode(self):
        info = BootInfo()
        info.feed(C5_ROM + "\n" + DOWNLOAD + "\ndebug: " + P4_ROM)
        self.assertEqual((info.chip, info.boots, info.mode), ("ESP32-C5", 1, "下载模式"))

    def test_continuous_c5_restarts_without_line_breaks(self):
        banner = "ESP-ROM:esp32c5-eco3-20250704"
        fragments = (banner, "ESP-ROM:esp32c5-eco3-20", "ESP-ROM:esp32c5-eco3\ufffd")
        info = BootInfo()
        info.feed(PARTIAL_DOWNLOAD + banner)
        for count in range(2, 302):
            fragment = fragments[count % len(fragments)]
            info.feed(fragment[:7])
            self.assertEqual(info.boots, count - 1)
            info.feed(fragment[7:])
            self.assertEqual((info.boots, info.chip, info.mode), (count, "ESP32-C5", ""))
        info.feed("\r\n" + WDT)
        self.assertEqual((info.boots, info.watchdogs, info.mode), (301, 1, "Flash 启动"))

    def test_listening_begins_mid_banner_or_in_noise(self):
        for prefix in ("eco3-20", "\x00\ufffd\x10", "p32c5-eco3-20"):
            info = BootInfo()
            info.feed(prefix)
            for _ in range(130):
                info.feed("ESP-ROM:esp32c5-eco3-20")
            self.assertEqual((info.chip, info.boots, info.mode), ("ESP32-C5", 130, ""))

    def test_long_burst_in_one_read_and_debug_quotes(self):
        burst = "ESP-ROM:esp32c5-eco3-20" * 200
        for end in ("", "\r\n"):
            with self.subTest(end=end):
                info = BootInfo()
                info.feed("debug: " + burst + "\n")
                self.assertEqual(info.boots, 0)
                info.feed(PARTIAL_DOWNLOAD + burst + end)
                self.assertEqual((info.boots, info.mode), (200, ""))
                info.feed(C5_ROM)
                self.assertEqual((info.boots, info.mode), (201, ""))

    def test_corrupt_download_and_split_banner_after_long_noise(self):
        info = BootInfo()
        info.feed(PARTIAL_DOWNLOAD + "\ufffdSB))\n")
        self.assertEqual(info.mode, "")
        info.feed(PARTIAL_DOWNLOAD + "\ufffd" * 4096 + "SB))")
        self.assertEqual(info.mode, "")
        info.feed("\ufffdESP-RO")
        info.feed("M:esp32c5-eco3")
        self.assertEqual((info.boots, info.chip, info.mode), (2, "ESP32-C5", ""))

    def test_probe_and_flash_are_not_boot_events(self):
        info = BootInfo()
        info.feed("Chip type:          ESP32-P4 (revision v1.0)\r\nDetected flash size: 16M")
        self.assertEqual((info.chip, info.revision), ("ESP32-P4", "v1.0"))
        self.assertEqual(info.flash, "")
        info.feed("B")
        self.assertEqual(info.flash, "16 MB")
        info.feed("\nChip is ESP32-C3 (QFN32) (revision v0.4)")
        self.assertEqual((info.chip, info.revision, info.flash), ("ESP32-C3", "v0.4", ""))
        self.assertEqual(info.boots, 0)

    def test_partial_ansi_reset_keeps_banner_visible(self):
        info = BootInfo()
        info.feed("ESP-ROM:esp32c3-api1-20210207")
        for char in "\x1b[0m\r\n":
            info.feed(char)
            self.assertEqual((info.chip, info.boots), ("ESP32-C3", 1))

    def test_chunk_boundaries_do_not_change_results(self):
        log = (
            "\x1b[32m" + P4_ROM + "\x1b[0m\r\n" + WDT + "\r\n"
            "I (20) boot: chip revision: v3.1\r\n"
            "\x1b[0;32mI (27) boot.esp32p4: SPI Flash Size : 16MB\x1b[0m"
        )
        for chunks in [[log[:i], log[i:]] for i in range(len(log) + 1)] + [list(log)]:
            info = BootInfo()
            for chunk in chunks:
                info.feed(chunk)
            self.assertEqual((info.chip, info.mode, info.revision, info.flash),
                             ("ESP32-P4", "Flash 启动", "v3.1", "16 MB"))
            self.assertEqual((info.boots, info.watchdogs), (1, 1))

    def test_restarts_and_reset_without_banner(self):
        info = BootInfo()
        info.feed("\n".join([WDT, C5_ROM, WDT, C5_ROM, DOWNLOAD]))
        self.assertEqual((info.boots, info.watchdogs, info.mode), (3, 2, "下载模式"))
        info.feed("\n" + C5_ROM)
        self.assertEqual((info.boots, info.watchdogs, info.mode, info.reset), (4, 2, "", ""))
        info.feed("\nrst:0x10 (RTCWDT_RTC_RST)")
        self.assertEqual((info.boots, info.watchdogs), (4, 3))

    def test_noise_mentions_and_incomplete_matches(self):
        info = BootInfo()
        info.feed(
            "COM5 - USB Serial Device (ESP32-C5)\n"
            "I (200) app: ESP32-P4 flash size: 8MB\n"
            "debug: " + P4_ROM + "\n"
            "echo: " + WDT + "\n"
            "Task watchdog got triggered. WDT reset SPI_FAST_FLASH_BOOT\n"
            "DOWNLOAD_BOOT waiting for download\n"
            "Chip type: ESP32-C5invalid\n"
            "ESP-ROM:esp32c5"
        )
        self.assertEqual(info.boots, 1)
        info.feed("invalid")
        self.assertEqual((info.chip, info.flash, info.revision, info.mode, info.reset),
                         ("", "", "", "", ""))
        self.assertEqual((info.boots, info.watchdogs), (0, 0))


if __name__ == "__main__":
    unittest.main()
