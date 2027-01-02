"""
fstcore - อ่าน / ตรวจเวอร์ชั่น / แปลงเวอร์ชั่น ไฟล์ preset (.fst) และโปรเจกต์ (.flp) ของ FL Studio

โครงสร้างไฟล์ .fst (เหมือน .flp):
    "FLhd" <uint32 len=6> <int16 format> <uint16 n_channels> <uint16 ppq>
    "FLdt" <uint32 len>   <events...>

event แต่ละตัว = 1 byte id + data
    id   0..63   -> data 1 byte
    id  64..127  -> data 2 bytes
    id 128..191  -> data 4 bytes
    id 192..255  -> varint ความยาว + data

event ที่เกี่ยวกับเวอร์ชั่น:
    199 (TEXT+7)   = สตริงเวอร์ชั่น FL ที่บันทึกไฟล์ เช่น "20.8.4.2576\\0" (ASCII เสมอ)
    159 (DWORD+31) = build number (มีตั้งแต่ FL 12.9 / FL 20 ขึ้นไป)

ข้อความ (ชื่อ plugin, ชื่อ preset, path sample ฯลฯ):
    FL < 11.5  -> ANSI (1 byte/ตัวอักษร)
    FL >= 11.5 -> UTF-16LE
"""
from __future__ import annotations

import argparse
import collections
import os
import struct
import sys
from dataclasses import dataclass, field

EV_VERSION = 199
EV_BUILD = 159
EV_DEFAULT_PLUGIN_NAME = 201
EV_PLUGIN_NAME = 203
EV_CHANNEL_NAME_OLD = 192

# event ข้อความที่ FL เปลี่ยน encoding ตามเวอร์ชั่น (ANSI <-> UTF-16LE)
TEXT_EVENTS = {192, 193, 194, 195, 196, 197, 201, 203, 204, 205, 206, 207, 231, 239, 241}

FMT_PROJECT = 0x00
FILE_EXTS = (".fst", ".flp")

FORMAT_NAMES = {
    0x00: "Project",
    0x10: "Score",
    0x18: "Automation",
    0x20: "Channel preset",
    0x30: "Plugin preset",
    0x31: "Generator preset",
    0x32: "Effect preset",
    0x33: "Mixer insert preset",
    0x40: "Patcher preset",
}

UNICODE_SINCE = (11, 5)      # เริ่มใช้ UTF-16 ในข้อความ
BUILD_EVENT_SINCE = (12, 9)  # เริ่มมี event build number

# ตั้งแต่ FL 25.2.3 ไฟล์มี record ใหม่ต่อจาก header:
#   event 172 ขนาด 3 bytes (01 01 00)  ตามด้วย  event 192 "FL Studio <version>" (UTF-16)
# และในไฟล์แบบนี้ event 172 ทุกตัวมีขนาด 3 bytes (.flp ของ FL 26 มี "00 01 00" กลางไฟล์ด้วย)
# FL ที่เก่ากว่าอ่าน 172 เป็น 4 bytes ตามกฎเดิม -> อ่านไฟล์เพี้ยนทั้งไฟล์ -> "invalid data"
EV_NEWFMT = 172
NEWFMT_DATA = b"\x01\x01\x00"
EV_SAVED_BY = 192
NEWFMT_SINCE = (25, 2, 3)

# event 169 = ธงบอกความสามารถของรูปแบบไฟล์ (bitmask) ค่าที่ FL แต่ละรุ่นเขียน
# (ดูจาก preset จริง) FL รุ่นเก่าอาจไม่ยอมรับ bit ที่ตัวเองไม่รู้จัก
EV_FORMAT_FLAGS = 169

NOTE_UPGRADE = "ไม่ต้องแปลงขึ้น"
FORMAT_FLAGS = [((25, 2, 99), 0x0F), ((25, 1), 0x07), ((24, 2), 0x05), ((24, 1, 2, 4400), 0x01)]

# ขนาด record ที่ FL แต่ละรุ่นเขียน (ดูจากไฟล์จริง ~10,000 ไฟล์)
# FL อ่าน record เหล่านี้ตามขนาดของ "เวอร์ชั่นที่เขียนในไฟล์" ถ้าเปลี่ยนเลขเวอร์ชั่นลงแต่ไม่ย่อ record
# FL รุ่นเก่าจะอ่านเพี้ยน -> "An error occurred while reading the FLP file"
# ฟิลด์ใหม่ของทุก record ต่อท้ายของเดิม จึงย่อได้ด้วยการตัดส่วนท้าย
EV_NEW_CHANNEL = 64     # เริ่ม channel ใหม่ในโปรเจกต์
EV_CHAN_PARAMS = 215    # ค่าพารามิเตอร์ของ channel
EV_TRACK_DATA = 238     # ข้อมูล track ใน playlist
EV_ROUTING = 235        # การส่งเสียงของ mixer insert (1 byte ต่อ insert: 0/1)
EV_PLAYLIST = 233       # item ใน playlist (หลาย record ต่อกัน)
RECORD_SIZES = {
    EV_CHAN_PARAMS: [((20, 9), 168), ((20, 6), 158), ((20, 0), 157), ((12, 9), 156),
                     ((12, 3), 125), ((11, 5), 116), ((0,), 112)],
    EV_TRACK_DATA: [((24, 2), 70), ((20, 1), 66), ((20, 0), 62), ((12, 9), 61),
                    ((12, 3), 49), ((0,), 47)],
    EV_PLAYLIST: [((25, 2, 99), 88), ((24, 2, 99), 80), ((20, 99), 60), ((0,), 32)],
}
ROUTING_SHORT_SINCE = (24, 2, 99)   # ตั้งแต่ FL 2025 ตัด 0 ท้าย routing ออก (ก่อนนั้นยาวเท่าจำนวน insert)
ROUTING_SIZES = [((12, 9), 127), ((0,), 105)]


def record_size(eid: int, t: tuple[int, ...]) -> int:
    table = RECORD_SIZES[eid] if eid in RECORD_SIZES else ROUTING_SIZES
    return next(s for since, s in table if t >= since)


