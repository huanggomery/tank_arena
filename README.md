# Tank Arena

极简 2D 俯视角迷宫坦克竞技场与 AI Bot 对战评测平台。支持本地双人同屏对战、AI 脚本自动混战与 60Hz 全帧录像回放。

## 快速启动

环境要求：Python 3.11+（推荐使用 `uv`）与 Node.js 18+。

```bash
# 一键启动后端 (FastAPI + WebSocket) 与前端 (Vite + React)
./start.sh
```

启动后访问：`http://127.0.0.1:5173`（按 `Ctrl+C` 同时停止前后端）。

---

## 游戏模式与规则

### 1. 大乱斗 (`free_for_all`)
- **多小局淘汰制**：每小局最后存活的坦克获胜；支持 `2 ~ 8` 名玩家同场竞技；每次开局与「再来一局」自动生成新随机种子（支持显式指定 `seed` 复现）。
- **BFS 连通缩圈**：每小局最后 `60s` 开启 4 波随机连通缩圈（安全区比例依次缩至 `70% → 40% → 20% → 10%`，每波先黄框预警 `8.0s` 再转为红区持续伤害），并基于迷宫连通距离保证安全区始终单连通、不会出现死胡同孤岛；被毒圈覆盖的地面道具会被即时清理，新道具优先在安全区刷新。
- **FINAL SHOWDOWN 最终决战**：倒计时剩余 `12s` 且仍有 `>= 2` 名存活者时，内墙提前闪烁 `2.0s` 预警；倒计时进入最后 `10s` 时内墙全部溶解，同时沿安全区外边界生成实体反射围墙，并激活**决战狂暴**（子弹速度 `+50%`、弹药装填间隔减半）；**不增加额外时长**，倒计时归零仍未决出唯一胜者则本小局平局。
- **计分与排名**：
  - 总积分 = `2 × 胜场 + 1 × 击杀`（无名次加分，无自杀扣分）
  - 排名优先级：`总积分 ↓` → `胜场 ↓` → `击杀 ↓` → `死亡 ↑`

### 2. 个人竞技 (`deathmatch`)
- **限时无限复活**：阵亡后 `2.0s` 在远离敌人与子弹的最安全格子复活，并获得短暂无敌保护（开火或触发激光会立即解除无敌）。
- **计分与排名**：
  - 净击杀 = `击杀 - 自杀`
  - 排名优先级：`净击杀 ↓` → `死亡 ↑` → `达成时间 ↑`

### 3. 核心战斗机制
- **坦克机动与惯性**：前进 `150 px/s`、后退 `100 px/s`，带有轻度线性加减速惯性（加速度 `900 px/s²`、减速度 `1100 px/s²`），转向角速度 `3.4 rad/s`。
- **血量**：默认 `1 HP`（一击必杀），可在对局配置中调整为 `1 ~ 10 HP`。
- **弹药与弹道**：弹匣容量 `7` 发，射击冷却 `0.2s`，后台每 `0.9s` 自动补充 1 发；子弹初速 `340 px/s`，最多在墙面反弹 `6` 次。
- **本地双人控制**：默认 P1 为 `WASD + Space（开火）+ E（使用道具）`，P2 为 `↑↓←→ + Enter（开火）+ R-Shift（使用道具）`，可在主界面「配置」中自定义物理按键（基于 `KeyboardEvent.code`）。

---

## 随机道具系统

拾取地面道具后**暂不立即生效**，而是存入坦克的 **1 格道具栏**（全场可见，新拾取会替换已有物品，道具栏内最多保留 `20.0s`）；玩家按下道具键（Bot 通过 `Action(use_item=True)`）即可主动触发：

| 道具 | 槽位 | 触发后效果说明 |
| :--- | :--- | :--- |
| **霰弹 (`shotgun`)** | 武器（互斥） | 持续 `5.0s`，期间每次开火消耗 `1` 发弹药发射 `3` 发扇形散射子弹（总扇角 `24°`） |
| **激光 (`laser`)** | 武器（互斥） | 触发后立刻定身蓄力 `0.15s`（显示瞄准引导线），随后自动发射穿透直线光束（最长 `12` 格、最多 `5` 次折射） |
| **保护罩 (`shield`)** | 增益（可共存） | 持续 `5.0s`，可抵挡 `1` 次子弹或激光伤害（不抵挡毒圈伤害） |

