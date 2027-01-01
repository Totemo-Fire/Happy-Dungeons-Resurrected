"""Online play: every CPU calculates the same dungeon.

In a quest the consoles exchange only the buttons. Each one calculates the whole dungeon itself, and after every step the game compares the sum of the players' places
(Lockstep_StateSum 0x178140); who differs in a single bit is out of the quest. The game calculates with vrsqrtps, vrsqrtss and vrcpps (1 / square root, 1 / x), which only promise
an estimate: its last digits are another number on a CPU of another maker. On consoles of one kind nobody notices.
Here each of these instructions that the game can reach becomes a square root and a division, which are exactly rounded, so the same on every CPU. What the game makes of the estimate stays.

approximate_instructions.txt names the places: address, how many such instructions stand there, the shipped bytes (with the instruction behind them, where the jump needs its room), and where in
these bytes an address counted from the instruction lies (- = none). At each place a jump leads to code in functions that the game never uses; the instruction behind is carried along.
Registers, flags and the 128 bytes below the stack pointer stay as they were. Only AVX, as on a PS4."""
import os
import struct

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "approximate_instructions.txt")
# functions that nothing in the game reaches; no other patch uses these places
ROOMS = ((0x16612C0, 0x1666380), (0x17C74B0, 0x17CC680), (0x8F86E0, 0x8FC1C0), (0x1838700, 0x183B450))
PIECE = 4096                     # longest patch line
SPARE = 0xA0                     # the 128 bytes below the stack pointer that a function may use without a word, and 32 of ours
SQRT, RSQRT, RCP = 0x51, 0x52, 0x53


def places():
    """[(address, how many, shipped bytes, where the distance lies or None)]"""
    with open(TABLE, encoding="utf-8") as f:
        rows = [r.split() for r in f if r.strip() and r[0] != "#"]
    return [(int(a, 16), int(n), bytes.fromhex(b), None if d == "-" else int(d)) for a, n, b, d in rows]


def size_of(code):
    """the length of one vrsqrtps, vrsqrtss or vrcpps (no number behind it)"""
    at = 3 if code[0] == 0xC5 else 4
    mod, rm = code[at] >> 6, code[at] & 7
    size = at + 1
    if mod != 3 and rm == 4:
        size += 1
        if mod == 0 and code[at + 1] & 7 == 5:
            size += 4
    return size + (4 if mod == 2 or mod == 0 and rm == 5 else 1 if mod == 1 else 0)


def exact(code, was, at, one):
    """the same result register with the exactly rounded value; code: one instruction, was: its address, at: where the new code lies, one: where eight times 1.0 lies"""
    long = code[0] == 0xC4
    assert code[0] in (0xC4, 0xC5) and (not long or code[1] & 31 == 1)
    op, second, modrm = (code[3], code[2], code[4]) if long else (code[2], code[1], code[3])
    reg = (modrm >> 3 & 7) | (0 if code[1] & 0x80 else 8)
    wide, single = second >> 2 & 1, second & 3 == 2
    assert op in (RSQRT, RCP) and second & 3 in (0, 2), "another kind of instruction"

    def vex(what, v, kind=None):
        return bytes([0xC5, (0 if reg > 7 else 0x80) | (~v & 15) << 3 | wide << 2 | (second & 3 if kind is None else kind), what])
    stack, rip = bytes([(reg & 7) << 3 | 4, 0x24]), bytes([(reg & 7) << 3 | 5])
    lower = b"\x48\x8D\xA4\x24"                                     # lea rsp, [rsp + ...]: the flags stay
    if op == RSQRT:
        k = 3 if long else 2
        out, value = code[:k] + bytes([SQRT]) + code[k + 1:], reg           # the same instruction, as a square root
        if modrm & 0xC7 == 5:                                       # its number lies at a distance from the instruction
            out = out[:-4] + struct.pack("<i", struct.unpack("<i", code[-4:])[0] + was - at)
    else:
        assert not single and modrm >> 6 == 3, "another kind of instruction"
        out, value = b"", (modrm & 7) | (8 if long and not code[1] & 0x20 else 0)
    out += lower + struct.pack("<i", -SPARE)
    out += bytes([0xC5, (0 if value > 7 else 0x80) | 15 << 3 | wide << 2 | second & 3, 0x11, (value & 7) << 3 | 4, 0x24])            # vmovups / vmovss [rsp], value
    if single:                                                      # the three upper numbers stay as the square root left them
        out += bytes([0xC4, (0 if reg > 7 else 0x80) | 0x63, (~reg & 15) << 3 | 1, 0x0C]) + rip         # vblendps reg, reg, [one], 1
        out += struct.pack("<i", one - (at + len(out) + 5)) + b"\x01"
    else:
        out += vex(0x28, 0) + rip                                   # vmovaps reg, [one]
        out += struct.pack("<i", one - (at + len(out) + 4))
    out += vex(0x5E, reg) + stack                                   # vdivps / vdivss reg, reg, [rsp]
    return out + lower + struct.pack("<i", SPARE)


def patch(text):
    """([(address, code)] of the new code, [(address, shipped, new)] of the places)"""
    rooms, pieces, jumps = iter(ROOMS), [], []
    at = end = one = 0
    for va, many, old, distance in places():
        assert text[va:va + len(old)] == old, "unexpected bytes at %#x" % va
        for _ in range(2):
            code, k = b"", 0
            for _ in range(many):
                n = size_of(old[k:])
                code += exact(old[k:k + n], va + k, at + len(code), one)
                k += n
            tail = bytearray(old[k:])                               # the instruction behind
            if distance is not None:
                value = struct.unpack_from("<i", tail, distance - k)[0]
                struct.pack_into("<i", tail, distance - k, value + va + k - (at + len(code)))
            code += bytes(tail)
            code += b"\xE9" + struct.pack("<i", va + len(old) - (at + len(code) + 5))
            if at + len(code) <= end:
                break
            one, end = next(rooms)                                  # the next room begins with the ones
            pieces.append([one, struct.pack("<8f", *[1.0] * 8)])
            at = one + 32
        else:
            raise AssertionError("a room is too small")
        if len(pieces[-1][1]) + len(code) > PIECE:
            pieces.append([at, b""])
        pieces[-1][1] += code
        jumps.append((va, old, b"\xE9" + struct.pack("<i", at - (va + 5)) + b"\x90" * (len(old) - 5)))
        at += len(code)
    return pieces, jumps


def lines(line, site, text):
    pieces, jumps = patch(text)
    for at, code in pieces:
        line("core", at, bytes(code), "online play: the same numbers on every CPU, same_on_every_cpu.py (code cave)")
    for at, old, new in jumps:
        site("core", at, old, new, "the same number on every CPU")