def playlist_item_size(d: bytes) -> int | None:
    """หาขนาด item ของ playlist จากข้อมูลจริง (ทุก item มี pattern base 0x5000 ที่ byte 4)"""
    for n in (88, 80, 60, 32):
        if d and len(d) % n == 0 and all(d[i + 4:i + 6] == b"\x00\x50" for i in range(0, len(d), n)):
            return n
    return None


# event ที่เพิ่งมีใน FL รุ่นใหม่ (ใช้ตรวจเวอร์ชั่นจริงของโปรเจกต์ ดูจากไฟล์จริง)
PROJECT_NEW_EVENTS = {240: (25, 1), 52: (25, 2), 171: (25, 2), 251: (25, 2), 252: (25, 2),
                      253: (25, 2), 170: (24, 2, 99), 50: (24, 2), 51: (24, 2, 99), 103: (24, 2, 99),
                      104: (24, 2, 99), 169: (24, 1, 2, 4400), 49: (24, 1, 2, 4400)}
PRESET_NEW_EVENTS = {53: (25, 2, 99)}   # event ใน mixer preset ที่เพิ่งมีใน FL 2026

# เลขช่อง mixer ในข้อมูลเสียง/automation: word = (ฐาน + ช่อง) << 6 | slot
# FL ถึง 24.2.2 ฐาน 0x80 มี 127 ช่อง (ก่อน 12.9 มี 105), FL 2025 (เบต้าใช้เลข 24.2.99) ฐาน 0x1C0 มี 502 ช่อง
# ช่องสุดท้ายคือ "Current" เสมอ ถ้าไม่แปลง FL รุ่นเก่าจะเห็นช่องที่ไม่มีจริง -> "contains invalid data"
WIDE_MIXER_SINCE = (24, 2, 99)
MIXER_OLD, MIXER_NEW, MIXER_NEW_CURRENT = 0x80, 0x1C0, 501
EV_MIXER_PARAMS = 225   # ค่าของ mixer (12 bytes ต่อค่า)
EV_LINK = 227           # ตัวคุม/automation clip ที่ผูกกับค่าหนึ่ง (20 bytes)
PARAM_EVENTS = {216, 223, EV_MIXER_PARAMS}   # 12 bytes ต่อค่า word อยู่ที่ byte 6
EV_INSERT = 236         # 1 ตัวต่อ 1 ช่อง mixer
EV_INSERT_END = 147     # event สุดท้ายของแต่ละช่องในโปรเจกต์
EV_CHAN_INSERT_OLD = 22 # channel ส่งเสียงไปช่อง mixer ไหน (1 byte)
EV_CHAN_INSERT = 104    # แบบเดียวกันของ FL 2025+ (2 bytes)
NEW_PARAM_GROUP = 32    # กลุ่มค่าที่เพิ่งมีใน FL 2025
VERSION_NAMES = [((25, 2, 99), "FL Studio 2026"), ((25, 2, 3), "FL Studio 2025 (25.2.3+)"),
                 ((25, 2), "FL Studio 2025 (25.2)"), ((25, 1), "FL Studio 2025 (25.1)"),
                 ((24, 2, 99), "FL Studio 2025"), ((24, 2), "FL Studio 2024 (24.2)"), ((24, 1), "FL Studio 2024 (24.1)"),
                 ((21, 2), "FL Studio 21.2"), ((20, 99), "FL Studio 21"), ((20, 9), "FL Studio 20.9"),
                 ((20, 6), "FL Studio 20.6"), ((20, 1), "FL Studio 20.1"), ((20, 0), "FL Studio 20"),
                 ((12, 9), "FL Studio 20 beta (12.9)"), ((12, 3), "FL Studio 12.3"),
                 ((11, 5), "FL Studio 11.5"), ((0,), "FL Studio รุ่นเก่า")]


def version_floor_name(t: tuple[int, ...]) -> str:
    return next(n for since, n in VERSION_NAMES if t >= since)


# ---------------------------------------------------------------- versions
@dataclass(frozen=True)
class FLVersion:
    label: str          # ชื่อที่แสดงใน dropdown
    version: str        # สตริงที่เขียนลง event 199
    build: int | None   # เขียนลง event 159 (None = ไม่มี event นี้)

    @property
    def tuple(self) -> tuple[int, ...]:
        return parse_version(self.version)


# เลขเวอร์ชั่น/บิลด์ทั้งหมดนำมาจาก preset จริงที่ FL Studio บันทึกไว้
FL_VERSIONS: list[FLVersion] = [
    FLVersion("FL Studio 2026 (26.1)", "26.1.1.5547", 5547),
    FLVersion("FL Studio 2025 (25.2)", "25.2.5.5319", 5319),
    FLVersion("FL Studio 2025 (25.1)", "25.1.6.4997", 4997),
    FLVersion("FL Studio 2024 (24.2)", "24.2.2.4649", 4649),
    FLVersion("FL Studio 2024 (24.1)", "24.1.2.4394", 4394),
    FLVersion("FL Studio 21.2", "21.2.2.3914", 3914),
    FLVersion("FL Studio 21.1", "21.1.1.3750", 3750),
    FLVersion("FL Studio 21.0", "21.0.3.3517", 3517),
    FLVersion("FL Studio 20.9", "20.9.2.2963", 2963),
    FLVersion("FL Studio 20.8", "20.8.4.2576", 2576),
    FLVersion("FL Studio 20 beta (12.9)", "12.9.2.275", 275),
    FLVersion("FL Studio 12.5", "12.5.1.165", None),
    FLVersion("FL Studio 12.4", "12.4.2.29", None),
    FLVersion("FL Studio 12.3", "12.3.1.25", None),
    FLVersion("FL Studio 12.2", "12.2.0.3", None),
    FLVersion("FL Studio 12.1", "12.1.3", None),
    FLVersion("FL Studio 12.0", "12.0.2", None),
    FLVersion("FL Studio 11.5 beta", "11.5.14", None),
    FLVersion("FL Studio 11", "11.1.1", None),
    FLVersion("FL Studio 10", "10.0.8", None),
    FLVersion("FL Studio 9", "9.1.0", None),
    FLVersion("FL Studio 8", "8.0.2", None),
    FLVersion("FL Studio 7", "7.0.2", None),
    FLVersion("FL Studio 6", "6.0.8", None),
    FLVersion("FL Studio 5", "5.0.2", None),
    FLVersion("FruityLoops 4", "4.5.5", None),
    FLVersion("FruityLoops 3", "3.5.5", None),
]


