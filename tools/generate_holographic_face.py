#!/usr/bin/env python3
"""Yaver Linux — Özgün, belirlenimci Holografik Yüz dokusu üreticisi (GPL-3.0-or-later).

Hiçbir harici telifli görsele dayanmadan, tamamen matematiksel 3B baş/yüz yüzey modeli,
ince takımyıldız bağlantı ağı, kenar Fresnel parıltısı ve yumuşak optik parçacık dokusuyla
1024x1024 saydam zeminli PNG üretir. Üretilen görsel `yaver_face.frag.qsb` GPU
gölgelendiricisinin odak noktalarıyla birebir hizalıdır.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

# yaver_face.frag.qsb ile uyumlu göz ve dudak odak noktaları (sol göz x, sağ göz x, göz y, ağız y)
DEFAULT_FACE_ANCHORS = (0.382, 0.618, 0.411, 0.651)


def _gauss(x: np.ndarray, sigma: float) -> np.ndarray:
    return np.exp(-((x / sigma) ** 2))


def _head_radii(y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Dikey konuma (y ∈ [-0.84, 0.94]) göre anatomik baş yarı genişliği ve derinliği."""
    cy, b = 0.08, 0.86
    s = np.clip((y - cy) / b, -0.999, 0.999)
    upper = (1.0 - np.abs(s) ** 2.5) ** (1.0 / 2.5)
    lower = (1.0 - np.abs(s) ** 2.45) ** (1.0 / 2.45)
    base = np.where(s >= 0.0, upper, lower)
    temple = 1.0 - 0.045 * _gauss(y - 0.28, 0.14)
    cheek = 1.0 + 0.015 * _gauss(y + 0.02, 0.14)
    jaw_taper = 1.0 - 0.13 * np.clip((-0.10 - y) / 0.68, 0.0, 1.0) ** 1.35
    a = 0.480 * base * temple * cheek * jaw_taper
    c = 0.66 * base
    return a, c


