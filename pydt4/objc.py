"""Small, in-process Objective-C runtime bridge."""
import ctypes as C
from threading import Lock, local
from contextlib import contextmanager
from datetime import datetime, timezone

objc = C.CDLL('/usr/lib/libobjc.A.dylib')
C.CDLL('/System/Library/Frameworks/Foundation.framework/Foundation')
_cs = C.CDLL(None)
_cs.GetMacOSStatusErrorString.argtypes = [C.c_int32]
_cs.GetMacOSStatusErrorString.restype = C.c_char_p
_cs.GetMacOSStatusCommentString.argtypes = [C.c_int32]
_cs.GetMacOSStatusCommentString.restype = C.c_char_p
_cs.AECountItems.argtypes = [C.c_void_p, C.POINTER(C.c_long)]
_cs.AECountItems.restype = C.c_int16
_cs.AEGetNthPtr.argtypes = [C.c_void_p, C.c_long, C.c_uint32, C.POINTER(C.c_uint32),
                            C.POINTER(C.c_uint32), C.c_void_p, C.c_long, C.POINTER(C.c_long)]
_cs.AEGetNthPtr.restype = C.c_int16

# The dispatch table is process-global and AEProcessMessage is not thread-safe.
# Replies arrive on an owned receive right, separate from Cocoa's registered port.
_ae_queue_lock = Lock()
_ae_queue_thread = local()
_ae_handler = C.CFUNCTYPE(C.c_int16, C.c_void_p, C.c_void_p, C.c_void_p)
_mach_handler = C.CFUNCTYPE(None, C.c_void_p, C.c_void_p, C.c_long, C.c_void_p)


@_ae_handler
def _answer(event, reply, refcon):
    receiver = getattr(_ae_queue_thread, 'receiver', None)
    if receiver is None:
        return -1708  # errAEEventNotHandled
    try:
        receiver(event)
    except BaseException as exc:
        _ae_queue_thread.error = exc
        return -1708
    return 0


@_mach_handler
def _process_message(port, message, size, info):
    _cs.AEProcessMessage(message)


class _AEDesc(C.Structure):
    _fields_ = [('descriptor_type', C.c_uint32), ('data_handle', C.c_void_p)]


def _bind(name, result, *args):
    fn = getattr(_cs, name)
    fn.restype, fn.argtypes = result, args
    return fn