def parse_version(s: str) -> tuple[int, ...]:
    out = []
    for part in s.strip().split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if not digits:
            break
        out.append(int(digits))
    return tuple(out)


def marketing_name(version: str | None) -> str:
    """แปลงสตริงเวอร์ชั่นเป็นชื่อ FL Studio ที่คนรู้จัก"""
    if not version:
        return "ไม่ทราบ"
    v = parse_version(version)
    if not v:
        return "ไม่ทราบ"
    major = v[0]
    minor = v[1] if len(v) > 1 else 0
    if major >= 24:
        return f"FL Studio 20{major}" + (" (beta)" if minor >= 99 else "")
    if major in (20, 21):
        if minor == 99:
            return f"FL Studio {major + 1} beta"
        return f"FL Studio {major}"
    if major == 12 and minor >= 9:
        return "FL Studio 20 (beta 12.9)"
    if major == 11 and minor >= 5:
        return "FL Studio 11.5 beta"
    if major <= 4:
        return f"FruityLoops {major}"
    return f"FL Studio {major}"


def installed_fl_versions() -> list[FLVersion]:
    """หา FL Studio ที่ติดตั้งอยู่ในเครื่อง (อ่าน file version ของ FL64.exe)"""
    found = []
    roots = [os.environ.get("ProgramFiles", r"C:\Program Files"),
             os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
    seen = set()
    for root in roots:
        il = os.path.join(root, "Image-Line")
        if not os.path.isdir(il):
            continue
        for name in sorted(os.listdir(il)):
            if not name.lower().startswith("fl studio"):
                continue
            for exe in ("FL64.exe", "FL.exe"):
                p = os.path.join(il, name, exe)
                if os.path.isfile(p):
                    ver = _exe_version(p)
                    if ver and ver not in seen:
                        seen.add(ver)
                        build = parse_version(ver)
                        b = build[3] if len(build) >= 4 else None
                        found.append(FLVersion(f"{name} — ติดตั้งในเครื่อง ({ver})", ver, b))
                    break
    return found


def _exe_version(path: str) -> str | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return None
        p = ctypes.c_void_p()
        n = wintypes.UINT()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(p), ctypes.byref(n)):
            return None
        data = ctypes.string_at(p.value, n.value)
        ms, ls = struct.unpack_from("<II", data, 8)
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:
        return None


# ---------------------------------------------------------------- file model
class FSTError(Exception):
    pass


@dataclass
class Event:
    id: int
    data: bytes

    def to_bytes(self) -> bytes:
        if self.id < 192:
            return bytes([self.id]) + self.data
        n = len(self.data)
        out = bytearray([self.id])
        while True:
            b = n & 0x7F
            n >>= 7
            if n:
                out.append(b | 0x80)
            else:
                out.append(b)
                break
        return bytes(out) + self.data


@dataclass
class FLFile:
    fmt: int
    n_channels: int
    ppq: int
    events: list[Event] = field(default_factory=list)
    header_extra: bytes = b""   # กรณี FLhd ยาวกว่า 6 bytes

    # ---- parse / write
    @classmethod
    def from_bytes(cls, b: bytes) -> "FLFile":
        if len(b) < 22 or b[:4] != b"FLhd":
            raise FSTError("ไม่ใช่ไฟล์ FL Studio (ไม่พบ header 'FLhd')")
        hlen = struct.unpack_from("<I", b, 4)[0]
        if hlen < 6 or 8 + hlen + 8 > len(b):
            raise FSTError("header เสียหาย")
        fmt, nch, ppq = struct.unpack_from("<hHH", b, 8)
        extra = b[14:8 + hlen]
        o = 8 + hlen
        if b[o:o + 4] != b"FLdt":
            raise FSTError("ไม่พบ chunk 'FLdt'")
        dlen = struct.unpack_from("<I", b, o + 4)[0]
        o += 8
        end = min(len(b), o + dlen) if dlen else len(b)
        events = []
        newfmt = False
        while o < end:
            eid = b[o]
            o += 1
            if eid == EV_NEWFMT and (newfmt or (b[o:o + 3] == NEWFMT_DATA and o + 3 < end
                                                and b[o + 3] == EV_SAVED_BY)):
                size = 3  # FL 25.2.3+ เขียน event 172 ขนาด 3 bytes (ทั้งใน header และกลางไฟล์ .flp)
                newfmt = True
            elif eid < 64:
                size = 1
            elif eid < 128:
                size = 2
            elif eid < 192:
                size = 4
            else:
                size = 0
                shift = 0
                while True:
                    if o >= end:
                        raise FSTError("ข้อมูล event ขาด (ไฟล์อาจไม่สมบูรณ์)")
                    c = b[o]
                    o += 1
                    size |= (c & 0x7F) << shift
                    shift += 7
                    if c < 0x80:
                        break
            if o + size > end:
                raise FSTError(f"ข้อมูล event {eid} ขาด (ไฟล์อาจไม่สมบูรณ์)")
            events.append(Event(eid, bytes(b[o:o + size])))
            o += size
        return cls(fmt, nch, ppq, events, extra)

    @classmethod
    def load(cls, path: str) -> "FLFile":
        with open(path, "rb") as f:
            return cls.from_bytes(f.read())

    def to_bytes(self) -> bytes:
        body = b"".join(e.to_bytes() for e in self.events)
        head = struct.pack("<hHH", self.fmt, self.n_channels, self.ppq) + self.header_extra
        return (b"FLhd" + struct.pack("<I", len(head)) + head +
                b"FLdt" + struct.pack("<I", len(body)) + body)

    # ---- helpers
    def find(self, eid: int) -> Event | None:
        for e in self.events:
            if e.id == eid:
                return e
        return None

    @property
    def version(self) -> str | None:
        e = self.find(EV_VERSION)
        if not e:
            return None
        return e.data.split(b"\0", 1)[0].decode("ascii", "replace")

    @property
    def build(self) -> int | None:
        e = self.find(EV_BUILD)
        return struct.unpack("<I", e.data)[0] if e else None

    @property
    def format_name(self) -> str:
        return FORMAT_NAMES.get(self.fmt, f"Unknown (0x{self.fmt:X})")

    @property
    def plugin_name(self) -> str:
        for eid in (EV_DEFAULT_PLUGIN_NAME, EV_PLUGIN_NAME):
            e = self.find(eid)
            if e:
                return decode_text(e.data)
        return ""

    @property
    def preset_name(self) -> str:
        for eid in (EV_PLUGIN_NAME, EV_CHANNEL_NAME_OLD):
            e = self.find(eid)
            if e:
                return decode_text(e.data)
        return ""

    def text_encoding(self) -> str:
        """'utf16', 'ansi' หรือ '' (ไม่มีข้อความ)

        ดูจากชื่อ plugin (201/203) ก่อนเพราะเป็นข้อความแน่นอน
        event อื่นในชุด TEXT_EVENTS บางทีเป็นข้อมูล binary (เช่นใน Patcher ของ FL รุ่นใหม่)
        """
        ordered = ([e for e in self.events if e.id in (EV_DEFAULT_PLUGIN_NAME, EV_PLUGIN_NAME)] +
                   [e for e in self.events if e.id in TEXT_EVENTS])
        for e in ordered:
            if len(e.data) <= 2:
                continue
            if is_utf16(e.data):
                return "utf16"
            if is_ansi_text(e.data):
                return "ansi"
        return ""


