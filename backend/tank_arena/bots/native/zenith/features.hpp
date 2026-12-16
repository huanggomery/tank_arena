// 以交手双方的相对位置为坐标系，不包含地图编号、选手身份或离线比赛信息。
// 两个方向共享特征变换。训练和部署使用同一段计算以避免数值偏差。
static constexpr int featureSize = 40;
struct LocalState {
    Body z;
    double wait;
    int shield, fan, laser;
};
static void mobility(const World &w, Body z, P forward, P normal, double *d) {
    d[0] = min(w.room(z.p) - 14, 30.) / 30.;
    P dir = unit(z.a);
    // 使用近墙空间近似未来两次加减速的可活动量。相同距离在死角和走廊中含义不同。
    P a[5] = {dir * 21., dir * -21., forward * -22., normal * 21., normal * -21.};
    double b[5];
    for (int j = 0; j < 5; j++)
        b[j] = min(w.room(z.p + a[j]), 22.) / 22.;
    d[1] = b[0];
    d[2] = b[1];
    d[3] = b[2];
    d[4] = min(b[3], b[4]);
    d[5] = max(b[3], b[4]);
}
static void features(const World &w, LocalState a, LocalState b, float *x) {
    P diff = b.z.p - a.z.p;
    double distance = max(1., diff.len());
    P u = diff * (1. / distance);
    P normal{-u.y, u.x};
    P va = unit(a.z.a), vb = unit(b.z.a);
    double ax = u.dot(va), ay = normal.dot(va), bx = -u.dot(vb), by = normal.dot(vb);
    double sa = a.z.v / 150., sb = b.z.v / 150.;
    double r[featureSize] = {};
    r[0] = (distance - 160.) / 120.;
    r[1] = ax;
    r[2] = bx;
    r[3] = abs(ay);
    r[4] = abs(by);
    r[5] = ay * by;
    r[6] = sa;
    r[7] = sb;
    r[8] = sa * ax;
    r[9] = sb * bx;
    r[10] = clamp(1. - 10 * (1. - ax), 0., 1.);
    r[11] = clamp(1. - 10 * (1. - bx), 0., 1.);
    r[12] = clamp(a.wait * .08, 0., 1.);
    r[13] = clamp(b.wait * .08, 0., 1.);
    r[14] = a.shield;
    r[15] = b.shield;
    r[16] = a.fan;
    r[17] = b.fan;
    r[18] = a.laser;
    r[19] = b.laser;
    r[20] = w.clear(a.z.p, b.z.p);
    r[21] = w.clear(a.z.p + va * (sa * 17), b.z.p + vb * (sb * 17));
    double stepSide = (a.z.v * ay - b.z.v * by) / 340.;
    r[22] = abs(stepSide);
    r[23] = clamp((distance - 36.) / (340 + bx * b.z.v), 0., 1.2);
    double leading = by * b.z.v / 340.;
    r[24] = min(1., abs(leading - ay) * 4.);
    r[25] = min(1., abs(leading - ay) * distance / 22.);
    r[26] = clamp(1. - abs(ay) * distance / 38., 0., 1.);
    r[27] = clamp(1. - abs(by) * distance / 38., 0., 1.);
    mobility(w, a.z, u, normal, r + 28);
    mobility(w, b.z, u * -1., normal, r + 34);
    for (int j = 0; j < featureSize; ++j)
        x[j] = float(r[j]);
}
