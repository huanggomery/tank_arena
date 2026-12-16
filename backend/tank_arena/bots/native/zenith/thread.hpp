// 仅在常规路径和应急组合都失败时启动。每层保留多种速度和朝向，
// 防止单一方向上暂时很宽的通道掩盖另一条能走完的窄路。
void detour(Path &best, double heading) {
    if (best.hit > H || (guarded && me.shield > .49))
        return;
    struct Node {
        Body z;
        Key path[H + 1];
        double margin, score;
    };
    constexpr int width = 13;
    Node current[width];
    struct Option {
        Body z;
        int parent;
        Key action;
        double margin, score;
    };
    Option edges[width * 9];
    current[0].z = me.z;
    current[0].score = 0.;
    current[0].margin = 7.;
    int count = 1;
    // 已经承诺的控制后缀用真实碰撞半径做一次复核。紧贴边界时不能直接丢弃。
    if (saved[2].m != 8) {
        Body z = me.z;
        bool ok = true;
        for (int k = 1; k <= lastRisk && ok; k++) {
            Key a = (k < H && saved[k + 1].m != 8) ? saved[k + 1] : best.key[k];
            z = step(z, a.m, a.t, closeCar && k <= 6);
            if (risk[cell(z.p)] == 2)
                ok = false;
            for (const auto &v : danger[k]) {
                if (v.kind == 0 && dist2(z.p, v.x, v.y) < (v.r + .018) * (v.r + .018)) {
                    ok = false;
                    break;
                }
            }
        }
        if (ok) {
            for (int k = 1; k < H && saved[k + 1].m != 8; k++)
                best.key[k] = saved[k + 1];
            best.hit = H + 1;
            return;
        }
    }
    for (int from = 0; from < lastRisk;) {
        int stop = min(lastRisk, from + (from < 9 ? 3 : from < 25 ? 4 : 6));
        int countNext = 0;
        for (int i = 0; i < count; i++) {
            auto &src = current[i];
            for (int m : {-1, 1, 0})
                for (int t : {-1, 0, 1}) {
                    Body z = src.z;
                    double margin = src.margin;
                    bool ok = true;
                    for (int k = from + 1; k <= stop; k++) {
                        z = step(z, m, t, closeCar && k <= 6);
                        if (risk[cell(z.p)] == 2) {
                            ok = false;
                            break;
                        }
                        for (const auto &v : danger[k]) {
                            if (v.kind != 0)
                                continue;
                            double ds = dist2(z.p, v.x, v.y);
                            if (ds > 676.)
                                continue;
                            double gap = sqrt(ds) - v.r;
                            margin = min(margin, gap);
                            if (gap < .018) {
                                ok = false;
                                break;
                            }
                        }
                        if (!ok) {
                            if (k > best.hit) {
                                for (int j = 1; j <= from; j++)
                                    best.key[j] = src.path[j];
                                for (int j = from + 1; j <= H; j++)
                                    best.key[j] = {m, t};
                                best.hit = k;
                            }
                            break;
                        }
                    }
                    if (!ok)
                        continue;
                    // 短期向前试探同一控制。分值较低的状态仍可能因空间差异被保留。
                    Body a = z;
                    double future = 8.;
                    for (int k = stop + 1; k <= min(lastRisk, stop + 9); k++) {
                        a = step(a, m, t, closeCar && k <= 6);
                        for (const auto &v : danger[k]) {
                            if (v.kind != 0)
                                continue;
                            double d = dist2(a.p, v.x, v.y);
                            if (d < 729.)
                                future = min(future, sqrt(d) - v.r + .25 * (k - stop));
                        }
                    }
                    double val = margin * 1.8 + max(-8., future) * .81 - abs(wrap(z.a - heading)) * .27 +
                                 min(12., room(z.p) - 14.) * .055;
                    edges[countNext++] = {z, i, {m, t}, margin, val};
                }
        }
        if (!countNext)
            return;
        stable_sort(edges, edges + countNext,
                    [](const Option &x, const Option &y) { return x.score > y.score; });
        Node next[width];
        int chosen = 0;
        for (int i = 0; i < countNext && chosen < width; i++) {
            auto &e = edges[i];
            bool same = false;
            for (int j = 0; j < chosen; j++) {
                auto &p = next[j].z;
                if ((p.p - e.z.p).len2() < 10. && abs(p.v - e.z.v) < 36 &&
                    abs(wrap(p.a - e.z.a)) < .148) {
                    same = true;
                    break;
                }
            }
            if (same)
                continue;
            Node &u = next[chosen++];
            u.z = e.z;
            u.margin = e.margin;
            u.score = e.score;
            for (int k = 1; k <= from; k++)
                u.path[k] = current[e.parent].path[k];
            for (int k = from + 1; k <= stop; k++)
                u.path[k] = e.action;
        }
        from = stop;
        count = chosen;
        for (int i = 0; i < count; i++)
            current[i] = next[i];
    }
    best.hit = H + 1;
    for (int k = 1; k <= lastRisk; k++)
        best.key[k] = current[0].path[k];
}
