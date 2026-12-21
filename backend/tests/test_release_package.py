"""Portable release checks use synthetic ZIPs only. No Windows installation needed."""
# Modified by Yun-ERP maintainers to cover packaged notices.
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from verify_package import REQUIRED, verify, write_checksum


class ReleasePackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name) / 'YunERP-Windows-x64.zip'

    def build(self, extra=None, omit=None, incomplete=False):
        with zipfile.ZipFile(self.archive, 'w') as package:
            for name in sorted(REQUIRED - {omit}):
                body = 'test'
                if name.endswith('THIRD_PARTY_NOTICES.txt') and not incomplete:
                    body = ('Python runtime pyinstaller 6 flask-cors 6 Lucide Cole Bemis '
                            'vue@3 element-plus@2 vue-router@4 pinia@3 Permission is hereby granted')
                package.writestr('YunERP/' + name, body)
            if extra:
                package.writestr(extra, 'test')

    def test_valid_package(self):
        self.build()
        checksum = write_checksum(self.archive)
        expected = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.assertEqual('YunERP-Windows-x64.zip.sha256', checksum.name)
        self.assertEqual(f'{expected}  {self.archive.name}\n', checksum.read_text('utf8'))
        self.assertEqual(expected, verify(self.archive))

    def test_missing_or_renamed_archive(self):
        self.build()
        checksum = write_checksum(self.archive)
        self.archive.rename(self.archive.with_suffix('.old'))
        with self.assertRaises(FileNotFoundError):
            verify(self.archive)
        self.build()
        checksum.write_text(f'{hashlib.sha256(self.archive.read_bytes()).hexdigest()}  other.zip\n')
        with self.assertRaisesRegex(ValueError, 'filename mismatch'):
            verify(self.archive)

    def test_missing_or_extra_checksum(self):
        self.build()
        with self.assertRaises(FileNotFoundError):
            verify(self.archive)
        checksum = write_checksum(self.archive)
        checksum.write_text(checksum.read_text() * 2)
        with self.assertRaises(ValueError):
            verify(self.archive)

    def test_changed_bytes_rejected_before_extraction(self):
        self.build()
        write_checksum(self.archive)
        with self.archive.open('ab') as file:
            file.write(b'changed')
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            verify(self.archive)

    def test_incomplete_package(self):
        for name in ('YunERP.exe', 'NOTICE', 'docs/upgrade.md', 'Start-Demo.cmd'):
            with self.subTest(name=name):
                self.build(omit=name)
                with self.assertRaisesRegex(ValueError, 'Missing or empty'):
                    write_checksum(self.archive)

    def test_third_party_notices(self):
        for name in REQUIRED:
            if name.endswith('THIRD_PARTY_NOTICES.txt'):
                self.build(omit=name)
                with self.assertRaisesRegex(ValueError, 'Missing or empty'):
                    write_checksum(self.archive)
        self.build(incomplete=True)
        with self.assertRaisesRegex(ValueError, 'Incomplete notices'):
            write_checksum(self.archive)

    def test_runtime_data_and_invalid_paths(self):
        for path in ('YunERP/.env', 'YunERP/data/.secret_key', 'YunERP/yunerp.db-wal',
                     'YunERP/.env.local', 'YunERP/old.BAK', 'YunERP/../extra', 'other/file'):
            with self.subTest(path=path):
                self.build(extra=path)
                with self.assertRaisesRegex(ValueError, 'Unexpected'):
                    write_checksum(self.archive)
