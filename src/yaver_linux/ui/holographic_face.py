"""Yaver Holografik Yüz — GPU Scene Graph 3B parçacık ve ağ görünümü (GPL-3.0-or-later).

Tamamen özgün, prosedürel 3B insan başı/boyun geometrisi, ince takımyıldız bağlantı çizgileri,
parlak enerji gözleri, yarı saydam karanlık iç yapı, çevrede süzülen parçacıklar ve gerçek
TTS ses seviyesine bağlı konuşma/çene hareketleri. Qt6 QSGGeometryNode ile doğrudan GPU'da çizilir.
"""
from __future__ import annotations

import ctypes
from functools import lru_cache
import math
from PySide6.QtCore import Property, Signal
from PySide6.QtGui import QColor
from PySide6.QtQuick import (
    QQuickItem,
    QSGGeometry,
    QSGGeometryNode,
    QSGNode,
    QSGVertexColorMaterial,
)

_VERTEX_DTYPE_CACHE = None
_HEAD_MESH_CACHE = None


def _ensure_vertex_dtype():
    global _VERTEX_DTYPE_CACHE
    if _VERTEX_DTYPE_CACHE is None:
        import numpy as np
        _VERTEX_DTYPE_CACHE = np.dtype(
            [("x", "<f4"), ("y", "<f4"), ("r", "u1"), ("g", "u1"), ("b", "u1"), ("a", "u1")],
            align=False,
        )
    return _VERTEX_DTYPE_CACHE


@lru_cache(maxsize=1)
def _head_mesh():
    global _HEAD_MESH_CACHE
    _ensure_vertex_dtype()
    _HEAD_MESH_CACHE = _build_holographic_head_geometry()
    return _HEAD_MESH_CACHE


def _ensure_head_mesh():
    return _head_mesh()


def __getattr__(name: str):
    if name == "_HEAD_MESH":
        return _ensure_head_mesh()
    if name == "_VERTEX_DTYPE":
        return _ensure_vertex_dtype()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_HEAD_CY = 0.06    # kafa merkezinin dikey konumu (çene -0.80, tepe 0.92)
_HEAD_B = 0.86     # yarı yükseklik
_HEAD_A = 0.60     # yarı genişlik (kulaklar hariç)
_HEAD_C = 0.70     # yarı derinlik
_EYE_X = 0.215
_EYE_Y = 0.075
_MOUTH_Y = -0.435


def _g(x, s: float):
    import numpy as np
    return np.exp(-(x / s) ** 2)


def _head_section(y):
    """Yükseklik başına (yarı genişlik, yarı derinlik) — oval kafatası, köşeli çene."""
    import numpy as np
    s = np.clip((y - _HEAD_CY) / _HEAD_B, -0.999, 0.999)
    upper = np.sqrt(1.0 - s * s)
    lower = (1.0 - np.abs(s) ** 2.8) ** (1.0 / 2.8)  # süperelips: düz, güçlü çene
    base = np.where(s >= 0.0, upper, lower)
    # Şakaklarda hafif daralma, elmacık kemiklerinde hafif genişleme, çeneye doğru incelme
    temple = 1.0 - 0.05 * _g(y - 0.30, 0.14)
    cheek = 1.0 + 0.035 * _g(y + 0.06, 0.14)
    jaw = 1.0 - 0.16 * np.clip((-0.18 - y) / 0.62, 0.0, 1.0) ** 1.5
    return _HEAD_A * base * temple * cheek * jaw, _HEAD_C * base


def _face_relief(x, y):
    """Ön yüz kabartması (z ofseti) ve detay parlaklığı."""
    import numpy as np
    ax = np.abs(x)
    brow = 0.050 * _g(y - 0.205, 0.06) * _g(ax - 0.20, 0.20)
    socket = -0.105 * _g(ax - _EYE_X, 0.105) * _g(y - _EYE_Y, 0.068)
    eyeball = 0.045 * _g(ax - _EYE_X, 0.055) * _g(y - _EYE_Y, 0.040)
    t = np.clip((0.13 - y) / 0.36, 0.0, 1.0)  # 0 = burun kökü, 1 = burun ucu
    in_nose = (y <= 0.15) & (y >= -0.27)
    bridge = np.where(in_nose, (0.025 + 0.15 * t ** 1.2) * _g(x, 0.040 + 0.040 * t), 0.0)
    tip = 0.060 * _g(x, 0.055) * _g(y + 0.215, 0.050)
    alae = 0.042 * _g(ax - 0.080, 0.035) * _g(y + 0.245, 0.032)
    philtrum = 0.018 * _g(x, 0.030) * _g(y + 0.33, 0.04)
    lip_env = _g(x, 0.15)
    upper_lip = 0.050 * _g(y - (_MOUTH_Y + 0.035), 0.026) * lip_env
    lower_lip = 0.055 * _g(y - (_MOUTH_Y - 0.040), 0.030) * lip_env
    seam = -0.030 * _g(y - _MOUTH_Y, 0.012) * _g(x, 0.13)
    chin = 0.060 * _g(x, 0.15) * _g(y + 0.67, 0.09)
    cheekbone = 0.040 * _g(ax - 0.33, 0.12) * _g(y + 0.04, 0.10)
    z = brow + socket + eyeball + bridge + tip + alae + philtrum + upper_lip + lower_lip + seam + chin + cheekbone
    detail = (
        np.abs(socket) * 5.0 + bridge * 4.5 + tip * 6.0 + alae * 8.0
        + (upper_lip + lower_lip) * 9.0 + brow * 3.0 + chin * 2.0
    )
    return z, np.clip(detail, 0.0, 1.0)


