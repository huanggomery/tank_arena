// 对近距离交手估计对方选定方向以后，自己的可行路线还剩多少横向余量。
// 分别检验前进或倒车时向左、向右转的四种组合。每种假设都跟踪到穿过同一距离处为止。
double freedom(Body a, Body b, double speed) const {
    P diff = b.p - a.p;
    double d = diff.len();
    if (d < 26 || d > 199)
        return 0.;
    P axis = diff * (1. / d), across{-axis.y, axis.x};
    if (!clear(a.p, b.p))
        return 0.;
    const double stepSize = dt * speed;
    double center = (unit(b.a) * b.v).dot(across) / speed;
    double bias = clamp(center, -.39, .39) * clamp((d - 32.) / 95., 0., .70);
    double need = abs(wrap(diff.ang() + bias - a.a));
    if (need > .53)
        return 0.;
    int n = min(34, int(ceil((d - 14.) / (stepSize - 1.4))));
    double low = 10., high = -10.;
    for (int m : {-1, 1})
        for (int t : {-1, 1}) {
            Body z = b;
            double frac = 0;
            for (int h = 1; h <= n; h++) {
                z = step(z, m, t);
                P q = z.p - a.p;
                double dx = max(20., q.dot(axis));
                // 最近接触出现在中心相交前。折算成原相隔距离上的横向偏差。
                frac = q.dot(across) / dx;
                if (dx < 32. + h * stepSize)
                    break;
            }
            low = min(low, frac);
            high = max(high, frac);
        }
    double span = .5 * d * (high - low);
    double lining = abs(wrap(diff.ang() + atan(.5 * (high + low)) - a.a));
    double face = clamp(1.16 - 2.40 * lining, 0., 1.);
    double proximity = clamp((198. - d) / 48., 0., 1.);
    // 若几种反应都集中在极窄范围内，较早结束逼近并主动改变横向姿态。
    return face * proximity * clamp((23. - span) / 14., 0., 1.);
}
