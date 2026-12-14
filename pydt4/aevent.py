"""Direct NSAppleEventDescriptor construction and Apple Event transport."""
import ctypes as C
import struct
import sys
from time import monotonic
from itertools import count
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass
from .objc import (_cs, cls, send, nsstr, pystr, nsdata_to_bytes, osstatus_info,
                   datetime_to_nsdate, nsdate_to_datetime, path_to_nsurl,
                   nsurl_to_path, autorelease_pool, _AEDesc, _AEDuplicateDesc, _AEDisposeDesc, _AEGetNthDesc,
                   _AEGetParamPtr, _AEGetAttributePtr, _AEPutAttributePtr, _AESendMessage,
                   _queued_replies, _run_queued_replies)

D = cls('NSAppleEventDescriptor')
_fourcc_cache = {}
def fourcc(code):
    if isinstance(code, str) and code in _fourcc_cache: return _fourcc_cache[code]
    b = code.encode('mac_roman') if isinstance(code, str) else bytes(code)
    if len(b) != 4: raise ValueError('FourCC must be exactly four bytes')
    v = int.from_bytes(b, 'big')
    if isinstance(code, str): _fourcc_cache[code] = v
    return v
def uncode(value): return value.to_bytes(4, 'big').decode('mac_roman')

class AEDescriptor:
    def __init__(self, ptr):
        if not ptr: raise ValueError('nil NSAppleEventDescriptor')
        self.ptr = send(ptr, 'retain')
    def __del__(self):
        if getattr(self, 'ptr', None): send(self.ptr, 'release', restype=None)
    @property
    def type(self): return send(self.ptr, 'descriptorType', restype=C.c_uint32)
    @property
    def data(self): return nsdata_to_bytes(send(self.ptr, 'data'))
    def coerce(self, code):
        p = send(self.ptr, 'coerceToDescriptorType:', fourcc(code), argtypes=(C.c_uint32,))
        return AEDescriptor(p) if p else None
    def keyword(self, code):
        p = send(self.ptr, 'descriptorForKeyword:', fourcc(code), argtypes=(C.c_uint32,))
        return AEDescriptor(p) if p else None
    def param(self, code):
        p = send(self.ptr, 'paramDescriptorForKeyword:', fourcc(code), argtypes=(C.c_uint32,))
        return AEDescriptor(p) if p else None
    def attribute(self, code):
        p = send(self.ptr, 'attributeDescriptorForKeyword:', fourcc(code), argtypes=(C.c_uint32,))
        return AEDescriptor(p) if p else None
    def item(self, i):
        p = send(self.ptr, 'descriptorAtIndex:', i, argtypes=(C.c_long,))
        return AEDescriptor(p) if p else None
    @property
    def count(self): return send(self.ptr, 'numberOfItems', restype=C.c_long)
    def put(self, code, value):
        send(self.ptr, 'setDescriptor:forKeyword:', value.ptr, fourcc(code), restype=None, argtypes=(C.c_void_p,C.c_uint32))
    def put_param(self, code, value):
        send(self.ptr, 'setParamDescriptor:forKeyword:', value.ptr, fourcc(code), restype=None, argtypes=(C.c_void_p,C.c_uint32))
    def append(self, value):
        send(self.ptr, 'insertDescriptor:atIndex:', value.ptr, 0, restype=None, argtypes=(C.c_void_p,C.c_long))
    @classmethod
    def raw(cls_, typ, data):
        return cls_(send(D,'descriptorWithDescriptorType:bytes:length:',fourcc(typ),data,len(data),argtypes=(C.c_uint32,C.c_char_p,C.c_ulong)))
    @classmethod
    def ordinal(cls_, code): return cls_.raw('abso', fourcc(code).to_bytes(4,sys.byteorder))

def factory(selector, *args, argtypes=()): return AEDescriptor(send(D,selector,*args,argtypes=argtypes))
def typecode(code): return factory('descriptorWithTypeCode:',fourcc(code),argtypes=(C.c_uint32,))
def enumcode(code): return factory('descriptorWithEnumCode:',fourcc(code),argtypes=(C.c_uint32,))
@dataclass(frozen=True)
class EnumValue:
    code: str

