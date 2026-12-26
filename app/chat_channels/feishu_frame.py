"""The protobuf envelope of Feishu's long connection (``pbbp2.Frame``).

Two tiny messages, so a hand-written codec instead of a protobuf (or
the vendor SDK) dependency; the unit tests pin it byte for byte against
frames the official ``lark-oapi`` SDK serializes.
"""

from dataclasses import dataclass, field

CONTROL = 0
DATA = 1

_VARINT = 0
_FIXED64 = 1
_BYTES = 2
_FIXED32 = 5


@dataclass
class Frame:
    """One websocket message, either direction."""

    seq_id: int = 0
    log_id: int = 0
    service: int = 0
    method: int = CONTROL
    headers: dict[str, str] = field(default_factory=dict)
    payload_encoding: str = ''
    payload_type: str = ''
    payload: bytes = b''
    log_id_new: str = ''


def _varint(value: int) -> bytes:
    value &= (1 << 64) - 1
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        if pos >= len(data) or shift > 63:
            raise ValueError('truncated frame')
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7


def _field(number: int, value: int | bytes) -> bytes:
    if isinstance(value, int):
        return _varint(number << 3 | _VARINT) + _varint(value)
    return _varint(number << 3 | _BYTES) + _varint(len(value)) + value


def _fields(data: bytes):
    """``(field number, int | bytes)`` of every field in a message."""
    pos = 0
    while pos < len(data):
        tag, pos = _read_varint(data, pos)
        number, wire = tag >> 3, tag & 7
        if wire == _VARINT:
            value, pos = _read_varint(data, pos)
        else:
            if wire == _BYTES:
                size, pos = _read_varint(data, pos)
            elif wire == _FIXED64:
                size = 8
            elif wire == _FIXED32:
                size = 4
            else:
                raise ValueError(f'unsupported wire type {wire}')
            value, pos = data[pos : pos + size], pos + size
            if len(value) != size:
                raise ValueError('truncated frame')
        yield number, value


def encode(frame: Frame) -> bytes:
    # Fields 1-4 are `required`: written even when zero.
    out = bytearray()
    out += _field(1, frame.seq_id)
    out += _field(2, frame.log_id)
    out += _field(3, frame.service)
    out += _field(4, frame.method)
    for key, value in frame.headers.items():
        out += _field(5, _field(1, key.encode()) + _field(2, value.encode()))
    for number, text in ((6, frame.payload_encoding), (7, frame.payload_type)):
        if text:
            out += _field(number, text.encode())
    if frame.payload:
        out += _field(8, frame.payload)
    if frame.log_id_new:
        out += _field(9, frame.log_id_new.encode())
    return bytes(out)


def decode(data: bytes) -> Frame:
    frame = Frame()
    for number, value in _fields(data):
        if number == 1:
            frame.seq_id = value
        elif number == 2:
            frame.log_id = value
        elif number == 3:
            frame.service = value
        elif number == 4:
            frame.method = value
        elif number == 5:
            header = dict(_fields(value))
            frame.headers[header.get(1, b'').decode()] = header.get(
                2, b''
            ).decode()
        elif number == 6:
            frame.payload_encoding = value.decode()
        elif number == 7:
            frame.payload_type = value.decode()
        elif number == 8:
            frame.payload = value
        elif number == 9:
            frame.log_id_new = value.decode()
    return frame
