"""Windows 主程序单实例。源码、打包版、Qt、Tk 共用当前账户的互斥量和唤起事件。"""
import ctypes as ct
from contextlib import ExitStack
from ctypes import wintypes as wt


_PREFIX = r"Global\Dreamtell.MinecraftMigrationTool"
_SYNCHRONIZE = 0x00100000
_EVENT_MODIFY_STATE = 0x0002
_CREATE_EVENT_MANUAL_RESET = 1
_HANDOFF_TIMEOUT_MS = 10000
_WAIT_OBJECT_0 = 0
_WAIT_ABANDONED = 0x80
_WAIT_TIMEOUT = 258


class _SecurityAttributes(ct.Structure):
    _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", wt.LPVOID),
                ("bInheritHandle", wt.BOOL)]


def _bind(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.argtypes = args
    fn.restype = result
    return fn


_kernel = ct.WinDLL("kernel32", use_last_error=True)
_advapi = ct.WinDLL("advapi32", use_last_error=True)
_current_process = _bind(_kernel, "GetCurrentProcess", wt.HANDLE)
_close = _bind(_kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
_free = _bind(_kernel, "LocalFree", wt.LPVOID, wt.LPVOID)
_open_token = _bind(_advapi, "OpenProcessToken", wt.BOOL, wt.HANDLE, wt.DWORD, wt.PHANDLE)
_token_info = _bind(_advapi, "GetTokenInformation", wt.BOOL, wt.HANDLE, wt.DWORD,
                    wt.LPVOID, wt.DWORD, wt.LPDWORD)
_sid_string = _bind(_advapi, "ConvertSidToStringSidW", wt.BOOL, wt.LPVOID, ct.POINTER(wt.LPWSTR))
_descriptor = _bind(_advapi, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                    wt.BOOL, wt.LPCWSTR, wt.DWORD, ct.POINTER(wt.LPVOID), wt.LPDWORD)
_create_args = (ct.POINTER(_SecurityAttributes), wt.LPCWSTR, wt.DWORD, wt.DWORD)
_create_mutex = _bind(_kernel, "CreateMutexExW", wt.HANDLE, *_create_args)
_create_event = _bind(_kernel, "CreateEventExW", wt.HANDLE, *_create_args)
_signal = _bind(_kernel, "SetEvent", wt.BOOL, wt.HANDLE)
_reset = _bind(_kernel, "ResetEvent", wt.BOOL, wt.HANDLE)
_wait = _bind(_kernel, "WaitForSingleObject", wt.DWORD, wt.HANDLE, wt.DWORD)
_wait_any = _bind(_kernel, "WaitForMultipleObjects", wt.DWORD, wt.DWORD,
                  ct.POINTER(wt.HANDLE), wt.BOOL, wt.DWORD)
_release = _bind(_kernel, "ReleaseMutex", wt.BOOL, wt.HANDLE)


def _check(value):
    if not value:
        raise ct.WinError(ct.get_last_error())
    return value


def _user_sid():
    """从进程令牌取 SID，换启动器、临时目录或同账号提权时都不变。"""
    token = wt.HANDLE()
    _check(_open_token(_current_process(), 0x0008, ct.byref(token)))  # TOKEN_QUERY
    try:
        # TOKEN_USER 以 SID 指针开头，后面还需容纳 SID 本身（最多 68 字节）。
        buf = ct.create_string_buffer(128)
        size = wt.DWORD()
        _check(_token_info(token, 1, buf, ct.sizeof(buf), ct.byref(size)))  # TokenUser
        sid = wt.LPWSTR()
        _check(_sid_string(wt.LPVOID.from_buffer(buf), ct.byref(sid)))
        try:
            return sid.value
        finally:
            _free(sid)
    finally:
        _close(token)


def _open_objects(handles):
    sid = _user_sid()
    name = f"{_PREFIX}.{sid}"
    # 同一账户的源码进程、目录包可能有不同完整性级别。只为这三个无数据的
    # 同步对象设置低完整性标签，DACL 限定当前 SID，不共享文件、参数或命令。
    def open_named(create, suffix, access, flags=0):
        sddl = f"D:P(A;;0x{access:x};;;{sid})S:(ML;;NW;;;LW)"
        descriptor = wt.LPVOID()
        _check(_descriptor(sddl, 1, ct.byref(descriptor), None))
        try:
            sa = _SecurityAttributes(ct.sizeof(_SecurityAttributes), descriptor, False)
            handle = _check(create(ct.byref(sa), name + suffix, flags, access))
            handles.callback(_close, handle)
            return handle
        finally:
            _free(descriptor)

    event_access = _SYNCHRONIZE | _EVENT_MODIFY_STATE
    # 自动复位的唤起事件在竞争互斥量前创建，窗口就绪前的通知也能保留。
    event = open_named(_create_event, ".Show", event_access)
    # 退出时手动复位，停止接收唤起，保留互斥量直到保存、关窗全部完成。
    accepting = open_named(_create_event, ".Accepting", event_access, _CREATE_EVENT_MANUAL_RESET)
    mutex = open_named(_create_mutex, ".Instance", _SYNCHRONIZE)
    return event, accepting, mutex


class SingleInstance:
    """由主线程获取和释放。正常退出显式关闭，进程崩溃时由系统回收。"""

    def __init__(self, event, accepting, handles):
        self.event = event
        self._accepting = accepting
        self._handles = handles

    @classmethod
    def acquire(cls, *, restarting=False):
        """持锁后启动。普通启动可立即唤起原窗口，交接期间则等旧进程收尾。"""
        with ExitStack() as handles:
            event, accepting, mutex = _open_objects(handles)
            if restarting:
                # 接替进程可能早于旧窗口开始关闭，不能给它发唤起请求。
                result = _wait(mutex, _HANDOFF_TIMEOUT_MS)
            else:
                # 互斥量排在首位。若原进程刚崩溃，即使仍有进程持有置位的
                # Accepting 句柄，也优先接管互斥量。多个等待者只会有一个接管。
                targets = (wt.HANDLE * 2)(mutex, accepting)
                result = _wait_any(2, targets, False, _HANDOFF_TIMEOUT_MS)
                if result == _WAIT_OBJECT_0 + 1:
                    ct.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
                    _check(_signal(event))
                    return None
            if result == _WAIT_TIMEOUT:
                raise ct.WinError(_WAIT_TIMEOUT)
            if result not in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
                raise ct.WinError(ct.get_last_error())
            handles.callback(_release, mutex)
            _check(_signal(accepting))
            handles.callback(_reset, accepting)
            return cls(event, accepting, handles.pop_all())

    def begin_shutdown(self):
        """停止接收唤起，避免二次启动向已经停掉的事件循环发消息。"""
        _check(_reset(self._accepting))

    def take_show_request(self):
        """Tk 的主线程轮询；Qt 由 QWinEventNotifier 直接等待同一个事件。"""
        result = _wait(self.event, 0)
        if result not in (_WAIT_OBJECT_0, _WAIT_TIMEOUT):
            raise ct.WinError(ct.get_last_error())
        return result == _WAIT_OBJECT_0

    def close(self):
        self._handles.close()