_ptr, _uint, _long = C.c_void_p, C.c_uint32, C.c_long
_AEGetNthDesc = _bind('AEGetNthDesc', C.c_int16, _ptr, _long, _uint, C.POINTER(_uint), C.POINTER(_AEDesc))
_AEGetParamPtr = _bind('AEGetParamPtr', C.c_int16, _ptr, _uint, _uint, C.POINTER(_uint), _ptr, _long, C.POINTER(_long))
_AEGetAttributePtr = _bind('AEGetAttributePtr', C.c_int16, _ptr, _uint, _uint, _ptr, _ptr, _long, _ptr)
_AEPutAttributePtr = _bind('AEPutAttributePtr', C.c_int16, _ptr, _uint, _uint, _ptr, _long)
_AEDuplicateDesc = _bind('AEDuplicateDesc', C.c_int16, _ptr, _ptr)
_AEDisposeDesc = _bind('AEDisposeDesc', C.c_int16, _ptr)
_AESendMessage = _bind('AESendMessage', C.c_int32, _ptr, _ptr, C.c_int32, _long)
_bind('AEProcessMessage', C.c_int32, _ptr)
_AEGetRegisteredMachPort = _bind('AEGetRegisteredMachPort', _uint)
_AEGetEventHandler = _bind('AEGetEventHandler', C.c_int16, _uint, _uint, _ptr, _ptr, C.c_bool)
_AEInstallEventHandler = _bind('AEInstallEventHandler', C.c_int16, _uint, _uint, _ae_handler, _ptr, C.c_bool)
_AERemoveEventHandler = _bind('AERemoveEventHandler', C.c_int16, _uint, _uint, _ae_handler, C.c_bool)
_CFMachPortCreateWithPort = _bind('CFMachPortCreateWithPort', _ptr, _ptr, _uint, _mach_handler, _ptr, _ptr)
_CFMachPortCreateRunLoopSource = _bind('CFMachPortCreateRunLoopSource', _ptr, _ptr, _ptr, _long)
_CFMachPortInvalidate = _bind('CFMachPortInvalidate', None, _ptr)
_CFRunLoopGetCurrent = _bind('CFRunLoopGetCurrent', _ptr)
_CFRunLoopAddSource = _bind('CFRunLoopAddSource', None, _ptr, _ptr, _ptr)
_CFRunLoopRemoveSource = _bind('CFRunLoopRemoveSource', None, _ptr, _ptr, _ptr)
_CFRunLoopRunInMode = _bind('CFRunLoopRunInMode', C.c_int32, _ptr, C.c_double, C.c_bool)
_CFRelease = _bind('CFRelease', None, _ptr)
_mach_port_allocate = _bind('mach_port_allocate', C.c_int, _uint, C.c_int, _ptr)
_mach_port_set_attributes = _bind('mach_port_set_attributes', C.c_int, _uint, _uint, C.c_int, _ptr, _uint)
_mach_port_mod_refs = _bind('mach_port_mod_refs', C.c_int, _uint, _uint, C.c_int, C.c_int)
_mach_task_self = _uint.in_dll(_cs, 'mach_task_self_')
_AE_CORE, _AE_ANSWER = (int.from_bytes(code, 'big') for code in (b'aevt', b'ansr'))
_RECEIVE_RIGHT = 1


@contextmanager
def _queued_replies(receiver, capacity):
    # Do not replace a handler installed by an embedding application or reenter AE dispatch.
    if getattr(_ae_queue_thread, 'receiver', None) is not None:
        yield None
        return
    with _ae_queue_lock:
        if (not _AEGetRegisteredMachPort() or
                _AEGetEventHandler(_AE_CORE, _AE_ANSWER, C.byref(_ptr()), C.byref(_ptr()), False) != -1717):
            yield None
            return
        port = _uint()
        if _mach_port_allocate(_mach_task_self.value, _RECEIVE_RIGHT, C.byref(port)):
            yield None
            return
        mach = source = loop = None
        installed = False
        try:
            if _mach_port_set_attributes(_mach_task_self.value, port, 1, C.byref(_uint(capacity)), 1):
                yield None
                return
            mach = _CFMachPortCreateWithPort(None, port, _process_message, None, None)
            source = _CFMachPortCreateRunLoopSource(None, mach, 0) if mach else None
            if not source or _AEInstallEventHandler(_AE_CORE, _AE_ANSWER, _answer, None, False):
                yield None
                return
            installed = True
            loop = _CFRunLoopGetCurrent()
            # A private mode avoids pumping timers, UI events or unrelated sources.
            mode = nsstr('org.pydt4.appleevent.replies')
            _CFRunLoopAddSource(loop, source, mode)
            _ae_queue_thread.receiver = receiver
            yield port
        finally:
            if installed:
                _ae_queue_thread.receiver = _ae_queue_thread.error = None
                _AERemoveEventHandler(_AE_CORE, _AE_ANSWER, _answer, False)
            if loop:
                _CFRunLoopRemoveSource(loop, source, mode)
            if source:
                _CFRelease(source)
            if mach:
                _CFMachPortInvalidate(mach)
                _CFRelease(mach)
            _mach_port_mod_refs(_mach_task_self.value, port, _RECEIVE_RIGHT, -1)


def _run_queued_replies(seconds):
    result = _CFRunLoopRunInMode(nsstr('org.pydt4.appleevent.replies'), seconds, True)
    error = getattr(_ae_queue_thread, 'error', None)
    if error is not None:
        raise error
    return result

