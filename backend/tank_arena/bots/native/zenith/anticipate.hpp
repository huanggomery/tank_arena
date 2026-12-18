// 对手可能在几帧后选定光束方向。预估那一刻还来不来得及横移，
// 已持有激光的同向窗口由逐帧风险预测处理。
struct ThreatLine {
    P a[6], b[6];
    int n = 0;
    double weight = 0.;
};
static constexpr int aheadLimit = 14;
vector<ThreatLine> attackLine[aheadLimit + 1];
Mark avoidMemo[512]{};
int upcoming = 0;
void lookAhead() {
    if (upcoming)
        for (auto &v : attackLine)
            v.clear();
    upcoming = 0;
    if (me.item == 1 || me.shield > .47)
        return;
    for (size_t j = 1; j < ts.size(); ++j) {
        auto &e = ts[j];
        if (e.item != 2)
            continue;
        // 转动一帧最多改变固定角度。短期先覆盖立刻可用的路线，再沿两个转向展开。
        for (int sign : {-1, 1}) {
            Body brake = e.z, keep = e.z;
            for (int turns = 0; turns < aheadLimit; turns++) {
                if (turns == 0 && sign < 0)
                    continue;
                if (turns * dt >= e.ttl)
                    break;
                if (turns > 0) {
                    brake = step(brake, 0, sign);
                    keep = step(keep, e.z.v > 25 ? 1 : e.z.v < -25 ? -1 : 0, sign);
                }
                // 对方可能停下或保持速度，两种假设接近时只需展开一次。
                int n = (keep.p - brake.p).len2() > 20. ? 2 : 1;
                for (int opt = 0; opt < n; ++opt) {
                    auto z = opt ? keep : brake;
                    auto r = ray(z.p, unit(z.a), 1200, 5);
                    if (e.shield <= .26 && r.gap(z.p, 1) < 13.)
                        continue;
                    ThreatLine one;
                    int k = turns + 1;
                    for (int a = 0; a < r.n; a++) {
                        auto span = r.s[a];
                        if (dist2(me.z.p, span.a, span.b) > pow(51. + k * 2.5, 2))
                            continue;
                        double w = (opt ? .63 : 1.) / (1. + .11 * turns + .04 * a);
                        if (turns > 2 && mem[e.id].omega * sign < -.028)
                            w *= .60;
                        one.a[one.n] = span.a;
                        one.b[one.n++] = span.b;
                        one.weight = max(one.weight, w);
                    }
                    if (one.n) {
                        attackLine[k].push_back(one);
                        upcoming = max(upcoming, k);
                    }
                }
            }
        }
    }
    if (upcoming) {
        for (auto &v : avoidMemo)
            v.key = 0;
    }
}
double spareRoom(Body z, int k, uint64_t key) {
    auto &slot = avoidMemo[(key ^ (key >> 19)) & 511];
    if (slot.key == key)
        return slot.value;

    // 假设对手在候选帧启动激光，按本局蓄力时长推演。保留加速、刹车、反向和贴墙后的实际端点。
    P options[6];
    bool usable[6];
    bool oneUsable = false;
    int n = 0;
    for (int m : {-1, 1})
        for (int t : {-1, 0, 1}) {
            Body p = z;
            bool available = true;
            for (int i = 1; i <= min(chargeTicks, H - k); ++i) {
                p = step(p, m, t);
                if (k + i <= lastRisk)
                    for (const auto &a : danger[k + i]) {
                        if (!a.kind && dist2(p.p, a.x, a.y) < (a.r + .35) * (a.r + .35))
                            available = false;
                    }
            }
            oneUsable |= available;
            usable[n] = available;
            options[n++] = p.p;
        }
    double worst = 0.;
    for (const auto &line : attackLine[k]) {
        double r = 0.;
        // 若至少有一条已知安全的退路，则只用这些退路计算是否能同时避开光束。
        for (int i = 0; i < n; i++) {
            if (oneUsable && !usable[i])
                continue;
            P p = options[i];
            double d = 1.e8;
            for (int j = 0; j < line.n; j++)
                d = min(d, dist2(p, line.a[j], line.b[j]));
            r = max(r, d);
        }
        // 处在难以脱离的姿态时优先改变速度和朝向。软余量吸收未观测到的后续移动。
        double deficit = max(0., 20.5 - sqrt(r));
        worst = max(worst, min(132., deficit * deficit * 2.25) * line.weight * 1.18);
    }
    slot = {key, worst};
    return worst;
}
