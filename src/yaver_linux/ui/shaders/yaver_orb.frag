// Yaver enerji küresi — tek geçişli GPU fragment gölgelendiricisi (GPL-3.0-or-later).
// Çekirdek, hacimsel aura, yörüngeler, parçacıklar ve gerçek ses seviyesine bağlı yan dalgalar
// tek bir ShaderEffect dörtgeninde çizilir; CPU yalnız birkaç uniform günceller.
// Derleme: pyside6-qsb --glsl "100es,120,150" --hlsl 50 --msl 12 -o yaver_orb.frag.qsb yaver_orb.frag
#version 440

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float time;      // animasyon fazı (saniye benzeri)
    float energy;    // gerçek giriş/çıkış ses seviyesi 0..1 (sahte değer yok)
    float speaking;  // 1 = konuşuyor (beyaz vurgu)
    float busy;      // 1 = düşünüyor (daha hızlı plazma)
    float bars;      // her yandaki dalga çubuğu sayısı
    float muted;     // 1 = mikrofon kapalı (sakin, kısık kırmızı)
    vec2 res;        // öğe boyutu (piksel)
    vec4 c1;         // birincil durum rengi
    vec4 c2;         // ikincil durum rengi
};

const float PI = 3.14159265;

float hash21(vec2 p) {
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

float vnoise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + vec2(1.0, 0.0));
    float c = hash21(i + vec2(0.0, 1.0));
    float d = hash21(i + vec2(1.0, 1.0));
    return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

float fbm(vec2 p) {
    float v = 0.0;
    float a = 0.5;
    for (int i = 0; i < 4; i++) {
        v += a * vnoise(p);
        p = p * 2.03 + vec2(1.7, 9.2);
        a *= 0.5;
    }
    return v;
}

vec2 rot(vec2 p, float a) {
    float c = cos(a);
    float s = sin(a);
    return vec2(c * p.x - s * p.y, s * p.x + c * p.y);
}