class AERecord(dict):
    """An Apple Event record with explicit FourCC keywords."""

def pack(value):
    if isinstance(value, AEDescriptor): return value
    if hasattr(value, '_spec'): return value._spec
    if value is None: return factory('nullDescriptor')
    if isinstance(value, EnumValue): return enumcode(value.code)
    if isinstance(value, bool): return factory('descriptorWithBoolean:',value,argtypes=(C.c_bool,))
    if isinstance(value, int):
        if -(2**31) <= value < 2**31: return factory('descriptorWithInt32:',value,argtypes=(C.c_int32,))
        return AEDescriptor.raw('comp',struct.pack('=q',value))
    if isinstance(value,float): return AEDescriptor.raw('doub',struct.pack('=d',value))
    if isinstance(value,str): return factory('descriptorWithString:',nsstr(value),argtypes=(C.c_void_p,))
    if isinstance(value,bytes): return AEDescriptor.raw('tdta',value)
    if isinstance(value,datetime):
        return factory('descriptorWithDate:',datetime_to_nsdate(value),argtypes=(C.c_void_p,))
    if isinstance(value,Path):
        return factory('descriptorWithFileURL:',path_to_nsurl(value),argtypes=(C.c_void_p,))
    if isinstance(value,(list,tuple)):
        d=factory('listDescriptor')
        for v in value: d.append(pack(v))
        return d
    if isinstance(value,AERecord):
        d=factory('recordDescriptor')
        for k,v in value.items(): d.put(k,pack(v))
        return d
    if isinstance(value,dict):
        d=factory('recordDescriptor'); user=[]
        for k,v in value.items(): user.extend((k,v))
        if user: d.put('usrf',pack(user))
        return d
    raise TypeError(f'Cannot pack {type(value).__name__}')

def spec(want, form, selection, container=None):
    r=factory('recordDescriptor')
    for k,v in [('want',typecode(want)),('from',pack(container)),('form',enumcode(form)),('seld',selection)]: r.put(k,v)
    result=r.coerce('obj ')
    if not result: raise ValueError('Could not coerce object specifier')
    return result
def prop_spec(code, container=None): return spec('prop','prop',typecode(code),container)
def index_spec(want,index,container=None): return spec(want,'indx',pack(index),container)
def all_spec(want,container=None): return spec(want,'indx',AEDescriptor.ordinal('all '),container)
def id_spec(want,unique_id,container=None): return spec(want,'ID  ',pack(unique_id),container)
def name_spec(want,name,container=None): return spec(want,'name',pack(name),container)

def range_spec(want, start, stop, container=None):
    boundary = AEDescriptor.raw('ccnt', b'') if container is not None else None
    bounds = pack(AERecord(star=index_spec(want, start, boundary), stop=index_spec(want, stop, boundary)))
    return spec(want, 'rang', bounds.coerce('rang'), container)

_INSERTION_POSITIONS = {'InsertionPosition': {'Enumerators': {
    'beginning': 'bgng', 'end': 'end ', 'before': 'befo', 'after': 'afte'}}}

def insertion_loc(obj, position: str = 'end') -> AEDescriptor:
    """Build an insertion location at the beginning, end, before or after an object specifier."""
    from .sdef import resolve_enum
    position = resolve_enum('InsertionPosition', position, enumerations=_INSERTION_POSITIONS)
    result = pack(AERecord(kobj=obj, kpos=position)).coerce('insl')
    if result is None:
        raise ValueError('Could not coerce insertion location')
    return result


def examined_spec(): return AEDescriptor.raw('exmn',b'')
def examined_prop_spec(code): return prop_spec(code,examined_spec())
def cmp_spec(op_code,obj1,obj2):
    r=factory('recordDescriptor')
    for k,v in [('relo',enumcode(op_code)),('obj1',pack(obj1)),('obj2',pack(obj2))]: r.put(k,v)
    return r.coerce('cmpd')
