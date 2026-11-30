#version 330 core

uniform vec2  u_res;
uniform float u_time;
uniform float u_yaw;
uniform float u_pitch;
uniform float u_fov;
uniform float u_spin;
uniform float u_rin;
uniform float u_rout;
uniform float u_temp;
uniform float u_bright;
uniform float u_exposure;
uniform float u_doppler;
uniform float u_star;
uniform vec3  u_tint;

out vec4 fragColor;

#define PI  3.14159265359
#define TAU 6.28318530718
#define M   0.5
#define STEPS 132

float hash11(float p) {
    p = fract(p * 0.1031);
    p *= p + 33.33;
    p *= p + p;
    return fract(p);
}

float hash21(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

vec3 hash33(vec3 p) {
    p = fract(p * vec3(0.1031, 0.1030, 0.0973));
    p += dot(p, p.yxz + 33.33);
    return fract((p.xxy + p.yxx) * p.zyx);
}

float vnoise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + vec2(1.0, 0.0));
    float c = hash21(i + vec2(0.0, 1.0));
    float d = hash21(i + vec2(1.0, 1.0));
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

float fbm(vec2 p) {
    float s = 0.0;
    float a = 0.52;
    for (int i = 0; i < 4; i++) {
        s += a * vnoise(p);
        p = p * 2.07 + vec2(11.3, 7.7);
        a *= 0.5;
    }
    return s;
}

mat2 rot2d(float a) {
    float c = cos(a), s = sin(a);
    return mat2(c, -s, s, c);
}

vec3 blackbody(float T) {
    T = clamp(T, 1000.0, 40000.0) / 100.0;
    float r, g, b;
    if (T <= 66.0) {
        r = 255.0;
        g = 99.4708025861 * log(T) - 161.1195681661;
        b = T <= 19.0 ? 0.0 : 138.5177312231 * log(T - 10.0) - 305.0447927307;
    } else {
        r = 329.698727446 * pow(T - 60.0, -0.1332047592);
        g = 288.1221695283 * pow(T - 60.0, -0.0755148492);
        b = 255.0;
    }
    vec3 c = clamp(vec3(r, g, b) / 255.0, 0.0, 1.0);
    return c / max(max(c.r, c.g), max(c.b, 1e-4));
}

vec4 shadeDisk(vec3 p, vec3 ray, float rr) {
    // Isotropic Cartesian clouds, each layer rotating rigidly.  A phase term
    // proportional to Omega(r) * time would wind up forever and alias into
    // concentric rings / spiral grooves; this formulation cannot do that.
    vec2 q = p.xz / max(u_rout, 1e-3);
    vec2 a = rot2d(u_time * (0.040 + 0.025 * u_spin)) * q;
    vec2 b = rot2d(-u_time * (0.020 + 0.010 * u_spin) + 2.1) * q;

    float n1 = fbm(a * 3.0 + vec2(u_time * 0.008, -u_time * 0.006));
    float n2 = fbm(b * 7.0 + vec2(0.13, 0.47));
    float n3 = fbm(b * 15.0 - vec2(0.29, 0.17));
    float n4 = fbm(b * 28.0 + vec2(0.61, 0.23));
    float nCart = fbm(q * 1.55 + vec2(0.31, 0.83));
    float ridge = 1.0 - abs(n3 * 2.0 - 1.0);
    float detail = clamp(0.30 * n1 + 0.26 * n2 + 0.18 * n3 + 0.12 * n4 + 0.14 * nCart, 0.0, 1.0);
    detail = smoothstep(0.18, 0.80, detail);

    float x = u_rin / rr;
    float shape = pow(x, 0.75) * pow(max(1.0 - sqrt(x), 0.0), 0.25) / 0.488;
    float T = u_temp * shape * (1.0 + 0.22 * u_spin);

    vec3 vdir = vec3(p.z, 0.0, -p.x) / max(rr, 1e-4);
    float beta = sqrt(M / rr) * (1.0 + 0.35 * u_spin * pow(M / rr, 1.5));
    beta = min(beta, 0.78);
    float gamma = 1.0 / sqrt(max(1.0 - beta * beta, 1e-4));
    float ndotv = dot(vdir, -normalize(ray));
    float dop = 1.0 / max(gamma * (1.0 - beta * ndotv), 0.06);
    float grav = sqrt(max(1.0 - 1.0 / rr, 0.0));
    float de = pow(dop, u_doppler);
    vec3 col = blackbody(T * de * pow(grav, u_doppler));
    col = clamp(col * u_tint, 0.0, 1.0);

    float beam = pow(de, 3.0) * pow(grav, 1.4);
    float radial = pow(x, 1.9)
        * smoothstep(1.0, 1.28, rr / u_rin)
        * (1.0 - smoothstep(0.66, 1.0, rr / u_rout));
    float tex = (0.035 + 3.15 * pow(detail, 2.05)) * (0.26 + 0.95 * ridge + 0.42 * n4);
    float intensity = u_bright * 2.55 * radial * tex * beam;
    float rim = exp(-pow((rr - 1.32 * u_rin) / (0.46 * u_rin), 2.0));
    intensity += u_bright * 1.75 * rim * (0.55 + 0.75 * detail) * beam;

    float alpha = clamp(0.62 + 0.42 * detail, 0.0, 0.99);
    alpha *= smoothstep(1.0, 1.12, rr / u_rin);
    alpha *= 1.0 - smoothstep(0.74, 1.0, rr / u_rout);
    alpha *= 0.80 + 0.20 * n1;

    return vec4(col * intensity, alpha);
}

