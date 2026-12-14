"""Read-only macOS PDF and image processing. Native parsing runs in a disposable Python process."""
from __future__ import annotations

import ctypes as C
import json
import math
import os
import stat
import struct
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

MAX_TEXT_PAGES = 100
MAX_PDF_PAGES = 5
MAX_PDF_DIMENSION = 1600
MAX_IMAGE_DIMENSION = 4096
MAX_BYTES = 16 * 1024 * 1024
DEFAULT_BYTES = 8 * 1024 * 1024
_TIMEOUT = 15


class ImagingError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _mime(data: bytes) -> str | None:
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'image/webp'
    if data.startswith((b'II*\0', b'MM\0*', b'II+\0', b'MM\0+')):
        return 'image/tiff'
    return None


def _run(operation, args, count, max_bytes, max_dimension, data=None):
    if sys.platform != 'darwin':
        raise ImagingError('unsupported_platform', 'Image processing requires macOS')
    with TemporaryDirectory(prefix='pydt4-imaging-') as directory:
        command = [sys.executable, '-I', str(Path(__file__).resolve()), operation, directory,
                   str(max_bytes), str(max_dimension), *map(str, args)]
        try:
            proc = subprocess.run(command, input=data, stdin=subprocess.DEVNULL if data is None else None,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise ImagingError('timeout', 'Document processing exceeded 15 seconds') from exc
        if operation in ('outline', 'text'):
            if proc.returncode == 2:
                raise ImagingError('content_limit', 'PDF content exceeds the output budget')
            if proc.returncode not in (0, 3):
                raise ImagingError('invalid_target', 'PDF is locked, invalid or unreadable')
            if not proc.returncode:
                with (Path(directory) / 'result.json').open('rb') as result:
                    raw = result.read(max_bytes + 1)
                if len(raw) > max_bytes:
                    raise ImagingError('content_limit', 'PDF content exceeds the output budget')
                return json.loads(raw)
        if proc.returncode == 2:
            raise ImagingError('visual_limit', 'Image data exceeds max_bytes or max_dimension')
        if proc.returncode == 3:
            raise ImagingError('invalid_target', 'The requested PDF page does not exist')
        if proc.returncode != 0:
            raise ImagingError('invalid_visual', 'Could not decode the image or render the PDF')
        images = []
        remaining = max_bytes
        for i in range(count):
            with (Path(directory) / str(i)).open('rb') as image:
                raw = image.read(remaining + 1)
            remaining -= len(raw)
            if remaining < 0:
                raise ImagingError('visual_limit', 'Image data exceeds max_bytes')
            mime = _mime(raw)
            if mime is None or mime == 'image/tiff':
                raise ImagingError('invalid_visual', 'Image processing returned an unsupported format')
            images.append((raw, mime))
        return tuple(images)


def record_image(value, *, max_bytes: int, max_dimension: int) -> tuple[tuple[bytes, str], ...]:
    from pydt4.aevent import AEDescriptor, EnumValue, fourcc

    if value is None or value == EnumValue('msng'):
        return ()
    if isinstance(value, AEDescriptor):
        value = None if value.type == fourcc('msng') else value.data
    if isinstance(value, str):
        if not value:
            return ()
        if any(c in value for c in '\r\n\0') or not (path := Path(value)).is_absolute():
            raise ImagingError('invalid_visual', 'Record does not contain a supported image format')
        try:
            if not stat.S_ISREG(path.stat().st_mode):
                raise ImagingError('invalid_visual', 'Record does not contain a supported image format')
            with path.open('rb') as handle:
                value = handle.read(max_bytes + 1)
        except OSError as exc:
            raise ImagingError('invalid_visual', 'Could not read stored image file') from exc
    if value is None or value == b'':
        return ()
    if not isinstance(value, bytes) or _mime(value) is None:
        raise ImagingError('invalid_visual', 'Record does not contain a supported image format')
    if len(value) > max_bytes:
        raise ImagingError('visual_limit', 'Image data exceeds max_bytes')
    return _run('image', (), 1, max_bytes, max_dimension, value)


def _pdf_path(path):
    try:
        if isinstance(path, (str, Path)) and Path(path).is_absolute() and stat.S_ISREG(Path(path).stat().st_mode):
            return path
    except (OSError, ValueError):
        pass
    raise ImagingError('invalid_target', 'The record has no readable regular local PDF file')


def pdf_content(path, pages=None):
    if pages is None:
        return _run('outline', (_pdf_path(path),), 0, DEFAULT_BYTES, 0)
    if not 1 <= len(pages) <= MAX_TEXT_PAGES or min(pages) < 1:
        raise ImagingError('invalid_target', 'Invalid PDF page selection')
    return _run('text', (_pdf_path(path), *pages), 0, DEFAULT_BYTES, 0)


def render_pdf(path, pages: list[int], *, max_bytes: int, max_dimension: int) -> tuple[tuple[bytes, str], ...]:
    path = _pdf_path(path)
    if not 1 <= len(pages) <= MAX_PDF_PAGES or min(pages) < 1 or not 1 <= max_dimension <= MAX_PDF_DIMENSION:
        raise ImagingError('invalid_target', 'Request one to five 1-based PDF pages at no more than 1600 px')
    return _run('pdf', (path, *pages), len(pages), max_bytes, max_dimension)


# Both supported macOS architectures are LP64 (CGFloat is double, CFIndex is long).
class _Rect(C.Structure):
    _fields_ = [(key, C.c_double) for key in ('x', 'y', 'width', 'height')]


class _Transform(C.Structure):
    _fields_ = [(key, C.c_double) for key in ('a', 'b', 'c', 'd', 'tx', 'ty')]


def _framework(name, signatures):
    lib = C.CDLL(f'/System/Library/Frameworks/{name}.framework/{name}')
    for symbol, (restype, *argtypes) in signatures.items():
        func = getattr(lib, symbol)
        func.argtypes, func.restype = argtypes, restype
    return lib


class _Limit(Exception):
    pass


class _PageMissing(Exception):
    pass


class _MacImaging:
    def __init__(self):
        ptr, size, idx, dbl, flag = C.c_void_p, C.c_size_t, C.c_long, C.c_double, C.c_bool
        boolean = C.c_ubyte  # CoreFoundation Boolean, distinct from C bool.
        self.cf = _framework('CoreFoundation', dict(
            CFRelease=(None, ptr), CFURLCreateFromFileSystemRepresentation=(ptr, ptr, C.c_char_p, idx, boolean),
            CFDataCreate=(ptr, ptr, C.c_char_p, idx), CFDataCreateMutable=(ptr, ptr, idx),
            CFDataGetLength=(idx, ptr), CFDataGetBytePtr=(ptr, ptr),
            CFDictionaryGetValue=(ptr, ptr, ptr), CFNumberGetValue=(boolean, ptr, idx, ptr),
            CFStringCreateWithCString=(ptr, ptr, C.c_char_p, C.c_uint32),
        ))
        self.cg = _framework('CoreGraphics', dict(
            CGPDFDocumentCreateWithURL=(ptr, ptr), CGPDFDocumentGetNumberOfPages=(size, ptr),
            CGPDFDocumentGetPage=(ptr, ptr, size), CGPDFPageGetBoxRect=(_Rect, ptr, C.c_int),
            CGPDFPageGetRotationAngle=(C.c_int32, ptr),
            CGPDFPageGetDrawingTransform=(_Transform, ptr, C.c_int, _Rect, C.c_int, flag),
            CGColorSpaceCreateDeviceRGB=(ptr,), CGBitmapContextCreate=(ptr, ptr, size, size, size, size, ptr, C.c_uint32),
            CGContextSetRGBFillColor=(None, ptr, dbl, dbl, dbl, dbl), CGContextFillRect=(None, ptr, _Rect),
            CGContextConcatCTM=(None, ptr, _Transform), CGContextDrawPDFPage=(None, ptr, ptr),
            CGBitmapContextCreateImage=(ptr, ptr), CGImageGetWidth=(size, ptr), CGImageGetHeight=(size, ptr),
        ))
        self.io = _framework('ImageIO', dict(
            CGImageSourceCreateWithData=(ptr, ptr, ptr), CGImageSourceGetCount=(size, ptr),
            CGImageSourceCopyPropertiesAtIndex=(ptr, ptr, size, ptr),
            CGImageSourceCreateImageAtIndex=(ptr, ptr, size, ptr), CGImageDestinationCreateWithData=(ptr, ptr, ptr, size, ptr),
            CGImageDestinationAddImage=(None, ptr, ptr, ptr), CGImageDestinationFinalize=(flag, ptr),
        ))

    @contextmanager
    def own(self, ref):
        if not ref:
            raise ValueError('Native imaging call returned no object')
        try:
            yield ref
        finally:
            self.cf.CFRelease(ref)

    def png(self, image, max_bytes):
        cf, io = self.cf, self.io
        # kCFStringEncodingUTF8, public.png, one image.
        with self.own(cf.CFDataCreateMutable(None, 0)) as data, \
                self.own(cf.CFStringCreateWithCString(None, b'public.png', 0x08000100)) as kind, \
                self.own(io.CGImageDestinationCreateWithData(data, kind, 1, None)) as dest:
            io.CGImageDestinationAddImage(dest, image, None)
            if not io.CGImageDestinationFinalize(dest):
                raise ValueError('PNG encoding failed')
            count = cf.CFDataGetLength(data)
            if count > max_bytes:
                raise _Limit
            return C.string_at(cf.CFDataGetBytePtr(data), count)

    def image(self, raw, max_bytes, limit):
        cf, io = self.cf, self.io
        mime = _mime(raw)
        # Animated GIF and extended WebP can have a canvas larger than their frames.
        if mime == 'image/gif' and max(struct.unpack_from('<HH', raw, 6)) > limit:
            raise _Limit
        if mime == 'image/webp' and raw[12:16] == b'VP8X' and len(raw) >= 30:
            if max(int.from_bytes(raw[i:i + 3], 'little') + 1 for i in (24, 27)) > limit:
                raise _Limit
        with self.own(cf.CFDataCreate(None, raw, len(raw))) as data, \
                self.own(io.CGImageSourceCreateWithData(data, None)) as source:
            frames = io.CGImageSourceGetCount(source)
            if not frames:
                raise ValueError('Image contains no readable frames')
            keys = [C.c_void_p.in_dll(io, 'kCGImagePropertyPixel' + axis) for axis in ('Width', 'Height')]
            for frame in range(1 if mime == 'image/tiff' else frames):
                with self.own(io.CGImageSourceCopyPropertiesAtIndex(source, frame, None)) as props:
                    for key in keys:
                        number, value = cf.CFDictionaryGetValue(props, key), C.c_int64()
                        # kCFNumberSInt64Type
                        if not number or not cf.CFNumberGetValue(number, 4, C.byref(value)) or value.value < 1:
                            raise ValueError('Invalid image dimensions')
                        if value.value > limit:
                            raise _Limit
            if mime == 'image/tiff':
                with self.own(io.CGImageSourceCreateImageAtIndex(source, 0, None)) as image:
                    if max(self.cg.CGImageGetWidth(image), self.cg.CGImageGetHeight(image)) > limit:
                        raise _Limit
                    return self.png(image, max_bytes)
        return raw

    def pdf(self, path, pages, max_bytes, limit):
        cf, cg, crop_box = self.cf, self.cg, 1
        file_path = os.fsencode(path)
        with ExitStack() as stack:
            own = lambda ref: stack.enter_context(self.own(ref))
            url = own(cf.CFURLCreateFromFileSystemRepresentation(None, file_path, len(file_path), False))
            pdf = own(cg.CGPDFDocumentCreateWithURL(url))
            colors = own(cg.CGColorSpaceCreateDeviceRGB())
            count = cg.CGPDFDocumentGetNumberOfPages(pdf)
            if not count:
                raise ValueError('Empty or unreadable PDF')
            if max(pages) > count:
                raise _PageMissing
            for number in pages:
                page = cg.CGPDFDocumentGetPage(pdf, number)  # borrowed from pdf
                if not page:
                    raise _PageMissing
                box = cg.CGPDFPageGetBoxRect(page, crop_box)
                width, height = box.width, box.height
                if not all(math.isfinite(x) and x > 0 for x in (width, height)):
                    raise ValueError('Invalid PDF page dimensions')
                if cg.CGPDFPageGetRotationAngle(page) % 180:
                    width, height = height, width
                span = max(width, height)
                w, h = (max(1, math.ceil((edge / span) * min(span, limit))) for edge in (width, height))
                rect = _Rect(0, 0, w, h)
                # kCGImageAlphaPremultipliedLast, RGBA 8 bits per component.
                with self.own(cg.CGBitmapContextCreate(None, w, h, 8, 4 * w, colors, 1)) as ctx:
                    cg.CGContextSetRGBFillColor(ctx, 1., 1., 1., 1.)
                    cg.CGContextFillRect(ctx, rect)
                    cg.CGContextConcatCTM(ctx, cg.CGPDFPageGetDrawingTransform(page, crop_box, rect, 0, True))
                    cg.CGContextDrawPDFPage(ctx, page)
                    with self.own(cg.CGBitmapContextCreateImage(ctx)) as image:
                        result = self.png(image, max_bytes)
                max_bytes -= len(result)
                yield result


def _extract_pdf(path, pages, budget):
    # This module is invoked as a file under -I. Import only from its own package root.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from pydt4.objc import autorelease_pool, cls, path_to_nsurl, pystr, send

    C.CDLL('/System/Library/Frameworks/PDFKit.framework/PDFKit')
    ptr, size = C.c_void_p, C.c_ulong
    with autorelease_pool():
        doc = send(send(cls('PDFDocument'), 'alloc'), 'initWithURL:', path_to_nsurl(path), argtypes=(ptr,))
        if not doc or send(doc, 'isLocked', restype=C.c_bool):
            raise ValueError('Invalid PDF')
        count = send(doc, 'pageCount', restype=size)
        if not count:
            raise ValueError('Empty PDF')
        rows = []

        def append(row):
            nonlocal budget
            budget -= len(json.dumps(row, ensure_ascii=False).encode())
            if budget < 0:
                raise _Limit
            rows.append(row)

        if pages:
            if any(i < 1 or i > count for i in pages):
                raise _PageMissing
            for i in pages:
                with autorelease_pool():
                    page = send(doc, 'pageAtIndex:', i - 1, argtypes=(size,))
                    if not page:
                        raise _PageMissing
                    append(dict(page=i, text=pystr(send(page, 'string')) or ''))
        else:
            root = send(doc, 'outlineRoot')
            # Traverse iteratively. A non-page bookmark (e.g. an external URL)
            # keeps its label and depth but has no local page or link.
            stack = [(root, 0, 0)] if root else []
            seen = set()
            while stack:
                parent, index, depth = stack.pop()
                if index >= send(parent, 'numberOfChildren', restype=size):
                    continue
                node = send(parent, 'childAtIndex:', index, argtypes=(size,))
                if not node or node in seen or len(seen) >= 50000:
                    raise _Limit
                seen.add(node)
                stack.extend(((parent, index + 1, depth), (node, 0, depth + 1)))
                dest = send(node, 'destination')
                if not dest:
                    action = send(node, 'action')
                    if action and send(action, 'isKindOfClass:', cls('PDFActionGoTo'), restype=C.c_bool, argtypes=(ptr,)):
                        dest = send(action, 'destination')
                page = send(dest, 'page') if dest else None
                idx = send(doc, 'indexForPage:', page, restype=size, argtypes=(ptr,)) if page else count
                append(dict(title=pystr(send(node, 'label')) or '', depth=depth, page=idx + 1 if idx < count else None))
        return dict(page_count=count, items=rows)


def _worker(operation, directory, budget, dimension, *args):
    max_bytes, limit = int(budget), int(dimension)
    try:
        if operation in ('outline', 'text'):
            result = _extract_pdf(args[0], list(map(int, args[1:])), max_bytes)
            raw = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()
            if len(raw) > max_bytes:
                raise _Limit
            (Path(directory) / 'result.json').write_bytes(raw)
            return 0
        api = _MacImaging()
        if operation == 'pdf':
            results = api.pdf(args[0], list(map(int, args[1:])), max_bytes, limit)
        else:
            raw = sys.stdin.buffer.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise _Limit
            results = (api.image(raw, max_bytes, limit),)
        for i, raw in enumerate(results):
            (Path(directory) / str(i)).write_bytes(raw)
    except _Limit:
        return 2
    except _PageMissing:
        return 3
    return 0


if __name__ == '__main__':
    raise SystemExit(_worker(*sys.argv[1:]))
