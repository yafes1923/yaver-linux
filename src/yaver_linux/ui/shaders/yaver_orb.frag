// Yaver Enerji Küresi V3 — gerçek zamanlı hacimsel plazma GPU fragment gölgelendiricisi (GPL-3.0-or-later).
// Yoğun hareketli 3B plazma damarları, parlak dış enerji çeperi, yüzeyden dışarı taşan koronal plazma
// hareketleri, doğal atmosferik ışık ve gerçek ses seviyesine bağlı yan enerji dalgaları.
// Derleme: pyside6-qsb --glsl "100es,120,150" --hlsl 50 --msl 12 -o yaver_orb.frag.qsb yaver_orb.frag
#version 440

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float time;      // animasyon fazı (saniye benzeri)
    float energy;    // gerçek giriş/çıkış ses seviyesi 0..1 (sahte değer yok)
    float speaking;  // 1 = konuşuyor (parlak beyaz-mavi enerji vurgusu)
    float busy;      // 1 = düşünüyor (hızlı plazma türbülansı)
    float bars;      // her yandaki dalga çubuğu sayısı
    float muted;     // 1 = mikrofon kapalı (kısık sakin kırmızı)
    vec2 res;        // öğe boyutu (piksel)
    vec4 c1;         // birincil durum rengi
    vec4 c2;         // ikincil sıcak durum rengi
};

const float PI = 3.14159265;

// Dikişsiz 3B değer gürültüsü (kutup yığılması ve ±PI dikişi yok)
float hash31(vec3 p) {
    p = fract(p * vec3(0.1031, 0.1030, 0.0973));
    p += dot(p, p.yxz + 33.33);
    return fract((p.x + p.y) * p.z);
}

float noise3(vec3 p) {
    vec3 i = floor(p);
    vec3 f = fract(p);
    vec3 u = f * f * (3.0 - 2.0 * f);

    float n000 = hash31(i + vec3(0.0, 0.0, 0.0));
    float n100 = hash31(i + vec3(1.0, 0.0, 0.0));
    float n010 = hash31(i + vec3(0.0, 1.0, 0.0));
    float n110 = hash31(i + vec3(1.0, 1.0, 0.0));
    float n001 = hash31(i + vec3(0.0, 0.0, 1.0));
    float n101 = hash31(i + vec3(1.0, 0.0, 1.0));
    float n011 = hash31(i + vec3(0.0, 1.0, 1.0));
    float n111 = hash31(i + vec3(1.0, 1.0, 1.0));

    float nx00 = mix(n000, n100, u.x);
    float nx10 = mix(n010, n110, u.x);
    float nx01 = mix(n001, n101, u.x);
    float nx11 = mix(n011, n111, u.x);
    float nxy0 = mix(nx00, nx10, u.y);
    float nxy1 = mix(nx01, nx11, u.y);
    return mix(nxy0, nxy1, u.z);
}

// Organik plazma damarları için sırtlı (ridged) 3B multifraktal FBM
float ridgedFbm(vec3 p) {
    float sum = 0.0;
    float amp = 0.54;
    float freq = 1.0;
    for (int i = 0; i < 4; i++) {
        float n = noise3(p * freq);
        float ridge = 1.0 - abs(n * 2.0 - 1.0);
        ridge = ridge * ridge;
        sum += ridge * amp;
        p = vec3(p.y * 1.15 - p.z * 0.65, p.z * 1.15 + p.x * 0.65, p.x * 0.95 - p.y * 0.85) + vec3(1.7, 3.1, 2.3);
        freq *= 1.92;
        amp *= 0.50;
    }
    return sum;
}

float softFbm(vec3 p) {
    float v = 0.0;
    float a = 0.5;
    for (int i = 0; i < 3; i++) {
        v += a * noise3(p);
        p = p * 2.05 + vec3(2.1, 4.7, 1.3);
        a *= 0.5;
    }
    return v;
}

vec3 rotY(vec3 v, float a) {
    float c = cos(a);
    float s = sin(a);
    return vec3(c * v.x + s * v.z, v.y, -s * v.x + c * v.z);
}

vec3 rotX(vec3 v, float a) {
    float c = cos(a);
    float s = sin(a);
    return vec3(v.x, c * v.y - s * v.z, s * v.y + c * v.z);
}

