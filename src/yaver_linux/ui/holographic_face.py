"""Yaver Holografik Yüz — GPU Scene Graph 3B parçacık ve ağ görünümü (GPL-3.0-or-later).

Tamamen özgün, prosedürel 3B insan başı/boyun geometrisi, ince takımyıldız bağlantı çizgileri,
parlak enerji gözleri, yarı saydam karanlık iç yapı, çevrede süzülen parçacıklar ve gerçek
TTS ses seviyesine bağlı konuşma/çene hareketleri. Qt6 QSGGeometryNode ile doğrudan GPU'da çizilir.
"""
from __future__ import annotations

import ctypes
import math
import numpy as np
from PySide6.QtCore import Property, Signal
from PySide6.QtGui import QColor
from PySide6.QtQuick import (
    QQuickItem,
    QSGGeometry,
    QSGGeometryNode,
    QSGNode,
    QSGVertexColorMaterial,
)

_VERTEX_DTYPE = np.dtype(
    [("x", "<f4"), ("y", "<f4"), ("r", "u1"), ("g", "u1"), ("b", "u1"), ("a", "u1")],
    align=False,
)


def _sculpt_head_point(theta: float, v: float) -> tuple[float, float, float, float, float]:
    """Return (x, y, z, feature_bright, jaw_weight) for a sculpted 3D human head & neck.

    theta in [-pi, pi] (0 = front center), v in [-1.22, 1.0] (vertical).
    """
    # Neck cylinder below chin (v < -0.76)
    if v < -0.76:
        t_neck = max(0.0, min(1.0, (-0.76 - v) / 0.46))
        r_x = 0.34 + 0.06 * t_neck
        r_z = 0.32 + 0.04 * t_neck
        x = r_x * math.sin(theta)
        z = r_z * math.cos(theta) - 0.10
        y = v
        # Fade brightness smoothly down the neck
        bright = max(0.18, 0.72 * (1.0 - 0.75 * t_neck))
        return x, y, z, bright, 0.0

    # Normalize head vertical u in [-1, 1] for v in [-0.76, 1.0]
    u = (v + 0.76) / 1.76 * 2.0 - 1.0
    u = max(-0.999, min(0.999, u))
    base_r = math.sqrt(max(0.001, 1.0 - u * u))

    # Cranium vs jawline width sculpting
    if u >= 0.18:
        # Rounded cranium dome with subtle temple indentation
        temple = -0.055 * math.exp(-((u - 0.32) / 0.16) ** 2) * (math.sin(theta) ** 2)
        rx = 0.74 * base_r + temple
        rz = 0.80 * base_r
    else:
        # Face tapers gracefully along cheekbones -> jaw -> chin
        t_low = (0.18 - u) / 1.18  # 0 at brow/cheek, 1 at chin tip
        cheek = 0.045 * math.exp(-((u - 0.02) / 0.15) ** 2)
        jaw_taper = 1.0 - 0.36 * (t_low ** 1.45)
        rx = (0.74 * base_r * jaw_taper) + cheek
        rz = 0.78 * base_r * (1.0 - 0.14 * (t_low ** 1.6))

    x = rx * math.sin(theta)
    z = rz * math.cos(theta)
    y = v

    front_mask = max(0.0, math.cos(theta))
    bright = 0.45
    jaw_weight = 0.0

    if front_mask > 0.15:
        # Brow ridge
        brow = 0.055 * math.exp(-((v - 0.25) / 0.075) ** 2) * math.exp(-(x / 0.44) ** 2)
        z += brow * front_mask

        # Sculpted eye sockets (deep orbital cavities)
        for sx in (-0.255, 0.255):
            de = ((x - sx) / 0.135) ** 2 + ((v - 0.095) / 0.095) ** 2
            socket = -0.135 * math.exp(-de * 1.45)
            z += socket * front_mask
            if 0.65 < de < 1.55:
                bright = max(bright, 0.92)

        # Prominent sculpted nasal bridge + tip + wings
        if -0.26 <= v <= 0.18:
            nose_bridge = 0.175 * math.exp(-(x / 0.068) ** 2) * math.exp(-((v + 0.07) / 0.175) ** 2)
            nose_tip = 0.095 * math.exp(-(x / 0.078) ** 2) * math.exp(-((v + 0.165) / 0.058) ** 2)
            alae = 0.045 * (
                math.exp(-(((abs(x) - 0.088) / 0.042) ** 2 + ((v + 0.185) / 0.036) ** 2))
            )
            z += (nose_bridge + nose_tip + alae) * front_mask
            if abs(x) < 0.12 and -0.22 <= v <= 0.14:
                bright = max(bright, 0.95)

        # Cheekbones highlight
        for sx in (-0.38, 0.38):
            dc = ((x - sx) / 0.16) ** 2 + ((v + 0.08) / 0.13) ** 2
            z += 0.045 * math.exp(-dc) * front_mask

        # Upper lip & lower lip contours
        mouth_x = x / 0.215
        if abs(mouth_x) < 1.35:
            lip_env = math.exp(-(mouth_x ** 2) * 1.15)
            upper_lip = 0.078 * math.exp(-((v + 0.355) / 0.036) ** 2) * lip_env
            lower_lip = 0.074 * math.exp(-((v + 0.425) / 0.038) ** 2) * lip_env
            mouth_seam = -0.045 * math.exp(-((v + 0.390) / 0.018) ** 2) * lip_env
            z += (upper_lip + lower_lip + mouth_seam) * front_mask
            if abs(x) < 0.22 and -0.47 <= v <= -0.32:
                bright = max(bright, 0.92)

        # Chin prominence
        chin = 0.068 * math.exp(-(x / 0.19) ** 2) * math.exp(-((v + 0.65) / 0.11) ** 2)
        z += chin * front_mask

    # Jaw & lip articulation weights for real speech animation
    if v < -0.37 and front_mask > 0.10:
        # Lower lip moves most cleanly; chin & lower jaw follow naturally
        lip_focus = math.exp(-((x / 0.24) ** 2)) * math.exp(-((v + 0.435) / 0.085) ** 2)
        chin_follow = math.exp(-((x / 0.42) ** 2)) * max(0.0, min(1.0, (-0.42 - v) / 0.34))
        jaw_weight = max(lip_focus * 1.0, chin_follow * 0.58)
    elif -0.37 <= v <= -0.31 and abs(x) < 0.22 and front_mask > 0.2:
        jaw_weight = -0.16 * math.exp(-(x / 0.18) ** 2)  # subtle upper lip lift

    # Outer silhouette rim boost (gives the iconic glowing holographic contour)
    rim_factor = abs(math.sin(theta))
    if rim_factor > 0.72:
        bright = max(bright, 0.72 + 0.28 * ((rim_factor - 0.72) / 0.28))
    if v > 0.76:
        bright = max(bright, 0.88)

    return x, y, z, bright, jaw_weight


