"""Transport framing from OOO0O0 and O0O0O. Payloads stay opaque bytes."""
from struct import pack, unpack_from


def _chain(data, seed, decrypt=False):
    out = bytearray()
    for value in data:
        result = value ^ seed
        out.append(result)
        seed = value if decrypt else result
    return bytes(out)


def _header(value):
    if not 0 <= value <= 65535:
        raise ValueError('16-bit field out of range')
    return pack('<H', value)


def _unframe(frame, offset, length):
    if len(frame) != offset + length:
        raise ValueError('frame size differs from header')
    return _chain(frame[offset:], frame[offset - 2], decrypt=True)


def encode_http_request(payload, key=0, sequence=0):
    header = _header(len(payload) ^ ((key + sequence) & 65535))
    return header + _chain(payload, header[0])


def decode_http_request(frame, key=0, sequence=0):
    if len(frame) < 2:
        raise ValueError('truncated HTTP header')
    size = unpack_from('<H', frame)[0] ^ ((key + sequence) & 65535)
    return _unframe(frame, 2, size)


def encode_http_response(payload, key=0):
    if len(payload) >= 65535:
        raise ValueError('response too long')
    return encode_http_request(payload, key)


def decode_http_response(frame, key=0):
    return decode_http_request(frame, key)


def _rotation(tag, state):
    state = (state * 214013 + 2531011) & 0xffffffff
    return ((state >> 16) + tag[0]) & 15, state


def socket_request_size(header, state=0):
    if len(header) != 6:
        raise ValueError('expected six socket header bytes')
    rotation, state = _rotation(header[:4], state)
    coded = unpack_from('<H', header, 4)[0]
    return ((coded << rotation) | (coded >> (16 - rotation))) & 65535, state


def encode_socket_request(payload, tag, state=0):
    if len(tag) != 4 or len(payload) > 65535:
        raise ValueError('invalid tag or payload length')
    rotation, state = _rotation(tag, state)
    size = len(payload)
    coded = ((size >> rotation) | (size << (16 - rotation))) & 65535
    header = tag + _header(coded)
    return header + _chain(payload, header[4]), state


def decode_socket_request(frame, state=0):
    size, state = socket_request_size(frame[:6], state)
    return frame[:4], _unframe(frame, 6, size), state


def encode_socket_response(payload, tag=b'\x01\x00\x00\x00'):
    if len(tag) != 4:
        raise ValueError('expected four tag bytes')
    header = tag + _header(len(payload) ^ 0xa5a5)
    return header + _chain(payload, header[4])


def decode_socket_response(frame):
    if len(frame) < 6:
        raise ValueError('truncated socket response')
    if frame == bytes(6):
        return frame[:4], b''
    size = unpack_from('<H', frame, 4)[0] ^ 0xa5a5
    return frame[:4], _unframe(frame, 6, size)