# ---------------------------------------------------------------- text
ANSI = "mbcs" if sys.platform == "win32" else "cp1252"


def is_utf16(d: bytes) -> bool:
    if len(d) < 2 or len(d) % 2:
        return False
    if d[-2:] != b"\0\0":
        return False
    if len(d) == 2:
        return True
    try:
        s = d[:-2].decode("utf-16-le")
    except UnicodeDecodeError:
        return False
    return "\0" not in s


def is_ansi_text(d: bytes) -> bool:
    """ข้อความ ANSI แบบ FL รุ่นเก่า: ลงท้ายด้วย \\0 ตัวเดียว ไม่มี byte ควบคุมข้างใน"""
    if not d or d[-1] != 0:
        return False
    body = d[:-1]
    return all(c >= 0x20 or c in (9, 10, 13) for c in body)


def decode_text(d: bytes) -> str:
    if is_utf16(d):
        return d[:-2].decode("utf-16-le", "replace")
    return d.split(b"\0", 1)[0].decode(ANSI, "replace")


def encode_text(s: str, utf16: bool) -> tuple[bytes, bool]:
    """คืน (bytes, lossy) — lossy=True ถ้ามีตัวอักษรที่ ANSI เขียนไม่ได้"""
    if utf16:
        return s.encode("utf-16-le") + b"\0\0", False
    try:
        return s.encode(ANSI, "strict") + b"\0", False
    except UnicodeEncodeError:
        return s.encode(ANSI, "replace") + b"\0", True


# ---------------------------------------------------------------- inspect / convert
@dataclass
class FileInfo:
    path: str
    ok: bool
    error: str = ""
    format_name: str = ""
    version: str | None = None
    build: int | None = None
    fl_name: str = ""
    plugin: str = ""
    preset: str = ""
    encoding: str = ""
    n_events: int = 0
    real_min: tuple = ()      # เวอร์ชั่นต่ำสุดที่ข้อมูลในไฟล์ต้องเป็น (ตรวจจากเนื้อไฟล์)
    real_note: str = ""       # ถ้าข้อมูลจริงใหม่กว่าเลขในไฟล์ = ข้อความเตือน
    mismatch: bool = False
    plugin_names: tuple = ()  # ชื่อปลั๊กอินที่แสดงผล (VST ใช้ชื่อจริงจากข้อมูลใน Fruity Wrapper)


def _stray_newfmt_index(f: FLFile) -> list[int]:
    """event 0 ที่อยู่ก่อน channel แรกของโปรเจกต์ = ข้อมูลข้างในตัวห่อ 172 ของ FL 25.2.3+
    ที่หลงเหลือ (เช่นไฟล์ที่แปลงด้วยโปรแกรมรุ่นก่อน) โปรเจกต์ของ FL รุ่นเก่าไม่เคยมี"""
    if f.fmt != FMT_PROJECT:
        return []
    out = []
    for i, e in enumerate(f.events):
        if e.id == EV_NEW_CHANNEL:
            break
        if e.id == 0:
            out.append(i)
    return out


def _drop_stray_newfmt(f: FLFile) -> int:
    bad = set(_stray_newfmt_index(f))
    if bad:
        f.events = [e for i, e in enumerate(f.events) if i not in bad]
    return len(bad)


def _mixer_word(e: Event, i: int) -> int:
    """word ของค่าที่ i ใน event (ดู WIDE_MIXER_SINCE)"""
    return struct.unpack_from("<H", e.data, 10 if e.id == EV_LINK else i + 6)[0]


def _mixer_steps(e: Event):
    """ตำแหน่งของแต่ละค่าที่มีเลขช่อง mixer"""
    if e.id == EV_LINK:
        return range(0, 1) if len(e.data) == 20 else range(0)
    return range(0, len(e.data), 12) if e.id in PARAM_EVENTS and len(e.data) % 12 == 0 else range(0)