// Plazma sıcaklık renk rampası: karanlık çekirdek -> c1 yoğun plazma -> c2 parlak damar -> beyaz kor
vec3 plasmaPalette(float t, vec3 col1, vec3 col2, vec3 whiteHot) {
    t = clamp(t, 0.0, 1.35);
    vec3 deep = col1 * 0.10;
    vec3 mid = mix(deep, col1 * 1.15, smoothstep(0.06, 0.48, t));
    vec3 bright = mix(mid, col2 * 1.25, smoothstep(0.42, 0.86, t));
    return mix(bright, whiteHot, smoothstep(0.84, 1.28, t));
}

void main() {
    vec2 px = qt_TexCoord0 * res;
    vec2 center = vec2(res.x * 0.5, res.y * 0.48);
    float minDim = min(res.x, res.y);
    float calmDim = mix(1.0, 0.68, muted);
    float speedMul = (1.0 + busy * 0.65 + energy * 0.85) * mix(1.0, 0.35, muted);
    float R = min(minDim * 0.285, 172.0) * (1.0 + energy * 0.085);
    vec2 p = (px - center) / R;
    float r = length(p);
    float pxu = 1.0 / R;

    vec3 col1 = c1.rgb;
    vec3 col2 = c2.rgb;
    vec3 whiteHot = mix(vec3(0.96, 0.98, 1.0), vec3(1.0, 0.99, 0.96), 0.35 - speaking * 0.25);
    vec3 hot = mix(col2, whiteHot, 0.45 + speaking * 0.40);

    vec3 col = vec3(0.0);
    float alpha = 0.0;

    // 1) Atmosferik dış hale (doğal ışık yayılımı)
    float atmo = (0.34 + energy * 0.26) * calmDim * exp(-max(r - 0.82, 0.0) * 2.15) * smoothstep(2.35, 0.92, r);
    vec3 atmoCol = mix(col1 * 0.85, col2 * 0.95, smoothstep(1.65, 0.96, r));
    col += atmoCol * atmo;
    alpha = max(alpha, atmo * 0.92);

    // 2) Yüzeyden dışarı taşan organik koronal plazma hareketleri (r > 0.92)
    if (r > 0.88 && r < 1.78) {
        vec2 dir2 = p / max(r, 0.0001);
        float dr = max(0.0, r - 0.96);
        float flareReach = 3.55 - energy * 1.10 - busy * 0.35;
        float tFlow = time * 0.42 * speedMul;

        // İki katmanlı kıvrımlı korona alevleri
        vec3 baseCoord = vec3(dir2 * 2.65, dr * 1.95 - tFlow);
        vec3 warpVec = vec3(
            softFbm(baseCoord * 1.25 + vec3(0.0, 2.3, tFlow * 0.5)) - 0.5,
            softFbm(baseCoord * 1.25 + vec3(4.1, 0.0, -tFlow * 0.4)) - 0.5,
            softFbm(baseCoord * 1.10 + vec3(1.7, 5.2, tFlow * 0.3)) - 0.5
        );
        float f1 = ridgedFbm(baseCoord + warpVec * 1.35);
        float f2 = ridgedFbm(vec3(dir2 * 4.4, dr * 2.6 - tFlow * 1.35) - warpVec * 0.95);
        float flareField = f1 * 0.65 + f2 * 0.45;

        // Çeperde yoğun, dışa doğru kıvrılarak incelen plazma dilleri
        float radialEnv = exp(-dr * flareReach) * smoothstep(1.72, 1.02, r);
        float wisp = smoothstep(0.42 + dr * 0.38, 0.92, flareField) * radialEnv;
        float fineTongue = pow(clamp(flareField * radialEnv * 1.35, 0.0, 1.2), 2.1);
        float flareIntensity = (wisp * 1.15 + fineTongue * 0.72) * (0.92 + energy * 0.55) * calmDim;

        vec3 flareCol = plasmaPalette(flareIntensity * 0.95 + (1.0 - dr) * 0.35, col1, col2, whiteHot);
        float outMask = smoothstep(0.92, 1.01, r);
        col += flareCol * flareIntensity * outMask;
        alpha = max(alpha, clamp(flareIntensity * outMask * 0.95, 0.0, 1.0));
    }

    // 3) İnce enerji eksen çizgileri ve korona ışık kırılımları (referanstaki zarif ışık eksenleri)
    float axisFade = exp(-max(r - 0.96, 0.0) * 2.8) * smoothstep(1.62, 0.98, r);
    float horizStreak = exp(-abs(p.y) * (88.0 - energy * 24.0)) * smoothstep(0.88, 1.05, abs(p.x)) * axisFade;
    float vertStreak = exp(-abs(p.x) * (95.0 - energy * 24.0)) * smoothstep(0.88, 1.05, abs(p.y)) * axisFade;
    float streakEnergy = (horizStreak + vertStreak * 0.85) * (0.42 + energy * 0.45) * calmDim;
    col += hot * streakEnergy;
    alpha = max(alpha, clamp(streakEnergy, 0.0, 1.0));

    // 4) Küre gövdesi: 3 derinlik katmanlı hacimsel organik plazma damarları + parlak dış enerji çeperi
    float sphereMask = smoothstep(1.01, 1.0 - 2.5 * pxu, r);
    if (sphereMask > 0.0) {
        float z = sqrt(max(0.0, 1.0 - min(r * r, 1.0)));
        vec3 n = vec3(p, z);
        float spinY = time * 0.28 * speedMul;
        float spinX = sin(time * 0.19) * 0.22;
        vec3 nr = rotX(rotY(n, spinY), spinX);
        float tPlasma = time * 0.26 * speedMul;

        // 3B hacimsel paralaks: dış kabuk, orta plazma katmanı ve derin iç çekirdek damarları
        vec3 pOuter = nr * 2.35 + vec3(tPlasma * 0.65, -tPlasma * 0.45, tPlasma * 0.35);
        vec3 wOuter = vec3(
            softFbm(pOuter * 1.15 + vec3(1.2, 3.4, 0.0)) - 0.5,
            softFbm(pOuter * 1.15 + vec3(5.1, 0.7, 2.2)) - 0.5,
            softFbm(pOuter * 1.15 + vec3(2.8, 4.9, 1.1)) - 0.5
        );
        float shellOuter = ridgedFbm(pOuter + wOuter * 1.65);

        // Orta katman: görüş doğrultusunda hafif derinlik kaydırması (gerçek 3B derinlik hissi)
        vec3 nMid = normalize(vec3(p * 0.86, sqrt(max(0.02, 1.0 - dot(p * 0.86, p * 0.86)))));
        vec3 nrMid = rotX(rotY(nMid, -spinY * 0.62 + 1.1), -spinX * 0.7);
        vec3 pMid = nrMid * 3.10 + vec3(-tPlasma * 0.50, tPlasma * 0.55, -tPlasma * 0.40);
        float shellMid = ridgedFbm(pMid + wOuter * 1.10);

        // Derin iç çekirdek: koyu boşluklar ve kıvılcımlı iç damarlar
        vec3 nrCore = rotY(n, spinY * 0.35 + 2.4);
        float shellCore = ridgedFbm(nrCore * 4.2 + vec3(0.0, tPlasma * 0.75, -tPlasma * 0.30));

        // Keskin organik enerji damarları (karanlık boşluklar + parlak ince filamanlar)
        float veinsOuter = pow(clamp(shellOuter, 0.0, 1.2), 2.15);
        float veinsMid = pow(clamp(shellMid, 0.0, 1.2), 2.45);
        float veinsCore = pow(clamp(shellCore, 0.0, 1.2), 3.10);

        // Merkeze doğru derin karanlık hacim, kenara doğru yoğunlaşan enerji
        float centerDepth = mix(0.42, 1.0, pow(r, 1.45));
        float volumetric = (veinsOuter * 0.68 + veinsMid * 0.52 * (0.45 + 0.55 * z) + veinsCore * 0.38 * z) * centerDepth;
        volumetric *= (0.95 + energy * 0.55 + busy * 0.14);

        // İnce iç enerji halkası detayı (referanstaki merkez halka vurgusu)
        float innerRing = exp(-pow((r - 0.44) * 32.0, 2.0)) * 0.14 * (0.6 + 0.4 * shellOuter);
        float coreRing = exp(-pow((r - 0.11) * 44.0, 2.0)) * (0.26 + energy * 0.28);

        // Parlak dış enerji çeperi (Fresnel + organik incelikli korona sınırı)
        float fresnel = pow(1.0 - z, 3.15);
        float sharpRim = exp(-pow((r - 0.985) * 42.0, 2.0)) * (0.68 + 0.55 * shellOuter);

        vec3 bodyCol = plasmaPalette(volumetric + innerRing, col1, col2, whiteHot) * calmDim;
        bodyCol += mix(col2, whiteHot, 0.42 + speaking * 0.30) * (fresnel * 0.85 + sharpRim * 0.92 + coreRing) * (0.90 + energy * 0.45) * calmDim;

        // Hafif doğal 3B üst-sol atmosferik yansıma
        vec3 L = normalize(vec3(-0.32, -0.44, 0.84));
        float spec = pow(max(dot(n, L), 0.0), 18.0) * 0.22 * (0.5 + 0.5 * shellOuter);
        bodyCol += whiteHot * spec * calmDim;

        col = mix(col, bodyCol, sphereMask * 0.96);
        alpha = max(alpha, sphereMask * 0.98);
    }

    // Dış çeperin hemen üzerinde ince, plazmayla bütünleşik parlayan taç çizgisi
    float rimNoise = 0.65 + 0.55 * softFbm(vec3(p * 3.8, time * 0.35 * speedMul));
    float outerShellGlow = exp(-pow((r - 0.994) * 58.0, 2.0)) * rimNoise * (0.68 + energy * 0.42) * calmDim;
    col += mix(col2, whiteHot, 0.52 + speaking * 0.28) * outerShellGlow;
    alpha = max(alpha, clamp(outerShellGlow, 0.0, 1.0));

    // 5) Konuşma / dinleme sırasında iki yana yayılan gerçek ses seviyesine bağlı enerji dalgaları
    float gap = bars < 14.0 ? 7.0 : 9.0;
    float waveStart = R * 1.48;
    if (center.x - waveStart > bars * gap * 0.55) {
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
                float amp = mix(0.022, 0.085 + energy * env * (0.48 + 0.52 * waveHarmonic), live);
                float bh = max(3.5, amp * R * 0.72);
                float capHalfY = max(0.5, bh * 0.5 - 1.35);
                float dy = max(0.0, abs(px.y - center.y) - capHalfY);
                float capDist = length(vec2(inBar, dy)) - 1.35;
                float coreMask = smoothstep(0.95, -0.35, capDist);
                float halo = exp(-max(capDist, 0.0) * 0.75) * (0.14 + 0.36 * energy) * live;
                float ba = mix(0.10 + (1.0 - frac) * 0.12, 0.38 + (1.0 - frac) * 0.60, live) * calmDim;
                float totalA = (ba * coreMask) + (ba * halo);
                vec3 bc = mod(b, 3.0) < 0.5 ? hot : col2;
                col += bc * totalA;
                alpha = max(alpha, clamp(totalA, 0.0, 1.0));
            }
        }
    }

    // 6) Küre çevresinde hafifçe süzülen ince enerji kıvılcımları (kürenin üzerinde nokta yok!)
    for (int f = 0; f < 14; f++) {
        float ff = float(f);
        float m3 = mod(ff, 3.0);
        float ang = ff * 0.448 * PI + time * (0.18 + m3 * 0.06) * speedMul;
        float dist = 1.24 + mod(ff, 5.0) * 0.11 + sin(time * 0.9 + ff) * 0.04;
        vec2 fp = vec2(cos(ang) * dist, sin(ang) * dist * 0.86);
        float s = (0.95 + m3 * 0.40) * pxu;
        float d2 = dot(p - fp, p - fp) / (s * s);
        float fa = (0.16 + 0.32 * (0.5 + 0.5 * sin(time * 1.5 + ff * 1.9))) * exp(-d2) * calmDim;
        col += hot * fa;
        alpha = max(alpha, fa);
    }

    alpha = clamp(alpha, 0.0, 1.0);
    col = clamp(col, 0.0, 1.0);
    fragColor = vec4(min(col, vec3(alpha)), alpha) * qt_Opacity;
}
