// 在对手自己的局部坐标系预测运动。镜像状态共享样本，靠近中线时用最近一次转向消解左右差异。
// 不依赖对手名字。输入仅来自当前可见几何、道具和上一帧保留的加速度、角速度。
struct Dynamics {
    struct Axis {
        P u, v;
        double sign;
    };
    static Axis basis(Body a, Body b, double omega) {
        P u = unit(a.a), v = {-u.y, u.x};
        double y = (b.p - a.p).dot(v);
        double sign = (abs(y) < 1. ? omega : y) < 0 ? -1. : 1.;
        return {u, v * sign, sign};
    }
    template <class Space>
    static Axis encode(const Space &w, const Tank &t, const Tank &player, double omega, double accel,
                       double ours, double ourAccel, float *x) {
        Body a = t.z, b = player.z;
        Axis f = basis(a, b, omega);
        P u = f.u, v = f.v, offset = b.p - a.p;
        double d = max(1., offset.len());
        P aim = unit(b.a);
        x[0] = clamp((d - 165.) / 140., -1.2, 2.);
        x[1] = offset.dot(u) / d;
        x[2] = offset.dot(v) / d;
        x[3] = aim.dot(u);
        x[4] = aim.dot(v);
        x[5] = a.v / 150.;
        x[6] = b.v / 150.;
        x[7] = omega * f.sign / da;
        x[8] = accel;
        x[9] = ours * f.sign / da;
        x[10] = ourAccel;
        x[11] = clamp(offset.dot(v) / 40., -1., 1.);
        x[12] = clamp(offset.dot(u) / 40., -1., 1.);
        x[13] = w.clear(a.p, b.p);
        x[14] = w.clear(a.p + u * (a.v * .14), b.p + aim * (b.v * .14));
        x[15] = -aim.dot(offset) / d;
        x[16] = clamp(aim.cross(offset) * f.sign / 41., -1., 1.);
        x[17] = clamp((d - 37.) / (340. + a.v) / .8, 0., 1.);
        x[18] = clamp((aim * b.v - u * a.v).dot(offset) / (d * 180.), -1., 1.);
        x[19] = f.sign * wrap(offset.ang() - a.a) / pi;
        int base = 20;
        for (auto &y : {t, player}) {
            x[base++] = y.shield > .05 || y.item == 1;
            x[base++] = y.fan > 0. || y.item == 3;
            x[base++] = y.item == 2 || y.charge > 0.;
            x[base++] = min(1., 4 * y.charge);
        }
        // 墙边的可达距离会改变后续惯性。沿走廊和两侧各取一个点，并实际走一段短轨迹。
        for (P p : {a.p, a.p + u * 22., a.p - u * 22., a.p + v * 22., a.p - v * 22.})
            x[base++] = min(36., w.room(p)) / 36.;
        double threat = 0, side = 0, reach = 0;
        for (auto &ball : w.bs) {
            P rel = ball.p - a.p, dv = ball.v - u * a.v;
            if (rel.len2() > 185. * 185.)
                continue;
            double hit = clamp(-rel.dot(dv) / max(1., dv.len2()), 0., .48);
            P part = rel + dv * hit;
            double p = (1. - hit * 1.6) * max(0., 1. - part.len() / 46.);
            if (p > threat) {
                threat = p;
                side = clamp(part.dot(v) / 22., -1., 1.);
                reach = clamp(dv.dot(u) / 360., -1., 1.);
            }
        }
        x[33] = threat;
        x[34] = side * threat;
        x[35] = reach * threat;
        x[36] = clamp(min(w.room(b.p), 34.) / 34., 0., 1.);
        x[37] = clamp(omega * f.sign * (a.v / 150.) / da, -1., 1.);
        x[38] = clamp(offset.dot(v) / d * 8., -1., 1.);
        x[39] = abs(a.v) / 150.;
        base = 40;
        for (int m : {-1, 1})
            for (int side : {-1, 1}) {
                Body q = a;
                for (int i = 0; i < 12; i++)
                    q = w.step(q, m, int(f.sign) * side);
                x[base++] = (q.p - a.p).dot(u) / 30.;
                x[base++] = (q.p - a.p).dot(v) / 15.;
            }
        return f;
    }
    // 对每个预估时点，分别以最大前进量、最大转角和最大正向速度归一化。
    static void target(Body a, Body b, Axis f, int k, float *y) {
        y[0] = (b.p - a.p).dot(f.u) / (k * 2.5);
        y[1] = (b.p - a.p).dot(f.v) / (k * 2.5);
        y[2] = f.sign * wrap(b.a - a.a) / (da * k);
        y[3] = b.v / 150.;
    }
};
