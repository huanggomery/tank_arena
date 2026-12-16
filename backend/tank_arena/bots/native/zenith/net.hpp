// 固定宽度网络只使用栈内存。两个输出分别预测未来二十四帧、八帧内开始一次有效得分交互的机会。
#include "horizon.hpp"
struct Evaluator {
    static constexpr bool extra = true;
#include "weights.hpp"
    static void logits(const float *x, float *y) {
        alignas(16) float h[32], k[16];
        copy(B0, B0 + 32, h);
        for (int i = 0; i < 40; i++) {
            const float *p = W0 + i * 32;
            for (int j = 0; j < 32; j++)
                h[j] += x[i] * p[j];
        }
        copy(B1, B1 + 16, k);
        for (int i = 0; i < 32; i++) {
            const float u = max(0.f, h[i]);
            const float *p = W1 + i * 16;
            for (int j = 0; j < 16; j++)
                k[j] += u * p[j];
        }
        y[0] = B2[0];
        y[1] = B2[1];
        for (int j = 0; j < 16; j++) {
            float z = max(0.f, k[j]);
            y[0] += W2[j * 2] * z;
            y[1] += W2[j * 2 + 1] * z;
        }
    }
    static float prob(const float *x) {
        float y[2];
        logits(x, y);
        return .68f / (1.f + exp(-y[0])) + .32f / (1.f + exp(-y[1]));
    }
};
// 前缀相同的候选序列会到达同一状态。按帧缓存结果，避免重复提取几何特征。
struct Mark {
    uint64_t key = 0;
    double value = 0.;
};
Mark memo[256]{};
struct Ahead {
    int index;
    Body future[3];
};
Ahead nearby[8];
int actors = 0;
// 邻近对手的运动在本帧内共用。缓存和状态只属于当前选手实例。
void assess() {
    actors = 0;
    for (auto &a : guess)
        a.ready = false;
    for (int i = 1; i < int(ts.size()); ++i) {
        auto &e = ts[i];
        if ((e.z.p - me.z.p).len2() > 292 * 292)
            continue;
        Ahead &a = nearby[actors++];
        a.index = i;
        if (!final && e.charge <= 0)
            inferMotion(e);
        Body z = e.z;
        for (int k = 1; k <= 19; k++) {
            if (k > ceil(e.charge * 60)) {
                Body next = step(z, z.v > 20 ? 1 : z.v < -20 ? -1 : 0, 0);
                if (abs(next.v) > abs(z.v))
                    next.v = z.v;
                z = next;
            }
            if (k == 4 || k == 11 || k == 19)
                a.future[k == 4 ? 0 : k == 11 ? 1 : 2] = z;
        }
    }
    if (actors)
        for (auto &m : memo)
            m.key = 0;
}
// 在候选路线的关键时点进行双向估值。多个对手的风险可以累加，同一时点只争取最高的一次得分。
double scoreState(Body z, int k, uint64_t key) {
    auto &slot = memo[(key ^ (key >> 17)) & 255];
    if (slot.key == key)
        return slot.value;
    auto mk = [&](Body state, const Tank &t, double delay) -> LocalState {
        return {state, max(0., delay - k), int(t.shield > k * dt + .26 || t.item == 1),
                int(t.fan > k * dt || t.item == 3), int(t.item == 2 || t.charge > k * dt)};
    };
    LocalState self = mk(z, me, cool * 60);
    double forcedCost = 0., forcedGain = 0.;
    double gain = 0, harm = 0, exposed = 0;
    for (int i = 0; i < actors; ++i) {
        auto &a = nearby[i];
        auto &t = ts[a.index];
        Body q = a.future[k == 4 ? 0 : k == 11 ? 1 : 2];
        P diff = z.p - q.p;
        double d = diff.len();
        if (d > 287.)
            continue;
        // 近敌预计继续调整朝向。限幅防止长期外推转角。
        double delta = wrap(diff.ang() - q.a);
        if (abs(delta) < 1.05)
            q.a += clamp(delta, -k * da * .65, k * da * .65) * .82;
        if (guess[t.id].ready) {
            const auto &g = guess[t.id].pos[k == 4 ? 0 : k == 11 ? 1 : 2];
            q.p = q.p + (g.p - q.p) * 1.0;
            q.a += wrap(g.a - q.a) * 1.0;
            q.v += (g.v - q.v) * 1.0;
            d = (z.p - q.p).len();
        }
        LocalState foe = mk(q, t, mem[t.id].shot + 12 - tick);
        alignas(16) float x[42];
        features(*this, foe, self, x);
        // 两组网络的训练时间窗不同。输出用于候选间排序，叠加后不再解释为概率。
        float loss = Evaluator::prob(x);
        if (Evaluator::extra && !final)
            loss += 0.33f * Timeline::predict(x, false, 0.53f);
        features(*this, self, foe, x);
        float value = Evaluator::prob(x);
        if (Evaluator::extra && !final)
            value += 0.31f * Timeline::predict(x, true, 0.53f);

        if (k == 11 && d < 199.) {
            // 优先检验近期能行动的一方，持盾时允许另一方更靠近。
            if (!self.shield && t.charge <= 11. * dt && foe.wait < 3.)
                exposed = max(exposed, freedom(q, z, sp));
        }
        if ((k == 4 || k == 11) && d < 200. && !final && (a.index == nearId || a.index == focus)) {
            // 已经面临无法整段躲开的情形时，降低对互换收益的估计。
            double bad = !self.shield && foe.wait < 1.5 && t.charge <= k * dt
                             ? exchange(q, z, k, true, foe.fan)
                             : 0.;
            double good =
                !foe.shield && self.wait < 1.5 && ammo > 0 ? exchange(z, q, k, false, self.fan) : 0.;
            forcedCost = max(forcedCost, bad * (1. - .18 * good));
            forcedGain = max(forcedGain, good * (1. - .60 * bad));
        }
        if (t.charge > k * dt)
            loss = 0.;
        if (ammo == 0)
            value *= .1;
        harm += min(.6f, loss);
        gain = max(gain, double(min(.6f, value)));
    }
    // 周围同时有多名对手时控制累积风险，残局只有一个对手时重新平衡攻守。
    // 局部得分由最有把握的一次交手决定，危险可以来自多方。
    // 最后只剩两人时按残局系数调节机会价值，避免在有多条退路时过早锁定。
    double lossWeight = 163. * Preference::riskValue * (actors > 1 ? Preference::crowdValue : 1.);
    double gainWeight = 231. * Preference::pointValue * (ts.size() == 2 ? Preference::finalValue : 1.);
    double phaseWeight = k == 4    ? 1.4 / Preference::forecastTime
                         : k == 11 ? 1.
                                   : .7 * Preference::forecastTime;
    double result = (harm * lossWeight - gain * gainWeight) * phaseWeight;
    result += 28.0 * exposed;
    result += 42.0 * forcedCost - 9.0 * forcedGain;
    slot = {key, result};
    return result;
}
