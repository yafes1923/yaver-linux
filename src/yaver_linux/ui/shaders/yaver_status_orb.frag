// Yaver masaüstü durum küresi V2 — parlak holografik cam küre ve duruma özgü iç simge (GPL-3.0-or-later).
// Sahibin referans tasarımı (21 Aralık 2026): parlak renkli cam kenarı, sol üst yansıma, alttan ışık, ince iç
// dalga telleri ve durum simgesi: 0 dalga (bekleme), 1 ses çubukları (dinliyor/konuşuyor), 2 yörünge halkası
// (düşünüyor), 3 bölümlü halka (işlem), 4 S dalgası (onay), 5 onay işareti, 6 ünlem, 7 üstü çizili mikrofon,
// 8 yatay enerji dalgaları (konuşuyor; gerçek ses çıkış seviyesine bağlı).
// Hareket yalnız QML'nin ilerlettiği `time` ile olur; `time` sabitse çizim sabittir (bekleme/mikrofon kapalı).
// Derleme: pyside6-qsb --glsl "100es,120,150" --hlsl 50 --msl 12 -o yaver_status_orb.frag.qsb yaver_status_orb.frag
#version 440

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float time;     // animasyon fazı
    float energy;   // gerçek mikrofon/hoparlör seviyesi 0..1 (yalnız dinleme/konuşma)
    float pulse;    // 0..1 parlaklık nabzı
    float flow;     // hareket hızı çarpanı
    float calm;     // 1 = mikrofon kapalı: sönük gri cam
    float glyph;    // iç simge kodu (üstte)
    vec4 tint;      // durum rengi
};

const float R = 0.70;      // küre yarıçapı (öğe yarı genişliğine oranla); kalan alan ışıma ve yörünge içindir
const float PI = 3.14159265;

float segDist(vec2 p, vec2 a, vec2 b) {
    vec2 pa = p - a, ba = b - a;
    float h = clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0);
    return length(pa - ba * h);
}
float line(float d, float w) { return exp(-(d * d) / (w * w)); }            // yumuşak parlak çizgi
float solid(float d, float w) { return smoothstep(w, w * 0.55, d); }        // keskin dolu çizgi

