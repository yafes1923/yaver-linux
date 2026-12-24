// Genel Bakış küresi: her nokta, GridMesh'in bir sütun çiftinden oluşan küçük bir dörtgendir (GPL-3.0-or-later).
// Derleme: pyside6-qsb -b --glsl "100es,120,150" --hlsl 50 --msl 12 -o overview_orb.vert.qsb overview_orb.vert
#version 440
layout(location = 0) in vec4 qt_Vertex;
layout(location = 1) in vec2 qt_MultiTexCoord0;
layout(location = 0) out vec2 spot;
layout(location = 1) out float extent;
layout(location = 2) out float column;
layout(location = 3) out vec4 ink;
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
out gl_PerVertex { vec4 gl_Position; };
void main() {
    float k = floor(qt_MultiTexCoord0.x * (2.0 * count - 1.0) + 0.5);
    float i = floor(k * 0.5);
    vec2 side = vec2((k - 2.0 * i) * 2.0 - 1.0, qt_MultiTexCoord0.y * 2.0 - 1.0);
    float y = 1.0 - i / (count - 1.0) * 2.0;
    float ring = sqrt(max(0.0, 1.0 - y * y));
    float phi = mod(i * 0.38196601125, 1.0) * 6.28318530718 + phase;
    float xr = cos(phi) * ring;
    float zr = sin(phi) * ring;
    float yr = y * 0.98006657784 - zr * 0.19866933080;
    float zz = y * 0.19866933080 + zr * 0.98006657784;
    vec2 centre = res * 0.5 + vec2(xr, yr) * radius * 2.8 / (2.8 - zz * 0.20);
    float depth = (zz + 1.0) * 0.5;
    extent = (0.5 + depth * 1.35) * clamp(min(res.x, res.y) / 250.0, 0.45, 1.0);
    spot = side * (extent + 1.0);
    column = k;
    vec4 light = vec4((alarm > 0.5 ? 170.0 : 14.0) + depth * 45.0, 176.0 + depth * 70.0, 232.0 + depth * 23.0, 0.0) / 255.0;
    ink = dark > 0.5 ? vec4((depth > 0.72 ? nearInk : farInk).rgb, 0.14 + depth * 0.76) : vec4(light.rgb, 0.30 + depth * 0.69);
    gl_Position = qt_Matrix * vec4(centre + spot, 0.0, 1.0);
}