def _relief(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Ön yüz anatomik kabartması (z ofseti) ve ince detay parlaklığı (0..1)."""
    ax = np.abs(x)
    eye_x, eye_y, mouth_y = 0.212, 0.135, -0.345

    brow = 0.048 * _gauss(y - (eye_y + 0.105 - 0.16 * (ax - eye_x) ** 2), 0.036) * _gauss(ax - eye_x, 0.13)
    socket = -0.105 * _gauss(ax - eye_x, 0.095) * _gauss(y - eye_y, 0.058)
    eyelid_u = 0.034 * _gauss(y - (eye_y + 0.032 - 0.34 * (ax - eye_x) ** 2), 0.013) * _gauss(ax - eye_x, 0.075)
    eyelid_l = 0.022 * _gauss(y - (eye_y - 0.030 + 0.26 * (ax - eye_x) ** 2), 0.013) * _gauss(ax - eye_x, 0.070)
    eyeball = 0.052 * _gauss(ax - eye_x, 0.046) * _gauss(y - eye_y, 0.034)

    t_nose = np.clip((0.16 - y) / 0.33, 0.0, 1.0)
    in_nose = (y <= 0.18) & (y >= -0.19)
    bridge = np.where(in_nose, (0.028 + 0.155 * (t_nose ** 1.15)) * _gauss(x, 0.030 + 0.034 * t_nose), 0.0)
    tip = 0.068 * _gauss(x, 0.044) * _gauss(y + 0.145, 0.040)
    alae = 0.044 * _gauss(ax - 0.070, 0.026) * _gauss(y + 0.168, 0.022)
    philtrum = 0.016 * _gauss(x, 0.024) * _gauss(y + 0.250, 0.034)

    cupid = 0.010 * _gauss(ax - 0.032, 0.022)
    upper_lip = (0.050 + cupid) * _gauss(y - (mouth_y + 0.030), 0.019) * _gauss(x, 0.145)
    lower_lip = 0.058 * _gauss(y - (mouth_y - 0.034), 0.023) * _gauss(x, 0.130)
    seam = -0.034 * _gauss(y - mouth_y, 0.010) * _gauss(x, 0.138)

    cheekbone = 0.042 * _gauss(ax - 0.30, 0.11) * _gauss(y + 0.02, 0.10)
    chin = 0.060 * _gauss(x, 0.135) * _gauss(y + 0.60, 0.090)

    z = brow + socket + eyelid_u + eyelid_l + eyeball + bridge + tip + alae + philtrum + upper_lip + lower_lip + seam + cheekbone + chin
    detail = (
        np.abs(socket) * 3.2
        + (eyelid_u + eyelid_l) * 11.0
        + bridge * 4.8
        + tip * 6.0
        + alae * 7.2
        + (upper_lip + lower_lip) * 8.0
        + brow * 4.2
        + cheekbone * 3.5
        + chin * 2.2
    )
    return z, np.clip(detail, 0.0, 1.0)


def _sample_head_surface(rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """Dengeli 3B düğüm ağı (ince ön kafes + zarif kenar parıltısı)."""
    pts: list[np.ndarray] = []
    bright: list[np.ndarray] = []
    sizes: list[np.ndarray] = []

    def add_surface(theta: np.ndarray, y: np.ndarray, jitter: float = 0.005, boost=0.0, sz_mul=1.0) -> None:
        a, c = _head_radii(y)
        x = a * np.sin(theta)
        z = c * np.cos(theta)
        front = np.clip(np.cos(theta), 0.0, 1.0)
        dz, det = _relief(x, y)
        z = z + dz * np.clip(front * 1.65, 0.0, 1.0)
        p = np.stack([x, y, z], axis=1)
        if jitter > 0:
            p[:, :2] += rng.normal(0.0, jitter, (len(p), 2))
        rim = np.clip((np.abs(np.sin(theta)) - 0.72) / 0.28, 0.0, 1.0)
        crown = np.clip((y - 0.70) / 0.24, 0.0, 1.0)
        b_val = np.clip(0.28 + 0.44 * det * front + 0.42 * (rim ** 1.4) + 0.28 * crown + boost, 0.14, 0.96)
        s_val = (0.55 + 0.48 * rim + 0.30 * crown + 0.32 * det * front) * sz_mul
        pts.append(p)
        bright.append(b_val)
        sizes.append(s_val)

    # 1. Yapısal jeodezik benzeri ön ve yan kafes (boşluksuz takımyıldız ağı)
    ys_grid = np.linspace(-0.76, 0.90, 21)
    th_list, y_list = [], []
    for idx, yv in enumerate(ys_grid):
        a_v, _ = _head_radii(np.array([yv]))
        n_ring = max(12, int(round(30 * float(a_v[0]) / 0.468)))
        offset = (0.5 if idx % 2 else 0.0) * (math.pi / n_ring)
        ths = np.linspace(-math.pi * 0.52, math.pi * 0.52, n_ring) + offset
        th_list.append(ths + rng.normal(0.0, 0.055, n_ring))
        y_list.append(np.full(n_ring, yv) + rng.normal(0.0, 0.020, n_ring))
    add_surface(np.concatenate(th_list), np.concatenate(y_list), jitter=0.006, boost=0.16, sz_mul=1.15)

    n_lattice = len(pts[0])

    # 2. Doğal organik detay serpiştirmesi (yüz + kenar)
    n_org = 420
    theta = rng.uniform(-math.pi * 0.54, math.pi * 0.54, n_org)
    y = rng.uniform(-0.78, 0.92, n_org)
    add_surface(theta, y, jitter=0.006, boost=0.0, sz_mul=0.78)

    # 3. Zarif siluet ve taç parçacıkları
    n_rim = 1050
    side = rng.choice([-1.0, 1.0], n_rim)
    th_rim = side * (math.pi * 0.5 - np.abs(rng.normal(0.0, 0.42, n_rim)))
    y_rim = rng.uniform(-0.70, 0.90, n_rim)
    add_surface(th_rim, y_rim, jitter=0.013, boost=rng.uniform(-0.32, 0.10, n_rim), sz_mul=rng.uniform(0.55, 1.45, n_rim))
    n_top = 420  # saç çizgisi yerine yoğun ışıklı taç
    add_surface(rng.uniform(-math.pi * 0.5, math.pi * 0.5, n_top), 0.94 - np.abs(rng.normal(0.0, 0.16, n_top)), jitter=0.012, boost=rng.uniform(-0.30, 0.10, n_top), sz_mul=rng.uniform(0.55, 1.35, n_top))

    # 4. Yüz özellikleri (burun sırtı, göz kapakları, dudaklar)
    n_nose = 330
    y_n = rng.uniform(-0.19, 0.18, n_nose)
    x_n = rng.choice([-1.0, 1.0], n_nose) * (0.022 + 0.055 * np.clip((0.16 - y_n) / 0.33, 0.0, 1.0)) + rng.normal(0.0, 0.011, n_nose)
    th_n = np.arcsin(np.clip(x_n / np.maximum(_head_radii(y_n)[0], 0.1), -0.95, 0.95))
    add_surface(th_n, y_n, jitter=0.0025, boost=0.18, sz_mul=0.72)

    n_lips = 260
    u_l = rng.uniform(-1.0, 1.0, n_lips)
    x_l = u_l * 0.160
    band = rng.choice([-1.0, 0.0, 1.0], n_lips, p=[0.4, 0.2, 0.4])
    y_l = -0.345 + band * (0.028 * np.sqrt(np.maximum(0.0, 1.0 - u_l * u_l))) + rng.normal(0.0, 0.005, n_lips)
    th_l = np.arcsin(np.clip(x_l / np.maximum(_head_radii(y_l)[0], 0.1), -0.95, 0.95))
    add_surface(th_l, y_l, jitter=0.002, boost=0.18, sz_mul=0.68)

    for sign in (-1.0, 1.0):
        ang = np.linspace(0, 2 * math.pi, 72, endpoint=False) + rng.normal(0, 0.03, 72)
        ex = sign * 0.212 + 0.088 * np.cos(ang)
        ey = 0.135 + 0.038 * np.sin(ang)
        th_e = np.arcsin(np.clip(ex / np.maximum(_head_radii(ey)[0], 0.1), -0.95, 0.95))
        add_surface(th_e, ey, jitter=0.002, boost=0.22, sz_mul=0.68)

    # 5. İnce kulak konturu
    for sign in (-1.0, 1.0):
        n_ear = 190
        t = rng.uniform(-1.0, 1.0, n_ear)
        ey = 0.02 + 0.18 * t
        a_e, _ = _head_radii(ey)
        ex = sign * (a_e + (0.012 + 0.062 * (1.0 - t * t)) * rng.uniform(0.25, 1.05, n_ear))
        ez = -0.08 + rng.normal(0.0, 0.03, n_ear)
        pts.append(np.stack([ex, ey, ez], axis=1))
        bright.append(rng.uniform(0.22, 0.72, n_ear))
        sizes.append(rng.uniform(0.6, 1.2, n_ear))

    # 6. Boyun silindiri
    n_neck = 900
    th_nk = np.where(rng.random(n_neck) < 0.55, rng.choice([-1.0, 1.0], n_neck) * (math.pi * 0.5 - np.abs(rng.normal(0.0, 0.22, n_neck))),
                     rng.uniform(-math.pi * 0.48, math.pi * 0.48, n_neck))
    y_nk = rng.uniform(-0.96, -0.40, n_neck)
    fade = np.clip((y_nk + 1.02) / 0.22, 0.0, 1.0)
    r_nk = 0.335 + 0.020 * np.clip((-0.62 - y_nk) / 0.34, 0.0, 1.0)
    x_nk = r_nk * np.sin(th_nk)
    z_nk = 0.5 * r_nk * np.cos(th_nk) - 0.34
    behind = np.abs(x_nk) < _head_radii(y_nk)[0] * 1.02  # çenenin arkasında kalan boyun görünmez
    x_nk, y_nk, z_nk, th_nk, fade = (v[~behind] for v in (x_nk, y_nk, z_nk, th_nk, fade))
    pts.append(np.stack([x_nk, y_nk, z_nk], axis=1))
    rim_nk = np.clip((np.abs(np.sin(th_nk)) - 0.58) / 0.42, 0.0, 1.0)
    bright.append(np.clip((0.24 + 0.45 * rim_nk) * (0.20 + 0.80 * fade), 0.08, 0.82))
    sizes.append(rng.uniform(0.6, 1.3, len(x_nk)))

    return np.concatenate(pts, axis=0), np.clip(np.concatenate(bright), 0.0, 1.0), np.concatenate(sizes), n_lattice


def _project_to_uv(pts: np.ndarray) -> np.ndarray:
    """3B noktaları perspektif projeksiyonla (0..1, 0..1) UV düzlemine hizala."""
    cam_z = 3.2
    persp = cam_z / (cam_z - pts[:, 2] * 0.45)
    scale_x = 0.503
    scale_y = 0.450
    u = 0.500 + pts[:, 0] * persp * scale_x
    v = 0.478 - pts[:, 1] * persp * scale_y
    return np.stack([u, v], axis=1)


def render_holographic_face(output_path: Path, size: int = 1024, seed: int = 20261214) -> Path:
    """Özgün, 100% GPL-3.0 prosedürel Holografik Yüz PNG dosyasını üret."""
    rng = np.random.default_rng(seed)
    pts, bright, sizes, n_lattice = _sample_head_surface(rng)
    uv = _project_to_uv(pts)
    px = uv * float(size)

    order = np.argsort(pts[:, 2])
    lattice = np.flatnonzero(order < n_lattice)
    pts, bright, sizes, px = pts[order], bright[order], sizes[order], px[order]

    # 1) İnce takımyıldız bağlantı ağı
    n = len(pts)
    line_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ldraw = ImageDraw.Draw(line_layer)

    chunk = 512
    for start in range(0, n, chunk):
        end = min(n, start + chunk)
        diff = pts[start:end, None, :] - pts[None, :, :]
        dist2 = np.sum(diff * diff, axis=2)
        for i_local in range(end - start):
            i = start + i_local
            drow = dist2[i_local]
            drow[i] = 999.0
            nbrs = np.argpartition(drow, 5)[:5]
            x0, y0 = float(px[i, 0]), float(px[i, 1])
            b0 = float(bright[i])
            for j in nbrs:
                if j <= i:
                    continue
                d = math.sqrt(float(drow[j]))
                if d > 0.170:
                    continue
                b_avg = 0.5 * (b0 + float(bright[j]))
                alpha = int(np.clip((1.0 - d / 0.185) * (0.35 + 0.65 * b_avg) * 165.0, 14, 175))
                r = int(np.clip(28 + 110 * b_avg, 0, 255))
                g = int(np.clip(165 + 80 * b_avg, 0, 255))
                b = int(np.clip(230 + 25 * b_avg, 0, 255))
                ldraw.line([(x0, y0), (float(px[j, 0]), float(px[j, 1]))], fill=(r, g, b, alpha), width=1)

    # Ana ağ: yalnız kafes düğümleri arasında uzun, ince bağlar (sık parçacıklar bu ağı bölmez)
    linked = set()
    for i in lattice:
        dist = np.linalg.norm(pts[lattice] - pts[i], axis=1)
        for j in lattice[np.argsort(dist)[1:7]]:
            pair = (min(i, j), max(i, j))
            if pair in linked or np.linalg.norm(pts[i] - pts[j]) > 0.26:
                continue
            linked.add(pair)
            ldraw.line([tuple(px[i]), tuple(px[j])], fill=(70, 185, 240, 92), width=1)

    line_glow = line_layer.filter(ImageFilter.GaussianBlur(radius=size * 0.0028))

    # 2) İnce ışıklı parçacık düğümleri
    dot_sharp = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    dot_halo = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d_sharp = ImageDraw.Draw(dot_sharp)
    d_halo = ImageDraw.Draw(dot_halo)

    for i in range(n):
        x0, y0 = float(px[i, 0]), float(px[i, 1])
        b_val = float(bright[i])
        rad = float(sizes[i]) * (size / 1024.0) * (0.95 + 1.15 * b_val)
        hr = rad * 2.3
        ha = int(np.clip(b_val * 105.0, 12, 130))
        d_halo.ellipse([x0 - hr, y0 - hr, x0 + hr, y0 + hr], fill=(20, 175, 255, ha))
        ca = int(np.clip(70 + b_val * 185.0, 48, 255))
        cr = int(np.clip(25 + 175 * (b_val ** 3.0), 0, 255))
        cg = int(np.clip(150 + 95 * b_val, 0, 255))
        d_sharp.ellipse([x0 - rad, y0 - rad, x0 + rad, y0 + rad], fill=(cr, cg, 255, ca))

    # Dış ortamda seyrek süzülen ince zerrecikler
    for _ in range(75):
        ang = rng.uniform(0, 2 * math.pi)
        dist = rng.uniform(0.32, 0.44)
        fx = (0.50 + dist * math.cos(ang) * 0.82) * size
        fy = (0.46 + dist * math.sin(ang) * 0.92) * size
        rad = rng.uniform(0.7, 1.7) * (size / 1024.0)
        fa = int(rng.uniform(30, 95))
        d_halo.ellipse([fx - rad * 2, fy - rad * 2, fx + rad * 2, fy + rad * 2], fill=(28, 175, 255, fa // 2))
        d_sharp.ellipse([fx - rad, fy - rad, fx + rad, fy + rad], fill=(130, 225, 255, fa))

    dot_halo_blur = dot_halo.filter(ImageFilter.GaussianBlur(radius=size * 0.0065))

    # 3) Parlayan camgöbeği göz irisleri (yumuşak organik parlaklık, sert halka olmadan)
    eye_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    edraw = ImageDraw.Draw(eye_layer)
    ex_l, ex_r, ey, _ = DEFAULT_FACE_ANCHORS
    for ex in (ex_l, ex_r):
        cx, cy = ex * size, ey * size
        for r_mul, col in (
            (0.036, (12, 135, 255, 65)),
            (0.024, (28, 190, 255, 135)),
            (0.015, (95, 230, 255, 210)),
            (0.009, (195, 248, 255, 245)),
            (0.005, (240, 253, 255, 255)),
        ):
            r = r_mul * size
            edraw.ellipse([cx - r, cy - r * 0.84, cx + r, cy + r * 0.84], fill=col)

    eye_glow = eye_layer.filter(ImageFilter.GaussianBlur(radius=size * 0.012))

    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 255))
    canvas = Image.alpha_composite(canvas, line_glow)
    canvas = Image.alpha_composite(canvas, line_layer)
    canvas = Image.alpha_composite(canvas, dot_halo_blur)
    canvas = Image.alpha_composite(canvas, dot_sharp)
    canvas = Image.alpha_composite(canvas, eye_glow)
    canvas = Image.alpha_composite(canvas, eye_layer)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    # Siyah zemin saydam kaydedilir: ön çarpımlı doku gölgelendiricide aynı kalır, gölgelendiricisiz çizimde kare zemin görünmez.
    rgb = np.asarray(canvas.convert("RGB"), dtype=np.float32)
    alpha = rgb.max(axis=2, keepdims=True)
    straight = np.where(alpha > 0, rgb * 255.0 / np.maximum(alpha, 1.0), 0.0)
    Image.fromarray(np.concatenate([straight, alpha], axis=2).round().astype(np.uint8), "RGBA").save(output_path, format="PNG", optimize=True)
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Yaver özgün Holografik Yüz PNG üreticisi (GPL-3.0)")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "assets" / "yaver-face-constellation.png",
        help="Çıktı PNG yolu",
    )
    parser.add_argument("--size", type=int, default=1024, help="Kare çözünürlük (varsayılan 1024)")
    args = parser.parse_args()
    out = render_holographic_face(args.output, size=args.size)
    print(f"Üretildi: {out} ({out.stat().st_size} bayt)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