def logic_spec(op_code,terms):
    r=factory('recordDescriptor')
    for k,v in [('logc',enumcode(op_code)),('term',pack(list(terms)))]: r.put(k,v)
    return r.coerce('logi')
def whose_spec(want,test_desc,container=None): return spec(want,'test',test_desc,container)

_UTF16 = 'utf-16-le' if sys.byteorder == 'little' else 'utf-16-be'
_WILD = fourcc('****')
_KW_WANT, _KW_SELD = fourcc('want'), fourcc('seld')


def spec_want_code(spec: AEDescriptor) -> str:
    ae = send(spec.ptr, 'aeDesc')
    if not ae:
        return ''
    tc, val, actual = C.c_uint32(), C.c_uint32(), C.c_long()
    if _AEGetParamPtr(ae, _KW_WANT, _WILD, C.byref(tc), C.byref(val), 4, C.byref(actual)) != 0 or actual.value != 4:
        return ''
    code = uncode(val.value)
    if code == 'prop' and _AEGetParamPtr(ae, _KW_SELD, _WILD, C.byref(tc), C.byref(val), 4, C.byref(actual)) == 0 and actual.value == 4:
        if uncode(val.value) == 'DTrm':
            return 'DTrm'
    return code
_T_UTXT, _T_UTF8 = fourcc('utxt'), fourcc('utf8')
_T_INTS = {fourcc('long'), fourcc('shor'), fourcc('comp')}
_T_MAGN, _T_DOUB, _T_SING = fourcc('magn'), fourcc('doub'), fourcc('sing')
_T_TRUE, _T_FALS, _T_BOOL = fourcc('true'), fourcc('fals'), fourcc('bool')
_T_CODES = {fourcc('enum'), fourcc('type')}
_T_NONE = {fourcc('null'), fourcc('msng')}
_T_DATE, _T_LIST = fourcc('ldt '), fourcc('list')

def _unpack_list(d, bridge):
    return _unpack_ae_list(send(d.ptr, 'aeDesc'), bridge, d)


def _unpack_ae_list(ae, bridge, d=None):
    cnt = C.c_long()
    if not ae or _cs.AECountItems(ae, C.byref(cnt)) != 0:
        return [unpack(d.item(i), bridge) for i in range(1, d.count + 1)] if d is not None else []
    if cnt.value == 0:
        return []
    kw, tc, actual, cap = C.c_uint32(), C.c_uint32(), C.c_long(), 4096
    raw = bytearray(cap); buf = (C.c_char * cap).from_buffer(raw); mv = memoryview(raw)
    out = []; append = out.append
    for i in range(1, cnt.value + 1):
        err = _cs.AEGetNthPtr(ae, i, _WILD, C.byref(kw), C.byref(tc), buf, cap, C.byref(actual))
        t, n = tc.value, actual.value
        if err == 0 and n > cap and t in (_T_UTXT, _T_UTF8):
            cap = n; raw = bytearray(cap); buf = (C.c_char * cap).from_buffer(raw); mv = memoryview(raw)
            err = _cs.AEGetNthPtr(ae, i, _WILD, C.byref(kw), C.byref(tc), buf, cap, C.byref(actual))
        if err == 0 and n <= cap:
            if t == _T_UTXT: append(bytes(mv[:n]).decode(_UTF16)); continue
            if t in _T_INTS: append(int.from_bytes(mv[:n], sys.byteorder, signed=True)); continue
            if t in _T_NONE: append(None); continue
            if t == _T_TRUE: append(True); continue
            if t == _T_FALS: append(False); continue
            if t == _T_BOOL: append(bool(mv[0]) if n else False); continue
            if t == _T_UTF8: append(bytes(mv[:n]).decode('utf-8')); continue
            if t == _T_MAGN: append(int.from_bytes(mv[:n], sys.byteorder, signed=False)); continue
            if t == _T_DOUB and n == 8: append(struct.unpack_from('=d', mv)[0]); continue
            if t == _T_SING and n == 4: append(struct.unpack_from('=f', mv)[0]); continue
            if t == _T_DATE and n == 8:
                # LongDateTime is local wall time. Let Foundation handle TZ and DST.
                ptr = send(D, 'descriptorWithDescriptorType:bytes:length:', t, buf, n,
                           argtypes=(C.c_uint32, C.c_void_p, C.c_ulong))
                append(nsdate_to_datetime(send(ptr, 'dateValue'))); continue
            if t in _T_CODES and n == 4: append(EnumValue(uncode(int.from_bytes(mv[:4], sys.byteorder)))); continue
        if t == _T_LIST or d is None:
            desc = _AEDesc()
            if _AEGetNthDesc(ae, i, _WILD, C.byref(kw), C.byref(desc)) == 0:
                if desc.descriptor_type == _T_LIST:
                    try:
                        append(_unpack_ae_list(C.byref(desc), bridge))
                    finally:
                        _AEDisposeDesc(C.byref(desc))
                else:
                    ptr = send(send(D, 'alloc'), 'initWithAEDescNoCopy:', C.byref(desc), argtypes=(C.c_void_p,))
                    try:
                        append(unpack(AEDescriptor(ptr), bridge))
                    finally:
                        send(ptr, 'release', restype=None)
                continue
        append(unpack(d.item(i), bridge) if d is not None else None)
    return out