def _surface(theta, y):
    import numpy as np
    a, c = _head_section(y)
    x = a * np.sin(theta)
    z = c * np.cos(theta)
    front = np.clip(np.cos(theta), 0.0, 1.0)
    relief, detail = _face_relief(x, y)
    z = z + relief * np.clip(front * 1.6, 0.0, 1.0)
    return np.stack([x, y, z], axis=1), detail * front, front


def _build_holographic_head_geometry():
    """Referans oranlarında belirlenimci 3B baş/boyun parçacık bulutu, ince bağlantılar ve aura."""
    import numpy as np
    rng = np.random.default_rng(20261214)
    chunks: list[np.ndarray] = []
    brights: list[np.ndarray] = []
    jaws: list[np.ndarray] = []
    kinds: list[np.ndarray] = []

    def jaw_weight(p: np.ndarray, front: np.ndarray) -> np.ndarray:
        x, y = p[:, 0], p[:, 1]
        lower_lip = _g(y - (_MOUTH_Y - 0.040), 0.050) * _g(x, 0.17)
        chin = np.clip((_MOUTH_Y - 0.02 - y) / 0.30, 0.0, 1.0) * _g(x, 0.36) * (y > -0.95)
        upper = -0.15 * _g(y - (_MOUTH_Y + 0.035), 0.030) * _g(x, 0.15)
        w = np.where(y < _MOUTH_Y - 0.005, np.maximum(lower_lip, chin * 0.75), upper)
        return (w * np.clip(front * 2.0, 0.0, 1.0)).astype(np.float32)

    # 1) Baş yüzeyi: önde yoğun, arkada seyrek (koyu yarı saydam iç yapı)
    n = 2600
    theta = rng.uniform(-math.pi, math.pi, n)
    y = rng.uniform(-0.80, 0.92, n)
    keep = (np.cos(theta) > -0.2) | (rng.random(n) < 0.35)
    theta, y = theta[keep], y[keep]
    p, detail, front = _surface(theta, y)
    p[:, :2] += rng.normal(0.0, 0.004, (len(p), 2))
    rim = np.clip((np.abs(np.sin(theta)) - 0.70) / 0.30, 0.0, 1.0)
    crown = np.clip((y - 0.70) / 0.22, 0.0, 1.0)
    chunks.append(p)
    brights.append(np.clip(0.36 + 0.45 * detail + 0.55 * rim + 0.25 * crown, 0.0, 1.0))
    jaws.append(jaw_weight(p, front))
    kinds.append(np.zeros(len(p), np.int32))

    # 2) Yüz detaylarında önem örneklemesi (göz çevresi, burun, dudak) — boncuk zinciri yok
    m = 6000
    theta = rng.uniform(-0.95, 0.95, m)
    y = rng.uniform(-0.75, 0.30, m)
    p, detail, front = _surface(theta, y)
    sel = rng.random(m) < detail ** 1.3 * 0.55
    p, detail, front = p[sel][:900], detail[sel][:900], front[sel][:900]
    p[:, 2] += 0.004
    chunks.append(p)
    brights.append(np.clip(0.48 + 0.40 * detail, 0.0, 1.0))
    jaws.append(jaw_weight(p, front))
    kinds.append(np.ones(len(p), np.int32))

    # 3) Göz kapağı çevresi: badem biçimli, düzensiz yerleşimli parlak parçacıklar
    for sx in (-_EYE_X, _EYE_X):
        u = rng.uniform(0.0, 2.0 * math.pi, 70)
        rr = rng.normal(1.0, 0.10, 70)
        ex = sx + 0.085 * np.cos(u) * rr
        ey = _EYE_Y + 0.040 * np.sin(u) * rr + 0.010 * np.cos(u) * np.sign(sx)
        ez = np.full(70, 0.0)
        pe, _, fe = _surface(np.arcsin(np.clip(ex / _HEAD_A, -0.99, 0.99)), ey)
        pe[:, 0] = ex
        pe[:, 2] += 0.012
        chunks.append(pe)
        brights.append(np.full(70, 0.70, np.float32))
        jaws.append(np.zeros(70, np.float32))
        kinds.append(np.ones(70, np.int32))

    # 3b) Burun sırtı, kanatları ve dudak hatları: dağınık (boncuk dizisi olmayan) kontur parçacıkları
    def scatter(xs: np.ndarray, ys: np.ndarray, sigma: float, bright: float, dz: float) -> None:
        xs = xs + rng.normal(0.0, sigma, len(xs))
        ys = ys + rng.normal(0.0, sigma, len(ys))
        th = np.arcsin(np.clip(xs / _HEAD_A, -0.99, 0.99))
        ps, _d, fr = _surface(th, ys)
        ps[:, 0] = xs
        ps[:, 2] += dz
        chunks.append(ps)
        brights.append(np.full(len(ps), bright, np.float32))
        jaws.append(jaw_weight(ps, fr))
        kinds.append(np.ones(len(ps), np.int32))

    for side in (-1.0, 1.0):
        u = rng.uniform(0.0, 1.0, 32)
        scatter(side * (0.026 + 0.040 * u ** 1.5), 0.08 - 0.27 * u, 0.008, 0.78, 0.006)
        a = rng.uniform(-0.2 * math.pi, 1.15 * math.pi, 22)
        scatter(side * (0.072 + 0.026 * np.cos(a)), -0.235 + 0.022 * np.sin(a), 0.005, 0.90, 0.008)
    a = rng.uniform(0.0, math.pi, 18)
    scatter(0.045 * np.cos(a), -0.205 - 0.030 * np.sin(a) * 0.4, 0.005, 1.0, 0.010)
    u = rng.uniform(-1.0, 1.0, 55)
    bow = 0.012 * np.cos(u * math.pi * 2.0) * np.cos(u * math.pi * 0.5)
    scatter(0.140 * u, _MOUTH_Y + 0.036 * np.cos(u * math.pi * 0.5) ** 0.7 + bow, 0.005, 0.82, 0.010)
    u = rng.uniform(-1.0, 1.0, 45)
    scatter(0.130 * u, _MOUTH_Y - 0.046 * np.cos(u * math.pi * 0.5) ** 0.8, 0.005, 0.80, 0.010)
    u = rng.uniform(-1.0, 1.0, 40)
    scatter(0.145 * u, _MOUTH_Y + 0.004 * np.cos(u * math.pi), 0.003, 0.88, 0.004)

    # 3c) Silüet: dış kontur boyunca yoğun parlak parçacıklar
    k = 650
    side = np.where(rng.random(k) < 0.5, -1.0, 1.0)
    theta = side * np.clip(rng.normal(math.pi * 0.5, 0.16, k), 0.15, math.pi - 0.15)
    y = rng.uniform(-0.80, 0.92, k)
    ps, _d, fr = _surface(theta, y)
    chunks.append(ps * np.array([1.012, 1.0, 1.0], np.float32))
    brights.append(np.clip(0.75 + 0.25 * rng.random(k), 0.0, 1.0).astype(np.float32))
    jaws.append(jaw_weight(ps, fr))
    kinds.append(np.full(k, 3, np.int32))

    # 4) Kulaklar
    for side in (-1.0, 1.0):
        k = 90
        u = rng.uniform(-math.pi * 0.5, math.pi * 0.5, k)
        rr = np.sqrt(rng.uniform(0.25, 1.0, k))
        ey = 0.02 + 0.17 * np.sin(u) * rr
        a, _c = _head_section(ey)
        ex = side * (a + 0.020 + 0.060 * np.cos(u) * rr)
        ez = -0.05 - 0.07 * np.cos(u) * rr + rng.normal(0.0, 0.01, k)
        chunks.append(np.stack([ex, ey, ez], axis=1))
        brights.append(np.clip(0.55 + 0.35 * rr, 0.0, 1.0))
        jaws.append(np.zeros(k, np.float32))
        kinds.append(np.full(k, 2, np.int32))

    # 5) Boyun: çenenin arkasından başlayan, aşağıda genişleyip sönen sütun
    k = 820
    theta = rng.uniform(-math.pi, math.pi, k)
    y = rng.uniform(-1.34, -0.62, k)
    tn = np.clip((-0.55 - y) / 0.75, 0.0, 1.0)
    rx = 0.29 + 0.11 * tn ** 1.6
    rz = 0.25 + 0.05 * tn
    keep = (np.cos(theta) > -0.1) | (rng.random(k) < 0.3)
    keep &= rng.random(k) > tn ** 1.8 * 0.70
    theta, y, tn, rx, rz = theta[keep], y[keep], tn[keep], rx[keep], rz[keep]
    pn = np.stack([rx * np.sin(theta), y, rz * np.cos(theta) - 0.12], axis=1)
    rim = np.clip((np.abs(np.sin(theta)) - 0.75) / 0.25, 0.0, 1.0)
    chunks.append(pn)
    brights.append(np.clip((0.70 + 0.30 * rim) * (1.0 - 0.70 * tn), 0.08, 1.0))
    jaws.append(np.zeros(len(pn), np.float32))
    kinds.append(np.zeros(len(pn), np.int32))

    verts = np.concatenate(chunks).astype(np.float32)
    br_arr = np.concatenate(brights).astype(np.float32)
    jw_arr = np.concatenate(jaws).astype(np.float32)
    kind_arr = np.concatenate(kinds).astype(np.int32)

    # 6) İnce takımyıldız bağlantıları: parça parça en yakın komşu (O(n²) bellek yok)
    n_verts = len(verts)
    max_k = np.where(kind_arr == 1, 2, 3)
    max_d2 = np.where(kind_arr == 1, 0.060 ** 2, 0.105 ** 2)
    edge_set: set[tuple[int, int]] = set()
    for s0 in range(0, n_verts, 256):
        blk = verts[s0:s0 + 256]
        d2 = np.sum((blk[:, None, :] - verts[None, :, :]) ** 2, axis=2)
        d2[np.arange(len(blk)), np.arange(s0, s0 + len(blk))] = 1e9
        nn = np.argpartition(d2, 3, axis=1)[:, :3]
        for bi in range(len(blk)):
            i = s0 + bi
            for jj in nn[bi, : int(max_k[i])]:
                j = int(jj)
                if d2[bi, j] <= max_d2[i]:
                    edge_set.add((i, j) if i < j else (j, i))
    edges = np.asarray(sorted(edge_set), dtype=np.int32)

    # 7) Baş çevresinde yavaşça süzülen enerji parçacıkları
    n_amb = 120
    amb_ang = rng.uniform(0.0, 2.0 * math.pi, size=n_amb).astype(np.float32)
    amb_y = rng.uniform(-1.20, 1.05, size=n_amb).astype(np.float32)
    amb_r = rng.uniform(0.78, 1.40, size=n_amb).astype(np.float32)
    amb_spd = (rng.uniform(0.05, 0.12, size=n_amb) * rng.choice([-1.0, 1.0], size=n_amb)).astype(np.float32)
    amb_phase = rng.uniform(0.0, 2.0 * math.pi, size=n_amb).astype(np.float32)
    amb_size = rng.uniform(0.7, 1.6, size=n_amb).astype(np.float32)

    return {
        "verts": verts,
        "bright": br_arr,
        "jaw": jw_arr,
        "edges": edges,
        "amb_ang": amb_ang,
        "amb_y": amb_y,
        "amb_r": amb_r,
        "amb_spd": amb_spd,
        "amb_phase": amb_phase,
        "amb_size": amb_size,
    }