---

## AI Bot 参赛开发

项目内置低/中/高三档基线 Bot：`baseline_novice`（新手）、`baseline_expert`（专家）、`baseline_master`（大师），并通过 `arena-cli` 为参赛者生成独立工作区：

```bash
# 在 contestants/<name>/ 下生成双模式策略骨架与配置托管文件：
#   选手编写：bot_free_for_all.py、bot_deathmatch.py、shared.py
#   平台同步：SDK_SPEC.md、game_params.py、arena_physics.py、test_local.py、review_matches.py
uv run arena-cli init-contestant my_bot

# 修改 game_config.toml 后，一键同步更新所有参赛者目录的托管文件（绝不覆盖选手策略代码）
uv run arena-cli sync-contestants

# 本地全员镜像自测（默认 4 个自身实例对战，战报存入 self_test_logs/，不污染全局 replays/）
cd contestants/my_bot
uv run python test_local.py --mode free_for_all --players 4 --rounds 1 --duration 45 --map-size small
uv run python test_local.py --mode deathmatch --players 4 --duration 60 --cols 9 --rows 6 --timeline
uv run python review_matches.py --latest --round 1 --timeline
```

`contestants/` 目录下的选手会被服务端自动发现并支持热重载；每个 Bot 每帧享有 `15ms` 决策超时熔断保护，异常与超时不会影响整局仿真。

也可以通过 CLI 直接运行无头对局：

```bash
uv run arena-cli run --mode free_for_all --rounds 3 --bots baseline_novice,baseline_expert,baseline_master
```

---

## 录像与回放

- 对局结束后自动在 `replays/` 生成两份文件（可在主界面「配置」中开关自动保存）：
  - `<match_id>.replay.json`：对局元数据、事件与 0.5s 摘要关键帧，供 CLI 复盘工具快速分析。
  - `<match_id>.frames.json.gz`：经紧凑元组编码、慢变图层差分与 `gzip` 压缩的 60Hz 全帧录像。
- 在主界面点击 **回放中心** 即可筛选、播放、倍速（`0.5x ~ 4x`）、拖拽时间轴（带击杀/FINAL SHOWDOWN 标记）或删除录像；大乱斗回放支持按小局手动切换。

---

## 目录结构

```text
tank_arena/
├── backend/
│   ├── tank_arena/
│   │   ├── core/          # 确定性 60Hz 仿真内核（无 Web/asyncio 依赖）
│   │   ├── sdk/           # BaseBot、Action、Observation 定义
│   │   ├── modes/         # 可插拔游戏模式（free_for_all / deathmatch）
│   │   ├── powerups/      # 可插拔道具系统（shotgun / shield / laser）
│   │   ├── bots/          # 内置基线 Bot
│   │   ├── controllers/   # Bot 自动发现、热重载与超时熔断沙箱
│   │   ├── replay/        # 60Hz 全帧压缩录制与无头对战运行器
│   │   ├── cli/           # arena-cli 命令行工具与选手脚手架
│   │   └── server/        # FastAPI REST + WebSocket 实时服务端
│   ├── tank_arena_sdk/    # 独立轻量 SDK 导出包
│   └── tests/             # 后端单元测试与集成测试
├── frontend/              # Vite + React 19 + TypeScript + Tailwind v4 + Canvas 2D
├── contestants/           # 用户参赛 Bot 目录（默认保持干净）
├── replays/               # 自动保存的对局录像
├── e2e_tests/             # 物理、CCD、卫生与端到端测试
├── docs/                  # 设计与架构文档
└── start.sh               # 一键启动脚本
```

---

## 后续规划

- **Phase 2（强化学习环境）**：基于现有确定性 `SimulationEngine` 封装 `PettingZoo ParallelEnv` 与 `Gymnasium Env` 接口，支持高吞吐无头自博弈训练。
- **Phase 3（爆破模式与扩展）**：基于内核预留的 `team_id`、观测过滤钩子与可破坏墙体/区域目标接口，扩展 2D 射线战争迷雾与 A/B 包点爆破玩法。

详细系统设计与待扩展接口请参阅 [docs/DESIGN.md](docs/DESIGN.md)。

---

## 测试验证

```bash
# 后端单元测试
uv run pytest backend/tests/ -q

# 前端类型检查与构建
cd frontend && npm run typecheck && npm run build
```