def has_wide_mixer(f: FLFile) -> bool:
    return any(_mixer_word(e, i) >> 6 >= MIXER_NEW for e in f.events for i in _mixer_steps(e))


def _narrow_mixer(f: FLFile, tgt_t: tuple[int, ...]) -> list[str]:
    """แปลงเลขช่อง mixer แบบ FL 2025+ ให้เป็นแบบ FL รุ่นเก่า"""
    notes = []
    project = f.fmt == FMT_PROJECT
    total = record_size(EV_ROUTING, tgt_t)   # จำนวนช่องของ FL ปลายทาง รวม Master และ Current
    last = total - 1
    lost = set()

    def slot(track):   # เลขช่องใหม่ -> เลขช่องเก่า (None = ไม่มีใน FL ปลายทาง)
        if track == MIXER_NEW_CURRENT:
            return last
        if track < last:
            return track
        lost.add(track)
        return None if project else 1   # preset มีช่องเดียว FL ย้ายไปช่องที่วางให้เอง

    events = []
    for e in f.events:
        steps = _mixer_steps(e)
        if not steps:
            events.append(e)
            continue
        size = len(e.data) if e.id == EV_LINK else 12
        at = 10 if e.id == EV_LINK else 6
        out = bytearray()
        for i in steps:
            rec = bytearray(e.data[i:i + size])
            w = _mixer_word(e, i)
            if w >> 6 >= MIXER_NEW:
                if e.id == EV_MIXER_PARAMS and rec[5] == NEW_PARAM_GROUP:
                    continue
                t = slot((w >> 6) - MIXER_NEW)
                if t is None:
                    continue
                struct.pack_into("<H", rec, at, (MIXER_OLD + t) << 6 | w & 0x3F)
            out += rec
        if out or not e.data:
            e.data = bytes(out)
            events.append(e)
    f.events = events
    if not project:
        return notes

    for e in f.events:
        if e.id == EV_CHAN_INSERT and len(e.data) == 2:
            t = struct.unpack("<h", e.data)[0]
            if t >= last:
                lost.add(t)
                t = 0
            e.id, e.data = EV_CHAN_INSERT_OLD, struct.pack("<b", max(t, -1))

    # FL รุ่นเก่าเขียนครบทุกช่องเสมอ: เติมช่องว่างก่อนช่อง Current หรือตัดช่องที่เกินออก
    heads = [i for i, e in enumerate(f.events) if e.id == EV_INSERT]
    ends = [next((j for j in range(h, len(f.events)) if f.events[j].id == EV_INSERT_END), None) for h in heads]
    if len(heads) > 1 and None not in ends and len(set(ends)) == len(ends):
        cur = ends[-2] + 1   # จุดเริ่มของช่อง Current
        if len(heads) < total:
            fill = []
            for _ in range(total - len(heads)):
                fill += [Event(42, b"\0"), Event(EV_INSERT, bytes(4) + b"\x4c" + bytes(7))]
                fill += [Event(98, struct.pack("<H", n)) for n in range(10)]
                fill += [Event(EV_ROUTING, b"\1" + bytes(last)), Event(165, struct.pack("<I", 3)),
                         Event(166, struct.pack("<I", 1)), Event(49, b"\0"),
                         Event(154, b"\xff" * 4), Event(EV_INSERT_END, b"\xff" * 4)]
            f.events[cur:cur] = fill
        elif len(heads) > total:
            lost.update(range(last, len(heads) - 1))
            del f.events[ends[last - 1] + 1:cur]
    if lost:
        notes.append(f"FL ปลายทางมีช่อง mixer ถึงช่อง {last - 1} — ช่องที่เกินถูกเอาออก "
                     "และเสียงที่ส่งไปช่องเหล่านั้นถูกส่งไป Master แทน")
    return notes


def content_version(f: FLFile) -> tuple[tuple[int, ...], str]:
    """ตรวจจากเนื้อไฟล์ว่าข้อมูลมาจาก FL รุ่นไหนเป็นอย่างน้อย (ไม่ดูเลขเวอร์ชั่นที่เขียนไว้)
    คืน (เวอร์ชั่นต่ำสุด, เหตุผล)"""
    best: tuple[int, ...] = ()
    why = ""

    def seen(t, reason):
        nonlocal best, why
        if t > best:
            best, why = t, reason

    if _stray_newfmt_index(f):
        seen(NEWFMT_SINCE, "มีข้อมูลแบบ FL 25.2.3+ หลงเหลือก่อน channel แรก")
    if has_wide_mixer(f):
        seen(WIDE_MIXER_SINCE, "เลขช่อง mixer แบบ FL 2025+")
    for e in f.events:
        n = len(e.data)
        if e.id == EV_NEWFMT and n == 3:
            seen(NEWFMT_SINCE, "มี record แบบ FL 25.2.3+")
        elif e.id == EV_PLAYLIST and n:
            size = playlist_item_size(e.data)
            if size:
                seen(next(s for s, z in RECORD_SIZES[EV_PLAYLIST] if z == size),
                     f"playlist item ขนาด {size} bytes")
        elif e.id in (EV_TRACK_DATA, EV_CHAN_PARAMS):
            since = next((s for s, z in RECORD_SIZES[e.id] if z == n), None)
            if since:
                seen(since, f"{'track' if e.id == EV_TRACK_DATA else 'channel'} data ขนาด {n} bytes")
        elif e.id == EV_ROUTING and f.fmt == FMT_PROJECT and n not in (105, 127):
            seen(ROUTING_SHORT_SINCE, "mixer routing แบบ FL 2025+")
        elif e.id == EV_FORMAT_FLAGS and n == 4:
            v = struct.unpack("<I", e.data)[0]
            if v & 0x08:
                seen((25, 2, 99), "ธงรูปแบบไฟล์ของ FL 2026")
        elif f.fmt == FMT_PROJECT and e.id in PROJECT_NEW_EVENTS:
            seen(PROJECT_NEW_EVENTS[e.id], f"มีข้อมูลชนิด {e.id} ที่เพิ่งมีใน FL {'.'.join(map(str, PROJECT_NEW_EVENTS[e.id]))}")
    return best, why


