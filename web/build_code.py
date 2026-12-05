"""Build-koder som går att klistra in i Deadlocks Build Editor (Heroes → Build Editor → Create Build → Paste).

Formatet är inte dokumenterat av Valve. Det är omvänt framtaget av communityn (bland annat
github.com/JoniSmiff/Deadlock-Browser-Build-Maker) och kan ändras i en patch:

    base64(zstd(CMsgHeroBuild))    standard-base64 med utfyllnad, inget prefix, ingen radbrytning

CMsgHeroBuild ur citadel_gcmessages_common.proto (SteamDatabase/GameTracking-Deadlock). Fälten speglar en kod som
bevisligen går att klistra in (exporterad från deadlocklabs.gg, avkodad 2026-12-05): hero_build_id = 0xFFFFFFFF,
hero_id, name och details, inget annat på toppnivå. Kategorier har bredd och höjd (layout i editorn), och
beskrivningen ligger som en kategori utan items. Med hero_build_id = 0 och extra fält gjorde Paste ingenting.
**Verifierat i spelet 2026-12-05**: en kod från den här modulen, med den okomprimerade zstd-ramen nedan, klistrades
in i Build Editor med namn, Build notes och alla tre faserna med rätt items.
Item-ID är spelets egna (MurmurHash2 av klassnamnet), samma ID som Deadlock API använder: kontrollerat 2026-12-05
för alla 250 shop-items. Annotationer på items skrivs inte: spelet vägrar enligt communityn vissa av dem.
"""
import base64
import struct

MAX_MESSAGE_BYTES = 16000  # maximum_size_bytes i protot: större byggen tar spelet inte emot

# Faser efter köptid. Spelets egna byggen delas också upp i kategorier, och köpordningen är det man vill följa.
PHASES = (("Early game (0–10 min)", 0, 600), ("Mid game (10–20 min)", 600, 1200), ("Late game (20+ min)", 1200, None))
NEW_BUILD_ID = 0xFFFFFFFF  # "inget ID än": spelet tilldelar ett eget när buildet sparas
# Kategoriernas layout, som i den fungerande exporten: 12 items per rad, 163 px för en rad och 120 px per extra rad.
CATEGORY_WIDTH, ROW_ITEMS, FIRST_ROW, EXTRA_ROW = 1042.0, 12, 163.0, 120.0


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n & 0x7F, n >> 7
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _uint(field: int, value: int) -> bytes:
    return _varint(field << 3) + _varint(value)


def _bytes(field: int, value: bytes) -> bytes:
    return _varint(field << 3 | 2) + _varint(len(value)) + value


def _str(field: int, value: str) -> bytes:
    return _bytes(field, value.encode("utf-8"))


def _float(field: int, value: float) -> bytes:
    return _varint(field << 3 | 5) + struct.pack("<f", value)


def _category(name: str, ids: list[int], description: str = "") -> bytes:
    """BuildModCategory: mods (1), name (2), description (3), width (4), height (5)."""
    rows = max(1, -(-len(ids) // ROW_ITEMS))
    return (
        b"".join(_bytes(1, _uint(1, item_id)) for item_id in ids)
        + _str(2, name)
        + (_str(3, description) if description else b"")
        + _float(4, CATEGORY_WIDTH)
        + _float(5, FIRST_ROW + EXTRA_ROW * (rows - 1))
    )


def _zstd_raw(data: bytes) -> bytes:
    """En giltig zstd-ram utan komprimering: ett enda rått block (räcker gott under 128 kB)."""
    if len(data) > 128 * 1024:
        raise ValueError("för stort för ett block")
    # Ramhuvud: single segment (0x20), innehållsstorlek i 1 byte (≤255) eller 4 byte (0xA0).
    header = bytes([0x20, len(data)]) if len(data) <= 255 else bytes([0xA0]) + struct.pack("<I", len(data))
    block = (len(data) << 3 | 1).to_bytes(3, "little")  # sista blocket, typ 0 (raw), storlek
    return b"\x28\xb5\x2f\xfd" + header + block + data


def phases(purchases: list[dict]) -> list[tuple[str, list[int]]]:
    """[(kategorinamn, [item_id])] i köpordning. `purchases` = [{id, t}], bara shop-items. Tomma faser utelämnas."""
    out = []
    for name, start, end in PHASES:
        ids = []
        for p in sorted(purchases, key=lambda p: p["t"]):
            if p["t"] >= start and (end is None or p["t"] < end) and p["id"] not in ids:
                ids.append(p["id"])
        if ids:
            out.append((name, ids))
    return out


def message(hero_id: int, name: str, description: str, categories: list[tuple[str, list[int]]]) -> bytes:
    """CMsgHeroBuild som protobuf-bytes. Beskrivningen blir en första kategori utan items, som i spelets egna byggen."""
    cats = ([_category("Build notes", [], description)] if description else []) + [
        _category(cat_name, ids) for cat_name, ids in categories
    ]
    return (
        _uint(1, NEW_BUILD_ID)                        # hero_build_id
        + _uint(2, hero_id)
        + _str(5, name)
        + _bytes(10, b"".join(_bytes(1, c) for c in cats))  # Details_V0.mod_categories
    )


def encode(hero_id: int, name: str, description: str, categories: list[tuple[str, list[int]]]) -> str | None:
    """Koden att kopiera, eller None om buildet saknar items eller blir för stort för spelet."""
    if not hero_id or not any(ids for _, ids in categories):
        return None
    msg = message(hero_id, name[:100], description[:500], categories)
    if len(msg) > MAX_MESSAGE_BYTES:
        return None
    return base64.b64encode(_zstd_raw(msg)).decode("ascii")