class HolographicFaceItem(QQuickItem):
    """GPU SceneGraph 3D holographic particle & constellation face for YaverPage."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        import numpy as np
        head_mesh = _ensure_head_mesh()
        vtype = _ensure_vertex_dtype()
        self.setFlag(QQuickItem.Flag.ItemHasContents, True)
        self._time = 0.0
        self._energy = 0.0
        self._speaking = 0.0
        self._busy = 0.0
        self._muted = 0.0
        self._listening = 0.0
        self._c1 = QColor("#2563eb")
        self._c2 = QColor("#38bdf8")

        # Pre-allocate reusable NumPy vertex buffers (zero per-frame heap churn)
        self._n_verts = len(head_mesh["verts"])
        self._n_edges = len(head_mesh["edges"])
        self._n_amb = len(head_mesh["amb_ang"])

        self._line_buf = np.zeros(self._n_edges * 2, dtype=vtype)
        # Each particle = 2 layered diamonds (outer soft halo + crisp core) = 4 triangles = 12 verts
        self._n_total_pts = self._n_verts + self._n_amb
        self._pt_buf = np.zeros(self._n_total_pts * 12, dtype=vtype)
        # Backdrop + 2 glowing 3-layer eyes + speech mouth glow = radial fans
        self._fan_seg = 24
        # 1 head backdrop + 2*(3 eye layers) + 1 mouth glow = 8 fans * 24 triangles * 3 verts
        self._glow_buf = np.zeros(8 * self._fan_seg * 3, dtype=vtype)
        self._fan_angles = np.linspace(0.0, 2.0 * math.pi, self._fan_seg + 1, dtype=np.float32)
        self._fan_cos = np.cos(self._fan_angles)
        self._fan_sin = np.sin(self._fan_angles)

    # --- QML Properties matching YaverPage orb bindings ---
    @Property(float, notify=changed)
    def time(self) -> float:
        return self._time

    @time.setter
    def time(self, val: float) -> None:
        v = float(val)
        if v != self._time:
            self._time = v
            # Baş hareketi çok yavaş: konuşma dışında her iki tikten birinde çiz (~15 kare/sn);
            # konuşurken çene/dudak eşlemesi için her tikte çizilir.
            self._tick = not getattr(self, "_tick", False)
            if self._speaking >= 0.5 or self._tick:
                self.update()

    @Property(float, notify=changed)
    def energy(self) -> float:
        return self._energy

    @energy.setter
    def energy(self, val: float) -> None:
        v = max(0.0, min(1.0, float(val)))
        if v != self._energy:
            self._energy = v
            self.update()

    @Property(float, notify=changed)
    def speaking(self) -> float:
        return self._speaking

    @speaking.setter
    def speaking(self, val: float) -> None:
        v = float(val)
        if v != self._speaking:
            self._speaking = v
            self.update()

    @Property(float, notify=changed)
    def busy(self) -> float:
        return self._busy

    @busy.setter
    def busy(self, val: float) -> None:
        v = float(val)
        if v != self._busy:
            self._busy = v
            self.update()

    @Property(float, notify=changed)
    def muted(self) -> float:
        return self._muted

    @muted.setter
    def muted(self, val: float) -> None:
        v = float(val)
        if v != self._muted:
            self._muted = v
            self.update()

    @Property(float, notify=changed)
    def listening(self) -> float:
        return self._listening

    @listening.setter
    def listening(self, val: float) -> None:
        v = float(val)
        if v != self._listening:
            self._listening = v
            self.update()

    @Property(QColor, notify=changed)
    def c1(self) -> QColor:
        return self._c1

    @c1.setter
    def c1(self, val: QColor) -> None:
        c = QColor(val)
        if c != self._c1:
            self._c1 = c
            self.changed.emit()
            self.update()

    @Property(QColor, notify=changed)
    def c2(self) -> QColor:
        return self._c2

    @c2.setter
    def c2(self, val: QColor) -> None:
        c = QColor(val)
        if c != self._c2:
            self._c2 = c
            self.changed.emit()
            self.update()

    def _fill_radial_fan(
        self,
        offset: int,
        cx: float,
        cy: float,
        rx: float,
        ry: float,
        center_rgba: tuple[int, int, int, int],
        edge_rgba: tuple[int, int, int, int],
    ) -> int:
        seg = self._fan_seg
        end = offset + seg * 3
        sl = self._glow_buf[offset:end]
        c0 = self._fan_cos[:-1]
        s0 = self._fan_sin[:-1]
        c1 = self._fan_cos[1:]
        s1 = self._fan_sin[1:]

        sl["x"][0::3] = cx
        sl["y"][0::3] = cy
        sl["x"][1::3] = cx + rx * c0
        sl["y"][1::3] = cy + ry * s0
        sl["x"][2::3] = cx + rx * c1
        sl["y"][2::3] = cy + ry * s1

        # Premultiplied RGBA for QSGVertexColorMaterial
        cr, cg, cb, ca = center_rgba
        er, eg, eb, ea = edge_rgba
        sl["r"][0::3] = int(cr * ca / 255)
        sl["g"][0::3] = int(cg * ca / 255)
        sl["b"][0::3] = int(cb * ca / 255)
        sl["a"][0::3] = ca
        for k in (1, 2):
            sl["r"][k::3] = int(er * ea / 255)
            sl["g"][k::3] = int(eg * ea / 255)
            sl["b"][k::3] = int(eb * ea / 255)
            sl["a"][k::3] = ea
        return end

    def _compute_frame(self, w: float, h: float) -> None:
        import numpy as np
        head_mesh = _ensure_head_mesh()
        t = self._time
        en = self._energy
        spk = self._speaking
        bsy = self._busy
        mut = self._muted
        lst = self._listening
        calm = 1.0 - 0.38 * mut

        # Colors in 0..255
        c1 = np.array([self._c1.red(), self._c1.green(), self._c1.blue()], dtype=np.float32)
        c2 = np.array([self._c2.red(), self._c2.green(), self._c2.blue()], dtype=np.float32)
        white = np.array([242.0, 250.0, 255.0], dtype=np.float32)
        hot = c2 * (1.0 - 0.45 * spk) + white * (0.45 * spk)

        # Gentle natural 3D head motion (yaw, pitch, roll + subtle breathing bob)
        # Çok hafif, yavaş baş hareketi (sürekli sallanma veya dönme yok)
        motion_amp = 1.0 - 0.6 * mut
        yaw = (0.050 * math.sin(t * 0.33) + 0.015 * math.sin(t * 0.61 + 1.2)) * motion_amp
        pitch = (0.022 * math.sin(t * 0.27 + 0.6) - 0.015 * lst) * motion_amp
        roll = (0.010 * math.sin(t * 0.21 + 2.1)) * motion_amp
        bob_y = (0.008 * math.sin(t * 0.45)) * motion_amp

        cy, sy = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(pitch), math.sin(pitch)
        cr, sr = math.cos(roll), math.sin(roll)

        # Combined 3D rotation matrix R = Rz(roll) @ Rx(pitch) @ Ry(yaw)
        ry_m = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float32)
        rx_m = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]], dtype=np.float32)
        rz_m = np.array([[cr, -sr, 0.0], [sr, cr, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
        rot_m = (rz_m @ rx_m @ ry_m).T  # transpose for row-vector matmul

        # Copy base head vertices & apply real speech-synced jaw/lip articulation
        verts = head_mesh["verts"].copy()
        jaw_w = head_mesh["jaw"]
        # Ağız/çene yalnız konuşurken gerçek çıkış ses düzeyiyle açılır (dinlerken kullanıcının sesiyle oynamaz)
        mouth_open = en * 0.085 * spk
        if mouth_open > 0.001:
            # Lower lip & chin smoothly articulate downward & slightly inward
            verts[:, 1] -= jaw_w * mouth_open
            verts[:, 2] -= np.maximum(0.0, jaw_w) * (mouth_open * 0.30)
        # Subtle living neural micro-ripple when thinking or listening
        if bsy > 0.5 or lst > 0.5:
            wave_amp = 0.010 * bsy + 0.006 * lst
            wave = np.sin(verts[:, 1] * 6.5 - t * (1.8 * bsy + 1.2 * lst) + verts[:, 0] * 3.0)
            verts[:, 2] += wave * wave_amp

        verts[:, 1] += bob_y
        rot_v = verts @ rot_m

        # Perspective projection into widget coordinates
        scale = min(w, h) * 0.385
        cx = w * 0.5
        cy_px = h * 0.46
        cam_d = 3.45
        persp = cam_d / np.maximum(0.8, cam_d - rot_v[:, 2])
        sx = cx + rot_v[:, 0] * scale * persp
        sy_px = cy_px - rot_v[:, 1] * scale * persp  # Qt y-down

        # Depth factor (front = 1.0, back = 0.14 for translucent dark interior)
        z_norm = np.clip((rot_v[:, 2] + 0.85) / 1.75, 0.0, 1.0)
        depth_vis = 0.14 + 0.86 * (z_norm ** 1.35)

        # Neural energy wave pulse across the mesh
        if bsy > 0.5:
            pulse = 0.80 + 0.30 * np.sin(rot_v[:, 1] * 5.0 - t * 1.9)
        elif lst > 0.5:
            pulse = 0.86 + (0.14 + 0.30 * en) * np.cos(np.abs(rot_v[:, 0]) * 5.5 - t * 1.4)
        elif spk > 0.5:
            mouth_boost = np.maximum(0.0, jaw_w) * (0.65 * en)
            pulse = 0.90 + 0.28 * en + mouth_boost
        else:
            pulse = 0.88 + 0.12 * np.sin(rot_v[:, 1] * 3.2 - t * 0.6)

        # --- 1) Constellation wireframe edges (DrawLines) ---
        edges = head_mesh["edges"]
        e0 = edges[:, 0]
        e1 = edges[:, 1]
        self._line_buf["x"][0::2] = sx[e0]
        self._line_buf["y"][0::2] = sy_px[e0]
        self._line_buf["x"][1::2] = sx[e1]
        self._line_buf["y"][1::2] = sy_px[e1]

        e_depth = 0.5 * (depth_vis[e0] + depth_vis[e1])
        e_br = 0.5 * (head_mesh["bright"][e0] + head_mesh["bright"][e1])
        e_pulse = 0.5 * (pulse[e0] + pulse[e1])
        e_alpha = np.clip((0.05 + 0.34 * e_depth * e_br * e_pulse) * calm * 255.0, 3.0, 170.0)
        e_mix = np.clip(e_depth * 0.65 + 0.20 * spk, 0.0, 1.0)
        er = c1[0] * (1.0 - e_mix) + hot[0] * e_mix
        eg = c1[1] * (1.0 - e_mix) + hot[1] * e_mix
        eb = c1[2] * (1.0 - e_mix) + hot[2] * e_mix

        # Premultiplied RGBA
        ea_f = e_alpha / 255.0
        for off in (0, 1):
            self._line_buf["r"][off::2] = np.clip(er * ea_f, 0, 255).astype(np.uint8)
            self._line_buf["g"][off::2] = np.clip(eg * ea_f, 0, 255).astype(np.uint8)
            self._line_buf["b"][off::2] = np.clip(eb * ea_f, 0, 255).astype(np.uint8)
            self._line_buf["a"][off::2] = e_alpha.astype(np.uint8)

        # --- 2) Head mesh particles + ambient aura particles (DrawTriangles, 2-layer glow diamonds) ---
        amb_ang = head_mesh["amb_ang"] + t * head_mesh["amb_spd"] * (1.0 + 0.3 * bsy) * (1.0 - 0.6 * mut)
        amb_x = np.cos(amb_ang) * head_mesh["amb_r"]
        amb_z = np.sin(amb_ang) * head_mesh["amb_r"] * 0.85
        amb_y = head_mesh["amb_y"] + 0.03 * np.sin(t * 0.35 + head_mesh["amb_phase"])
        amb_persp = cam_d / np.maximum(0.9, cam_d - amb_z)
        amb_sx = cx + amb_x * scale * amb_persp
        amb_sy = cy_px - amb_y * scale * amb_persp
        amb_twinkle = 0.25 + 0.50 * (0.5 + 0.5 * np.sin(t * 0.8 + head_mesh["amb_phase"]))
        amb_depth = np.clip((amb_z + 1.4) / 2.8, 0.15, 0.95) * amb_twinkle

        all_sx = np.concatenate([sx, amb_sx])
        all_sy = np.concatenate([sy_px, amb_sy])
        mesh_rad = (0.85 + 1.05 * head_mesh["bright"] * z_norm) * (scale / 220.0) * (1.0 + 0.10 * en * spk)
        amb_rad = head_mesh["amb_size"] * (scale / 220.0)
        all_rad = np.concatenate([mesh_rad, amb_rad])

        mesh_alpha = np.clip((0.28 + 0.90 * depth_vis * head_mesh["bright"] * pulse) * calm * 255.0, 14.0, 255.0)
        amb_alpha = np.clip(amb_depth * 185.0 * calm, 10.0, 210.0)
        all_alpha = np.concatenate([mesh_alpha, amb_alpha])

        mesh_hot_mix = np.clip(z_norm * head_mesh["bright"] * (0.68 + 0.32 * spk), 0.0, 1.0)
        amb_hot_mix = np.full(self._n_amb, 0.55, dtype=np.float32)
        all_mix = np.concatenate([mesh_hot_mix, amb_hot_mix])

        pr = c2[0] * (1.0 - all_mix) + white[0] * all_mix
        pg = c2[1] * (1.0 - all_mix) + white[1] * all_mix
        pb = c2[2] * (1.0 - all_mix) + white[2] * all_mix

        # Fill 2-layer glowing diamond quads (4 triangles = 12 vertices per particle)
        buf = self._pt_buf
        # Layer A (verts 0..5): soft outer halo diamond (2.4x radius, 0.28x alpha)
        hr = all_rad * 2.6
        ha = (all_alpha * 0.22).astype(np.uint8)
        ha_f = ha.astype(np.float32) / 255.0
        h_r = np.clip(c2[0] * ha_f, 0, 255).astype(np.uint8)
        h_g = np.clip(c2[1] * ha_f, 0, 255).astype(np.uint8)
        h_b = np.clip(c2[2] * ha_f, 0, 255).astype(np.uint8)

        # Triangle 1: top, right, bottom; Triangle 2: top, bottom, left
        ox = [0.0, 1.0, 0.0, 0.0, 0.0, -1.0]
        oy = [-1.0, 0.0, 1.0, -1.0, 1.0, 0.0]
        for k in range(6):
            buf["x"][k::12] = all_sx + hr * ox[k]
            buf["y"][k::12] = all_sy + hr * oy[k]
            buf["r"][k::12] = h_r
            buf["g"][k::12] = h_g
            buf["b"][k::12] = h_b
            buf["a"][k::12] = ha

        # Layer B (verts 6..11): crisp bright core diamond (1.0x radius, full alpha)
        ca = all_alpha.astype(np.uint8)
        ca_f = ca.astype(np.float32) / 255.0
        c_r = np.clip(pr * ca_f, 0, 255).astype(np.uint8)
        c_g = np.clip(pg * ca_f, 0, 255).astype(np.uint8)
        c_b = np.clip(pb * ca_f, 0, 255).astype(np.uint8)
        for k in range(6):
            idx = 6 + k
            buf["x"][idx::12] = all_sx + all_rad * ox[k]
            buf["y"][idx::12] = all_sy + all_rad * oy[k]
            buf["r"][idx::12] = c_r
            buf["g"][idx::12] = c_g
            buf["b"][idx::12] = c_b
            buf["a"][idx::12] = ca

        # --- 3) Translucent dark interior backdrop + Bright Glowing Energy Eyes + Mouth Speech Glow ---
        off = 0
        # Subtle atmospheric aura behind head
        off = self._fill_radial_fan(
            off,
            cx,
            cy_px + 0.02 * scale,
            scale * 0.92,
            scale * 1.15,
            (int(c1[0] * 0.25), int(c1[1] * 0.28), int(c1[2] * 0.35), int(92 * calm)),
            (0, 0, 0, 0),
        )

        # Gentle natural micro-blink every ~5.2s (brief 130ms vertical squeeze)
        blink_cycle = (t * 0.19) % 1.0
        blink_y = 1.0
        if blink_cycle > 0.965:
            b_u = (blink_cycle - 0.965) / 0.035
            blink_y = max(0.22, 1.0 - 0.78 * math.sin(b_u * math.pi))

        eye_centers_3d = np.array(
            [[-_EYE_X, _EYE_Y + bob_y, 0.60], [_EYE_X, _EYE_Y + bob_y, 0.60]],
            dtype=np.float32,
        )
        eye_rot = eye_centers_3d @ rot_m
        eye_p = cam_d / np.maximum(0.8, cam_d - eye_rot[:, 2])
        eye_sx = cx + eye_rot[:, 0] * scale * eye_p
        eye_sy = cy_px - eye_rot[:, 1] * scale * eye_p

        eye_boost = (0.90 + 0.25 * en + 0.15 * lst + 0.12 * spk) * calm
        for ei in range(2):
            ex, ey = float(eye_sx[ei]), float(eye_sy[ei])
            ep = float(eye_p[ei])
            # Outer soft orbital energy bloom
            off = self._fill_radial_fan(
                off,
                ex,
                ey,
                scale * 0.135 * ep,
                scale * 0.080 * ep * blink_y,
                (int(c1[0]), int(c1[1]), int(c1[2]), int(min(255, 165 * eye_boost))),
                (int(c1[0]), int(c1[1]), int(c1[2]), 0),
            )
            # Mid glowing cyan/state iris
            off = self._fill_radial_fan(
                off,
                ex,
                ey,
                scale * 0.060 * ep,
                scale * 0.046 * ep * blink_y,
                (int(hot[0]), int(hot[1]), int(hot[2]), int(min(255, 235 * eye_boost))),
                (int(c2[0]), int(c2[1]), int(c2[2]), 0),
            )
            # Bright incandescent energy eye core
            off = self._fill_radial_fan(
                off,
                ex,
                ey,
                scale * 0.028 * ep,
                scale * 0.024 * ep * blink_y,
                (250, 253, 255, int(min(255, 250 * eye_boost))),
                (int(hot[0]), int(hot[1]), int(hot[2]), int(min(255, 120 * eye_boost))),
            )

        # Subtle mouth inner energy glow strictly tied to real speech energy
        mouth_3d = np.array([[0.0, _MOUTH_Y - mouth_open * 0.5 + bob_y, 0.70]], dtype=np.float32) @ rot_m
        mp = float(cam_d / max(0.8, cam_d - float(mouth_3d[0, 2])))
        mx = cx + float(mouth_3d[0, 0]) * scale * mp
        my = cy_px - float(mouth_3d[0, 1]) * scale * mp
        m_alpha = int(min(200, (180 * en * spk) * calm))
        off = self._fill_radial_fan(
            off,
            mx,
            my,
            scale * (0.11 + 0.04 * en * spk) * mp,
            scale * (0.012 + 0.30 * mouth_open) * mp,
            (int(hot[0]), int(hot[1]), int(hot[2]), m_alpha),
            (int(c1[0]), int(c1[1]), int(c1[2]), 0),
        )

    def updatePaintNode(self, old_node, _data):
        w = float(self.width())
        h = float(self.height())
        if w < 10.0 or h < 10.0:
            return old_node

        self._compute_frame(w, h)

        if old_node is None:
            root = QSGNode()
            # Keep AttributeSet alive for the lifetime of the item (PySide6 stores a raw pointer)
            self._sg_attr = QSGGeometry.defaultAttributes_ColoredPoint2D()
            attr = self._sg_attr

            # Child 0: Glows (backdrop + glowing energy eyes + speech mouth glow)
            glow_node = QSGGeometryNode()
            glow_geom = QSGGeometry(attr, len(self._glow_buf))
            glow_geom.setDrawingMode(QSGGeometry.DrawingMode.DrawTriangles)
            glow_node.setGeometry(glow_geom)
            glow_node.setFlag(QSGNode.Flag.OwnsGeometry, True)
            glow_node.setMaterial(QSGVertexColorMaterial())
            glow_node.setFlag(QSGNode.Flag.OwnsMaterial, True)
            glow_node.setFlag(QSGNode.Flag.OwnedByParent, True)
            root.appendChildNode(glow_node)

            # Child 1: Constellation wireframe edges
            line_node = QSGGeometryNode()
            line_geom = QSGGeometry(attr, len(self._line_buf))
            line_geom.setDrawingMode(QSGGeometry.DrawingMode.DrawLines)
            line_geom.setLineWidth(1.0)
            line_node.setGeometry(line_geom)
            line_node.setFlag(QSGNode.Flag.OwnsGeometry, True)
            line_node.setMaterial(QSGVertexColorMaterial())
            line_node.setFlag(QSGNode.Flag.OwnsMaterial, True)
            line_node.setFlag(QSGNode.Flag.OwnedByParent, True)
            root.appendChildNode(line_node)

            # Child 2: Luminous head + ambient energy particles
            pt_node = QSGGeometryNode()
            pt_geom = QSGGeometry(attr, len(self._pt_buf))
            pt_geom.setDrawingMode(QSGGeometry.DrawingMode.DrawTriangles)
            pt_node.setGeometry(pt_geom)
            pt_node.setFlag(QSGNode.Flag.OwnsGeometry, True)
            pt_node.setMaterial(QSGVertexColorMaterial())
            pt_node.setFlag(QSGNode.Flag.OwnsMaterial, True)
            pt_node.setFlag(QSGNode.Flag.OwnedByParent, True)
            root.appendChildNode(pt_node)

            self._sg_children = (glow_node, line_node, pt_node)
        else:
            root = old_node
            glow_node, line_node, pt_node = self._sg_children

        vtype = _ensure_vertex_dtype()
        for node, arr in (
            (glow_node, self._glow_buf),
            (line_node, self._line_buf),
            (pt_node, self._pt_buf),
        ):
            geom = node.geometry()
            if geom is not None and geom.sizeOfVertex() == vtype.itemsize and geom.vertexCount() == len(arr):
                ctypes.memmove(int(geom.vertexData()), arr.ctypes.data, arr.nbytes)
                node.markDirty(QSGNode.DirtyStateBit.DirtyGeometry)

        return root


# Sahibin yerel holografik yüz referansı (depoya girmez; yalnız yerel veri klasöründe durur)
FACE_REFERENCE_NAMES = ("holographic-face.png", "holographic-face.webp", "holographic-face.jpg")
# Referans görselde sol göz x, sağ göz x, göz y, dudak çizgisi y (uv)
FACE_REFERENCE_ANCHORS = (0.376, 0.612, 0.411, 0.651)
# Depodaki özgün GPL-3.0 prosedürel takımyıldız yüz dokusu odakları (tools/generate_holographic_face.py)
BUNDLED_FACE_ASSET = "yaver-face-constellation.png"
BUNDLED_FACE_ANCHORS = (0.382, 0.618, 0.411, 0.651)


def face_reference_url(data_dir) -> str:
    """Yerel referans görsel varsa file:// adresini, yoksa boş metni döndürür."""
    from pathlib import Path
    from PySide6.QtCore import QUrl

    folder = Path(data_dir) / "appearance"
    for name in FACE_REFERENCE_NAMES:
        path = folder / name
        if path.is_file() and path.stat().st_size > 0:
            return QUrl.fromLocalFile(str(path)).toString()
    return ""


def bundled_face_source_url() -> str:
    """Yeni kurulumlar için depodaki özgün GPL-3.0 Holografik Yüz dokusunun file:// adresini döndürür."""
    from pathlib import Path
    from PySide6.QtCore import QUrl

    asset = Path(__file__).resolve().parents[1] / "assets" / BUNDLED_FACE_ASSET
    if asset.is_file() and asset.stat().st_size > 0:
        return QUrl.fromLocalFile(str(asset)).toString()
    return ""
