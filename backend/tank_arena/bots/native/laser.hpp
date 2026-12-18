// 星弧和天顶共用光路决策，几何和子弹风险沿用各自的 World。
// 从激活帧到发射帧两端都要移动，因此新启动时预测步数比倒计时多一帧。
int chargeTicks = 15, laserMove = 0;
struct Sight {
    int seen = -2, straight = 0;
    double angle = 0;
};
Sight sights[8];

void anticipateLaser(const Tank &e) {
    if (e.item != 2)
        return;
    // 只有持有信息公开。连续同向越久，可能的最早发射时刻越近。
    auto &s = sights[e.id];
    s.straight = s.seen == tick - 1 && abs(wrap(s.angle - e.z.a)) < 1e-5
                     ? min(chargeTicks, s.straight + 1) : 0;
    s.seen = tick;
    s.angle = e.z.a;
    int last = min(H, chargeTicks + 1);
    int first = max(1, last - s.straight - 1);
    auto beam = ray(e.z.p, unit(e.z.a), 1200, 5);
    for (int j = 0; j < beam.n; ++j) {
        auto span = beam.s[j];
        if (dist2(me.z.p, span.a, span.b) > pow(2.5 * last + 34, 2))
            continue;
        // 用软风险表达发射时刻的不确定性，不把整条光路当成必死区域。
        for (int k = first; k <= last; ++k)
            put(k, span.a, span.b, 14, 1. + .12 * s.straight, 2);
    }
}

// 锁定朝向后仍可换挡。逐帧检查路径，贴墙滑动会改变最后的反弹光路。
double laserRoute(Body &z, int move, int steps) const {
    double cost = 0;
    for (int k = 1; k <= steps; ++k) {
        z = step(z, move, 0, true);
        if (risk[cell(z.p)] == 2)
            cost += 5000;
        if (me.shield > k * dt)
            continue;
        for (const auto &a : danger[k]) {
            if (dist2(z.p, a.x, a.y) < pow(a.r + 2, 2))
                cost += a.kind == 0 ? 1000 : a.weight;
        }
    }
    return cost;
}

int steerLaser() {
    // 观测秒数保留四位小数，允许半个末位的误差，避免刚好整帧时多算一步。
    int steps = clamp(int(ceil(me.charge * 60 - .0031)), 1, H);
    double best = 1e12;
    int next = laserMove;
    for (int m : {laserMove, 0, 1, -1}) {
        Body z = me.z;
        double cost = laserRoute(z, m, steps) + (m == laserMove ? 0 : 3);
        if (ray(z.p, unit(z.a), 1200, 5).gap(z.p, 1) < 16)
            cost += 10000;
        if (cost < best) {
            best = cost;
            next = m;
        }
    }
    laserMove = next;
    return next;
}

int laserAim() {
    if (me.item != 2 || evac || (!guarded && duel && range < 143 && face < .85))
        return 99;
    // 即时激光在移动前结算。自定义超长蓄力按当前求解器的预测窗口截断。
    int steps = chargeTicks ? min(H, chargeTicks + 1) : 0;
    int limit = min(duel ? 13 : 36, H - steps);
    array<array<array<P, 9>, H + 1>, 8> paths;
    for (size_t i = 1; i < ts.size(); ++i) {
        int j = 0;
        for (int m : {-1, 0, 1})
            for (int t : {-1, 0, 1}) {
                Body z = ts[i].z;
                paths[i][0][j] = z.p;
                for (int k = 1; k <= steps + limit; ++k) {
                    z = step(z, m, t);
                    paths[i][k][j] = z.p;
                }
                ++j;
            }
    }
    double best = 1e9;
    int opt = 99;
    for (int offset = -limit; offset <= limit; ++offset) {
        // 预转向阶段先制动，到位后重新计算三种移动方案，避免把转向误差带入发射。
        Body start = me.z;
        for (int k = 0; k < abs(offset); ++k)
            start = step(start, 0, offset > 0 ? 1 : -1, true);
        int k = steps + abs(offset);
        for (int m : {0, 1, -1}) {
            if (offset && m)
                continue;
            Body z = start;
            if (offset) {
                // 预瞄尚未承诺路线，先按刹车推演余速造成的位移和滑墙。
                for (int i = 0; i < steps && abs(z.v) > 1e-6; ++i)
                    z = step(z, 0, 0, true);
            }
            double cost = offset ? 0 : laserRoute(z, m, steps);
            if (cost >= 1000)
                continue;
            auto beam = ray(z.p, unit(z.a), 1200, 5);
            if (beam.gap(z.p, 1) < 18)
                continue;
            for (size_t i = 1; i < ts.size(); ++i) {
                if (ts[i].shield > k * dt || beam.gap(ts[i].z.p) > k * 2.5 + 20)
                    continue;
                double worst = 0, avg = 0;
                for (P p : paths[i][k]) {
                    double d = beam.gap(p);
                    worst = max(worst, d);
                    avg += d / 9;
                }
                // 优先覆盖全部九种动作。预瞄和即将到期时适当放宽。
                if (worst > (me.ttl < 1.5 ? 19 : offset ? 17 : 13.5))
                    continue;
                double score = worst + .17 * avg + abs(offset) * .56 + cost;
                if (m * me.z.v > 0)
                    score -= .15;
                if (score < best) {
                    best = score;
                    opt = offset;
                    laserMove = m;
                }
            }
        }
    }
    return opt;
}
