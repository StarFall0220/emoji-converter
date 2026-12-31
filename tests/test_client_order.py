from __future__ import annotations

import hashlib
import os
import sqlite3
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))
import client_order as order  # noqa: E402


def _encrypt_page(plain: bytes, key: bytes, page_number: int, iv: bytes) -> bytes:
    cipher_start = 16 if page_number == 1 else 0
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ciphertext = (
        encryptor.update(plain[cipher_start : order.PAGE_SIZE - order.CRYPTO_TAIL_SIZE])
        + encryptor.finalize()
    )
    if page_number == 1:
        return plain[0:16] + ciphertext + iv + bytes(32)
    return ciphertext + iv + bytes(32)


def _make_qq_database(root: Path, passphrase: str) -> tuple[Path, Path, Path]:
    account = "12345"
    ntqq = root / account / "nt_qq"
    db_dir = ntqq / "nt_db"
    db_dir.mkdir(parents=True)
    source = ntqq / "nt_data" / "Emoji" / "personal_emoji"
    source.mkdir(parents=True)
    plain_path = root / "fixture-plain.db"
    connection = sqlite3.connect(plain_path)
    connection.execute(
        "CREATE TABLE fav_emoji_info_storage_table ("
        "[80001] INTEGER, [80002] TEXT, [1002] TEXT, [80011] TEXT, [80012] TEXT)"
    )
    rows = [
        (20, "12345_0_0_0_" + "C" * 32 + "_0_0", "12345", "C" * 32, None),
        (5, "12345_0_0_0_" + "A" * 32 + "_0_0", "12345", "A" * 32, None),
        (9, "12345_0_0_0_" + "B" * 32 + "_0_0", "12345", None, None),
        (1, "99999_0_0_0_" + "D" * 32 + "_0_0", "99999", "D" * 32, None),
    ]
    connection.executemany(
        "INSERT INTO fav_emoji_info_storage_table "
        "([80001], [80002], [1002], [80011], [80012]) VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    connection.commit()
    connection.execute("PRAGMA journal_mode=WAL")
    connection.close()

    plain = plain_path.read_bytes()
    salt = b"0123456789abcdef"
    key = hashlib.pbkdf2_hmac(
        "sha512", passphrase.encode("ascii"), salt, order.KDF_ITERATIONS, 32
    )
    header = bytearray(order.NTQQ_HEADER_SIZE)
    header[0:16] = b"SQLite header 3\x00"
    header[18:20] = order.PAGE_SIZE.to_bytes(2, "big")
    encrypted = bytearray(header)
    pages = len(plain) // order.PAGE_SIZE
    for index in range(pages):
        page = plain[index * order.PAGE_SIZE : (index + 1) * order.PAGE_SIZE]
        iv = bytes([index % 251, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61])
        page_bytes = _encrypt_page(page, key, index + 1, iv)
        if index == 0:
            page_bytes = salt + page_bytes[16:]
        encrypted.extend(page_bytes)
    db_path = db_dir / "emoji.db"
    db_path.write_bytes(encrypted)
    return source, db_path, plain_path


class QQOrderTests(unittest.TestCase):
    PASSPHRASE = "Ab3!xY9@kLm2#Qw7"

    def test_finds_db_and_reads_only_the_accounts_panel_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, db_path, plain_path = _make_qq_database(Path(tmp), self.PASSPHRASE)
            self.assertEqual(order.find_qq_favorite_db(source), db_path)
            self.assertEqual(order.qq_favorite_account(source), "12345")
            self.assertTrue(order.verify_passphrase(db_path, self.PASSPHRASE))
            self.assertFalse(order.verify_passphrase(db_path, "wrong-passphrase"))
            db_data, wal_data = order._read_consistent_files(db_path)
            plain = order._decrypt_database_bytes(db_data, wal_data, self.PASSPHRASE)
            self.assertTrue(plain.startswith(b"SQLite format 3\x00"))

            connection = sqlite3.connect(plain_path)
            try:
                ranks = order._read_ranks_from_connection(connection, "12345")
            finally:
                connection.close()
            self.assertEqual(
                list(ranks.items()),
                [("A" * 32, 0), ("B" * 32, 1), ("C" * 32, 2)],
            )

    def test_dpapi_cache_round_trip(self):
        if not sys.platform.startswith("win"):
            self.skipTest("Windows-only DPAPI cache")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _source, db_path, _plain = _make_qq_database(root, self.PASSPHRASE)
            cache_home = root / "cache"
            with mock.patch.dict(os.environ, {"STICKER_ORDER_HOME": str(cache_home)}):
                order._store_cached_key(self.PASSPHRASE)
                self.assertEqual(order._load_cached_key(db_path), self.PASSPHRASE)

    def test_collects_ascii_and_wide_candidates_from_memory(self):
        chunk = (
            b"prefix Ab3!xY9@kLm2#Qw7 suffix"
            + self.PASSPHRASE.encode("utf-16-le")
        )
        candidates: set[str] = set()
        order._collect_candidates(chunk, candidates, 100)
        self.assertIn(self.PASSPHRASE, candidates)

    def test_wal_checksum_and_commit_parsing(self):
        page = bytes((index % 256 for index in range(order.PAGE_SIZE)))
        page_size = order.PAGE_SIZE
        header = bytearray(32)
        struct.pack_into(">I", header, 0, 0x377F0682)
        struct.pack_into(">I", header, 4, 3007000)
        struct.pack_into(">I", header, 8, page_size)
        struct.pack_into(">I", header, 12, 1)
        struct.pack_into(">I", header, 16, 0x11223344)
        struct.pack_into(">I", header, 20, 0x55667788)
        s0, s1 = order._wal_checksum(bytes(header[:24]), 0, 0, False)
        struct.pack_into(">II", header, 24, s0, s1)

        frame = bytearray(24)
        struct.pack_into(">II", frame, 0, 2, 2)
        struct.pack_into(">I", frame, 8, 0x11223344)
        struct.pack_into(">I", frame, 12, 0x55667788)
        s0, s1 = order._wal_checksum(bytes(frame[:8]), s0, s1, False)
        s0, s1 = order._wal_checksum(page, s0, s1, False)
        struct.pack_into(">II", frame, 16, s0, s1)
        pages, db_size = order._read_committed_wal(bytes(header) + bytes(frame) + page)
        self.assertEqual(db_size, 2)
        self.assertEqual(pages, {2: page})

    def test_matches_files_by_md5_and_keeps_unmatched_last(self):
        files = [
            Path("C" * 32 + ".jpg"),
            Path("unmatched.jpg"),
            Path("A" * 32 + ".jpg"),
            Path("B" * 32 + ".jpg"),
        ]
        ranks = {"A" * 32: 0, "B" * 32: 1, "C" * 32: 2}
        from convert_to_gif import _apply_client_panel_order

        ordered, matched = _apply_client_panel_order(files, ranks)
        self.assertEqual(matched, 3)
        self.assertEqual([path.name[:1] for path in ordered], ["A", "B", "C", "u"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
