// 按完整开发比赛的结果校准。每个系数在所有地图和对手之间共享。
struct Preference {
    static constexpr double riskValue = 1.38515564;    // 可能失分的代价。
    static constexpr double pointValue = 0.97543428;   // 争取得分的收益。
    static constexpr double crowdValue = 0.97774201;   // 同时接近多位对手时的风险调整系数。
    static constexpr double finalValue = 0.66356896;   // 最后两人时的进攻权重。
    static constexpr double forecastTime = 0.79124257; // 远期相对近期的估值权重。
    static constexpr double alignment = 0.86822434;    // 保持交手朝向的偏好。
    static constexpr double clearance = 0.53757814;    // 避开近墙位置的偏好。
    static constexpr double spacing = 0.98008284;      // 近距离保留退路的权重。
    static constexpr double rhythm = 0.47714439;       // 沿用当前移动节奏的偏好。
    static constexpr double glance = 2.22343912;       // 可能出现而尚未发生的近身风险。
    static constexpr double supply = 1.11138483;       // 对地图道具的重视程度。
    static constexpr double hub = 1.87232926;          // 开局向多出口路口转移的偏好。
    static constexpr double patience = 0.96782936;     // 消耗资源所需要的最小收益。
    static constexpr double exitRoom = 1.06503391;     // 经过已知危险时保留余量的权重。
    static constexpr double stockRange = 1.01512663;   // 按剩余资源决定的交手距离。
    static constexpr double routeValue = 0.77360223;   // 未遭遇对手时的行进效率权重。
};
