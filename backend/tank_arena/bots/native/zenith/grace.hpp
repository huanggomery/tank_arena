// 对手的转向是离散的。比较各条退路在同一时刻的角度区间，
// 只有某个实际可用的转向能同时覆盖全部退路时，才判为很难逃离。
Mark corridors[512]{};
void resetGrace() {
    if (actors)
        for (auto &c : corridors)
            c.key = 0;
}
double grace(Body pos, int k, uint64_t key) {
    if (final || me.item == 1 || me.shield > (k + 24) * dt)
        return 0.;
    auto &memoized = corridors[(key ^ (key >> 18)) & 511];
    if (memoized.key == key)
        return memoized.value;
    const double stride = sp * dt;
    double worst = 0.;
    for (int i = 0; i < actors; i++) {
        const auto &a = nearby[i];
        if (a.index != nearId && a.index != focus)
            continue;
        const auto &e = ts[a.index];
        if (e.charge > 0 || tick + k <= mem[e.id].shot + 12)
            continue;
        P origin = e.z.p;
        // 只用当前可见运动推测位置。转向范围从观测到的角度开始计算。
        if (guess[e.id].ready)
            origin = predictPoint(e, k * dt);
        else {
            P next = origin + unit(e.z.a) * (e.z.v * dt * min(k, 7));
            if (clear(origin, next))
                origin = next;
        }
        P diff = pos.p - origin;
        double d = diff.len();
        if (d > 198. || d < 27.)
            continue;
        double angle = diff.ang();
        double turn0 = wrap(e.z.a - angle);
        if (abs(turn0) > k * da + .55 || !clear(origin, pos.p))
            continue;
        P axis = diff * (1. / d);
        double low = 10., high = -10.;
        int valid = 0;
        // 假设本帧结束后可以观察到新的局面，再选择加速、反向和转动。
        // 在与对手相遇的半径上测量每条路线的角偏差，排除穿过已知危险的路线。
        for (int m : {-1, 1})
            for (int t : {-1, 0, 1}) {
                Body z = pos;
                bool free = true;
                P sep = diff;
                for (int f = 1;
                     f <= min(42, H - k) && sep.len2() > (26. + stride * f) * (26. + stride * f); f++) {
                    z = step(z, m, t);
                    if (k + f <= lastRisk) {
                        for (const auto &v : danger[k + f]) {
                            if (v.kind == 0 && dist2(z.p, v.x, v.y) < (v.r - .5) * (v.r - .5)) {
                                free = false;
                                break;
                            }
                        }
                    }
                    if (!free)
                        break;
                    sep = z.p - origin;
                }
                if (!free)
                    continue;
                double bearing = atan2(axis.cross(sep), axis.dot(sep));
                low = min(low, bearing);
                high = max(high, bearing);
                ++valid;
            }
        if (!valid)
            continue;
        // 逐帧可转角度给出两侧的上限。最近的可达角度是连续最优解的离散投影。
        double center = (low + high) * .5;
        double turn = clamp(round((center - turn0) / da), -double(k), double(k));
        double facing = turn0 + turn * da;
        double aperture = (high - low) * .5 + abs(center - facing);
        double hitGap = aperture * d;
        if (hitGap >= 27.)
            continue;
        int mask;
        if (hit(origin, unit(facing + angle), d, mask) < d - 20.)
            continue;
        double dangerNow = clamp((25. - hitGap) / 13., 0., 1.) * clamp((198. - d) / 50., 0., 1.);
        worst = max(worst, dangerNow);
    }
    memoized = {key, worst};
    return worst;
}
