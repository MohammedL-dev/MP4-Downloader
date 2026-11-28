"""
security.py - Secure credential storage using Windows Data Protection API (DPAPI).
Tokens and passwords are encrypted with the logged-in user's Windows credentials
so they are never stored in plaintext on disk, in logs, or exposed to the frontend.
"""
import base64
import os
import sys

IS_WIN = os.name == "nt"

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    CryptProtectData = ctypes.windll.crypt32.CryptProtectData
    CryptProtectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),  # pDataIn
        wintypes.LPCWSTR,           # szDataDescr
        ctypes.POINTER(DATA_BLOB),  # pOptionalEntropy
        ctypes.c_void_p,            # pvReserved
        ctypes.c_void_p,            # pPromptStruct
        wintypes.DWORD,             # dwFlags
        ctypes.POINTER(DATA_BLOB),  # pDataOut
    ]
    CryptProtectData.restype = wintypes.BOOL

    CryptUnprotectData = ctypes.windll.crypt32.CryptUnprotectData
    CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),  # pDataIn
        ctypes.POINTER(wintypes.LPWSTR),  # ppszDataDescr
        ctypes.POINTER(DATA_BLOB),  # pOptionalEntropy
        ctypes.c_void_p,            # pvReserved
        ctypes.c_void_p,            # pPromptStruct
        wintypes.DWORD,             # dwFlags
        ctypes.POINTER(DATA_BLOB),  # pDataOut
    ]
    CryptUnprotectData.restype = wintypes.BOOL

    LocalFree = ctypes.windll.kernel32.LocalFree
    LocalFree.argtypes = [ctypes.c_void_p]


def protect(text: str) -> str:
    """Encrypt a string and return a base64-encoded encrypted blob."""
    if not text:
        return ""
    data_bytes = text.encode("utf-8")
    if IS_WIN:
        try:
            in_blob = DATA_BLOB(len(data_bytes), ctypes.cast(ctypes.create_string_buffer(data_bytes), ctypes.POINTER(ctypes.c_byte)))
            out_blob = DATA_BLOB()
            if CryptProtectData(ctypes.byref(in_blob), "WitAnimeSecret", None, None, None, 0, ctypes.byref(out_blob)):
                try:
                    raw = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                    return base64.b64encode(b"DPAPI:" + raw).decode("ascii")
                finally:
                    LocalFree(out_blob.pbData)
        except Exception:
            pass

    # Fallback: simple obfuscated storage with machine-scoped key
    import hashlib
    salt = hashlib.sha256((os.environ.get("COMPUTERNAME", "HOST") + os.environ.get("USERNAME", "USER")).encode()).digest()
    encrypted = bytes(b ^ salt[i % len(salt)] for i, b in enumerate(data_bytes))
    return base64.b64encode(b"OBFUSC:" + encrypted).decode("ascii")


def unprotect(cipher: str) -> str:
    """Decrypt a base64-encoded ciphertext produced by protect()."""
    if not cipher:
        return ""
    try:
        raw_b64 = base64.b64decode(cipher.encode("ascii"))
    except Exception:
        return ""

    if raw_b64.startswith(b"DPAPI:") and IS_WIN:
        payload = raw_b64[6:]
        try:
            in_blob = DATA_BLOB(len(payload), ctypes.cast(ctypes.create_string_buffer(payload), ctypes.POINTER(ctypes.c_byte)))
            out_blob = DATA_BLOB()
            if CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
                try:
                    decrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                    return decrypted.decode("utf-8", errors="replace")
                finally:
                    LocalFree(out_blob.pbData)
        except Exception:
            return ""

    if raw_b64.startswith(b"OBFUSC:"):
        payload = raw_b64[7:]
        import hashlib
        salt = hashlib.sha256((os.environ.get("COMPUTERNAME", "HOST") + os.environ.get("USERNAME", "USER")).encode()).digest()
        decrypted = bytes(b ^ salt[i % len(salt)] for i, b in enumerate(payload))
        return decrypted.decode("utf-8", errors="replace")

    return ""
