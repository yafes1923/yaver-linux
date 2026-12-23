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
    t = clamp(t, 0.0, 1.60);
    vec3 deep = col1 * 0.10;
    vec3 mid = mix(deep, col1 * 1.15, smoothstep(0.06, 0.48, t));
    vec3 bright = mix(mid, mix(col1, col2, 0.60) * 1.30, smoothstep(0.42, 0.86, t));
    return mix(bright, whiteHot, smoothstep(1.05, 1.60, t) * 0.70);
}

void main() {
    vec2 px = qt_TexCoord0 * res;
    vec2 center = vec2(res.x * 0.5, res.y * 0.48);
    float minDim = min(res.x, res.y);
    float calmDim = mix(1.0, 0.68, muted);
    // Sakin, ağır hareket: hız ses düzeyiyle sıçramaz; düşünürken yalnız hafif artar.
    float speedMul = (1.0 + busy * 0.35) * mix(1.0, 0.45, muted);
    float R = min(minDim * 0.30, 250.0) * (1.0 + energy * 0.06);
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

    // 2) Çepere yapışık, kürenin kendi renginde kıvrılan koronal alev dilleri
    if (r > 0.90 && r < 1.70) {
        vec2 dir2 = p / max(r, 0.0001);
        float dr = r - 1.0;
        float tFlow = time * 0.30 * speedMul;
        // Alev yüksekliği çeper boyunca doğal biçimde değişir. Önce o bulunur: alevin üstünde kalan piksel için gerisi hesaplanmaz.
        float height = 0.12 + 0.34 * smoothstep(0.30, 0.80, softFbm(vec3(dir2 * 2.2, tFlow * 0.35 + 3.0)));
        height *= 1.0 + energy * 0.35;
        float env = (1.0 - smoothstep(-0.02, height + 0.02, dr)) * smoothstep(0.94, 1.0, r);
        if (env > 0.0) {
        vec3 q = vec3(dir2 * 3.1, dr * 2.4 - tFlow);
        vec3 w = vec3(
            softFbm(q + vec3(0.0, 2.3, tFlow * 0.4)) - 0.5,
            softFbm(q + vec3(4.1, 0.0, -tFlow * 0.3)) - 0.5,
            0.0
        );
        float f = ridgedFbm(q + w * 1.7);
        float g = ridgedFbm(vec3(dir2 * 6.5, dr * 4.2 - tFlow * 1.5) + w * 1.2);
        float tongue = pow(clamp(f * 1.15, 0.0, 1.2), 2.4) + pow(clamp(g, 0.0, 1.0), 3.4) * 0.70;
        float flame = tongue * env * (0.95 + energy * 0.45) * calmDim;
        float hotness = clamp(flame * 0.9 + (1.0 - clamp(dr / height, 0.0, 1.0)) * 0.35, 0.0, 1.0);
        vec3 fc = mix(col1 * 1.15, mix(col1, col2, 0.55) * 1.25, smoothstep(0.30, 0.95, hotness));
        col += fc * flame * 1.75;
        alpha = max(alpha, clamp(flame * 1.45, 0.0, 1.0));
        }
    }

    // 3) İnce ışık eksenleri (referanstaki zarif yatay/dikey kırılımlar)
    float axisFade = exp(-max(r - 0.98, 0.0) * 2.6) * (1.0 - smoothstep(0.98, 1.65, r));
    float horizStreak = exp(-abs(p.y) * 110.0) * smoothstep(0.90, 1.05, abs(p.x)) * axisFade;
    float vertStreak = exp(-abs(p.x) * 120.0) * smoothstep(0.90, 1.05, abs(p.y)) * axisFade;
    float streakEnergy = (horizStreak + vertStreak * 0.8) * (0.30 + energy * 0.30) * calmDim;
    col += col2 * streakEnergy;
    alpha = max(alpha, clamp(streakEnergy, 0.0, 1.0));

    // 4) Küre gövdesi: karanlık çekirdek üzerinde ince, parlak organik enerji damarları
    float sphereMask = 1.0 - smoothstep(1.0 - 2.5 * pxu, 1.004, r);
    if (sphereMask > 0.0) {
        float z = sqrt(max(0.0, 1.0 - min(r * r, 1.0)));
        vec3 n = vec3(p, z);
        float spinY = time * 0.16 * speedMul;
        vec3 nr = rotX(rotY(n, spinY), 0.22 * sin(time * 0.07));
        float tp = time * 0.14 * speedMul;
        vec3 q = nr * 3.4 + vec3(0.0, tp * 0.6, -tp * 0.4);
        vec3 w = vec3(
            softFbm(q + vec3(1.2, 3.4, 0.0)) - 0.5,
            softFbm(q + vec3(5.1, 0.7, 2.2)) - 0.5,
            softFbm(q + vec3(2.8, 4.9, 1.1)) - 0.5
        );
        // İki ölçekli keskin filamanlar: geniş kıvrımlı damarlar + ince kılcal damarlar
        float r1 = ridgedFbm(q * 1.35 + w * 2.0);
        float r2 = ridgedFbm(nr * 7.6 + w * 1.4 + vec3(tp * 0.5, 0.0, tp * 0.3));
        float fil = pow(clamp(r1, 0.0, 1.2), 3.0) * 1.10 + pow(clamp(r2, 0.0, 1.2), 4.2) * 0.85;
        // Damarların arkasında hafif parlayan benekli gaz
        float gas = softFbm(q * 0.9 - w * 0.8 + 7.3);
        // Merkez karanlık, kenara doğru yoğunlaşan enerji (referanstaki gibi)
        float limb = mix(0.55, 1.0, pow(r, 1.8));
        float heat = (fil * 1.05 + smoothstep(0.30, 0.72, gas) * 0.42 + 0.06) * limb;
        heat *= 0.95 + energy * 0.45 + busy * 0.10;
        vec3 bodyCol = plasmaPalette(heat, col1, col2, whiteHot);
        // Çeper içinde kalın parlak enerji kuşağı
        float edgeGlow = smoothstep(0.70, 1.0, r);
        bodyCol += mix(col1, col2, 0.45) * pow(edgeGlow, 2.6) * 0.70;
        float rimBand = exp(-pow((r - 0.982) * 24.0, 2.0));
        bodyCol += mix(mix(col1, col2, 0.65), whiteHot, 0.12 + speaking * 0.30) * rimBand * (0.80 + 0.40 * r1);
        bodyCol *= calmDim;
        col = mix(col, bodyCol, sphereMask * 0.97);
        alpha = max(alpha, sphereMask * 0.98);
    }

    // Çeperin hemen dışında plazmayla bütünleşik yumuşak taç ışıması
    if (abs(r - 1.0) < 0.10) {  // ötesinde katkısı 1/8000'in altında
        float rimNoise = 0.70 + 0.50 * softFbm(vec3(p * 3.8, time * 0.22 * speedMul));
        float outerShellGlow = exp(-pow((r - 1.0) * 30.0, 2.0)) * rimNoise * (0.55 + energy * 0.35) * calmDim;
        col += mix(col1, col2, 0.7) * outerShellGlow;
        alpha = max(alpha, clamp(outerShellGlow, 0.0, 1.0));
    }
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
                // Yükseklik gerçek ses düzeyini izler; harmonik yalnız çubuklar arası doğal farklılık verir.
                float waveHarmonic = 0.70 + 0.30 * sin(time * 1.6 + b * 0.85 * side);
                float amp = mix(0.022, 0.085 + energy * env * (0.48 + 0.52 * waveHarmonic), live);
                float bh = max(3.5, amp * R * 0.52);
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
    if (r > 1.03 && r < 1.84)  // kıvılcımların merkeze uzaklığı 1,09 ile 1,77 arasındadır
    for (int f = 0; f < 14; f++) {
        float ff = float(f);
        float m3 = mod(ff, 3.0);
        float ang = ff * 0.448 * PI + time * (0.07 + m3 * 0.025) * speedMul;
        float dist = 1.30 + mod(ff, 5.0) * 0.11 + sin(time * 0.35 + ff) * 0.03;
        vec2 fp = vec2(cos(ang) * dist, sin(ang) * dist * 0.86);
        float s = (0.95 + m3 * 0.40) * pxu;
        float d2 = dot(p - fp, p - fp) / (s * s);
        float fa = (0.10 + 0.22 * (0.5 + 0.5 * sin(time * 0.6 + ff * 1.9))) * exp(-d2) * calmDim;
        col += hot * fa;
        alpha = max(alpha, fa);
    }

    alpha = clamp(alpha, 0.0, 1.0);
    col = clamp(col, 0.0, 1.0);
    fragColor = vec4(min(col, vec3(alpha)), alpha) * qt_Opacity;
}
