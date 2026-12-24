// Genel Bakış küresinin noktaları. Çift sütunlar noktadır, aradakiler iki noktayı bağlayan boş şerittir (GPL-3.0-or-later).
// Derleme: pyside6-qsb --glsl "100es,120,150" --hlsl 50 --msl 12 -o overview_orb.frag.qsb overview_orb.frag
#version 440
layout(location = 0) in vec2 spot;
layout(location = 1) in float extent;
layout(location = 2) in float column;
layout(location = 3) in vec4 ink;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float phase;
    float radius;
    float count;
    float dark;
    float alarm;
    vec2 res;
    vec4 nearInk;
    vec4 farInk;
};
void main() {
    if (mod(floor(column), 2.0) > 0.5) discard;
    float cover = clamp(extent + 0.5 - length(spot), 0.0, 1.0) * ink.a * qt_Opacity;
    fragColor = vec4(ink.rgb * cover, cover);
}
