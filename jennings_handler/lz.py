"""Overlapping LZ backreferences shared by the memory and streaming decoders."""


def match(history, distance, length):
    """Return the bytes a forward copy would read, including its own output."""
    if not 1 <= distance <= len(history):
        raise ValueError("invalid match distance")
    start = len(history) - distance
    pattern = bytes(history[start : start + length])
    if length <= distance:
        return pattern
    whole, tail = divmod(length, distance)
    return pattern * whole + pattern[:tail]