def _build_holographic_head_geometry() -> dict[str, np.ndarray]:
    """Build deterministic procedural 3D head mesh, constellation edges, and ambient particles."""
    rng = np.random.default_rng(20261214)
    pts: list[tuple[float, float, float]] = []
    brights: list[float] = []
    jaws: list[float] = []
    kinds: list[int] = []  # 0=head mesh, 1=feature contour, 2=ear, 3=dense rim sparkle

    # 1) Dense organic Fibonacci-jittered head & neck cloud
    rows = 32
    for r_i in range(rows):
        v = -1.20 + (2.18 * r_i / (rows - 1))
        if v < -0.76:
            cols = 18
        elif v > 0.72:
            cols = max(10, int(28 * math.cos((v - 0.72) / 0.32 * math.pi * 0.45)))
        else:
            cols = 30
        for c_i in range(cols):
            base_t = -math.pi + (2.0 * math.pi * (c_i + 0.5 * (r_i % 2)) / cols)
            jitter_t = float(rng.uniform(-0.075, 0.075))
            jitter_v = float(rng.uniform(-0.025, 0.025))
            tv = max(-1.24, min(0.985, v + jitter_v))
            tt = base_t + jitter_t
            # Keep back hemisphere sparser for dark translucent interior
            if math.cos(tt) < -0.35 and (c_i + r_i) % 2 == 0:
                continue
            x, y, z, br, jw = _sculpt_head_point(tt, tv)
            # Soft exponential fade at bottom of neck (no hard horizontal edge)
            if tv < -0.92:
                neck_fade = max(0.08, 1.0 - ((-0.92 - tv) / 0.34) ** 1.35)
                br *= neck_fade
                if rng.random() > neck_fade + 0.20:
                    continue
            pts.append((x, y, z))
            brights.append(br)
            jaws.append(jw)
            kinds.append(0)

    # 2) Luminous outer silhouette particle cluster (iconic glowing holographic rim)
    for _ in range(170):
        tv = float(rng.uniform(-1.12, 0.98))
        side = -1.0 if rng.random() < 0.5 else 1.0
        # Concentrate around silhouette angle |theta| ~ pi/2
        tt = side * float(rng.normal(math.pi * 0.48, 0.22))
        x, y, z, br, jw = _sculpt_head_point(tt, tv)
        radial_jitter = float(rng.uniform(0.985, 1.035))
        x *= radial_jitter
        z *= radial_jitter
        rim_br = min(1.0, br * 1.18 + 0.12)
        if tv < -0.92:
            rim_br *= max(0.12, 1.0 - ((-0.92 - tv) / 0.34))
        pts.append((x, y, z))
        brights.append(rim_br)
        jaws.append(jw)
        kinds.append(3)

    # 3) Natural almond-shaped eyes & brow arches (organic particle placement, no uniform beads)
    for sx in (-0.252, 0.252):
        sign = -1.0 if sx < 0 else 1.0
        # Upper & lower almond eyelid arcs
        for k in range(18):
            u = -1.0 + 2.0 * k / 17.0  # -1 = inner/outer corner
            arch = math.cos(u * math.pi * 0.5)
            ex = sx + 0.138 * u
            # Upper lid: higher & slightly arched outward
            uy = 0.098 + (0.058 * arch) + 0.008 * sign * u + float(rng.uniform(-0.005, 0.005))
            uz = 0.652 - 0.045 * (u ** 2)
            pts.append((ex, uy, uz))
            brights.append(0.95)
            jaws.append(0.0)
            kinds.append(1)
            # Lower lid: gentler curve
            if k % 2 == 0:
                ly = 0.092 - (0.040 * arch) + float(rng.uniform(-0.004, 0.004))
                pts.append((ex, ly, uz - 0.006))
                brights.append(0.84)
                jaws.append(0.0)
                kinds.append(1)
        # Subtle brow ridge arc
        for k in range(8):
            u = -1.0 + 2.0 * k / 7.0
            bx = sx + 0.165 * u
            by = 0.225 + 0.035 * math.cos(u * math.pi * 0.48) - 0.012 * sign * u
            bz = 0.695 - 0.05 * (u ** 2)
            pts.append((bx, by, bz))
            brights.append(0.82)
            jaws.append(0.0)
            kinds.append(1)

    # 4) Organic sculpted luminous nose (narrow glowing bridge flaring smoothly into tip & wings)
    for _ in range(52):
        t = float(rng.uniform(0.0, 1.0))  # 0 = between eyes, 1 = nose tip/base
        ny = 0.14 - 0.34 * t
        width = 0.022 + 0.078 * (t ** 1.65)
        nx = float(rng.normal(0.0, width * 0.52))
        nx = max(-width * 1.15, min(width * 1.15, nx))
        ridge = math.exp(-(nx / max(0.028, width * 0.65)) ** 2)
        nz = 0.72 + (0.145 * math.sin(t * math.pi * 0.82) + 0.045 * (t ** 2)) * ridge
        br = 0.80 + 0.20 * ridge * (0.65 + 0.35 * t)
        pts.append((nx, ny, nz))
        brights.append(min(1.0, br))
        jaws.append(0.0)
        kinds.append(1)

    # 5) Refined Cupid's-bow lips (articulated smoothly during real speech)
    for k in range(15):
        u = -1.0 + 2.0 * k / 14.0
        lx = 0.188 * u
        arch = math.cos(u * math.pi * 0.5)
        cupid = 0.016 * math.cos(u * math.pi * 2.1) * arch
        # Upper lip
        uy = -0.352 + 0.024 * arch + cupid + float(rng.uniform(-0.004, 0.004))
        uz = 0.735 - 0.105 * (u ** 2)
        pts.append((lx, uy, uz))
        brights.append(0.82 + 0.18 * arch)
        jaws.append(-0.18 * arch)
        kinds.append(1)
        # Lower lip
        ly = -0.408 - 0.032 * arch + float(rng.uniform(-0.004, 0.004))
        lz = 0.728 - 0.105 * (u ** 2)
        pts.append((lx, ly, lz))
        brights.append(0.84 + 0.16 * arch)
        jaws.append(1.0 * arch)
        kinds.append(1)

    # 6) Sculpted ears (left & right silhouette arcs)
    for sx in (-1.0, 1.0):
        for k in range(12):
            ang = -math.pi * 0.55 + math.pi * 1.10 * k / 11.0
            ex = sx * (0.695 + 0.088 * math.cos(ang) + float(rng.uniform(-0.012, 0.012)))
            ey = -0.01 + 0.182 * math.sin(ang) + float(rng.uniform(-0.012, 0.012))
            ez = -0.07 - 0.05 * math.cos(ang)
            pts.append((ex, ey, ez))
            brights.append(0.88)
            jaws.append(0.0)
            kinds.append(2)

    verts = np.asarray(pts, dtype=np.float32)
    br_arr = np.asarray(brights, dtype=np.float32)
    jw_arr = np.asarray(jaws, dtype=np.float32)
    kind_arr = np.asarray(kinds, dtype=np.int32)

    # 7) Build delicate 3D constellation edges (fine spiderweb connections, never cluttered)
    n_verts = len(verts)
    diff = verts[:, None, :] - verts[None, :, :]
    dist2 = np.sum(diff * diff, axis=2)
    np.fill_diagonal(dist2, 1e9)

    edge_set: set[tuple[int, int]] = set()
    for i in range(n_verts):
        k_kind = int(kind_arr[i])
        if k_kind == 3:
            max_k = 2
            max_d2 = 0.165 ** 2
        elif k_kind == 1:
            max_k = 2
            max_d2 = 0.115 ** 2
        else:
            max_k = 3
            max_d2 = 0.225 ** 2
        nn = np.argpartition(dist2[i], max_k)[:max_k]
        for j in nn:
            jj = int(j)
            if dist2[i, jj] <= max_d2:
                a, b = (i, jj) if i < jj else (jj, i)
                edge_set.add((a, b))
    edges = np.asarray(sorted(edge_set), dtype=np.int32)

    # 8) Ambient floating energy particles around the head & neck
    n_amb = 110
    amb_ang = rng.uniform(0.0, 2.0 * math.pi, size=n_amb).astype(np.float32)
    amb_y = rng.uniform(-1.18, 1.08, size=n_amb).astype(np.float32)
    amb_r = rng.uniform(0.75, 1.42, size=n_amb).astype(np.float32)
    amb_spd = rng.uniform(0.14, 0.36, size=n_amb).astype(np.float32) * rng.choice([-1.0, 1.0], size=n_amb).astype(np.float32)
    amb_phase = rng.uniform(0.0, 2.0 * math.pi, size=n_amb).astype(np.float32)
    amb_size = rng.uniform(1.1, 2.5, size=n_amb).astype(np.float32)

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


