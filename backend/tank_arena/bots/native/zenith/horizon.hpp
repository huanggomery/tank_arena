// 对手的策略不随名字区分。最后两个特征表示估计我方得分还是失分，
// 用两段不同长度的未来局面同时校准。组合时不把两个窗口当成独立事件。
struct Timeline {
#include "horizon_weights.hpp"
    static void forward(const float *x, float *y) {
        alignas(16) float h[48], k[32];
        copy(B0, B0 + 48, h);
        for (int i = 0; i < 42; i++) {
            const auto *q = W0 + 48 * i;
            for (int j = 0; j < 48; j++)
                h[j] += x[i] * q[j];
        }
        copy(B1, B1 + 32, k);
        for (int i = 0; i < 48; i++) {
            const auto *q = W1 + 32 * i;
            float s = max(0.f, h[i]);
            for (int j = 0; j < 32; j++)
                k[j] += s * q[j];
        }
        y[0] = B2[0];
        y[1] = B2[1];
        for (int j = 0; j < 32; j++) {
            float z = max(0.f, k[j]);
            y[0] += z * W2[2 * j];
            y[1] += z * W2[2 * j + 1];
        }
    }
    static float predict(float *x, bool gaining, float ratio) {
        x[40] = gaining ? 1.f : 0.f;
        x[41] = gaining ? 0.f : 1.f;
        float out[2];
        forward(x, out);
        return ratio / (1.f + exp(-out[0])) + (1.f - ratio) / (1.f + exp(-out[1]));
    }
};