void main() {
    vec2 px = qt_TexCoord0 * res;
    vec2 center = vec2(res.x * 0.5, res.y * 0.48);
    float minDim = min(res.x, res.y);
    float calmDim = mix(1.0, 0.62, muted);
    float R = min(minDim * 0.30, 175.0) * (1.0 + energy * 0.11);
    vec2 p = (px - center) / R;          // birim = küre yarıçapı
    float r = length(p);
    float pxu = 1.0 / R;                 // bir pikselin birim karşılığı

    vec3 col = vec3(0.0);
    float alpha = 0.0;
    vec3 hot = mix(c2.rgb, vec3(0.95, 0.98, 1.0), speaking);

    // 1) Yan ses dalgaları: yalnız gerçek ses genliğine (energy) bağlı; sessizken sakin taban çizgisi.
    float gap = bars < 14.0 ? 7.0 : 9.0;
    float waveStart = R * 1.38;
    if (center.x - waveStart > bars * gap * 0.6) {
        float side = px.x < center.x ? -1.0 : 1.0;
        float dx = abs(px.x - center.x) - waveStart + gap * 0.5;
        if (dx >= 0.0) {
            float b = floor(dx / gap);
            float inBar = abs(dx - (b + 0.5) * gap);
            if (b < bars && inBar < 3.6) {
                float frac = b / max(1.0, bars - 1.0);
                float env = sin((1.0 - frac) * PI * 0.85 + 0.15);
                float live = smoothstep(0.004, 0.035, energy);
                float waveHarmonic = 0.65 * abs(sin(time * 5.2 + b * 0.85 * side))
                                   + 0.35 * abs(sin(time * 8.7 - b * 1.45 * side));
                float amp = mix(0.025, 0.09 + energy * env * (0.48 + 0.52 * waveHarmonic), live);
                float bh = max(4.0, amp * R * 0.78);
                // Yuvarlatılmış kapsül SDF (pürüzsüz uçlar + gerçek genliğe bağlı yumuşak hale)
                float capHalfY = max(0.5, bh * 0.5 - 1.35);
                float dy = max(0.0, abs(px.y - center.y) - capHalfY);
                float capDist = length(vec2(inBar, dy)) - 1.35;
                float coreMask = smoothstep(0.95, -0.35, capDist);
                float halo = exp(-max(capDist, 0.0) * 0.75) * (0.14 + 0.34 * energy) * live;
                float ba = mix(0.14 + (1.0 - frac) * 0.16, 0.36 + (1.0 - frac) * 0.60, live) * calmDim;
                float totalA = (ba * coreMask) + (ba * halo);
                vec3 bc = mod(b, 3.0) < 0.5 ? hot : c2.rgb;
                col += bc * totalA;
                alpha = max(alpha, clamp(totalA, 0.0, 1.0));
            }
        }
    }

    // 2) Hacimsel aura
    float aura = (0.30 + energy * 0.28) * calmDim * exp(-max(r - 0.55, 0.0) * 2.55) * smoothstep(2.05, 0.88, r);
    vec3 auraCol = mix(c1.rgb, c2.rgb, smoothstep(1.6, 0.58, r));
    col += auraCol * aura;
    alpha = max(alpha, aura);

    // 3) Eğik yörünge halkaları (arka yarıları kürenin arkasında kalır)
    for (int i = 0; i < 3; i++) {
        float fi = float(i);
        float tilt = (i == 0 ? -0.38 : (i == 1 ? 0.44 : 1.12)) + sin(time * 0.35 + fi) * 0.06;
        float sy = i == 0 ? 0.36 : (i == 1 ? 0.42 : 0.30);
        float sc = i == 0 ? 1.28 : (i == 1 ? 1.18 : 1.35);
        float spd = i == 0 ? 1.0 : (i == 1 ? -0.75 : 0.55);
        float strength = (i == 0 ? 0.65 : (i == 1 ? 0.48 : 0.32)) * calmDim;
        vec2 q = rot(p, -tilt);
        q.y /= sy;
        float d = abs(length(q) - sc) * R * sy;
        float line = exp(-d * d / 1.65) * strength * 0.55;
        float ang = atan(q.y, q.x);
        float a0 = time * spd + fi * 2.1;
        float rel = mod(ang - a0, 2.0 * PI);
        float arc = smoothstep(0.0, 0.25, rel) * smoothstep(PI * 0.55, PI * 0.30, rel);
        float glow = exp(-d * d / (4.0 + energy * 2.0)) * arc * (strength + 0.25 + energy * 0.35 + speaking * 0.14);
        float behind = (q.y < 0.0 && r < 1.0) ? 0.12 : 1.0;
        col += (c1.rgb * line + hot * glow) * behind;
        alpha = max(alpha, (line + glow) * behind);
    }

    // 4) Küre gövdesi: koyu cam, dikişsiz plazma, Fresnel kenarı, ızgara parçacıkları ve çekirdek
    float edge = smoothstep(1.0, 1.0 - 2.0 * pxu, r);
    if (edge > 0.0) {
        float z = sqrt(max(0.0, 1.0 - r * r));
        vec3 n = vec3(p, z);
        float spin = time * (0.40 + busy * 0.35) * mix(1.0, 0.35, muted);
        vec3 nr = vec3(cos(spin) * n.x - sin(spin) * n.z, n.y, sin(spin) * n.x + cos(spin) * n.z);
        float lon = atan(nr.x, nr.z);
        float lat = asin(clamp(nr.y, -1.0, 1.0));
        float flow = time * (0.12 + busy * 0.30 + energy * 0.25) * mix(1.0, 0.35, muted);
        // Dikişsiz 3B alan bükümlü plazma (atan ±PI kesintisi yok)
        vec2 pCoord = nr.xy * 2.25 + vec2(nr.z * 0.65, -nr.z * 0.45);
        float warp = fbm(nr.xz * 2.0 + vec2(flow, -flow * 0.65));
        float plasma = fbm(pCoord + vec2(warp * 1.15 + flow * 0.55, -warp * 0.85 - flow * 0.35));
        plasma = smoothstep(0.28, 0.84, plasma);
        vec3 glass = vec3(0.03, 0.07, 0.17);
        vec3 body = mix(glass, c1.rgb, (0.24 + 0.58 * plasma * (0.6 + 0.4 * z)) * calmDim);
        float fres = pow(1.0 - z, 2.4);
        float caustic = pow(1.0 - z, 4.0) * (0.35 + 0.45 * plasma);
        body += c2.rgb * fres * 1.12 * calmDim + hot * caustic * 0.45 * calmDim;
        vec3 L = normalize(vec3(-0.35, -0.45, 0.82));
        float spec = pow(max(dot(n, L), 0.0), 28.0);
        body += hot * spec * 0.58 * calmDim;
        // Parçacık kafesi: kutuplarda yığılmayı önleyen cos(lat) ağırlığıyla
        vec2 g = vec2(lon / (2.0 * PI) * 28.0, lat / PI * 14.0);
        vec2 cell = floor(g);
        vec2 off = vec2(hash21(cell), hash21(cell + 7.3)) * 0.6 + 0.2;
        float dd = length(fract(g) - off);
        float poleFade = smoothstep(0.15, 0.55, cos(lat));
        float dotv = smoothstep(0.16, 0.02, dd) * (0.25 + 0.75 * z) * (1.0 + energy * 0.6) * poleFade * calmDim;
        body += mix(c2.rgb, hot, step(0.75, z)) * dotv * 0.85;
        // Parlayan çekirdek nabzı
        float coreR = 0.28 + energy * 0.15 + sin(time * 2.1) * 0.018 * mix(1.0, 0.25, muted);
        float core = exp(-(r * r) / (coreR * coreR));
        body += mix(c2.rgb, vec3(1.0), 0.65) * core * (0.95 * calmDim);
        col = mix(col, body, edge * 0.96);
        alpha = max(alpha, edge * 0.97);
    }

    // 5) Kürenin çevresinde süzülen ince parçacıklar
    for (int f = 0; f < 22; f++) {
        float ff = float(f);
        float m3 = mod(ff, 3.0);
        float ang = ff * 0.285 * PI + time * (0.22 + m3 * 0.08);
        float dist = 1.16 + mod(ff, 5.0) * 0.12 + sin(time * 0.8 + ff) * 0.04;
        vec2 fp = vec2(cos(ang) * dist, sin(ang) * dist * 0.78);
        float s = (1.2 + m3 * 0.55) * pxu;
        float d2 = dot(p - fp, p - fp) / (s * s);
        float fa = (0.22 + 0.38 * (0.5 + 0.5 * sin(time * 1.4 + ff * 1.7))) * exp(-d2) * calmDim;
        col += c2.rgb * fa;
        alpha = max(alpha, fa);
    }

    alpha = clamp(alpha, 0.0, 1.0);
    col = clamp(col, 0.0, 1.0);
    fragColor = vec4(min(col, vec3(alpha)), alpha) * qt_Opacity;
}
