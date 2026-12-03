"""Pure-Python ISO/IEC 18004 QR code encoder (Versions 1-10, Level L, Byte mode)."""

from __future__ import annotations

import io
from typing import Iterable

from PIL import Image

# (data_codewords, ec_codewords_per_block, group1_blocks, group1_data, group2_blocks, group2_data)
_VERSION_SPEC_L: dict[int, tuple[int, int, int, int, int, int]] = {
    1: (19, 7, 1, 19, 0, 0),
    2: (34, 10, 1, 34, 0, 0),
    3: (55, 15, 1, 55, 0, 0),
    4: (80, 20, 1, 80, 0, 0),
    5: (108, 26, 1, 108, 0, 0),
    6: (136, 18, 2, 68, 0, 0),
    7: (156, 20, 2, 78, 0, 0),
    8: (194, 24, 2, 97, 0, 0),
    9: (232, 30, 2, 116, 0, 0),
    10: (274, 18, 2, 68, 2, 69),
}

_ALIGNMENT_POSITIONS: dict[int, list[int]] = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}

# GF(256) with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        next_poly = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coef in enumerate(poly):
            next_poly[j] ^= coef
            next_poly[j + 1] ^= _gf_mul(coef, factor)
        poly = next_poly
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    buf = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data) :]


def _choose_version(byte_len: int) -> int:
    for v in range(1, 11):
        cap_bytes = _VERSION_SPEC_L[v][0]
        count_bits = 8 if v <= 9 else 16
        header_bits = 4 + count_bits
        # Minimum overhead: header_bits + 4-bit terminator (or byte-aligned)
        max_payload_bytes = (cap_bytes * 8 - header_bits) // 8
        if byte_len <= max_payload_bytes:
            return v
    raise ValueError(f"QR payload too long ({byte_len} bytes; max supported ~271 bytes)")


def _encode_codewords(payload: bytes, version: int) -> list[int]:
    total_data_cw, ec_cw_per_block, g1_blocks, g1_data, g2_blocks, g2_data = _VERSION_SPEC_L[version]
    count_bits = 8 if version <= 9 else 16

    bits: list[int] = []

    def push_bits(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)  # Byte mode
    push_bits(len(payload), count_bits)
    for b in payload:
        push_bits(b, 8)

    cap_bits = total_data_cw * 8
    term_len = min(4, cap_bits - len(bits))
    push_bits(0, term_len)

    while len(bits) % 8 != 0:
        bits.append(0)

    pad_bytes = [0xEC, 0x11]
    pad_idx = 0
    while len(bits) < cap_bits:
        push_bits(pad_bytes[pad_idx % 2], 8)
        pad_idx += 1

    data_cws = [
        int("".join(str(b) for b in bits[i : i + 8]), 2)
        for i in range(0, len(bits), 8)
    ]

    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    offset = 0
    for count, size in ((g1_blocks, g1_data), (g2_blocks, g2_data)):
        for _ in range(count):
            blk = data_cws[offset : offset + size]
            offset += size
            data_blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, ec_cw_per_block))

    interleaved: list[int] = []
    max_data = max(len(b) for b in data_blocks)
    for i in range(max_data):
        for blk in data_blocks:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_cw_per_block):
        for blk in ec_blocks:
            interleaved.append(blk[i])
    return interleaved


def _format_bits(mask_id: int) -> int:
    # EC Level L = 01
    data = (0b01 << 3) | mask_id
    rem = data << 10
    poly = 0x537
    for i in range(4, -1, -1):
        if rem & (1 << (i + 10)):
            rem ^= poly << i
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version << 12
    poly = 0x1F25
    for i in range(5, -1, -1):
        if rem & (1 << (i + 12)):
            rem ^= poly << i
    return (version << 12) | rem


