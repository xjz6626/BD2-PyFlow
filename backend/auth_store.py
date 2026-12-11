"""Current-user encrypted storage for local browser authorization material.

Only encrypted bytes are ever written, including temporary files. Production
uses Windows DPAPI with UI disabled and without the machine-wide flag; there is
no plaintext fallback. Test protectors may be injected as a pair.
"""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading


_IS_WINDOWS = os.name == 'nt'
_MAGIC = b'BD2-PyFlow-DPAPI\x00\x01\n'
_ENTROPY = b'BD2-PyFlow.web-auth.v1'
_MAX_BYTES = 4 * 1024 * 1024
_NAME = re.compile(r'[a-z0-9_-]{1,64}', re.ASCII)


class AuthStoreError(RuntimeError):
    """An authored, safe error; never includes native exceptions or payloads."""


class _DataBlob(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD),
                ('pbData', ctypes.POINTER(ctypes.c_ubyte))]


def _blob(value):
    buffer = ctypes.create_string_buffer(value)
    return _DataBlob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))), buffer


def _dpapi(value, *, decrypt=False):
    """Bind calls explicitly so pointer widths remain correct on 64-bit Windows."""
    if not _IS_WINDOWS:
        raise AuthStoreError('当前系统不支持 Windows 用户凭据保护，未保存任何明文凭据。')
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    pointer = ctypes.POINTER(_DataBlob)
    crypt.CryptProtectData.argtypes = [pointer, wintypes.LPCWSTR, pointer,
                                      ctypes.c_void_p, ctypes.c_void_p,
                                      wintypes.DWORD, pointer]
    crypt.CryptProtectData.restype = wintypes.BOOL
    crypt.CryptUnprotectData.argtypes = [pointer, ctypes.c_void_p, pointer,
                                        ctypes.c_void_p, ctypes.c_void_p,
                                        wintypes.DWORD, pointer]
    crypt.CryptUnprotectData.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    source, source_buffer = _blob(value)
    entropy, entropy_buffer = _blob(_ENTROPY)
    output = _DataBlob()
    try:
        if decrypt:
            success = crypt.CryptUnprotectData(ctypes.byref(source), None,
                ctypes.byref(entropy), None, None, 1, ctypes.byref(output))
        else:
            success = crypt.CryptProtectData(ctypes.byref(source),
                'BD2-PyFlow browser authorization', ctypes.byref(entropy),
                None, None, 1, ctypes.byref(output))
        if not success or not output.pbData:
            raise AuthStoreError('Windows 用户凭据保护失败，请使用保存授权时的 Windows 用户重试。')
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        if output.pbData:
            kernel.LocalFree(ctypes.cast(output.pbData, ctypes.c_void_p))
        # Keep both input buffers alive until the native operation finishes.
        del source_buffer, entropy_buffer


class AuthStore:
    def __init__(self, root=None, *, protect=None, unprotect=None):
        if (protect is None) != (unprotect is None):
            raise AuthStoreError('本地授权保护器配置不完整，未启用凭据存储。')
        if protect is None:
            if not _IS_WINDOWS:
                raise AuthStoreError('当前系统不支持 Windows 用户凭据保护，未保存任何明文凭据。')
            protect = _dpapi
            unprotect = lambda value: _dpapi(value, decrypt=True)
        if not callable(protect) or not callable(unprotect):
            raise AuthStoreError('本地授权保护器配置无效，未启用凭据存储。')
        if root is None:
            local = os.environ.get('LOCALAPPDATA')
            if not local:
                raise AuthStoreError('无法定位当前 Windows 用户的本地数据目录，请检查系统用户环境。')
            root = Path(local) / 'BD2-PyFlow' / 'web-auth'
        try:
            self.root = Path(root).expanduser().resolve()
        except (OSError, ValueError, TypeError, RuntimeError):
            raise AuthStoreError('无法访问本地授权存储目录，请检查当前用户权限。') from None
        self._protect = protect
        self._unprotect = unprotect
        self._lock = threading.RLock()

    def _path(self, name):
        if not isinstance(name, str) or _NAME.fullmatch(name) is None:
            raise AuthStoreError('本地授权记录名称无效。')
        try:
            path = self.root / (name + '.dpapi')
            if path.is_symlink() or path.resolve().parent != self.root:
                raise AuthStoreError('本地授权记录路径无效。')
            return path
        except (OSError, ValueError, RuntimeError) as exc:
            if isinstance(exc, AuthStoreError):
                raise
            raise AuthStoreError('无法访问本地授权记录，请检查当前用户权限。') from None

    def load(self, name, default=None):
        with self._lock:
            path = self._path(name)
            try:
                with path.open('rb') as stream:
                    data = stream.read(_MAX_BYTES + 1)
            except FileNotFoundError:
                return default
            except OSError:
                raise AuthStoreError('无法读取本地授权记录，请检查当前用户权限。') from None
            try:
                if not data.startswith(_MAGIC) or len(data) > _MAX_BYTES:
                    raise ValueError()
                protected = data[len(_MAGIC):]
                if not protected:
                    raise ValueError()
                plain = self._unprotect(protected)
                if not isinstance(plain, bytes) or len(plain) > _MAX_BYTES:
                    raise ValueError()
                return json.loads(plain.decode('utf-8'))
            except Exception:
                raise AuthStoreError('本地授权记录已损坏或不属于当前 Windows 用户，请重新授权。') from None

    def save(self, name, value):
        with self._lock:
            path = self._path(name)
            temp = None
            try:
                plain = json.dumps(value, ensure_ascii=False, allow_nan=False,
                                   separators=(',', ':')).encode('utf-8')
                if len(plain) > _MAX_BYTES:
                    raise ValueError()
                protected = self._protect(plain)
                if not isinstance(protected, bytes) or not protected:
                    raise ValueError()
                data = _MAGIC + protected
                if len(data) > _MAX_BYTES:
                    raise ValueError()
                self.root.mkdir(parents=True, exist_ok=True)
                descriptor, temporary_name = tempfile.mkstemp(prefix='.' + name + '-',
                    suffix='.tmp', dir=str(self.root))
                temp = Path(temporary_name)
                with os.fdopen(descriptor, 'wb') as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, path)
                temp = None
            except Exception:
                raise AuthStoreError('无法安全保存本地授权，原有记录未被替换；请检查当前用户权限后重试。') from None
            finally:
                if temp is not None:
                    try:
                        temp.unlink()
                    except OSError:
                        pass

    def delete(self, name):
        with self._lock:
            path = self._path(name)
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                raise AuthStoreError('无法移除本地授权记录，请检查当前用户权限。') from None

    def exists(self, name):
        with self._lock:
            path = self._path(name)
            try:
                if not stat.S_ISREG(path.stat().st_mode):
                    raise AuthStoreError('本地授权记录不是有效文件，请检查存储目录。')
                return True
            except FileNotFoundError:
                return False
            except OSError:
                raise AuthStoreError('无法检查本地授权记录，请检查当前用户权限。') from None
