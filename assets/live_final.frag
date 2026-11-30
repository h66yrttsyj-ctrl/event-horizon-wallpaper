#version 330 core
uniform sampler2D u_scene;
uniform sampler2D u_bloom_tex;
uniform vec2 u_res;
uniform float u_exposure;
uniform float u_bloom;
uniform float u_time;
out vec4 fragColor;

vec3 aces(vec3 x) {
    return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0);
}
float hash21(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}
void main() {
    vec2 uv = gl_FragCoord.xy / u_res;
    vec3 scene = texture(u_scene, uv).rgb;
    vec3 bloom = texture(u_bloom_tex, uv).rgb;
    vec3 col = scene + bloom * u_bloom;
    col *= u_exposure;
    col = aces(col);
    col = pow(clamp(col, 0.0, 1.0), vec3(1.0 / 2.2));

    vec2 q = (gl_FragCoord.xy / u_res) * 2.0 - 1.0;
    float vig = 1.0 - 0.26 * pow(clamp(length(q * vec2(0.70, 0.90)), 0.0, 1.0), 1.4);
    col *= vig;

    float grain = hash21(gl_FragCoord.xy + fract(u_time) * 517.0) - 0.5;
    col += grain * (0.9 / 255.0);
    fragColor = vec4(col, 1.0);
}