_HEAD_MESH = _build_holographic_head_geometry()


class HolographicFaceItem(QQuickItem):
    """GPU SceneGraph 3D holographic particle & constellation face for YaverPage."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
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
        self._n_verts = len(_HEAD_MESH["verts"])
        self._n_edges = len(_HEAD_MESH["edges"])
        self._n_amb = len(_HEAD_MESH["amb_ang"])

        self._line_buf = np.zeros(self._n_edges * 2, dtype=_VERTEX_DTYPE)
        # Each particle = 2 layered diamonds (outer soft halo + crisp core) = 4 triangles = 12 verts
        self._n_total_pts = self._n_verts + self._n_amb
        self._pt_buf = np.zeros(self._n_total_pts * 12, dtype=_VERTEX_DTYPE)
        # Backdrop + 2 glowing 3-layer eyes + speech mouth glow = radial fans
        self._fan_seg = 24
        # 1 head backdrop + 2*(3 eye layers) + 1 mouth glow = 8 fans * 24 triangles * 3 verts
        self._glow_buf = np.zeros(8 * self._fan_seg * 3, dtype=_VERTEX_DTYPE)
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
        motion_amp = (1.0 - 0.65 * mut) * (1.0 + 0.25 * spk + 0.20 * lst)
        yaw = (0.145 * math.sin(t * 0.48) + 0.055 * math.sin(t * 0.91 + 1.2)) * motion_amp
        pitch = (0.065 * math.sin(t * 0.37 + 0.6) - 0.03 * lst + 0.035 * en * spk) * motion_amp
        roll = (0.032 * math.sin(t * 0.31 + 2.1)) * motion_amp
        bob_y = (0.018 * math.sin(t * 0.85)) * motion_amp

        cy, sy = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(pitch), math.sin(pitch)
        cr, sr = math.cos(roll), math.sin(roll)

        # Combined 3D rotation matrix R = Rz(roll) @ Rx(pitch) @ Ry(yaw)
        ry_m = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float32)
        rx_m = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]], dtype=np.float32)
        rz_m = np.array([[cr, -sr, 0.0], [sr, cr, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
        rot_m = (rz_m @ rx_m @ ry_m).T  # transpose for row-vector matmul

        # Copy base head vertices & apply real speech-synced jaw/lip articulation
        verts = _HEAD_MESH["verts"].copy()
        jaw_w = _HEAD_MESH["jaw"]
        mouth_open = en * (0.20 * spk + 0.04 * lst)
        if mouth_open > 0.001:
            # Lower lip & chin smoothly articulate downward & slightly inward
            verts[:, 1] -= jaw_w * mouth_open
            verts[:, 2] -= np.maximum(0.0, jaw_w) * (mouth_open * 0.22)
        # Subtle living neural micro-ripple when thinking or listening
        if bsy > 0.5 or lst > 0.5:
            wave_amp = 0.016 * bsy + (0.010 + 0.025 * en) * lst
            wave = np.sin(verts[:, 1] * 6.5 - t * (4.2 * bsy + 2.8 * lst) + verts[:, 0] * 3.0)
            verts[:, 2] += wave * wave_amp

        verts[:, 1] += bob_y
        rot_v = verts @ rot_m

        # Perspective projection into widget coordinates
        scale = min(w, h) * 0.37
        cx = w * 0.5
        cy_px = h * 0.475
        cam_d = 3.45
        persp = cam_d / np.maximum(0.8, cam_d - rot_v[:, 2])
        sx = cx + rot_v[:, 0] * scale * persp
        sy_px = cy_px - rot_v[:, 1] * scale * persp  # Qt y-down

        # Depth factor (front = 1.0, back = 0.14 for translucent dark interior)
        z_norm = np.clip((rot_v[:, 2] + 0.85) / 1.75, 0.0, 1.0)
        depth_vis = 0.14 + 0.86 * (z_norm ** 1.35)

        # Neural energy wave pulse across the mesh
        if bsy > 0.5:
            pulse = 0.72 + 0.48 * np.sin(rot_v[:, 1] * 5.0 - t * 4.8)
        elif lst > 0.5:
            pulse = 0.82 + (0.25 + 0.55 * en) * np.cos(np.abs(rot_v[:, 0]) * 5.5 - t * 3.6)
        elif spk > 0.5:
            mouth_boost = np.maximum(0.0, jaw_w) * (0.65 * en)
            pulse = 0.90 + 0.28 * en + mouth_boost
        else:
            pulse = 0.84 + 0.16 * np.sin(rot_v[:, 1] * 3.2 - t * 1.4)

        # --- 1) Constellation wireframe edges (DrawLines) ---
        edges = _HEAD_MESH["edges"]
        e0 = edges[:, 0]
        e1 = edges[:, 1]
        self._line_buf["x"][0::2] = sx[e0]
        self._line_buf["y"][0::2] = sy_px[e0]
        self._line_buf["x"][1::2] = sx[e1]
        self._line_buf["y"][1::2] = sy_px[e1]

        e_depth = 0.5 * (depth_vis[e0] + depth_vis[e1])
        e_br = 0.5 * (_HEAD_MESH["bright"][e0] + _HEAD_MESH["bright"][e1])
        e_pulse = 0.5 * (pulse[e0] + pulse[e1])
        e_alpha = np.clip((0.12 + 0.44 * e_depth * e_br * e_pulse) * calm * 255.0, 4.0, 210.0)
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
        amb_ang = _HEAD_MESH["amb_ang"] + t * _HEAD_MESH["amb_spd"] * (1.0 + 0.5 * bsy + 0.5 * en) * (1.0 - 0.6 * mut)
        amb_x = np.cos(amb_ang) * _HEAD_MESH["amb_r"]
        amb_z = np.sin(amb_ang) * _HEAD_MESH["amb_r"] * 0.85
        amb_y = _HEAD_MESH["amb_y"] + 0.04 * np.sin(t * 0.9 + _HEAD_MESH["amb_phase"])
        amb_persp = cam_d / np.maximum(0.9, cam_d - amb_z)
        amb_sx = cx + amb_x * scale * amb_persp
        amb_sy = cy_px - amb_y * scale * amb_persp
        amb_twinkle = 0.25 + 0.55 * (0.5 + 0.5 * np.sin(t * 1.9 + _HEAD_MESH["amb_phase"]))
        amb_depth = np.clip((amb_z + 1.4) / 2.8, 0.15, 0.95) * amb_twinkle

        all_sx = np.concatenate([sx, amb_sx])
        all_sy = np.concatenate([sy_px, amb_sy])
        mesh_rad = (1.35 + 1.45 * _HEAD_MESH["bright"] * z_norm) * (scale / 220.0) * (1.0 + 0.22 * en)
        amb_rad = _HEAD_MESH["amb_size"] * (scale / 220.0)
        all_rad = np.concatenate([mesh_rad, amb_rad])

        mesh_alpha = np.clip((0.20 + 0.80 * depth_vis * _HEAD_MESH["bright"] * pulse) * calm * 255.0, 12.0, 255.0)
        amb_alpha = np.clip(amb_depth * 185.0 * calm, 10.0, 210.0)
        all_alpha = np.concatenate([mesh_alpha, amb_alpha])

        mesh_hot_mix = np.clip(z_norm * _HEAD_MESH["bright"] * (0.68 + 0.32 * spk), 0.0, 1.0)
        amb_hot_mix = np.full(self._n_amb, 0.55, dtype=np.float32)
        all_mix = np.concatenate([mesh_hot_mix, amb_hot_mix])

        pr = c2[0] * (1.0 - all_mix) + white[0] * all_mix
        pg = c2[1] * (1.0 - all_mix) + white[1] * all_mix
        pb = c2[2] * (1.0 - all_mix) + white[2] * all_mix

        # Fill 2-layer glowing diamond quads (4 triangles = 12 vertices per particle)
        buf = self._pt_buf
        # Layer A (verts 0..5): soft outer halo diamond (2.4x radius, 0.28x alpha)
        hr = all_rad * 2.45
        ha = (all_alpha * 0.28).astype(np.uint8)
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
            [[-0.252, 0.095 + bob_y, 0.625], [0.252, 0.095 + bob_y, 0.625]],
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
                scale * 0.145 * ep,
                scale * 0.088 * ep * blink_y,
                (int(c1[0]), int(c1[1]), int(c1[2]), int(min(255, 165 * eye_boost))),
                (int(c1[0]), int(c1[1]), int(c1[2]), 0),
            )
            # Mid glowing cyan/state iris
            off = self._fill_radial_fan(
                off,
                ex,
                ey,
                scale * 0.068 * ep,
                scale * 0.052 * ep * blink_y,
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
        mouth_3d = np.array([[0.0, -0.39 - mouth_open * 0.45 + bob_y, 0.69]], dtype=np.float32) @ rot_m
        mp = float(cam_d / max(0.8, cam_d - float(mouth_3d[0, 2])))
        mx = cx + float(mouth_3d[0, 0]) * scale * mp
        my = cy_px - float(mouth_3d[0, 1]) * scale * mp
        m_alpha = int(min(220, (22 + 195 * en * spk) * calm))
        off = self._fill_radial_fan(
            off,
            mx,
            my,
            scale * (0.14 + 0.07 * en * spk) * mp,
            scale * (0.028 + 0.075 * mouth_open) * mp,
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

        for node, arr in (
            (glow_node, self._glow_buf),
            (line_node, self._line_buf),
            (pt_node, self._pt_buf),
        ):
            geom = node.geometry()
            if geom is not None and geom.sizeOfVertex() == _VERTEX_DTYPE.itemsize and geom.vertexCount() == len(arr):
                ctypes.memmove(int(geom.vertexData()), arr.ctypes.data, arr.nbytes)
                node.markDirty(QSGNode.DirtyStateBit.DirtyGeometry)

        return root
