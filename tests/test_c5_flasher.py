"""Offline tests for the ESP32-C5 firmware and flash safeguards."""

import hashlib
from pathlib import Path
import tempfile
import unittest

import esp_c5_flasher as flasher


IMAGE_SIZE = 1_384_640
IMAGE_SHA256 = "a9b2eaec9428ba37fc4aec23f16908462215eecef230e61ffab8b44f81c39a73"
MIB = 1024 * 1024


class FakeRom:
    chip = "ESP32-C5"
    revision = 100
    secure_boot = False
    encrypted = False
    mac = "0123456789ab"

    def __init__(self, backup_dir, flash_size=4 * MIB):
        self.backup_dir = backup_dir
        self.flash_size = flash_size
        self.flash = bytearray(hashlib.shake_256(b"C5 flash fixture").digest(flash_size))
        self.writes = []
        self.backups_before_write = {}
        self.fail_backup = False
        self.backup_failed = False
        self.corrupt_at = None
        self.corruption_read = False

    def read(self, offset, length):
        end = offset + length
        if self.fail_backup and not self.writes and end >= self.flash_size:
            self.backup_failed = True
            raise OSError("Simulated failure reading the final flash sector")
        data = self.flash[offset:end]
        if self.writes and self.corrupt_at is not None and offset <= self.corrupt_at < end:
            data[self.corrupt_at - offset] ^= 1
            self.corruption_read = True
        return bytes(data)

    def write(self, offset, data):
        if not self.writes:
            # Capture the on-disk contents at the moment flash first changes.
            self.backups_before_write = {
                path: hashlib.sha256(path.read_bytes()).digest()
                for path in self.backup_dir.rglob("*.bin")
            }
        self.writes.append((offset, bytes(data)))
        self.flash[offset:offset + len(data)] = data


class C5FlasherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.reports = []

    def report(self, stage, percent, message):
        self.reports.append((stage, percent, message))

    def test_checked_image_matches_pinned_firmware(self):
        self.assertIsInstance(flasher.IMAGE, Path)
        image = flasher.checked_image(flasher.IMAGE)
        self.assertIsInstance(image, bytes)
        self.assertEqual(len(image), IMAGE_SIZE)
        self.assertEqual(hashlib.sha256(image).hexdigest(), IMAGE_SHA256)

    def test_checked_image_rejects_changed_and_truncated_files(self):
        original = flasher.IMAGE.read_bytes()
        changed = bytearray(original)
        changed[len(changed) // 2] ^= 1
        path = self.directory / "candidate.bin"
        for case, data in (("one bit changed", changed), ("truncated", original[:-1])):
            with self.subTest(case=case):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    flasher.checked_image(path)

    def test_incompatible_devices_are_never_written(self):
        image = flasher.IMAGE.read_bytes()
        for field, value in (
            ("chip", "ESP32-C6"),
            ("revision", 99),
            ("revision", 200),
            ("flash_size", 2 * MIB),
            ("secure_boot", True),
            ("encrypted", True),
        ):
            with self.subTest(field=field, value=value):
                rom = FakeRom(self.directory)
                setattr(rom, field, value)
                with self.assertRaises(Exception):
                    flasher.install(rom, image, self.directory, self.report)
                self.assertEqual(rom.writes, [])

    def test_full_backup_precedes_single_write_at_zero(self):
        image = flasher.IMAGE.read_bytes()
        for revision, size in ((100, 4 * MIB), (199, 8 * MIB)):
            with self.subTest(revision=revision, size=size):
                backup_dir = self.directory / str(revision)
                backup_dir.mkdir()
                rom = FakeRom(backup_dir, size)
                rom.revision = revision
                original_hash = hashlib.sha256(rom.flash).digest()
                self.reports.clear()

                backup = flasher.install(rom, image, backup_dir, self.report)

                self.assertIsInstance(backup, Path)
                self.assertEqual(len(rom.writes), 1)
                offset, written = rom.writes[0]
                self.assertEqual(offset, 0)
                self.assertTrue(written == image, "Expected exactly the firmware image")
                self.assertIn(backup, rom.backups_before_write)
                self.assertEqual(rom.backups_before_write[backup], original_hash)
                self.assertEqual(backup.stat().st_size, size)
                self.assertEqual(hashlib.sha256(backup.read_bytes()).digest(), original_hash)
                self.assertTrue(self.reports)
                for stage, percent, message in self.reports:
                    self.assertIsInstance(stage, str)
                    self.assertIsInstance(percent, int)
                    self.assertIsInstance(message, str)

    def test_incomplete_backup_prevents_writing(self):
        rom = FakeRom(self.directory)
        rom.fail_backup = True
        image = flasher.IMAGE.read_bytes()
        with self.assertRaises(Exception):
            flasher.install(rom, image, self.directory, self.report)
        self.assertTrue(rom.backup_failed)
        self.assertEqual(rom.writes, [])

    def test_last_byte_readback_mismatch_fails_install(self):
        rom = FakeRom(self.directory)
        image = flasher.IMAGE.read_bytes()
        rom.corrupt_at = len(image) - 1
        with self.assertRaises(Exception):
            flasher.install(rom, image, self.directory, self.report)
        self.assertTrue(rom.corruption_read, "Verification must read through the last byte")
        self.assertEqual(len(rom.writes), 1)


if __name__ == "__main__":
    unittest.main()
