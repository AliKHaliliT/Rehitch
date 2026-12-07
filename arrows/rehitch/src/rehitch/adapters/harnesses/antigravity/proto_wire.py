from dataclasses import dataclass

from rehitch.domain.exceptions import CorruptSessionError

WIRE_VARINT = 0
WIRE_64BIT = 1
WIRE_BYTES = 2
WIRE_START_GROUP = 3
WIRE_END_GROUP = 4
WIRE_32BIT = 5

MAX_PROTO_FIELDS = 100_000
MAX_PROTO_VALUE_BYTES = 67_108_864


@dataclass(frozen=True, slots=True)
class ProtoField:

    """

    One decoded protobuf wire field carrying its tag number, wire type, and raw value.

    """

    field_number: int
    wire_type: int
    value: int | bytes


def encode_varint(value: int) -> bytes:

    """

    Encode a non-negative integer as a canonical unsigned base-128 protobuf varint.


    Parameters
    ----------
    value : int
        Non-negative integer value to encode.


    Returns
    -------
    encoded : bytes
        Varint-encoded byte sequence.


    Raises
    ------
    ValueError
        When `value` is negative.

    """

    if value < 0:
        raise ValueError(f"Protobuf varint requires a non-negative integer, got {value}")
    chunks = bytearray()
    remaining = value
    while True:
        byte = remaining & 0x7F
        remaining >>= 7
        if remaining:
            chunks.append(byte | 0x80)
        else:
            chunks.append(byte)
            return bytes(chunks)


def decode_varint(data: bytes, offset: int) -> tuple[int, int]:

    """

    Decode one unsigned base-128 protobuf varint starting at `offset`.


    Parameters
    ----------
    data : bytes
        Raw protobuf byte buffer.
    offset : int
        Starting byte index within `data`.


    Returns
    -------
    decoded : tuple[int, int]
        Decoded integer value paired with the next unread byte index.


    Raises
    ------
    CorruptSessionError
        When the varint is truncated or exceeds 10 continuation bytes.

    """

    result = 0
    shift = 0
    pos = offset
    for _ in range(10):
        if pos >= len(data):
            raise CorruptSessionError("Antigravity protobuf varint is truncated.")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
    raise CorruptSessionError("Antigravity protobuf varint exceeds 64-bit encoding bounds.")


def field_varint(field_number: int, value: int) -> bytes:

    """

    Encode a wire-type `0` varint field.


    Parameters
    ----------
    field_number : int
        Positive protobuf field tag number.
    value : int
        Non-negative integer value to encode.


    Returns
    -------
    encoded : bytes
        Encoded tag plus varint value.


    Raises
    ------
    None.

    """

    return encode_varint((field_number << 3) | WIRE_VARINT) + encode_varint(value)


def field_bytes(field_number: int, payload: bytes) -> bytes:

    """

    Encode a wire-type `2` length-delimited byte or submessage field.


    Parameters
    ----------
    field_number : int
        Positive protobuf field tag number.
    payload : bytes
        Raw byte slice to length-prefix and emit.


    Returns
    -------
    encoded : bytes
        Encoded tag, byte length, and payload bytes.


    Raises
    ------
    None.

    """

    return encode_varint((field_number << 3) | WIRE_BYTES) + encode_varint(len(payload)) + payload


def field_text(field_number: int, text: str) -> bytes:

    """

    Encode a wire-type `2` length-delimited UTF-8 string field.


    Parameters
    ----------
    field_number : int
        Positive protobuf field tag number.
    text : str
        Unicode string serialized as UTF-8 bytes.


    Returns
    -------
    encoded : bytes
        Length-delimited UTF-8 protobuf field bytes.


    Raises
    ------
    None.

    """

    return field_bytes(field_number, text.encode("utf-8"))


