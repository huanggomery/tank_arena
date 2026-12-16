// 一次推理得到三个时点的局部位移、角度变化和速度。结果在整帧的所有候选动作之间复用。
struct MotionNet {
#include "motion_weights.hpp"
    static void logits(const float *x, float *y) {
        alignas(16) float h[48], k[32];
        copy(B0, B0 + 48, h);
        for (int i = 0; i < 48; i++) {
            const float *p = W0 + i * 48;
            for (int j = 0; j < 48; j++)
                h[j] += x[i] * p[j];
        }
        copy(B1, B1 + 32, k);
        for (int i = 0; i < 48; i++) {
            const float u = max(0.f, h[i]);
            const float *p = W1 + i * 32;
            for (int j = 0; j < 32; j++)
                k[j] += u * p[j];
        }
        copy(B2, B2 + 12, y);
        for (int i = 0; i < 32; i++) {
            const float u = max(0.f, k[i]);
            const float *p = W2 + i * 12;
            for (int j = 0; j < 12; j++)
                y[j] += u * p[j];
        }
    }
};
struct Projection {
    Body pos[3];
    bool ready = false;
};
Projection guess[8];
// 只在常规阶段对仍可移动的近邻启用预测。蓄力期间的位置服从游戏规则。
void inferMotion(const Tank &t) {
    const auto &f = mem[t.id];
    const auto &g = mem[me.id];
    auto &path = guess[t.id];
    alignas(16) float x[48], y[12];
    auto axis = Dynamics::encode(*this, t, me, f.omega, f.accel, g.omega, g.accel, x);
    MotionNet::logits(x, y);
    int j = 0;
    for (int k : {4, 11, 19}) {
        float *o = y + 4 * j;
        Body q = t.z;
        // 把统计位移约束到物理可达范围。穿墙预测留给原先的逐帧外推处理。
        P shift = axis.u * (k * 2.5 * o[0]) + axis.v * (k * 2.5 * o[1]);
        if (shift.len2() > 6.25 * k * k)
            shift = shift * (2.5 * k / shift.len());
        q.p = q.p + shift;
        if (!clear(t.z.p, q.p) || room(q.p) < 8.) {
            path.ready = false;
            return;
        }
        q.a += axis.sign * (da * k) * clamp(double(o[2]), -1., 1.);
        q.v = clamp(150. * o[3], -100., 150.);
        path.pos[j++] = q;
    }
    path.ready = true;
}
P predictPoint(const Tank &t, double time) {
    const auto &a = guess[t.id];
    double k = clamp(time * 60., 0., 27.);
    if (k <= 4.)
        return t.z.p + (a.pos[0].p - t.z.p) * (k * .25);
    if (k <= 11.)
        return a.pos[0].p + (a.pos[1].p - a.pos[0].p) * ((k - 4.) / 7.);
    if (k <= 19.)
        return a.pos[1].p + (a.pos[2].p - a.pos[1].p) * ((k - 11.) / 8.);
    const Body &z = a.pos[2];
    P next = z.p + unit(z.a) * (z.v * (k - 19.) / 60.);
    return clear(z.p, next) ? next : z.p;
}
