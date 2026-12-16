// 常规路径全部触及危险区时，用多段控制补搜细小的可行区域。
// 首先尝试保留原路径的低风险前半段，然后用新的转向和变速时机接续。
// 全程检查已经看见的威胁，后段的临界距离不会被视为立即出局。
void rescue(Path &best, double heading) {
    if (best.hit > H || (guarded && me.shield > .49))
        return;
    int end = lastRisk;
    int budget = best.hit > 29 ? 174 : best.hit > 12 ? 268 : 375;
    int firstDanger = best.hit;
    Path original = best;
    double high = -1e30;
    auto test = [&](int cut, int mid, Key first, Key second, Key third, bool keep) {
        if (--budget < 0)
            return;
        Body z = me.z;
        double gap = 7., cost = 0.;
        int firstHit = H + 1;
        Key path[H + 1];
        for (int k = 1; k <= end; k++) {
            Key a = k <= cut ? (keep ? original.key[k] : first) : k <= mid ? second : third;
            path[k] = a;
            z = step(z, a.m, a.t, closeCar && k <= 6);
            if (risk[cell(z.p)] == 2)
                cost += 3.;
            for (const auto &v : danger[k]) {
                if (v.kind != 0)
                    continue;
                double d = dist2(z.p, v.x, v.y);
                if (d >= 784)
                    continue;
                double margin = sqrt(d) - v.r;
                gap = min(gap, margin);
                if (margin < .025) {
                    firstHit = k;
                    break;
                }
            }
            if (firstHit <= H)
                break;
        }
        // 先保证碰撞发生得更晚，再比较余量和转向。这也适用于仅是触及保守外边界的路线。
        double score = firstHit * 100 + 4 * gap - abs(wrap(z.a - heading)) - cost;
        if (score > high && firstHit >= firstDanger) {
            high = score;
            best.hit = firstHit;
            int used = min(end, firstHit);
            for (int k = 1; k <= H; k++)
                best.key[k] = k <= used ? path[k] : third;
        }
    };
    test(H, H, {}, {}, {}, true);
    for (int lead : {10, 18, 6, 25}) {
        int c = max(0, firstDanger - lead);
        for (int m : {1, -1, 0})
            for (int r : {1, -1, 0}) {
                test(c, H, {}, {m, r}, {m, r}, true);
                test(c, c + 7, {}, {m, r}, {-m, -r}, true);
            }
    }
    for (int cut : {4, 8, 13, 2, 17, 11, 22, 29}) {
        for (int m : {1, -1, 0})
            for (int t : {1, -1, 0}) {
                for (int a : {-1, 1})
                    for (int r : {-1, 1}) {
                        test(cut, H, {m, t}, {a, r}, {a, r}, false);
                        if (budget <= 0)
                            return;
                        test(cut, cut + 8, {m, t}, {a, r}, {-a, -r}, false);
                        if (budget <= 0)
                            return;
                    }
            }
    }
}
