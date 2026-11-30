#version 330 core
uniform sampler2D u_tex;
uniform vec2 u_res;
uniform vec2 u_dir;
out vec4 fragColor;
void main() {
    vec2 uv = gl_FragCoord.xy / u_res;
    vec3 c = texture(u_tex, uv).rgb * 0.227027;
    c += texture(u_tex, uv + u_dir * 1.384615).rgb * 0.316216;
    c += texture(u_tex, uv - u_dir * 1.384615).rgb * 0.316216;
    c += texture(u_tex, uv + u_dir * 3.230769).rgb * 0.070270;
    c += texture(u_tex, uv - u_dir * 3.230769).rgb * 0.070270;
    fragColor = vec4(c, 1.0);
}