_AE_TCC_ERRORS = {
    -1743: (
        'errAEEventNotPermitted',
        'The target of the AppleEvent does not allow this sender to execute this event '
        '(check System Settings > Privacy & Security > Automation, or host '
        'com.apple.security.automation.apple-events entitlement)',
    ),
    -1744: (
        'errAEEventWouldRequireUserConsent',
        'Determining whether this AppleEvent can be sent would require prompting the user, '
        'and the event was sent with kAEDoNotPromptForUserConsent',
    ),
}

def osstatus_info(code):
    if code in _AE_TCC_ERRORS:
        return _AE_TCC_ERRORS[code]
    err = _cs.GetMacOSStatusErrorString(int(code))
    cmt = _cs.GetMacOSStatusCommentString(int(code))
    return (err.decode('utf-8', 'replace') if err else None,
            cmt.decode('utf-8', 'replace') if cmt else None)
objc.objc_getClass.argtypes = [C.c_char_p]
objc.objc_getClass.restype = C.c_void_p
objc.sel_registerName.argtypes = [C.c_char_p]
objc.sel_registerName.restype = C.c_void_p
_address = C.cast(objc.objc_msgSend, C.c_void_p).value
_cache, _classes, _selectors = {}, {}, {}

def cls(name):
    if name not in _classes:
        _classes[name] = objc.objc_getClass(name.encode() if isinstance(name, str) else name)
    return _classes[name]

def sel(name):
    if name not in _selectors:
        _selectors[name] = objc.sel_registerName(name.encode() if isinstance(name, str) else name)
    return _selectors[name]

def send(obj, selector, *args, restype=C.c_void_p, argtypes=()):
    key = (restype, tuple(argtypes))
    if key not in _cache:
        _cache[key] = C.CFUNCTYPE(restype, C.c_void_p, C.c_void_p, *argtypes)(_address)
    return _cache[key](obj, sel(selector), *args)

def nsstr(value):
    b = value.encode('utf-8')
    obj = send(send(cls('NSString'), 'alloc'), 'initWithBytes:length:encoding:', b, len(b), 4,
               argtypes=(C.c_char_p, C.c_ulong, C.c_ulong))
    return send(obj, 'autorelease') if obj else None

def pystr(value):
    if not value: return None
    ptr = send(value, 'UTF8String')
    if not ptr: return None
    n = send(value, 'lengthOfBytesUsingEncoding:', 4, restype=C.c_ulong, argtypes=(C.c_ulong,))
    return C.string_at(ptr, n).decode('utf-8') if n else ''

def bytes_to_nsdata(value):
    return send(cls('NSData'), 'dataWithBytes:length:', value, len(value), argtypes=(C.c_char_p, C.c_ulong))

def nsdata_to_bytes(value):
    if not value: return None
    n = send(value, 'length', restype=C.c_ulong)
    return C.string_at(send(value, 'bytes'), n) if n else b''

def datetime_to_nsdate(value):
    if value.tzinfo is None: value = value.astimezone()
    return send(cls('NSDate'), 'dateWithTimeIntervalSince1970:', value.timestamp(), argtypes=(C.c_double,))

def nsdate_to_datetime(value):
    if not value: return None
    return datetime.fromtimestamp(send(value, 'timeIntervalSince1970', restype=C.c_double), timezone.utc)

def path_to_nsurl(path):
    return send(cls('NSURL'), 'fileURLWithPath:', nsstr(str(path)), argtypes=(C.c_void_p,))

def nsurl_to_path(value):
    if not value: return None
    return pystr(send(value, 'path'))

@contextmanager
def autorelease_pool():
    pool = send(send(cls('NSAutoreleasePool'), 'alloc'), 'init')
    try: yield
    finally: send(pool, 'drain', restype=None)