vec3 stars(vec3 d) {
    vec3 c = vec3(0.0);
    for (int k = 0; k < 2; k++) {
        float scale = k == 0 ? 115.0 : 255.0;
        vec3 p = d * scale;
        vec3 cell = floor(p);
        vec3 h = hash33(cell);
        if (h.x < (k == 0 ? 0.040 : 0.020)) {
            vec3 sp = normalize(cell + 0.12 + 0.76 * h);
            float ang = length(d - sp);
            float core = exp(-pow(ang / 0.00095, 2.0));
            float bright = 0.06 + 1.45 * pow(h.y, 12.0);
            vec3 tint = mix(vec3(0.58, 0.72, 1.0), vec3(1.0, 0.78, 0.52), h.z);
            c += tint * core * bright * (k == 0 ? 0.55 : 0.9);
        }
    }
    return c;
}

vec3 nebula(vec3 d) {
    vec3 n = normalize(vec3(0.34, 0.82, 0.46));
    float band = exp(-pow(dot(d, n) / 0.245, 2.0));
    float f = fbm(d.xz * 2.2 + d.y * 1.1 + vec2(0.3));
    vec3 col = vec3(0.0015, 0.0022, 0.0048);
    col += band * (vec3(0.048, 0.028, 0.018) * f + vec3(0.014, 0.024, 0.052) * (1.0 - f));
    col += f * 0.0025 * vec3(0.4, 0.6, 1.0);
    return col;
}

vec3 aces(vec3 x) {
    return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0);
}

void main() {
    vec2 uv = (gl_FragCoord.xy / u_res) * 2.0 - 1.0;
    uv.x *= u_res.x / u_res.y;

    float pitch = u_pitch;
    vec3 cam = vec3(sin(u_yaw) * cos(pitch), sin(pitch), cos(u_yaw) * cos(pitch)) * 23.0;
    vec3 fwd = normalize(-cam);
    vec3 right = normalize(cross(fwd, vec3(0.0, 1.0, 0.0)));
    vec3 up = cross(right, fwd);
    float tf = tan(u_fov * 0.5);
    vec3 rd = normalize(fwd + uv.x * tf * right + uv.y * tf * up);

    vec3 pos = cam;
    vec3 vel = rd;
    vec3 hv = cross(pos, vel);
    float h2 = dot(hv, hv);

    vec3 col = vec3(0.0);
    float trans = 1.0;
    float glow = 0.0;
    bool captured = false;

    for (int i = 0; i < STEPS; i++) {
        float r2 = dot(pos, pos);
        if (r2 < 1.0) { captured = true; break; }
        if (r2 > 3600.0) break;

        float r = sqrt(r2);
        float dt = clamp(0.072 * r, 0.028, 0.85);
        vec3 acc = -1.5 * h2 * pos / pow(r2, 2.5);
        vec3 np = pos + vel * dt + 0.5 * acc * dt * dt;

        if (pos.y * np.y < 0.0) {
            float t = pos.y / (pos.y - np.y);
            vec3 cp = mix(pos, np, t);
            float rr = length(cp.xz);
            if (rr > u_rin && rr < u_rout) {
                vec4 ds = shadeDisk(cp, normalize(vel), rr);
                col += trans * ds.a * ds.rgb;
                glow += trans * ds.a;
                trans *= 1.0 - 0.92 * ds.a;
            }
        }
        if (trans < 0.012) break;

        vec3 nacc = -1.5 * h2 * np / pow(dot(np, np), 2.5);
        vel += 0.5 * (acc + nacc) * dt;
        pos = np;
    }

    if (!captured && trans > 0.0) {
        vec3 d = normalize(vel);
        col += trans * (stars(d) * u_star + nebula(d));
    }

    // Cheap atmospheric halo around the bright inner flow.
    col += vec3(1.0, 0.48, 0.16) * glow * 0.028;
    fragColor = vec4(col, 1.0);
}