def real_version_check(f: FLFile) -> tuple[tuple[int, ...], str, bool]:
    """(เวอร์ชั่นจริงขั้นต่ำ, ข้อความ, ข้อมูลใหม่กว่าเลขในไฟล์หรือไม่)"""
    real, why = content_version(f)
    label = parse_version(f.version or "")
    if real and label and real > label:
        return real, (f"เลขในไฟล์บอก {f.version} แต่ข้อมูลจริงมาจาก {version_floor_name(real)} ขึ้นไป "
                      f"({why}) — FL {'.'.join(map(str, label[:2]))} จะเปิดไม่ได้ ให้แปลงใหม่"), True
    return real, "", False


def wrapper_name(data: bytes) -> str:
    """ชื่อปลั๊กอิน VST จริงจากข้อมูลของ Fruity Wrapper (chunk 54)"""
    if len(data) < 4 or struct.unpack_from("<I", data, 0)[0] <= 4:
        return ""
    pos = 4
    while len(data) - pos >= 12:
        chunk, size = struct.unpack_from("<IQ", data, pos)
        pos += 12
        if size > len(data) - pos:
            return ""
        if chunk == 54 and 0 < size <= 4096:
            try:
                name = data[pos:pos + size].rstrip(b"\0").decode("utf-8").strip()
            except UnicodeDecodeError:
                name = ""
            if name and name.isprintable() and name.casefold() != "fruity wrapper":
                return name
        pos += size
    return ""


def display_plugins(f: FLFile) -> list[str]:
    """ชื่อปลั๊กอินทั้งหมดในไฟล์ ตามลำดับที่พบ"""
    names: list[str] = []

    def finish(internal, payloads):
        if not internal:
            return
        if internal.casefold() != "fruity wrapper" or not payloads:
            names.append(internal)
            return
        names.extend([n for n in map(wrapper_name, payloads) if n] or [internal])

    current = ""
    states: list[bytes] = []
    orphans: list[bytes] = []
    seen = False
    for e in f.events:
        if e.id == EV_DEFAULT_PLUGIN_NAME:
            finish(current, states)
            current, states = decode_text(e.data).strip(), []
            if not seen and current.casefold() == "fruity wrapper":
                states.extend(orphans)
            seen, orphans = True, []
        elif e.id == 213:
            (states if seen else orphans).append(e.data)
    finish(current, states)
    if not names and f.plugin_name.strip():
        finish(f.plugin_name.strip(), orphans)
    return names


def inspect(path: str) -> FileInfo:
    try:
        f = FLFile.load(path)
    except (OSError, FSTError) as e:
        return FileInfo(path, False, str(e))
    project = f.fmt == FMT_PROJECT
    real, note, bad = real_version_check(f)
    names = tuple(display_plugins(f))
    return FileInfo(
        path=path, ok=True, format_name=f.format_name, version=f.version,
        build=f.build, fl_name=marketing_name(f.version),
        plugin=f"{f.n_channels} channels" if project else ", ".join(names),
        preset="" if project else f.preset_name, encoding=f.text_encoding(), n_events=len(f.events),
        real_min=real, real_note=note, mismatch=bad, plugin_names=names,
    )


