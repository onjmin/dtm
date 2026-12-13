"""仮名1音 → VOCALOID 日本語の発音記号（X-SAMPA）。V4X の標準の読みに合わせる。"""

_ROWS = {
    "": ("a", "i", "M", "e", "o"),
    "か": ("k a", "k' i", "k M", "k e", "k o"),
    "が": ("g a", "g' i", "g M", "g e", "g o"),
    "さ": ("s a", "S i", "s M", "s e", "s o"),
    "ざ": ("dz a", "dZ i", "dz M", "dz e", "dz o"),
    "た": ("t a", "tS i", "ts M", "t e", "t o"),
    "だ": ("d a", "dZ i", "dz M", "d e", "d o"),
    "な": ("n a", "J i", "n M", "n e", "n o"),
    "は": ("h a", "C i", "p\\ M", "h e", "h o"),
    "ば": ("b a", "b' i", "b M", "b e", "b o"),
    "ぱ": ("p a", "p' i", "p M", "p e", "p o"),
    "ま": ("m a", "m' i", "m M", "m e", "m o"),
    "ら": ("4 a", "4' i", "4 M", "4 e", "4 o"),
}
_KANA = {
    "": "あいうえお", "か": "かきくけこ", "が": "がぎぐげご", "さ": "さしすせそ", "ざ": "ざじずぜぞ",
    "た": "たちつてと", "だ": "だぢづでど", "な": "なにぬねの", "は": "はひふへほ", "ば": "ばびぶべぼ",
    "ぱ": "ぱぴぷぺぽ", "ま": "まみむめも", "ら": "らりるれろ",
}
TABLE = {k: p for row, ks in _KANA.items() for k, p in zip(ks, _ROWS[row])}
TABLE.update({"や": "j a", "ゆ": "j M", "よ": "j o", "わ": "w a", "を": "o", "ん": "N\\"})

# 拗音: い段の子音 + や行の母音
_YOUON = {
    "き": "k'", "ぎ": "g'", "し": "S", "じ": "dZ", "ち": "tS", "ぢ": "dZ", "に": "J",
    "ひ": "C", "び": "b'", "ぴ": "p'", "み": "m'", "り": "4'",
}
for k, c in _YOUON.items():
    for small, v in (("ゃ", "a"), ("ゅ", "M"), ("ぇ", "e"), ("ょ", "o")):
        TABLE[k + small] = f"{c} {v}"
TABLE.update({
    "てぃ": "t' i", "でぃ": "d' i", "とぅ": "t M", "どぅ": "d M",
    "ふぁ": "p\\ a", "ふぃ": "p\\' i", "ふぇ": "p\\ e", "ふぉ": "p\\ o",
    "うぃ": "w i", "うぇ": "w e", "うぉ": "w o", "つぁ": "ts a", "つぇ": "ts e", "つぉ": "ts o",
    "すぃ": "s i", "ずぃ": "dz i", "いぇ": "j e",
})

_VOWEL = {"a": "a", "i": "i", "M": "M", "e": "e", "o": "o"}


def to_hira(s):
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)


def n_by_next(next_ph):
    """「ん」は次の音の子音で読みが変わる（文末・母音の前は N\\）。"""
    c = (next_ph or "").split()[0] if next_ph and len(next_ph.split()) > 1 else ""
    if c in ("t", "d", "n", "ts", "dz", "4", "tS", "dZ", "J"):
        return "n"
    if c in ("m", "m'", "p", "p'", "b", "b'"):
        return "m"
    if c in ("k", "k'", "g", "g'"):
        return "N"
    return "N\\"


def fill_phonemes(notes):
    """ph の無い音符に、歌詞から発音記号を入れる（「ん」は次の音を見て決める）。"""
    prev, auto_n = None, []
    for i, n in enumerate(notes):
        if not n.get("ph"):
            n["ph"] = phoneme(n["lyric"], prev)
            if to_hira(n["lyric"].strip()) == "ん":
                auto_n.append(i)
        prev = n["ph"]
    for i in auto_n:
        notes[i]["ph"] = n_by_next(notes[i + 1]["ph"] if i + 1 < len(notes) else None)
    return notes


def phoneme(lyric, prev_ph=None):
    """1音ぶんの仮名（拗音は2字）を発音記号へ。「ー」は直前の母音。分からなければ KeyError。"""
    k = to_hira(lyric.strip())
    if k == "ー":
        if not prev_ph:
            raise KeyError("ー needs a previous note")
        last = prev_ph.split()[-1].rstrip("'")
        if last in ("N\\", "n", "m", "N", "J"):  # 「ん」の後の「ー」は「ん」のまま伸ばす
            return prev_ph.split()[-1]
        return _VOWEL[last]
    return TABLE[k]