_PALL_ALIASES = {'DTty': 'DTrp', 'DTrp': 'DTty', 'DTda': 'ldt ', 'ldt ': 'DTda'}


def unpack(d, bridge=None, *, reco_keys=None):
    if d is None: return None
    t = uncode(d.type)
    if t in ('null', 'msng'): return None
    if t in ('utxt', 'TEXT', 'utf8', 'ctxt'): return pystr(send(d.ptr, 'stringValue'))
    if t == 'long': return send(d.ptr, 'int32Value', restype=C.c_int32)
    if t in ('bool', 'true', 'fals'):
        return t == 'true' or (t == 'bool' and bool(send(d.ptr, 'booleanValue', restype=C.c_bool)))
    if t in ('enum', 'type'):
        return EnumValue(uncode(send(d.ptr, 'enumCodeValue' if t == 'enum' else 'typeCodeValue', restype=C.c_uint32)))
    if t == 'ldt ': return nsdate_to_datetime(send(d.ptr, 'dateValue'))
    if t == 'furl': return nsurl_to_path(send(d.ptr, 'fileURLValue'))
    if t == 'list':
        if reco_keys is not None:
            return [unpack(d.item(i), bridge, reco_keys=reco_keys) for i in range(1, d.count + 1)]
        return _unpack_list(d, bridge)
    if t == 'reco':
        result = {}
        if reco_keys is not None:
            for code in reco_keys:
                if code == 'usrf':
                    continue
                for key in (code, _PALL_ALIASES.get(code)):
                    if key and key not in result and (sub := d.param(key)) is not None:
                        result[key] = unpack(sub, bridge)
            if 'usrf' in reco_keys and (sub := d.param('usrf')) is not None and isinstance(val := unpack(sub, bridge), list):
                result.update(zip(val[::2], val[1::2]))
            return result
        for i in range(1, d.count + 1):
            key = uncode(send(d.ptr, 'keywordForDescriptorAtIndex:', i, restype=C.c_uint32, argtypes=(C.c_long,)))
            val = unpack(d.item(i), bridge)
            if key == 'usrf' and isinstance(val, list): result.update(zip(val[::2], val[1::2]))
            else: result[key] = val
        return result
    if t == 'obj ':
        from .models import object_for_spec
        return object_for_spec(bridge, d)
    b = d.data
    if t in ('shor', 'comp', 'magn'): return int.from_bytes(b, sys.byteorder, signed=t != 'magn')
    if t in ('doub', 'sing'): return struct.unpack('=d' if t == 'doub' else '=f', b)[0]
    if t == 'qdrt':
        top, left, bottom, right = struct.unpack('=hhhh', b)
        return [left, top, right, bottom]
    if t == 'cRGB': return list(struct.unpack('=HHH', b))
    if t in ('tdta', 'rdat', 'pgPD'): return b
    return d