def convert(f: FLFile, target: FLVersion, convert_text: bool = True) -> list[str]:
    """แก้ FLFile ให้เป็นเวอร์ชั่น target (แก้ในตัว) คืนรายการคำเตือน"""
    notes: list[str] = []
    src_ver = f.version
    src_t = parse_version(src_ver) if src_ver else ()
    tgt_t = target.tuple
    if not tgt_t:
        raise FSTError(f"เวอร์ชั่นปลายทางไม่ถูกต้อง: {target.version!r}")

    # 0) แปลงขึ้นเวอร์ชั่นใหม่กว่า = ไม่ต้องแก้อะไร
    # FL เปิด preset จากรุ่นเก่าได้เองและอัปเกรดข้อมูลให้ตอนโหลด
    # ถ้าไปเปลี่ยนเลขเวอร์ชั่นเป็นรุ่นใหม่ FL จะเข้าใจว่าข้อมูลเป็นรูปแบบใหม่แล้ว -> ข้ามการอัปเกรด -> อ่านเพี้ยน
    # ไฟล์ที่เลขเวอร์ชั่นไม่ตรงกับข้อมูลจริง (เช่นแปลงด้วยโปรแกรมรุ่นก่อน) ต้องแปลงใหม่เสมอ
    real_t, _, mismatch = real_version_check(f)
    if mismatch:
        notes.append(f"ข้อมูลจริงมาจาก {version_floor_name(real_t)} ขึ้นไป แต่เลขในไฟล์บอก {src_ver} "
                     "— แก้ให้ตรงกับเวอร์ชั่นปลายทาง")
        src_t = max(src_t, real_t)
    elif src_t and tgt_t == src_t[:len(tgt_t)]:
        notes.append(f"{NOTE_UPGRADE}: เป็นเวอร์ชั่นเดียวกันอยู่แล้ว ({src_ver}) — บันทึกเป็นสำเนาเดิม")
        return notes
    if not mismatch and src_t and tgt_t > src_t:
        notes.append(f"{NOTE_UPGRADE}: FL {target.version} เปิดไฟล์จาก FL {src_ver} ได้เองอยู่แล้ว "
                     "— บันทึกเป็นสำเนาเดิมโดยไม่แก้อะไร")
        return notes

    # build ที่ไม่ได้ระบุ: ใช้ตัวเลขชุดที่ 4 ของเวอร์ชั่น (เช่น 25.1.4.4951 -> 4951)
    build = target.build
    if build is None and len(tgt_t) >= 4:
        build = tgt_t[3]

    # 1) version string (event 199)
    vdata = target.version.encode("ascii") + b"\0"
    ev = f.find(EV_VERSION)
    if ev:
        ev.data = vdata
    else:
        f.events.insert(0, Event(EV_VERSION, vdata))
        notes.append("ไฟล์ต้นฉบับไม่มีข้อมูลเวอร์ชั่น — เพิ่มให้ใหม่")
    vidx = next(i for i, e in enumerate(f.events) if e.id == EV_VERSION)

    # 2) build number (event 159)
    old_build = f.find(EV_BUILD)
    f.events = [e for e in f.events if e.id != EV_BUILD]
    if tgt_t[:2] >= BUILD_EVENT_SINCE:
        if build is not None:
            f.events.insert(vidx + 1, Event(EV_BUILD, struct.pack("<I", build)))
        elif old_build is not None:
            f.events.insert(vidx + 1, old_build)  # ไม่รู้ build ปลายทาง -> คงของเดิมไว้ ไม่ลบทิ้ง

    # 3) text encoding
    # แปลงเฉพาะเมื่อข้ามเส้น FL 11.5 จริงๆ (ANSI <-> Unicode)
    # และแปลงเฉพาะ event ที่เป็นข้อความแน่ๆ — event ที่เป็น binary ห้ามแตะ
    want_utf16 = tgt_t[:2] >= UNICODE_SINCE
    if src_t:
        src_utf16 = src_t[:2] >= UNICODE_SINCE
    else:
        src_utf16 = f.text_encoding() != "ansi"
    if convert_text and src_utf16 != want_utf16:
        lossy = False
        changed = 0
        for e in f.events:
            if e.id not in TEXT_EVENTS or not e.data:
                continue
            if want_utf16:
                if not is_ansi_text(e.data):
                    continue
            elif not is_utf16(e.data):
                continue
            new, bad = encode_text(decode_text(e.data), want_utf16)
            e.data = new
            lossy |= bad
            changed += 1
        if changed:
            notes.append(f"แปลงข้อความ {changed} รายการเป็น {'UTF-16' if want_utf16 else 'ANSI'}")
        if lossy:
            notes.append("มีตัวอักษรที่ FL รุ่นเก่าแสดงไม่ได้ ถูกแทนด้วย '?'")

    # 4) record แบบใหม่ของ FL 25.2.3+ (172 + ข้อความ "FL Studio ...")
    idx = next((i for i, e in enumerate(f.events)
                if e.id == EV_NEWFMT and e.data == NEWFMT_DATA), None)
    if idx is not None:
        nxt = f.events[idx + 1] if idx + 1 < len(f.events) else None
        has_text = (nxt is not None and nxt.id == EV_SAVED_BY
                    and decode_text(nxt.data).startswith("FL Studio"))
        if tgt_t < NEWFMT_SINCE:
            del f.events[idx:idx + (2 if has_text else 1)]
            notes.append("ลบ record แบบใหม่ของ FL 25.2.3+ ออก เพื่อให้ FL รุ่นเก่าอ่านไฟล์ได้")
        elif has_text:
            label = target.version + (f".{build}" if build is not None else "")
            nxt.data = encode_text(f"FL Studio {label}", True)[0]
    if tgt_t < NEWFMT_SINCE:
        # event 172 (3 bytes) ของ FL 25.2.3+ เป็นตัวห่อ: byte ที่ 2 = จำนวน event ถัดไปที่เป็นข้อมูลแบบใหม่
        #   หัวไฟล์:  172 [01 01 00] + 192 "FL Studio ..."
        #   กลางไฟล์ .flp: 172 [00 01 00] + event 0 [00]
        # ต้องลบทั้งตัวห่อและ event ข้างใน — ถ้าเหลือ event 0 ไว้ก่อน channel แรก FL รุ่นเก่าจะ error
        kept, removed, skip = [], 0, 0
        for e in f.events:
            if skip:
                skip -= 1
                removed += 1
                continue
            if e.id == EV_NEWFMT and len(e.data) == 3:
                skip = min(e.data[1], 4)
                removed += 1
                continue
            kept.append(e)
        f.events = kept
        removed += _drop_stray_newfmt(f)
        if removed:
            notes.append(f"ลบข้อมูลแบบใหม่ของ FL 25.2.3+ อีก {removed} รายการ")

    # 5) ธงรูปแบบไฟล์ (event 169) — เหลือเฉพาะ bit ที่ FL ปลายทางรู้จัก
    ev = f.find(EV_FORMAT_FLAGS)
    if ev is not None and len(ev.data) == 4:
        old = struct.unpack("<I", ev.data)[0]
        mask = next((m for since, m in FORMAT_FLAGS if tgt_t >= since), None)
        if mask is None:
            f.events.remove(ev)
            notes.append("ลบธงรูปแบบไฟล์ (FL รุ่นปลายทางยังไม่มี)")
        elif old & ~mask:
            ev.data = struct.pack("<I", old & mask)
            notes.append(f"ปรับธงรูปแบบไฟล์ 0x{old:X} → 0x{old & mask:X} ให้ตรงกับ FL ปลายทาง")

    # 5.5) เลขช่อง mixer (ต้องทำก่อนลบ event ที่ FL ปลายทางไม่มี)
    if tgt_t < WIDE_MIXER_SINCE and (has_wide_mixer(f) or f.find(EV_CHAN_INSERT)):
        notes.append("ปรับเลขช่อง mixer ให้ตรงกับ FL ปลายทาง")
        notes += _narrow_mixer(f, tgt_t)
    if f.fmt != FMT_PROJECT:
        f.events = [e for e in f.events if not (e.id in PRESET_NEW_EVENTS and tgt_t < PRESET_NEW_EVENTS[e.id])]

    # 6) ย่อ record ให้เท่าขนาดที่ FL ปลายทางอ่าน
    resized = collections.Counter()
    unknown_playlist = 0
    for e in f.events:
        n = len(e.data)
        if e.id in (EV_CHAN_PARAMS, EV_TRACK_DATA):
            want = record_size(e.id, tgt_t)
            if n > want:
                e.data = e.data[:want]
                resized[e.id] += 1
        elif e.id == EV_ROUTING and tgt_t < ROUTING_SHORT_SINCE and f.fmt == FMT_PROJECT:
            want = record_size(EV_ROUTING, tgt_t)
            if n != want and set(e.data) <= {0, 1}:
                e.data = (e.data + bytes(want))[:want]
                resized[e.id] += 1
        elif e.id == EV_PLAYLIST and n:
            size = playlist_item_size(e.data)
            want = record_size(EV_PLAYLIST, tgt_t)
            if size is None:
                unknown_playlist += 1
            elif size > want:
                out = bytearray()
                for i in range(0, n, size):
                    rec = e.data[i:i + size]
                    if size == 88 and want == 80:
                        rec = rec[:76] + bytes(4)   # FL 26 ใส่ค่าใหม่ไว้ที่ byte 76
                    out += rec[:want]
                e.data = bytes(out)
                resized[e.id] += 1
    if f.fmt == FMT_PROJECT:
        # event ชนิดที่ FL ปลายทางยังไม่มี (FL รุ่นนั้นไม่เคยเขียน) เอาออก
        n_before = len(f.events)
        f.events = [e for e in f.events
                    if not (e.id in PROJECT_NEW_EVENTS and tgt_t < PROJECT_NEW_EVENTS[e.id])]
        if len(f.events) != n_before:
            notes.append(f"เอาข้อมูลของฟีเจอร์ที่ FL ปลายทางยังไม่มีออก {n_before - len(f.events)} รายการ")
    if resized:
        names = {EV_PLAYLIST: "playlist", EV_TRACK_DATA: "track", EV_CHAN_PARAMS: "channel",
                 EV_ROUTING: "mixer routing"}
        notes.append("ปรับขนาดข้อมูลให้ตรงกับ FL ปลายทาง: " +
                     ", ".join(f"{names[k]} {v}" for k, v in sorted(resized.items())))
    if unknown_playlist:
        notes.append(f"มีข้อมูล playlist {unknown_playlist} ชุดที่อ่านรูปแบบไม่ออก — ปล่อยไว้ตามเดิม")

    # 7) คำเตือนเรื่องการลดเวอร์ชั่น
    if mismatch:
        src_ver = version_floor_name(real_t)
    if src_t and tgt_t < src_t:
        if f.fmt == FMT_PROJECT:
            notes.append(f"ลดเวอร์ชั่นโปรเจกต์ {src_ver} → {target.version}: ปลั๊กอินและฟีเจอร์ที่ FL ปลายทาง"
                         "ไม่มีจะหายหรือถูกข้าม — เปิดเช็กก่อนเซฟทับ")
        else:
            plug = f.plugin_name or "plugin นี้"
            notes.append(f"ลดเวอร์ชั่น {src_ver} → {target.version}: ต้องมี '{plug}' ใน FL ปลายทาง "
                         "และค่าที่เป็นฟีเจอร์ใหม่ของ plugin อาจไม่ถูกโหลด")
    return notes