def _build_base_matrix(version: int) -> tuple[list[list[int]], list[list[bool]]]:
    size = 17 + 4 * version
    mat = [[0] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            mat[r][c] = val
            func[r][c] = True

    # Finder patterns + separators
    for fr, fc in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = fr + dr, fc + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                if not in_outer:
                    set_func(r, c, 0)
                else:
                    dark = (
                        dr in (0, 6)
                        or dc in (0, 6)
                        or (2 <= dr <= 4 and 2 <= dc <= 4)
                    )
                    set_func(r, c, 1 if dark else 0)

    # Alignment patterns
    centers = _ALIGNMENT_POSITIONS[version]
    for cr in centers:
        for cc in centers:
            if func[cr][cc]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_func(cr + dr, cc + dc, 1 if dark else 0)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not func[6][i]:
            set_func(6, i, val)
        if not func[i][6]:
            set_func(i, 6, val)

    # Dark module
    set_func(4 * version + 9, 8, 1)

    # Reserve format info cells
    for i in range(9):
        if i != 6:
            set_func(8, i, 0)
            set_func(i, 8, 0)
    for i in range(8):
        set_func(8, size - 1 - i, 0)
        if i < 7:
            set_func(size - 1 - i, 8, 0)

    # Version info for V >= 7
    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            bit = (vbits >> i) & 1
            a = size - 11 + (i % 3)
            b = i // 3
            set_func(a, b, bit)
            set_func(b, a, bit)

    return mat, func


def _place_data(
    mat: list[list[int]], func: list[list[bool]], codewords: Iterable[int]
) -> None:
    size = len(mat)
    bits: list[int] = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bits.append((cw >> shift) & 1)

    idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    mat[r][c] = bits[idx] if idx < len(bits) else 0
                    idx += 1
        upward = not upward
        col -= 2


def _apply_mask_and_format(
    base: list[list[int]], func: list[list[bool]], mask_id: int
) -> list[list[int]]:
    size = len(base)
    out = [row[:] for row in base]
    for r in range(size):
        for c in range(size):
            if func[r][c]:
                continue
            if mask_id == 0:
                cond = (r + c) % 2 == 0
            elif mask_id == 1:
                cond = r % 2 == 0
            elif mask_id == 2:
                cond = c % 3 == 0
            elif mask_id == 3:
                cond = (r + c) % 3 == 0
            elif mask_id == 4:
                cond = (r // 2 + c // 3) % 2 == 0
            elif mask_id == 5:
                cond = ((r * c) % 2 + (r * c) % 3) == 0
            elif mask_id == 6:
                cond = ((r * c) % 2 + (r * c) % 3) % 2 == 0
            else:
                cond = ((r + c) % 2 + (r * c) % 3) % 2 == 0
            if cond:
                out[r][c] ^= 1

    fbits = _format_bits(mask_id)
    for i in range(15):
        bit = (fbits >> i) & 1
        # Vertical (top-left) -> Horizontal (top-left)
        if i < 6:
            out[i][8] = bit
        elif i < 8:
            out[i + 1][8] = bit
        elif i == 8:
            out[8][7] = bit
        else:
            out[8][14 - i] = bit

        # Horizontal (top-right) & Vertical (bottom-left)
        if i < 8:
            out[8][size - 1 - i] = bit
        else:
            out[size - 15 + i][8] = bit

    return out


def _penalty_score(mat: list[list[int]]) -> int:
    size = len(mat)
    score = 0
    # Rule 1: 5+ consecutive same-color modules
    for r in range(size):
        run_color = mat[r][0]
        run_len = 1
        for c in range(1, size):
            if mat[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = mat[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    for c in range(size):
        run_color = mat[0][c]
        run_len = 1
        for r in range(1, size):
            if mat[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = mat[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    # Rule 2: 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = mat[r][c]
            if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                score += 3

    # Rule 4: dark ratio
    dark = sum(sum(row) for row in mat)
    total = size * size
    pct = (dark * 100) // total
    score += (abs(pct - 50) // 5) * 10
    return score


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encode UTF-8 text into a boolean QR matrix (True = dark module)."""
    payload = text.encode("utf-8")
    version = _choose_version(len(payload))
    codewords = _encode_codewords(payload, version)
    base, func = _build_base_matrix(version)
    _place_data(base, func, codewords)

    best_mat = None
    best_score = 10**9
    for mask_id in range(8):
        cand = _apply_mask_and_format(base, func, mask_id)
        sc = _penalty_score(cand)
        if sc < best_score:
            best_score = sc
            best_mat = cand
    assert best_mat is not None
    return [[bool(cell) for cell in row] for row in best_mat]


def render_qr_png_bytes(text: str, box_size: int = 8, border: int = 4) -> bytes:
    """Render UTF-8 text as a crisp PNG QR code image."""
    matrix = encode_qr_matrix(text)
    dim = len(matrix)
    img_size = (dim + border * 2) * box_size
    img = Image.new("RGB", (img_size, img_size), "white")
    pixels = img.load()
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if not dark:
                continue
            x0 = (c + border) * box_size
            y0 = (r + border) * box_size
            for y in range(y0, y0 + box_size):
                for x in range(x0, x0 + box_size):
                    pixels[x, y] = (0, 0, 0)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
