#version 330 core
uniform sampler2D u_scene;
uniform vec2 u_res;
out vec4 fragColor;
void main() {
    vec2 uv = gl_FragCoord.xy / u_res;
    vec3 c = texture(u_scene, uv).rgb;
    fragColor = vec4(max(c - 0.62, 0.0), 1.0);
}