def _read_single_field(data: bytes, offset: int) -> tuple[ProtoField, int]:
    tag, pos = decode_varint(data, offset)
    field_number = tag >> 3
    wire_type = tag & 0x07
    if field_number <= 0:
        raise CorruptSessionError("Antigravity protobuf tag has non-positive field number.")
    if wire_type == WIRE_VARINT:
        val, next_pos = decode_varint(data, pos)
        return ProtoField(field_number, wire_type, val), next_pos
    if wire_type == WIRE_64BIT:
        if pos + 8 > len(data):
            raise CorruptSessionError("Antigravity protobuf 64-bit field is truncated.")
        return ProtoField(field_number, wire_type, data[pos : pos + 8]), pos + 8
    if wire_type == WIRE_32BIT:
        if pos + 4 > len(data):
            raise CorruptSessionError("Antigravity protobuf 32-bit field is truncated.")
        return ProtoField(field_number, wire_type, data[pos : pos + 4]), pos + 4
    if wire_type == WIRE_BYTES:
        length, body_pos = decode_varint(data, pos)
        if length > MAX_PROTO_VALUE_BYTES or body_pos + length > len(data):
            raise CorruptSessionError("Antigravity protobuf length-delimited field out of bounds.")
        return ProtoField(field_number, wire_type, data[body_pos : body_pos + length]), body_pos + length
    if wire_type in {WIRE_START_GROUP, WIRE_END_GROUP}:
        raise CorruptSessionError("Antigravity protobuf deprecated group wire types are rejected.")
    raise CorruptSessionError(f"Unsupported Antigravity protobuf wire type: {wire_type}")


def decode_fields(data: bytes, max_fields: int = MAX_PROTO_FIELDS) -> tuple[ProtoField, ...]:

    """

    Decode all top-level fields from a bounded protobuf binary message.


    Parameters
    ----------
    data : bytes
        Raw protobuf wire bytes to inspect.
    max_fields : int
        Safety ceiling bounding decoded fields per message.


    Returns
    -------
    fields : tuple[ProtoField, ...]
        Ordered sequence of decoded wire fields.


    Raises
    ------
    CorruptSessionError
        When the wire payload is truncated, malformed, or exceeds safety limits.

    """

    if len(data) > MAX_PROTO_VALUE_BYTES:
        raise CorruptSessionError("Antigravity protobuf payload exceeds maximum byte limit.")
    fields: list[ProtoField] = []
    pos = 0
    while pos < len(data):
        if len(fields) >= max_fields:
            raise CorruptSessionError("Antigravity protobuf field count exceeds safety limit.")
        field, pos = _read_single_field(data, pos)
        fields.append(field)
    return tuple(fields)


def first_varint(fields: tuple[ProtoField, ...], field_number: int) -> int | None:

    """

    Return the first integer value decoded for `field_number`, if present.


    Parameters
    ----------
    fields : tuple[ProtoField, ...]
        Decoded protobuf field sequence.
    field_number : int
        Target protobuf field tag number.


    Returns
    -------
    value : int | None
        First decoded varint value, or `None` if absent.


    Raises
    ------
    None.

    """

    for field in fields:
        if field.field_number == field_number and field.wire_type == WIRE_VARINT and isinstance(field.value, int):
            return field.value
    return None


def all_bytes(fields: tuple[ProtoField, ...], field_number: int) -> list[bytes]:

    """

    Collect all length-delimited byte payloads matching `field_number`.


    Parameters
    ----------
    fields : tuple[ProtoField, ...]
        Decoded protobuf field sequence.
    field_number : int
        Target protobuf field tag number.


    Returns
    -------
    values : list[bytes]
        Ordered byte slices carried in `field_number`.


    Raises
    ------
    None.

    """

    return [
        field.value
        for field in fields
        if field.field_number == field_number and field.wire_type == WIRE_BYTES and isinstance(field.value, bytes)
    ]


def first_bytes(fields: tuple[ProtoField, ...], field_number: int) -> bytes | None:

    """

    Return the first byte payload matching `field_number`, if any.


    Parameters
    ----------
    fields : tuple[ProtoField, ...]
        Decoded protobuf field sequence.
    field_number : int
        Target protobuf field tag number.


    Returns
    -------
    value : bytes | None
        First decoded byte slice, or `None` when absent.


    Raises
    ------
    None.

    """

    values = all_bytes(fields, field_number)
    return values[0] if values else None


def first_text(fields: tuple[ProtoField, ...], field_number: int) -> str | None:

    """

    Decode the first UTF-8 string value matching `field_number`, or `None` when invalid or absent.


    Parameters
    ----------
    fields : tuple[ProtoField, ...]
        Decoded protobuf field sequence.
    field_number : int
        Target protobuf field tag number.


    Returns
    -------
    text : str | None
        Decoded UTF-8 text if `field_number` holds valid UTF-8 bytes.


    Raises
    ------
    None.

    """

    raw = first_bytes(fields, field_number)
    if raw is None:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
