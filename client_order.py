"""Read QQ NT's favourite-emoji order from the local encrypted emoji.db.

QQ keeps the favourites panel order in ``fav_emoji_info_storage_table``
(column ``80001``).  Its NTQQ databases are SQLCipher files wrapped in a
1024-byte QQ header.  The short device passphrase is not stored on disk, but a
logged-in QQ process keeps it in memory, and it is stable for that Windows user
and QQ installation.

This module is deliberately narrow: it reads *only* the favourites ordering
table.  It never uploads anything, never writes to the QQ data directory, and
never stores the passphrase in plaintext.  On the first successful read the
passphrase is protected with Windows DPAPI and cached for the current Windows
user; later conversions can work without QQ running.  Users can disable this
feature in 转换设置.

The QQ page format and WAL layout were validated against public NTQQ database
research (QQBackup/QQDecrypt, powercess/qq-mcp).  The implementation here is
original and limited to this application's read-only ordering use case.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import re
import sqlite3
import struct
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except ImportError:  # handled when the feature is actually used
    Cipher = None  # type: ignore[assignment]
    algorithms = None  # type: ignore[assignment]
    modes = None  # type: ignore[assignment]


NTQQ_HEADER_SIZE = 1024
PAGE_SIZE = 4096
CRYPTO_TAIL_SIZE = 48
KEY_LENGTHS = (16, 20)
KDF_ITERATIONS = 4000

SQLITE_MAGIC = b"SQLite format 3\x00"
KEY_CACHE_NAME = "qq_order_key.dpapi"
KEY_CACHE_MARKER = b"EMOJI-CONVERTER-QQKEY\0"
KEY_CACHE_ENTROPY = b"emoji-converter:qq-order-key:v1"

_MD5_RE = re.compile(r"(?<![0-9A-Fa-f])([0-9A-Fa-f]{32})(?![0-9A-Fa-f])")
_ASCII_RUN = re.compile(rb"[\x20-\x7e]{12,}")
_WIDE_RUN = re.compile(rb"(?:[\x20-\x7e]\x00){12,}")
_MAX_WINDOWS_PER_RUN = 128
_MAX_CANDIDATES = 1_200_000
_SCAN_EXTRA_PROCESS_CANDIDATES = 350_000


class ClientOrderUnavailable(RuntimeError):
    """The client panel order exists but cannot be read right now."""


class ClientOrderCancelled(RuntimeError):
    """The user stopped a conversion while the order was being read."""


@dataclass
class ClientPanelOrder:
    kind: str
    label: str
    ranks: dict[str, int]
    owner_uin: Optional[str] = None
    db_path: Optional[Path] = None


def find_qq_favorite_db(input_path: Path) -> Optional[Path]:
    """Return the emoji.db belonging to a QQ favourites input folder."""
    try:
        resolved = input_path.resolve()
    except OSError:
        resolved = input_path
    if resolved.is_file():
        resolved = resolved.parent
    parts = resolved.parts
    folded = [part.casefold() for part in parts]
    try:
        index = folded.index("personal_emoji")
    except ValueError:
        return None
    if index < 3:
        return None
    if folded[index - 1] != "emoji" or folded[index - 2] != "nt_data" or folded[index - 3] != "nt_qq":
        return None
    # nt_qq itself is at index-3; its nt_db directory is a direct child.
    ntqq_root = Path(*parts[: index - 2])
    db_path = ntqq_root / "nt_db" / "emoji.db"
    return db_path if db_path.is_file() else None


def qq_favorite_account(input_path: Path) -> Optional[str]:
    """Return the account UIN segment that precedes nt_qq, when present."""
    try:
        folded = [part.casefold() for part in input_path.resolve().parts]
    except OSError:
        folded = [part.casefold() for part in input_path.parts]
    try:
        index = folded.index("nt_qq")
    except ValueError:
        return None
    if index > 0 and folded[index - 1].isdigit():
        return folded[index - 1]
    return None


def favorite_md5_from_path(path: Path) -> Optional[str]:
    match = _MD5_RE.search(path.stem)
    return match.group(1).upper() if match else None


def _emit(log: Optional[Callable[[str], None]], message: str) -> None:
    if log is not None:
        log(message)


def _check_cancelled(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise ClientOrderCancelled()


def _require_crypto() -> None:
    if Cipher is None or algorithms is None or modes is None:
        raise ClientOrderUnavailable(
            "缺少 cryptography 组件。请安装 requirements.txt 中的依赖，或使用新版“表情转换.exe”。"
        )


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha512", passphrase.encode("ascii"), salt, KDF_ITERATIONS, 32
    )


def _decrypt_page(encrypted: bytes, key: bytes, page_number: int) -> bytes:
    """Decrypt one NTQQ SQLCipher page (the trailing 32-byte tag is unused)."""
    if len(encrypted) != PAGE_SIZE:
        raise ValueError("unexpected page size")
    cipher_start = 16 if page_number == 1 else 0
    cipher_end = PAGE_SIZE - CRYPTO_TAIL_SIZE
    iv_start = cipher_end
    decryptor = Cipher(
        algorithms.AES(key), modes.CBC(encrypted[iv_start : iv_start + 16])
    ).decryptor()
    plain = decryptor.update(encrypted[cipher_start:cipher_end]) + decryptor.finalize()
    page = bytearray(PAGE_SIZE)
    page[cipher_start : cipher_start + len(plain)] = plain
    return bytes(page)


def verify_passphrase(db_path: Path, passphrase: str) -> bool:
    """Cheaply validate a passphrase against page 1 of an NTQQ database."""
    _require_crypto()
    try:
        with db_path.open("rb") as handle:
            salt = handle.read(NTQQ_HEADER_SIZE + 16)[-16:]
            handle.seek(NTQQ_HEADER_SIZE)
            page = handle.read(PAGE_SIZE)
        if len(salt) != 16 or len(page) != PAGE_SIZE:
            return False
        key = _derive_key(passphrase, salt)
        # The first 89 decrypted bytes cover page size, format versions and the
        # b-tree header. 96 bytes keep AES-CBC block alignment.
        decryptor = Cipher(
            algorithms.AES(key), modes.CBC(page[PAGE_SIZE - CRYPTO_TAIL_SIZE : PAGE_SIZE - CRYPTO_TAIL_SIZE + 16])
        ).decryptor()
        plain = decryptor.update(page[16:112])
        # SQLite header offset 16 is the first decrypted byte of page 1.
        if plain[0:2] != b"\x10\x00":
            return False
        if plain[2] not in (1, 2) or plain[3] not in (1, 2):
            return False
        if plain[5:8] != b"\x40\x20\x20":
            return False
        page_type = plain[84]
        if page_type not in (2, 5, 10, 13):
            return False
        freeblock = int.from_bytes(plain[85:87], "big")
        cell_count = int.from_bytes(plain[87:89], "big")
        if freeblock not in (0,) and not (100 <= freeblock < PAGE_SIZE):
            return False
        return cell_count <= PAGE_SIZE // 4
    except (OSError, ValueError, AttributeError, UnicodeError):
        return False


def _read_consistent_files(db_path: Path) -> tuple[bytes, bytes]:
    """Read the database and its WAL as a consistent-enough small snapshot."""
    wal_path = db_path.with_name(db_path.name + "-wal")
    last_db = b""
    last_wal = b""
    for _ in range(3):
        try:
            def identity(path: Path) -> Optional[tuple[int, int]]:
                try:
                    stat = path.stat()
                    return stat.st_size, stat.st_mtime_ns
                except OSError:
                    return None

            before_db = identity(db_path)
            before_wal = identity(wal_path)
            last_db = db_path.read_bytes()
            last_wal = wal_path.read_bytes() if wal_path.is_file() else b""
            if (
                before_db is not None
                and before_db == identity(db_path)
                and before_wal == identity(wal_path)
            ):
                return last_db, last_wal
        except OSError as exc:
            raise ClientOrderUnavailable(f"无法读取 QQ 表情排序数据库：{exc}") from exc
    return last_db, last_wal


def _wal_checksum(data: bytes, s0: int, s1: int, big_endian: bool) -> tuple[int, int]:
    for offset in range(0, len(data) - 7, 8):
        if big_endian:
            a, b = struct.unpack_from(">II", data, offset)
        else:
            a, b = struct.unpack_from("<II", data, offset)
        s0 = (s0 + a + s1) & 0xFFFFFFFF
        s1 = (s1 + b + s0) & 0xFFFFFFFF
    return s0, s1


def _read_committed_wal(wal: bytes) -> tuple[dict[int, bytes], Optional[int]]:
    """Return committed pages and DB page count, or empty when WAL is invalid."""
    if len(wal) < 32 + 24 + PAGE_SIZE:
        return {}, None
    magic = int.from_bytes(wal[0:4], "big")
    if int.from_bytes(wal[8:12], "big") != PAGE_SIZE:
        return {}, None
    big_endian = bool(magic & 1)
    salt1 = wal[16:20]
    salt2 = wal[20:24]
    expected_s0, expected_s1 = struct.unpack_from(">II", wal, 24)
    s0, s1 = _wal_checksum(wal[:24], 0, 0, big_endian)
    if (s0, s1) != (expected_s0, expected_s1):
        return {}, None

    frame_size = 24 + PAGE_SIZE
    frames: list[tuple[int, bytes, int]] = []
    for index in range((len(wal) - 32) // frame_size):
        offset = 32 + index * frame_size
        head = wal[offset : offset + 24]
        if head[8:16] != salt1 + salt2:
            break
        s0, s1 = _wal_checksum(head[:8], s0, s1, big_endian)
        page = wal[offset + 24 : offset + 24 + PAGE_SIZE]
        s0, s1 = _wal_checksum(page, s0, s1, big_endian)
        expected = struct.unpack_from(">II", head, 16)
        if (s0, s1) != expected:
            break
        frames.append((int.from_bytes(head[0:4], "big"), page, int.from_bytes(head[4:8], "big")))

    last_commit = -1
    for index, (_, _, dbsize) in enumerate(frames):
        if dbsize:
            last_commit = index
    if last_commit < 0:
        return {}, None
    committed = frames[: last_commit + 1]
    return (
        {page_number: page for page_number, page, _ in committed},
        committed[-1][2],
    )


def _decrypt_database_bytes(db_data: bytes, wal_data: bytes, passphrase: str) -> bytes:
    """Decrypt the NTQQ database and replay committed WAL frames in memory."""
    if not db_data.startswith(b"SQLite header 3"):
        raise ClientOrderUnavailable("这不是可识别的 QQ NT 表情排序数据库。")
    pages = (len(db_data) - NTQQ_HEADER_SIZE) // PAGE_SIZE
    if pages <= 0:
        raise ClientOrderUnavailable("QQ 表情排序数据库为空或格式不受支持。")
    salt = db_data[NTQQ_HEADER_SIZE : NTQQ_HEADER_SIZE + 16]
    if len(salt) != 16:
        raise ClientOrderUnavailable("QQ 表情排序数据库缺少头部信息。")
    key = _derive_key(passphrase, salt)
    wal_pages, wal_size = _read_committed_wal(wal_data)
    total = max(pages, wal_size or 0)
    plain = bytearray(total * PAGE_SIZE)
    for page_number in range(1, total + 1):
        encrypted = wal_pages.get(page_number)
        if encrypted is None:
            offset = NTQQ_HEADER_SIZE + (page_number - 1) * PAGE_SIZE
            encrypted = db_data[offset : offset + PAGE_SIZE]
        if len(encrypted) != PAGE_SIZE:
            encrypted = bytes(PAGE_SIZE)
        decrypted = _decrypt_page(encrypted, key, page_number)
        if page_number == 1:
            decrypted = SQLITE_MAGIC + decrypted[16:]
        plain[(page_number - 1) * PAGE_SIZE : page_number * PAGE_SIZE] = decrypted
    return bytes(plain)


def _md5_from_text(value: object) -> Optional[str]:
    if value is None:
        return None
    match = _MD5_RE.search(str(value))
    return match.group(1).upper() if match else None


def _read_ranks_from_connection(
    connection: sqlite3.Connection, owner_uin: Optional[str]
) -> dict[str, int]:
    cursor = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        ("fav_emoji_info_storage_table",),
    )
    if cursor.fetchone() is None:
        raise ClientOrderUnavailable("QQ 表情数据库中找不到收藏表情排序表。")
    columns = {
        str(row[1]) for row in connection.execute("PRAGMA table_info(fav_emoji_info_storage_table)")
    }
    if "80001" not in columns:
        raise ClientOrderUnavailable("QQ 表情数据库的排序字段格式已变化。")
    md5_column = "80011" if "80011" in columns else None
    key_column = "80002" if "80002" in columns else None
    local_column = "80012" if "80012" in columns else None
    owner_column = "1002" if "1002" in columns else None
    wanted = ["80001"]
    for column in (md5_column, key_column, local_column, owner_column):
        if column and column not in wanted:
            wanted.append(column)
    select = ", ".join(f"[{name}]" for name in wanted)
    rows = connection.execute(
        f"SELECT {select} FROM fav_emoji_info_storage_table "
        "ORDER BY CAST([80001] AS INTEGER), rowid"
    ).fetchall()
    mapped: list[tuple[object, Optional[str]]] = []
    owners: set[str] = set()
    for row in rows:
        values = dict(zip(wanted, row))
        owner = values.get(owner_column) if owner_column else None
        if owner is not None:
            owners.add(str(owner))
        md5 = _md5_from_text(values.get(md5_column)) if md5_column else None
        if md5 is None and key_column:
            md5 = _md5_from_text(values.get(key_column))
        if md5 is None and local_column:
            local = values.get(local_column)
            if local:
                md5 = favorite_md5_from_path(Path(str(local)))
        mapped.append((values.get("80001"), md5))
    if owner_uin and owner_uin in owners:
        filtered = []
        for row, pair in zip(
            rows,
            mapped,
        ):
            values = dict(zip(wanted, row))
            owner = values.get(owner_column) if owner_column else None
            if owner is None or str(owner) == owner_uin:
                filtered.append(pair)
        mapped = filtered
    ranks: dict[str, int] = {}
    for position, (_, md5) in enumerate(mapped):
        if md5 and md5 not in ranks:
            ranks[md5] = position
    return ranks


def _read_qq_ranks(db_path: Path, passphrase: str, owner_uin: Optional[str]) -> dict[str, int]:
    _require_crypto()
    try:
        db_data, wal_data = _read_consistent_files(db_path)
        plain = _decrypt_database_bytes(db_data, wal_data, passphrase)
        # The source is WAL-mode. After replaying the WAL in memory, expose it
        # as a rollback-journal database so sqlite3.deserialize can open it.
        in_memory = bytearray(plain)
        if len(in_memory) > 19:
            in_memory[18] = 1
            in_memory[19] = 1
        connection = sqlite3.connect(":memory:")
        try:
            connection.deserialize(bytes(in_memory))
            return _read_ranks_from_connection(connection, owner_uin)
        finally:
            connection.close()
    except ClientOrderUnavailable:
        raise
    except (sqlite3.Error, ValueError, OSError, AttributeError) as exc:
        raise ClientOrderUnavailable(
            "无法解析 QQ 收藏表情排序数据库。QQ 可能刚更新了数据格式，或当前排序密钥已失效。"
        ) from exc


def _key_cache_path() -> Optional[Path]:
    override = os.environ.get("STICKER_ORDER_HOME")
    if override:
        return Path(override) / KEY_CACHE_NAME
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "StickerGIF" / KEY_CACHE_NAME


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_transform(data: bytes, protect: bool) -> bytes:
    if not sys.platform.startswith("win"):
        raise OSError("Windows DPAPI is unavailable")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    buffer = ctypes.create_string_buffer(data)
    in_blob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    entropy_buffer = ctypes.create_string_buffer(KEY_CACHE_ENTROPY)
    entropy = _DataBlob(
        len(KEY_CACHE_ENTROPY),
        ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_char)),
    )
    out_blob = _DataBlob()
    if protect:
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_wchar_p, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptProtectData.restype = ctypes.c_int
        ok = crypt32.CryptProtectData(
            ctypes.byref(in_blob), "表情转换 QQ 收藏排序密钥", ctypes.byref(entropy),
            None, None, 0x1, ctypes.byref(out_blob),
        )
    else:
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptUnprotectData.restype = ctypes.c_int
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, ctypes.byref(entropy),
            None, None, 0x1, ctypes.byref(out_blob),
        )
    if not ok:
        raise OSError(ctypes.get_last_error(), "DPAPI operation failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(out_blob.pbData)


def _load_cached_key(db_path: Path) -> Optional[str]:
    path = _key_cache_path()
    if path is None or not path.is_file():
        return None
    try:
        protected = path.read_bytes()
        if len(protected) > 8192:
            return None
        raw = _dpapi_transform(protected, protect=False)
        if not raw.startswith(KEY_CACHE_MARKER):
            return None
        passphrase = raw[len(KEY_CACHE_MARKER) :].decode("ascii")
        if len(passphrase) not in KEY_LENGTHS + (32,) or not verify_passphrase(db_path, passphrase):
            return None
        return passphrase
    except (OSError, UnicodeError, ValueError, ctypes.ArgumentError):
        return None


def _store_cached_key(passphrase: str) -> None:
    path = _key_cache_path()
    if path is None:
        return
    temporary: Optional[Path] = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        protected = _dpapi_transform(
            KEY_CACHE_MARKER + passphrase.encode("ascii"), protect=True
        )
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        with temporary.open("wb") as handle:
            handle.write(protected)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except OSError:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


_CACHED_KEY_LOCK = threading.Lock()
_SESSION_KEY: Optional[str] = None


def _looks_like_secret(text: str) -> bool:
    classes = sum(
        (
            any(char.isdigit() for char in text),
            any(char.isalpha() for char in text),
            any(not char.isalnum() for char in text),
        )
    )
    return classes >= 2


def _secret_class_count(text: str) -> int:
    return sum(
        (
            any(char.isdigit() for char in text),
            any(char.isalpha() for char in text),
            any(not char.isalnum() for char in text),
        )
    )


def _add_run_candidates(run: str, candidates: set[str], limit: int) -> None:
    if all(0x20 <= ord(char) <= 0x7E for char in run):
        if len(run) in KEY_LENGTHS:
            if not any(char.isspace() for char in run):
                candidates.add(run)
        elif len(run) > 20 and _looks_like_secret(run):
            for length in KEY_LENGTHS:
                if len(run) < length:
                    continue
                for start in range(min(len(run) - length + 1, _MAX_WINDOWS_PER_RUN)):
                    token = run[start : start + length]
                    if not any(char.isspace() for char in token):
                        candidates.add(token)
                    if len(candidates) >= limit:
                        return


def _collect_candidates(chunk: bytes, candidates: set[str], limit: int) -> None:
    for match in _ASCII_RUN.finditer(chunk):
        _add_run_candidates(match.group(0).decode("ascii", "ignore"), candidates, limit)
        if len(candidates) >= limit:
            return
    for match in _WIDE_RUN.finditer(chunk):
        _add_run_candidates(match.group(0).decode("utf-16-le", "ignore"), candidates, limit)
        if len(candidates) >= limit:
            return


class _MemoryRegion(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", ctypes.c_uint32),
        ("PartitionId", ctypes.c_uint16),
        ("RegionSize", ctypes.c_size_t),
        ("State", ctypes.c_uint32),
        ("Protect", ctypes.c_uint32),
        ("Type", ctypes.c_uint32),
    ]


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("cntUsage", ctypes.c_uint32),
        ("th32ProcessID", ctypes.c_uint32),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", ctypes.c_uint32),
        ("cntThreads", ctypes.c_uint32),
        ("th32ParentProcessID", ctypes.c_uint32),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.c_uint32),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("PageFaultCount", ctypes.c_uint32),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


def _list_qq_pids() -> list[tuple[int, int]]:
    if not sys.platform.startswith("win"):
        return []
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    invalid = ctypes.c_void_p(-1).value
    if not snapshot or snapshot == invalid:
        return []
    pids: list[tuple[int, int]] = []
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        kernel32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcessEntry)]
        kernel32.Process32FirstW.restype = ctypes.c_int
        kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcessEntry)]
        kernel32.Process32NextW.restype = ctypes.c_int
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.casefold() == "qq.exe":
                handle = kernel32.OpenProcess(0x1000, False, entry.th32ProcessID)
                private_bytes = 0
                if handle:
                    counters = _ProcessMemoryCounters()
                    counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
                    ctypes.WinDLL("psapi").GetProcessMemoryInfo.argtypes = [
                        ctypes.c_void_p,
                        ctypes.POINTER(_ProcessMemoryCounters),
                        ctypes.c_uint32,
                    ]
                    if ctypes.WinDLL("psapi").GetProcessMemoryInfo(
                        handle, ctypes.byref(counters), counters.cb
                    ):
                        private_bytes = int(counters.PrivateUsage)
                    kernel32.CloseHandle(handle)
                pids.append((private_bytes, int(entry.th32ProcessID)))
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    pids.sort(reverse=True)
    return pids


def _scan_process_candidates(
    pid: int, limit: int, cancel_event: Optional[threading.Event]
) -> set[str]:
    """Collect short printable key candidates from one QQ process."""
    if not sys.platform.startswith("win"):
        return set()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.VirtualQueryEx.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p,
        ctypes.POINTER(_MemoryRegion), ctypes.c_size_t,
    ]
    kernel32.VirtualQueryEx.restype = ctypes.c_size_t
    kernel32.ReadProcessMemory.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.ReadProcessMemory.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(0x0400 | 0x0010, False, pid)
    if not handle:
        return set()
    candidates: set[str] = set()
    address = 0x10000
    max_address = 0x7FFFFFFFFFFF
    chunk_size = 4 * 1024 * 1024
    try:
        while address < max_address and len(candidates) < limit:
            _check_cancelled(cancel_event)
            region = _MemoryRegion()
            if kernel32.VirtualQueryEx(
                handle, ctypes.c_void_p(address), ctypes.byref(region), ctypes.sizeof(region)
            ) == 0:
                break
            size = int(region.RegionSize)
            base = int(region.BaseAddress or address)
            if size <= 0:
                break
            readable = (
                region.State == 0x1000
                and not (region.Protect & 0x1)
                and not (region.Protect & 0x100)
            )
            if readable:
                offset = 0
                while offset < size and len(candidates) < limit:
                    _check_cancelled(cancel_event)
                    chunk = min(chunk_size, size - offset)
                    overlap = min(256, size - offset - chunk)
                    read_size = chunk + overlap
                    buffer = ctypes.create_string_buffer(read_size)
                    read = ctypes.c_size_t()
                    if kernel32.ReadProcessMemory(
                        handle, ctypes.c_void_p(base + offset), buffer,
                        read_size, ctypes.byref(read),
                    ) and read.value:
                        _collect_candidates(buffer.raw[: read.value], candidates, limit)
                    offset += chunk
            address = base + size
    finally:
        kernel32.CloseHandle(handle)
    return candidates


def _page1_oracle(db_path: Path) -> tuple[bytes, bytes, bytes]:
    with db_path.open("rb") as handle:
        header = handle.read(NTQQ_HEADER_SIZE)
        if not header.startswith(b"SQLite header 3"):
            raise ClientOrderUnavailable("这不是可识别的 QQ NT 表情数据库。")
        page = handle.read(PAGE_SIZE)
    if len(page) != PAGE_SIZE:
        raise ClientOrderUnavailable("QQ 表情排序数据库不完整。")
    return page[0:16], page[16:112], page[PAGE_SIZE - CRYPTO_TAIL_SIZE : PAGE_SIZE - CRYPTO_TAIL_SIZE + 16]


def _candidate_matches(passphrase: str, salt: bytes, ciphertext: bytes, iv: bytes) -> bool:
    try:
        key = _derive_key(passphrase, salt)
        decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        plain = decryptor.update(ciphertext)
        if len(plain) < 89:
            return False
        if plain[0:2] != b"\x10\x00" or plain[2] not in (1, 2) or plain[3] not in (1, 2):
            return False
        if plain[5:8] != b"\x40\x20\x20":
            return False
        if plain[84] not in (2, 5, 10, 13):
            return False
        freeblock = int.from_bytes(plain[85:87], "big")
        cell_count = int.from_bytes(plain[87:89], "big")
        if freeblock != 0 and not (100 <= freeblock < PAGE_SIZE):
            return False
        return cell_count <= PAGE_SIZE // 4
    except (ValueError, UnicodeError):
        return False


def _candidate_sort_key(candidate: str) -> tuple[int, int, int]:
    return (
        0 if len(candidate) == 16 else 1,
        -_secret_class_count(candidate),
        len(candidate),
    )


def _find_key_in_candidates(
    candidates: Iterable[str],
    salt: bytes,
    ciphertext: bytes,
    iv: bytes,
    cancel_event: Optional[threading.Event],
) -> Optional[str]:
    ordered = sorted(set(candidates), key=_candidate_sort_key)
    if not ordered:
        return None
    worker_count = min(16, max(2, os.cpu_count() or 2), len(ordered))
    slices = [ordered[index::worker_count] for index in range(worker_count)]
    stop = threading.Event()
    found: list[str] = []
    lock = threading.Lock()

    def worker(values: list[str]) -> None:
        for candidate in values:
            if stop.is_set():
                return
            if cancel_event is not None and cancel_event.is_set():
                return
            if _candidate_matches(candidate, salt, ciphertext, iv):
                with lock:
                    if not found:
                        found.append(candidate)
                        stop.set()
                return

    threads = [
        threading.Thread(target=worker, args=(values,), daemon=True)
        for values in slices
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    _check_cancelled(cancel_event)
    return found[0] if found else None


def _recover_key_from_qq(
    db_path: Path, log: Optional[Callable[[str], None]], cancel_event: Optional[threading.Event]
) -> Optional[str]:
    _require_crypto()
    if not sys.platform.startswith("win"):
        raise ClientOrderUnavailable("读取 QQ 收藏面板顺序仅支持 Windows。")
    qq_processes = _list_qq_pids()
    if not qq_processes:
        raise ClientOrderUnavailable(
            "未检测到正在运行的 QQ。首次读取 QQ 收藏面板顺序需要先启动并登录 QQ；读取成功后会安全缓存，之后可离线使用。"
        )
    salt, ciphertext, iv = _page1_oracle(db_path)
    _emit(
        log,
        "[排序] 首次读取需要从已登录的 QQ 获取本机数据库密钥，"
        "可能要 1–2 分钟；只保留短密钥候选，不解析或保存聊天记录，也不上传任何内容。",
    )
    for index, (_, pid) in enumerate(qq_processes):
        _check_cancelled(cancel_event)
        # The main (largest) process carries the key in tested QQ versions.
        limit = _MAX_CANDIDATES if index == 0 else _SCAN_EXTRA_PROCESS_CANDIDATES
        candidates = _scan_process_candidates(pid, limit, cancel_event)
        passphrase = _find_key_in_candidates(
            candidates, salt, ciphertext, iv, cancel_event
        )
        if passphrase:
            return passphrase
    return None


def _get_passphrase(
    db_path: Path, log: Optional[Callable[[str], None]], cancel_event: Optional[threading.Event]
) -> tuple[str, bool]:
    """Return (passphrase, newly_recovered)."""
    global _SESSION_KEY
    with _CACHED_KEY_LOCK:
        if _SESSION_KEY and verify_passphrase(db_path, _SESSION_KEY):
            return _SESSION_KEY, False
        cached = _load_cached_key(db_path)
        if cached:
            _SESSION_KEY = cached
            return cached, False
    passphrase = _recover_key_from_qq(db_path, log, cancel_event)
    if not passphrase:
        raise ClientOrderUnavailable(
            "未能从 QQ 进程获取排序密钥。请确认 QQ 已启动、已登录并打开过表情面板，然后重试；"
            "也可以在「转换设置」中关闭“读取 QQ 收藏面板顺序”，改用文件名顺序。"
        )
    if not verify_passphrase(db_path, passphrase):
        raise ClientOrderUnavailable("读取到的 QQ 排序密钥无法验证，请重新登录 QQ 后重试。")
    _emit(log, "[排序] 已取得 QQ 收藏排序密钥。")
    return passphrase, True


def read_qq_client_order(
    input_path: Path,
    *,
    log: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[ClientPanelOrder]:
    """Return the current QQ favourites panel order for this input folder.

    Returns ``None`` when the input is not a QQ favourites folder (or its
    emoji.db is not next to it). Raises ClientOrderUnavailable when it is a QQ
    favourites folder but the panel order cannot be read.
    """
    db_path = find_qq_favorite_db(input_path)
    if db_path is None:
        return None
    owner_uin = qq_favorite_account(input_path)
    passphrase, newly_recovered = _get_passphrase(db_path, log, cancel_event)
    ranks = _read_qq_ranks(db_path, passphrase, owner_uin)
    if not ranks:
        raise ClientOrderUnavailable(
            "QQ 表情排序表中没有可用于匹配收藏的顺序信息。"
        )
    _emit(log, f"[排序] 已读取 QQ 收藏面板顺序，共 {len(ranks)} 项。")
    with _CACHED_KEY_LOCK:
        _SESSION_KEY = passphrase
    if newly_recovered:
        _store_cached_key(passphrase)
        _emit(
            log,
            "[排序] 排序密钥已用 Windows DPAPI 加密缓存（仅当前 Windows 用户可解密）。",
        )
    return ClientPanelOrder(
        kind="qq-client-panel",
        label="QQ 收藏面板顺序",
        ranks=ranks,
        owner_uin=owner_uin,
        db_path=db_path,
    )
