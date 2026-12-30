"""LLDB Python hook: capture WeChat 4.x macOS DB master-key derivation inputs.

Usage (in a real Terminal.app window, with a re-signed copy of WeChat launched
under LLDB, or LLDB attached while WeChat is still at the login screen):

    lldb -w -n WeChat --batch \
        -o "command script import /path/to/macos_pbkdf_hook.py" \
        -o "process continue"

Then log in to WeChat. Each call to CCKeyDerivationPBKDF (rounds=256000,
PRF=SHA512) writes one line to the capture file:

    <rounds> <prf> <password_hex> <salt_hex>

where password is the 32-byte master key and salt is the per-DB 16-byte salt.
Set WECHAT_MESSAGE_PBKDF_OUT to override the output path.
"""

import binascii
import os

import lldb

OUT_PBKDF = os.environ.get(
    "WECHAT_MESSAGE_PBKDF_OUT", "/tmp/wx_pbkdf_capture.txt")
OUT_KEYS = os.environ.get(
    "WECHAT_MESSAGE_KEYS_OUT", "/tmp/wx_ccrypt_keys.txt")


def _reg(frame, name):
    value = frame.FindRegister(name)
    if not value or not value.IsValid():
        return 0
    return value.GetValueAsUnsigned()


def _read(process, ptr, length):
    if not ptr or not (0 < length < 512):
        return b""
    err = lldb.SBError()
    data = process.ReadMemory(ptr, length, err)
    if not err.Success() or not data:
        return b""
    return bytes(data)


def _append(path, line):
    try:
        with open(path, "a") as f:
            f.write(line + "\n")
            f.flush()
    except Exception:
        pass


def _save_key(process, ptr, length):
    if length != 32:
        return
    data = _read(process, ptr, 32)
    if len(data) == 32:
        _append(OUT_KEYS, binascii.hexlify(data).decode())


def on_crypt(frame, bp_loc, _dict):
    try:
        process = frame.GetThread().GetProcess()
        _save_key(process, _reg(frame, "x3"), _reg(frame, "x4"))
        _save_key(process, _reg(frame, "x5"), _reg(frame, "x6"))
    except Exception:
        pass
    return False


def on_pbkdf(frame, bp_loc, _dict):
    try:
        process = frame.GetThread().GetProcess()
        # arm64: CCKeyDerivationPBKDF(alg=x0, pwd=x1, pwdLen=x2,
        #   salt=x3, saltLen=x4, prf=x5, rounds=x6, derived=x7, ...)
        rounds = _reg(frame, "x6")
        prf = _reg(frame, "x5")
        pwd = _read(process, _reg(frame, "x1"), _reg(frame, "x2"))
        salt = _read(process, _reg(frame, "x3"), _reg(frame, "x4"))
        if pwd or salt:
            _append(OUT_PBKDF, "{:d} {:d} {} {}".format(
                rounds, prf, binascii.hexlify(pwd).decode(),
                binascii.hexlify(salt).decode()))
    except Exception:
        pass
    return False


def __lldb_init_module(debugger, _internal_dict):
    open(OUT_PBKDF, "w").close()
    open(OUT_KEYS, "w").close()
    target = debugger.GetSelectedTarget()
    for name, callback in (
        ("CCKeyDerivationPBKDF", on_pbkdf),
        ("CCCryptorCreate", on_crypt),
        ("CCCryptorCreateWithMode", on_crypt),
        ("CCCrypt", on_crypt),
        ("CCCryptorCreateFromData", on_crypt),
    ):
        bp = target.BreakpointCreateByName(name)
        # At dyld entry CommonCrypto is not loaded yet: keep the breakpoint
        # pending and attach the callback so it resolves automatically.
        bp.SetScriptCallbackFunction(
            __name__ + "." + callback.__name__)
        bp.SetAutoContinue(True)
        print("[hook] {} locs={}".format(name, bp.GetNumLocations()),
              flush=True)
    print("[hook] ready -> {}".format(OUT_PBKDF), flush=True)