class AppleEventError(Exception):
    def __init__(self, code, message='', event_class=None, event_id=None):
        if message is not None: message = str(message)
        symbol, comment = (None, None) if code == -1 and message else osstatus_info(code)
        if not message:
            message = ': '.join(p for p in (symbol, comment) if p) or 'Apple Event failed'
        elif symbol and symbol not in message:
            message = f'{symbol}: {message}'
        self.code, self.symbol, self.message = code, symbol, message
        self.event_class, self.event_id = event_class, event_id
        loc = f' {event_class}/{event_id}' if event_class and event_id else ''
        super().__init__(f'Apple Event{loc} ({code}): {message}')

class AppleEventPermissionError(AppleEventError, PermissionError): pass
class AppleEventTimeoutError(AppleEventError, TimeoutError): pass
class AppleEventObjectNotFoundError(AppleEventError, LookupError): pass

_ERROR_CLASSES = {
    -1743: AppleEventPermissionError,
    -1744: AppleEventPermissionError,
    -1712: AppleEventTimeoutError,
    -1728: AppleEventObjectNotFoundError,
    -1719: AppleEventObjectNotFoundError,
}

def make_apple_event_error(code, message='', event_class=None, event_id=None):
    err_cls = _ERROR_CLASSES.get(code, AppleEventError)
    return err_cls(code, message, event_class, event_id)

_QUEUE_LIMIT = 32
_RETURN_IDS = count()
_READ_COMMANDS = {('core', 'getd'), ('core', 'cnte'), ('DTpa', 'cd86')}