void main() {
    vec2 uv = qt_TexCoord0 * 2.0 - 1.0;
    vec2 p = uv / R;                     // küre birimi: kenar = 1
    float d = length(p);
    vec3 col = tint.rgb;
    vec3 hot = mix(col, vec3(1.0), 0.45);
    float t = time * flow;
    float g = floor(glyph + 0.5);

    // --- Dış ışıma ve alttaki yansıma ışığı ---
    float o = max(d - 1.0, 0.0);
    float idleDim = g < 0.5 ? 0.45 : 1.0;                            // bekleme: beyaz parlama kısık
    float bloom = exp(-o * o * 22.0) * (0.58 + 0.25 * pulse + 0.22 * energy) * (1.0 - 0.75 * calm) * idleDim;
    float floorGlow = exp(-pow((p.y - 1.08) * 7.0, 2.0) - pow(p.x * 2.2, 2.0)) * 0.40 * (1.0 - 0.8 * calm) * idleDim;
    vec3 rgb = mix(col, hot, 0.25);                                   // ışıma rengi koyulaşmaz
    float a = clamp(bloom * 0.40 + floorGlow * 0.45, 0.0, 1.0);    // önceki görünüme göre ~%28 daha az ışıma

    // --- Cam küre gövdesi ---
    if (d < 1.0) {
        float z = sqrt(max(1.0 - d * d, 0.0));
        float rim = pow(1.0 - z, 2.2);                                  // Fresnel kenar
        float edge = line(1.0 - d, 0.050);                              // parlak dış çeper
        float body = 0.30 + 0.34 * (0.5 + 0.5 * p.y) + 0.25 * pulse;    // renkli cam dolgusu (alta doğru artar)
        vec3 c = col * (body + 1.5 * rim + 1.4 * edge * idleDim) + hot * edge * 0.6 * idleDim;
        // cam derinliği: merkeze doğru koyulaşan iç gölge, iç çeper ve hafif holografik renk kayması
        c *= 0.80 + 0.20 * (1.0 - z);
        c += hot * line(d - 0.93, 0.020) * 0.30;
        c += vec3(0.55, 0.85, 1.0) * rim * 0.22 * (0.5 + 0.5 * sin(atan(p.y, p.x) * 3.0 + 1.2));
        vec2 hp2 = (p - vec2(0.42, 0.50)) * vec2(1.6, 1.0);
        c += vec3(1.0) * exp(-dot(hp2, hp2) * 18.0) * 0.18;           // sağ alt ikincil yansıma
        float ca = clamp(0.68 + 0.32 * rim + edge, 0.0, 1.0);

        c *= 1.0 - 0.38 * calm;                                         // mikrofon kapalı: kısık cam
        // ince iç dalga telleri (alt yarı) — cam içindeki enerji dokusu
        float strands = 0.0;
        for (int i = 0; i < 6; i++) {
            float fi = float(i);
            float y = 0.22 + 0.05 * fi + 0.10 * sin(p.x * 2.4 + t * 0.8 + fi * 0.5);
            strands += line(p.y - y, 0.012) * (0.35 - 0.04 * fi);
        }
        strands *= smoothstep(1.0, 0.6, d) * (1.0 - 0.7 * calm);
        c += hot * strands * 0.9;
        ca = max(ca, strands * 0.8);

        // iç ince çember
        float inner = line(d - 0.70, 0.010) * 0.35 * (1.0 - 0.5 * calm);
        c += col * inner; ca = max(ca, inner);

        // sol üst parlak yansıma + ince yay
        vec2 hp = (p - vec2(-0.38, -0.45)) * vec2(1.0, 1.7);
        float spec = exp(-dot(hp, hp) * 9.0) * 0.55;
        float arc = line(d - 0.90, 0.025) * smoothstep(0.1, -0.6, p.x + p.y) * 0.55;
        c += vec3(spec + arc);
        ca = max(ca, spec + arc);

        // --- Duruma özgü iç simge ---
        float s = 0.0;                                                   // simge yoğunluğu
        if (g < 0.5) {                                                   // bekleme: tek yumuşak dalga
            s = line(p.y - (0.05 + 0.16 * sin(p.x * 2.2 + 0.6 + t)), 0.03) * smoothstep(0.95, 0.5, abs(p.x));
            s *= 0.55;
        } else if (g < 1.5) {                                            // ses çubukları
            float x = p.x / 0.055;
            float idx = floor(x + 0.5);
            if (abs(idx) <= 8.0) {
                float env = exp(-idx * idx / 22.0);
                float wob = 0.55 + 0.45 * sin(t * 7.0 + idx * 1.9) * sin(t * 3.1 + idx * 0.7);
                float h = 0.05 + env * (0.12 + 0.42 * energy) * wob;
                float bx = abs(x - idx) * 0.055;
                float by = max(abs(p.y) - h, 0.0);
                s = solid(length(vec2(max(bx - 0.008, 0.0), by)), 0.016);
            }
            s = max(s, line(p.y, 0.008) * 0.5 * smoothstep(0.85, 0.3, abs(p.x)));
        } else if (g > 7.5) {                                            // konuşuyor: yatay enerji dalgaları
            float env = smoothstep(0.95, 0.35, abs(p.x));
            for (int i = 0; i < 4; i++) {
                float fi = float(i);
                float amp = (0.04 + 0.30 * energy) * (1.0 - 0.18 * fi);
                float y = amp * sin(p.x * (5.0 + fi * 1.3) - t * (5.0 + fi) + fi * 1.7) * env;
                s += line(p.y - y, 0.020 - 0.003 * fi) * (1.0 - 0.2 * fi);
            }
            s = min(s, 1.4);
        } else if (g < 2.5) {                                            // yörünge halkası (ön kısmı)
            float ang = -0.35;
            vec2 q = mat2(cos(ang), -sin(ang), sin(ang), cos(ang)) * p;
            float e = abs(length(q / vec2(1.18, 0.34)) - 1.0) * 0.34;
            float phase = atan(q.y / 0.34, q.x / 1.18);
            float run = 0.55 + 0.45 * cos(phase - t * 1.6);
            s = line(e, 0.024) * (q.y > 0.0 ? 1.0 : 0.55) * run;
        } else if (g < 3.5) {                                            // bölümlü dönen halka
            float ang = atan(p.y, p.x);
            float k = fract((ang + PI) / (2.0 * PI) * 14.0);
            float seg = smoothstep(0.0, 0.08, k) * smoothstep(0.80, 0.70, k);
            float head = 0.25 + 0.75 * pow(0.5 + 0.5 * cos(ang - t * 2.2), 3.0);
            s = (line(d - 0.62, 0.045) * seg * head + line(d - 0.48, 0.012) * 0.35) * 1.4;
        } else if (g < 4.5) {                                            // onay: parlak S dalgası
            float y = 0.20 * sin(p.x * 2.6 - 0.4 + t * 0.9);
            s = line(p.y - y, 0.030) * smoothstep(1.0, 0.55, abs(p.x));
            for (int i = 1; i < 4; i++) {
                float fi = float(i);
                s += line(p.y - y - 0.05 * fi * sin(p.x * 3.0 + fi), 0.012) * 0.30 * smoothstep(1.0, 0.5, abs(p.x));
            }
        } else if (g < 5.5) {                                            // tamamlandı: çember + onay işareti
            float ring = line(d - 0.42, 0.018);
            float ck = min(segDist(p, vec2(-0.20, 0.0), vec2(-0.05, 0.15)), segDist(p, vec2(-0.05, 0.15), vec2(0.21, -0.13)));
            s = max(ring * 0.75, solid(ck, 0.050));
        } else if (g < 6.5) {                                            // hata: çember + ünlem
            float ring = line(d - 0.42, 0.018);
            float bar = segDist(p, vec2(0.0, -0.22), vec2(0.0, 0.04));
            float dot2 = length(p - vec2(0.0, 0.16));
            s = max(ring * 0.75, max(solid(bar, 0.050), solid(dot2, 0.050)));
        } else {                                                         // mikrofon kapalı: üstü çizili mikrofon
            float cap = segDist(p, vec2(0.0, -0.27), vec2(0.0, -0.04));
            float cup = abs(length(p - vec2(0.0, -0.06)) - 0.17);
            cup = p.y > -0.06 ? cup : 1.0;
            float stem = segDist(p, vec2(0.0, 0.11), vec2(0.0, 0.22));
            float base = segDist(p, vec2(-0.10, 0.22), vec2(0.10, 0.22));
            float slash = segDist(p, vec2(-0.30, 0.30), vec2(0.30, -0.32));
            float m = max(max(solid(cap, 0.085) - solid(cap, 0.045), solid(cup, 0.022)),
                          max(solid(stem, 0.022), solid(base, 0.022)));
            s = max(m, solid(slash, 0.026));
        }
        vec3 glyphColor = calm > 0.5 ? vec3(0.80, 0.85, 0.92) : hot;
        c += glyphColor * s * (1.15 + 0.35 * pulse);
        ca = max(ca, clamp(s, 0.0, 1.0));

        float aa = smoothstep(1.0, 0.985, d);
        rgb = mix(rgb, c, aa);
        a = mix(a, clamp(ca, 0.0, 1.0), aa);
    } else if (g > 1.5 && g < 2.5) {                                     // yörünge halkası kürenin dışına taşar
        float ang = -0.35;
        vec2 q = mat2(cos(ang), -sin(ang), sin(ang), cos(ang)) * p;
        float e = abs(length(q / vec2(1.18, 0.34)) - 1.0) * 0.34;
        float phase = atan(q.y / 0.34, q.x / 1.18);
        float s = line(e, 0.022) * (0.55 + 0.45 * cos(phase - t * 1.6));
        rgb += mix(col, vec3(1.0), 0.45) * s * 1.2;
        a = max(a, s);
    }
    fragColor = vec4(rgb * a, a) * qt_Opacity;
}
