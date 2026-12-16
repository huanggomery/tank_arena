// 对一次近距接触，先固定本帧朝向，再让对面从九种动作里选择退路。
// 所有退路要面对同一个已选方向。若分开取每条退路上的最好方向，会夸大对手的能力。
double exchange(Body source, Body other, int frame, bool defending, bool spread) const {
    P off = other.p - source.p;
    double rangeNow = off.len();
    if (rangeNow < 27. || rangeNow > 200. || abs(wrap(off.ang() - source.a)) > .61)
        return 0.;
    if (!clear(source.p, other.p))
        return 0.;
    double stride = sp * dt;
    int stop = clamp(int(ceil((rangeNow + 2.) / (stride - 1.52))), 2, min(H - frame, 34));
    P axis[9];
    double extent[9] = {};
    int first = spread ? -4 : -1, last = spread ? 4 : 1;
    // 只有三个可选转向。扇形道具对应的三个分支必须一起评估。
    for (int t = first; t <= last; t++) {
        int shift = t < -1 ? -1 : t > 1 ? 1 : 0;
        P v = unit(source.a + (t - 3 * shift) * da + shift * pi / 15.);
        axis[4 + t] = v;
        int mask;
        extent[4 + t] = hit(source.p, v, 21. + stop * stride, mask);
    }
    double all[3] = {1., 1., 1.};
    double total[3] = {}, count = 0.;
    const P forward = off * (1. / rangeNow);
    for (int m : {-1, 1, 0})
        for (int steer : {-1, 1, 0}) {
            Body z = other;
            double best[3] = {1.e6, 1.e6, 1.e6};
            bool open = true;
            for (int h = 1; h <= stop; h++) {
                z = step(z, m, steer);
                P shift = z.p - source.p;
                double along = shift.dot(forward);
                const double start = 20. + (h - 1) * stride;
                if (defending && frame + h <= lastRisk) {
                    for (const auto &a : danger[frame + h]) {
                        if (a.kind == 0 && dist2(z.p, a.x, a.y) < (a.r - .4) * (a.r - .4)) {
                            open = false;
                            break;
                        }
                    }
                    if (!open)
                        break;
                }
                if (start + stride + 25. < along)
                    continue;
                if (start > along + 26.)
                    break;
                for (int t = first; t <= last; t++) {
                    P v = axis[4 + t];
                    double end = min(extent[4 + t], start + stride);
                    if (end <= start)
                        continue;
                    int j = (t + 4) % 3;
                    best[j] = min(best[j], (shift - v * clamp(shift.dot(v), start, end)).len2());
                }
            }
            // 已有危险导致这条退路无法执行，交给主搜索负责。均不可行时也交回主搜索。
            if (!open)
                continue;
            count++;
            for (int j = 0; j < 3; j++) {
                double score = clamp((22.5 - sqrt(best[j])) / 9., 0., 1.);
                all[j] = min(all[j], score);
                total[j] += score;
            }
        }
    if (count < 1.)
        return 0.;
    double robust = 0.;
    for (int j = 0; j < 3; j++) {
        double coverage = .34 * total[j] / count + .66 * all[j];
        robust = max(robust, coverage);
    }
    return robust * clamp((200. - rangeNow) / 59., 0., 1.);
}