def convert_file(src: str, dst: str, target: FLVersion, convert_text: bool = True) -> list[str]:
    f = FLFile.load(src)
    notes = convert(f, target, convert_text)
    data = f.to_bytes()
    FLFile.from_bytes(data)  # ตรวจซ้ำว่าเขียนออกมาอ่านได้
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    tmp = dst + ".tmp"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, dst)
    except OSError:
        if os.path.exists(tmp):  # เขียนทับไม่ได้ (เช่นไฟล์อ่านอย่างเดียว) อย่าทิ้งไฟล์ชั่วคราวไว้
            os.remove(tmp)
        raise
    return notes


def find_version(text: str) -> FLVersion:
    """หาเวอร์ชั่นจากชื่อ/เลข เช่น '20.8' '2024' '12.5.1.165'"""
    t = text.strip().lower().replace("fl studio", "").strip()
    for v in installed_fl_versions() + FL_VERSIONS:
        if t in (v.version.lower(), v.label.lower()):
            return v
    for v in FL_VERSIONS:
        name = v.label.lower().split(" (")[0]
        if name in (f"fl studio {t}", f"fruityloops {t}", f"fl studio 20{t}"):
            return v
    ordered = sorted(FL_VERSIONS, key=lambda v: "beta" in v.label)
    for v in ordered:
        if v.version.startswith(t + "."):
            return v
    for v in ordered:
        if t in v.label.lower():
            return v
    pv = parse_version(t)
    if len(pv) >= 2:
        return FLVersion(f"กำหนดเอง {t}", t, pv[3] if len(pv) >= 4 else None)
    raise FSTError(f"ไม่รู้จักเวอร์ชั่น: {text}")


# ---------------------------------------------------------------- CLI (ใช้ทดสอบ)
def _cli(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="FL Studio .fst / .flp version tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pi = sub.add_parser("info")
    pi.add_argument("files", nargs="+")
    pc = sub.add_parser("convert")
    pc.add_argument("src")
    pc.add_argument("dst")
    pc.add_argument("--to", required=True, help="เช่น 20.8 / 2024 / 12.5.1.165")
    pc.add_argument("--keep-text", action="store_true", help="ไม่แปลง encoding ข้อความ")
    sub.add_parser("versions")
    a = ap.parse_args(argv)
    if a.cmd == "info":
        for p in a.files:
            i = inspect(p)
            if not i.ok:
                print(f"{p}: ERROR {i.error}")
            else:
                print(f"{p}: {i.format_name} | {i.version} ({i.fl_name}) build={i.build} "
                      f"| plugin={i.plugin!r} preset={i.preset!r} text={i.encoding}")
    elif a.cmd == "convert":
        t = find_version(a.to)
        for n in convert_file(a.src, a.dst, t, not a.keep_text):
            print("-", n)
        print(f"OK -> {a.dst} ({t.label} {t.version})")
    else:
        for v in installed_fl_versions() + FL_VERSIONS:
            print(f"{v.label:45} {v.version:14} build={v.build}")


if __name__ == "__main__":
    _cli()