class AEBridge:
    def __init__(self,bundle_id=None,*,sender=None,timeout=60.0,terminology=None):
        from .sdef import select_terminology
        self.bundle_id, self.terminology = select_terminology(bundle_id, terminology)
        self.sender,self.timeout=sender,timeout
        self._target_id, self._target = None, None

    def _make_event(self, event_class, event_id, direct, params, return_id=-1):
        if self._target is None or self._target_id != self.bundle_id:
            self._target = factory('descriptorWithBundleIdentifier:', nsstr(self.bundle_id), argtypes=(C.c_void_p,))
            self._target_id = self.bundle_id
        event = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
                        fourcc(event_class), fourcc(event_id), self._target.ptr, return_id, 0,
                        argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
        if direct is not None:
            event.put_param('----', pack(direct))
        for key, value in params.items():
            if value is not None:
                event.put_param(key, pack(value))
        return event

    def _reply_value(self, reply, event_class, event_id, *, reco_keys=None):
        code = unpack(reply.param('errn'))
        if code:
            raise make_apple_event_error(code, unpack(reply.param('errs')) or '', event_class, event_id)
        return unpack(reply.param('----'), self, reco_keys=reco_keys)

    def event(self,event_class,event_id,direct=None,*,_reco_keys=None,**kwargs):
        with autorelease_pool():
            event = self._make_event(event_class, event_id, direct, kwargs)
            return self._reply_value(self.send_event(event), event_class, event_id, reco_keys=_reco_keys)

    def pipeline(self, requests, *, reco_keys=None):
        """Read independent (class, ID, direct object, params) requests in bounded waves.

        Results are in request order. An AppleEventError occupies only its own slot.
        """
        requests = list(requests)
        if any(tuple(request[:2]) not in _READ_COMMANDS for request in requests):
            raise ValueError('Only independent read requests can use the Apple Event pipeline')
        results = []
        for offset in range(0, len(requests), _QUEUE_LIMIT):
            chunk = requests[offset:offset + _QUEUE_LIMIT]
            with autorelease_pool():
                queued = (None if self.sender is not None or len(chunk) == 1 else
                          (self._send_queued(chunk) if reco_keys is None
                           else self._send_queued(chunk, reco_keys=reco_keys)))
                if queued is None:
                    for event_class, event_id, direct, params in chunk:
                        try:
                            results.append(self.event(event_class, event_id, direct, _reco_keys=reco_keys, **params))
                        except AppleEventError as exc:
                            results.append(exc)
                else:
                    results.extend(queued)
        return results

    def _send_queued(self, requests, *, reco_keys=None):
        results = [None] * len(requests)
        pending = {}

        def receive(event):
            return_id = C.c_int16()
            if _AEGetAttributePtr(event, fourcc('rtid'), fourcc('shor'), None,
                                  C.byref(return_id), C.sizeof(return_id), None):
                return
            slot = pending.pop(return_id.value, None)
            if slot is None:
                return
            index, deadline = slot
            event_class, event_id = requests[index][:2]
            if monotonic() >= deadline:
                results[index] = make_apple_event_error(-1712, '', event_class, event_id)
                return
            desc = _AEDesc()
            try:
                status = _AEDuplicateDesc(event, C.byref(desc))
                if status:
                    raise make_apple_event_error(status, '', event_class, event_id)
                # initWithAEDescNoCopy takes ownership of the handle, not the struct.
                ptr = send(send(D, 'alloc'), 'initWithAEDescNoCopy:', C.byref(desc), argtypes=(C.c_void_p,))
                if not ptr:
                    raise make_apple_event_error(-1, 'Could not wrap queued Apple Event reply', event_class, event_id)
                desc = _AEDesc()
                try:
                    results[index] = self._reply_value(AEDescriptor(ptr), event_class, event_id, reco_keys=reco_keys)
                finally:
                    send(ptr, 'release', restype=None)
            except AppleEventError as exc:
                results[index] = exc
            finally:
                if desc.data_handle:
                    _AEDisposeDesc(C.byref(desc))

        with _queued_replies(receive, _QUEUE_LIMIT) as port:
            if port is None:
                return None
            timeout = self.timeout if self.timeout > 0 else 60.0
            ticks = min(2**31 - 1, max(1, int(timeout * 60)))
            for index, (event_class, event_id, direct, params) in enumerate(requests):
                return_id = next(_RETURN_IDS) % 32767 + 1
                event = self._make_event(event_class, event_id, direct, params, return_id)
                desc = send(event.ptr, 'aeDesc')
                status = _AEPutAttributePtr(desc, fourcc('repp'), fourcc('port'), C.byref(port), C.sizeof(port))
                deadline = monotonic() + timeout
                if not status:
                    status = _AESendMessage(desc, None, 0x22, ticks)  # kAEQueueReply | kAECanInteract
                if status:
                    results[index] = make_apple_event_error(status, '', event_class, event_id)
                else:
                    pending[return_id] = (index, deadline)
            while pending:
                now = monotonic()
                for return_id, (index, deadline) in list(pending.items()):
                    if deadline <= now:
                        results[index] = make_apple_event_error(-1712, '', *requests[index][:2])
                        del pending[return_id]
                if pending:
                    remaining = min(deadline for _, deadline in pending.values()) - monotonic()
                    if remaining > 0:
                        _run_queued_replies(remaining)
        return results
    def send_event(self,event):
        if self.sender is not None: return self.sender(event,self.timeout)
        error=C.c_void_p()
        p=send(event.ptr,'sendEventWithOptions:timeout:error:',0x23,self.timeout,C.byref(error),argtypes=(C.c_ulong,C.c_double,C.c_void_p))
        if not p:
            code=send(error.value,'code',restype=C.c_long) if error.value else -1
            message=pystr(send(error.value,'localizedDescription')) if error.value else 'Apple Event send failed without NSError'
            raise make_apple_event_error(code,message)
        return AEDescriptor(p)
    def get(self,spec): return self.event('core','getd',spec)
    def set(self,spec,value): return self.event('core','setd',spec, data=value)
    def count(self,container,want=None):
        params = {} if want is None else {'kocl': typecode(want)}
        return self.event('core','cnte',container, **params)
