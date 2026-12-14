// Yaver Holografik Yüz — sahibin yerel referans görselini GPU'da canlandıran gölgelendirici (GPL-3.0-or-later).
// Görsel depoda bulunmaz; sahibin yerel veri klasöründen yüklenir. Görünüm referansın kendisidir;
// gölgelendirici yalnız durum rengini, çok hafif baş hareketini, göz parıltısını ve gerçek ses
// düzeyine bağlı çene/dudak açılmasını ekler.
// Derleme: pyside6-qsb --glsl "100es,120,150" --hlsl 50 --msl 12 -o yaver_face.frag.qsb yaver_face.frag
#version 440

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float time;       // animasyon fazı
    float energy;     // gerçek ses düzeyi 0..1
    float speaking;   // 1 = konuşuyor
    float busy;       // 1 = düşünüyor
    float listening;  // 1 = dinliyor
    float muted;      // 1 = mikrofon kapalı
    vec2 res;         // öğe boyutu (piksel)
    vec4 c1;          // birincil durum rengi
    vec4 c2;          // ikincil durum rengi
    vec4 faceAnchors;     // sol göz x, sağ göz x, göz y, dudak çizgisi y (görsel uv)
};

layout(binding = 1) uniform sampler2D src;

float hash21(vec2 p) {
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

void main() {
    // Görseli öğe içinde ortalanmış kare alana sığdır
    float side = min(res.x, res.y) * 0.98;
    vec2 px = qt_TexCoord0 * res;
    vec2 origin = vec2((res.x - side) * 0.5, (res.y - side) * 0.42);
    vec2 uv = (px - origin) / side;

    // Çok hafif, yavaş baş hareketi ve nefes (sürekli sallanma yok)
    float calm = 1.0 - 0.6 * muted;
    vec2 sway = vec2(0.0035 * sin(time * 0.33) + 0.0012 * sin(time * 0.61 + 1.2),
                     0.0025 * sin(time * 0.27 + 0.6)) * calm;
    float breathe = 1.0 + 0.004 * sin(time * 0.45) * calm;
    uv = (uv - vec2(0.5, 0.5)) / breathe + vec2(0.5, 0.5) - sway;

    // Çene/dudak: yalnız konuşurken gerçek çıkış ses düzeyiyle açılır
    float mouthY = faceAnchors.w;
    float open = clamp(energy, 0.0, 1.0) * speaking * 0.026;
    float mx = (uv.x - 0.5) / 0.115;
    float jawX = exp(-mx * mx * 0.9);
    float below = smoothstep(mouthY - 0.004, mouthY + 0.010, uv.y);
    float jawFade = 1.0 - smoothstep(mouthY + 0.12, mouthY + 0.22, uv.y);
    vec2 suv = uv;
    suv.y -= open * below * jawX * jawFade;

    if (suv.x < 0.0 || suv.x > 1.0 || suv.y < 0.0 || suv.y > 1.0) {
        fragColor = vec4(0.0);
        return;
    }
    vec3 ref = texture(src, suv).rgb;

    // Ağız aralığı: açıklık kadar koyu yarık ve içte yumuşak enerji parıltısı
    float gapD = (uv.y - mouthY - open * 0.5) / max(0.0015, open * 0.42 + 0.0012);
    float gap = exp(-gapD * gapD) * smoothstep(0.002, 0.012, open) * exp(-mx * mx * 3.2);
    ref *= 1.0 - 0.92 * gap;

    // Referansın koyu lacivert zemini tamamen saydam olsun (kare kenar görünmesin)
    float L = max(max(ref.r, max(ref.g, ref.b)) - 0.075, 0.0) / 0.925;

    // Durum rengine yeniden renklendirme (parlaklık yapısı referanstan korunur)
    vec3 col1 = c1.rgb;
    vec3 col2 = c2.rgb;
    vec3 tint = mix(col1 * 1.05, col2 * 1.20, smoothstep(0.25, 0.85, L));
    vec3 col = tint * L * 1.15 + vec3(0.92, 0.97, 1.0) * smoothstep(0.80, 1.0, L) * 0.35;

    // Parçacıklarda çok hafif, yavaş pırıltı
    float cell = hash21(floor(suv * 260.0));
    col *= 1.0 + 0.10 * sin(time * 0.9 + cell * 6.2831) * smoothstep(0.45, 0.85, L);

    // Düşünürken yukarıdan aşağı yavaş akan nöral dalga; dinlerken hafif nabız
    col *= 1.0 + 0.16 * busy * sin(suv.y * 16.0 - time * 1.4);
    col *= 1.0 + 0.10 * listening * (0.5 + 0.5 * sin(time * 1.1));

    // Göz parıltısı (dinleme ve gerçek konuşma sesiyle hafifçe artar)
    vec2 eL = vec2(faceAnchors.x, faceAnchors.z);
    vec2 eR = vec2(faceAnchors.y, faceAnchors.z);
    float eg = exp(-dot(suv - eL, suv - eL) / 0.0009) + exp(-dot(suv - eR, suv - eR) / 0.0009);
    col += col2 * eg * (0.18 + 0.20 * listening + 0.30 * energy * speaking) * calm;

    // Ağız içi parıltı yalnız gerçek sesle
    col += col1 * gap * 0.06 * clamp(energy * speaking * 2.0, 0.0, 1.0);

    col *= mix(1.0, 0.72, muted);
    // Kare kenarlarında yumuşak geçiş (referansın siyah zemini saydamlaşır)
    float edge = smoothstep(0.0, 0.06, suv.x) * (1.0 - smoothstep(0.94, 1.0, suv.x))
               * smoothstep(0.0, 0.05, suv.y) * (1.0 - smoothstep(0.90, 1.0, suv.y));
    col = clamp(col * edge, 0.0, 1.0);
    float a = clamp(max(col.r, max(col.g, col.b)) * 1.1, 0.0, 1.0);
    fragColor = vec4(min(col, vec3(a)), a) * qt_Opacity;
}
