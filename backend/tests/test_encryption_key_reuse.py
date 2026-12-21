import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config
from utils import security


class EncryptionKeyReuseTests(unittest.TestCase):
    def setUp(self):
        security._derive_encryption_key.cache_clear()
        self.addCleanup(security._derive_encryption_key.cache_clear)

    def test_reuse_preserves_ciphertext_format_fresh_nonces_and_decryption(self):
        with patch.object(Config, 'SECRET_KEY', 'test-application-key'), \
                patch.object(security.hashlib, 'pbkdf2_hmac', wraps=security.hashlib.pbkdf2_hmac) as derive:
            first = security.encrypt_secret('test-provider-key')
            second = security.encrypt_secret('test-provider-key')
            self.assertTrue(first.startswith('enc$v1$'))
            self.assertNotEqual(first, second)
            self.assertEqual('test-provider-key', security.decrypt_secret(first))
            self.assertEqual('test-provider-key', security.decrypt_secret(second))
            self.assertEqual('legacy-key', security.decrypt_secret('legacy-key'))
            derive.assert_called_once_with('sha256', b'test-application-key', b'yunerp-enc-salt',
                                           security._PBKDF2_ITERATIONS, dklen=security._KEY_LEN)

    def test_key_rotation_and_parameters_invalidate_cached_derivation(self):
        with patch.object(Config, 'SECRET_KEY', 'old-key'), \
                patch.object(security.hashlib, 'pbkdf2_hmac', wraps=security.hashlib.pbkdf2_hmac) as derive:
            first = security._get_encryption_key()
            self.assertEqual(first, security._get_encryption_key())
            with patch.object(Config, 'SECRET_KEY', 'new-key'):
                self.assertNotEqual(first, security._get_encryption_key())
            self.assertEqual(first, security._get_encryption_key())
            with patch.object(security, '_PBKDF2_ITERATIONS', security._PBKDF2_ITERATIONS + 1):
                self.assertNotEqual(first, security._get_encryption_key())
            self.assertEqual(4, derive.call_count)
            with patch.object(Config, 'SECRET_KEY', ''):
                with self.assertRaises(RuntimeError):
                    security._get_encryption_key()

    def test_password_hashing_still_uses_fresh_salts_and_derivation(self):
        with patch.object(security.hashlib, 'pbkdf2_hmac', wraps=security.hashlib.pbkdf2_hmac) as derive:
            first = security.hash_password('test-password')
            second = security.hash_password('test-password')
            self.assertNotEqual(first, second)
            self.assertTrue(security.verify_password('test-password', first))
            self.assertFalse(security.verify_password('wrong', first))
            self.assertEqual(4, derive.call_count)
            self.assertEqual(0, security._derive_encryption_key.cache_info().currsize)


if __name__ == '__main__':
    unittest.main()
