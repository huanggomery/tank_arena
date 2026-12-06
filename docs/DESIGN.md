# Tank Arena — 游戏设计与架构文档

## 1. 架构原则与模块分层

Tank Arena 采用**确定性仿真内核与表现层解耦**的分层架构：

1. **纯仿真内核 (`backend/tank_arena/core/`)**
   - 仅依赖标准库、`numpy` 与 `pydantic`，严禁引入 `fastapi`、`uvicorn`、`asyncio` 或系统墙钟时间，确保相同配置与 `seed` 下多端/无头回放结果完全一致。
   - 以固定 `dt = 1/60` 秒（60Hz）步进，所有计时（冷却、装填、无敌、道具、毒圈、加时）均基于仿真步数推进。
2. **可扩展规则层 (`modes/` & `powerups/`)**
   - **道具注册表 (`PowerUpRegistry`)**：区分 `weapon`（武器槽互斥替换）与 `buff`（增益槽可共存）；拾取后存入 1 格道具栏（最多保留 `20s`），由玩家/Bot 通过 `Action.use_item` 主动调用 `on_activate` 触发，并通过 `on_fire`、`on_before_damage`、`on_tick` 生命周期钩子接入内核。
   - **模式注册表 (`ModeRegistry`)**：通过 `on_match_start`、`on_round_start`、`on_tank_killed`、`on_tick`、`check_round_end`、`compute_standings` 与声明式 `scoreboard_schema()` 驱动前后端计分与排名。
3. **Bot 沙箱与 SDK (`sdk/` & `controllers/`)**
   - `Observation` 使用只读视图模型向 Bot 暴露当前迷宫、坦克、子弹、道具与安全区信息。
   - `BotGuard` 为每个 Bot 实例提供独立线程池超时熔断（默认 `15ms`）与异常隔离，单帧超时或抛错仅降级为空动作并记录诊断计数。
4. **实时服务与表现层 (`server/` & `frontend/`)**
   - 服务端 `MatchSession` 驱动 60Hz 循环并通过 WebSocket 推流（无人类玩家时支持 `1x / 2x / 4x` 观战倍速；大乱斗小局结束强制按 `1x` 停留 `180` tick / `3.0s` 展示胜出者）。
   - 前端使用单屏无滚动布局，围绕 **主界面 → 模式专属配置 → 实时战场 / 回放中心** 组织交互。

---

## 2. 核心玩法与算法设计

### 2.1 迷宫生成与连通毒圈 (`core/maze.py` & `modes/free_for_all.py`)
- **迷宫生成**：基于随机化 DFS 生成完美迷宫树后，按 `loop_ratio = 0.28` 打通部分内墙形成环路，兼顾绕后博弈与弹道反弹乐趣。
- **最远点初始出生采样 (`core/engine.py`)**：
  - 第 1 辆坦克从偏外围（`bfs_dist` 较大的前 1/3 格子）随机选取。
  - 后续坦克采用 Max-Min 最远点采样，最大化新出生点到所有已选出生点的 `(最小迷宫图步数, 最小欧氏距离)`，并随机打乱席位映射，避免贴脸开局或固定出生角落。
- **BFS 单连通缩圈**：
  - 迷宫生成时预计算从 `safe_center` 出发的图最短路径距离 `bfs_dist`。
  - 毒圈按固定图距离阈值由外向内收缩，使得任意时刻安全区 `{v | dist(safe_center, v) <= D}` 在数学上严格保持单连通，绝不会将玩家孤立在死胡同孤岛中。

### 2.2 物理碰撞与连续反弹 (`core/geometry.py`)
- **坦克运动学**：支持带线性加减速惯性的前进、倒车与原地转向，与墙体碰撞采用多轮平滑滑墙松弛（`wall_slide_iterations`），保证贴墙移动不卡顿。
- **子弹连续碰撞检测 (Swept CCD)**：
  - 子弹单步内可能高速穿过角落或多次撞墙，采用分段射线求交与镜面反射（`step_bullet_ccd`），避免高速穿墙与穿模。
  - 枪口出膛预追踪（`trace_muzzle_spawn`）处理贴脸射击与贴墙反射出膛。
- **激光射线追踪 (`trace_laser_beam`)**：瞬时多段反射求交，首段豁免自伤、后续反射可命中自身或穿过多个目标。

### 2.3 60Hz 全帧压缩回放 (`replay/recorder.py`)
为了在不拖慢实时仿真且占用极小磁盘空间的前提下完整回看每一帧：
1. **紧凑元组帧格式**：去掉 JSON 对象键名，每帧按固定位置编码状态数组、子弹列表与布尔位掩码 `flags`。
2. **慢变图层差分（Delta）**：仅在 `powerups`、`hazard_cells`、`warning_cells` 发生变化时写入当前快照，其余帧记为 `null`，前端解压时间复杂度 `O(N)` 线性还原后即可任意帧 `O(1)` 拖拽跳转。
3. **双文件落盘**：
   - `<match_id>.replay.json`：轻量元数据、战绩汇总与 `0.5s` 关键帧 + 阵亡前 `2.0s` 诊断切片（用于列表秒开与 `review_matches.py`）。
   - `<match_id>.frames.json.gz`：`gzip` 压缩的 60Hz 全帧文件，通过 `/api/replays/{match_id}/frames` 以 `Content-Encoding: gzip` 直接传输给浏览器原生解压播放。

---

## 3. 当前已实现状态（Phase 1）

- [x] 确定性 60Hz 仿真引擎、DFS 环路迷宫、Swept CCD 反弹物理、最远点出生采样
- [x] `free_for_all`（多小局 + 4 波 BFS 缩圈 + FINAL SHOWDOWN 安全区围墙与狂暴）与 `deathmatch`（限时无限复活）
- [x] 可插拔道具（1 格道具栏主动触发）：`shotgun`、`shield`、`laser`
- [x] Bot SDK、3 个内置基线 Bot、`arena-cli init-contestant` 脚手架与 `15ms` 熔断沙箱
- [x] FastAPI + WebSocket 实时服务端、60Hz gzip 全帧录制与删除接口
- [x] Web 前端：主界面、模式配置、通用配置与双人自定义键位、实时战场渲染、赛后数据总览、回放中心与逐帧播放器

---

## 4. 后续待完成规划

### Phase 2：强化学习环境封装（待开发）
内核已完全解耦 Web 与时钟，下一步可在 `backend/tank_arena/` 下新增 `rl/` 模块：
- **`PettingZoo ParallelEnv`**：多智能体并行接口，支持全对战自博弈（Self-Play）与异构策略对抗。
- **`Gymnasium Env`**：单智能体训练接口，可挂载内置基线或历史快照对手。
- **观测与奖励适配器**：将 `Observation` 转换为定长张量/局部射线特征，并提供可配置的稀疏/稠密奖励塑形（击杀、躲避、控图、存活）。

### Phase 3：爆破模式与高阶玩法（待开发）
当前内核数据类型与生命周期已为爆破模式预留了以下扩展钩子（详见 `core/types.py`、`sdk/models.py`、`modes/base.py`）：
- **阵营与队伍 (`team_id`)**：支持红蓝攻防分队与友伤规则。
- **观测过滤钩子 (`filter_observation()`)**：用于实现 **2D 射线战争迷雾 (Fog of War)** 与脚步/枪声波纹提示（仅向 Bot 与客户端暴露视野及听觉范围内的信息）。
- **可破坏墙体 (`wall_type="destructible"`, `hp`)** 与 **地图区域/目标 (`zones`, `objectives`)**：支持 A/B 雷区、C4 埋包/拆包交互动作（预留 `Action.interact` / `Action.skill`）。
- **前端渲染扩展**：在 `ArenaCanvas.tsx` 中补齐迷雾遮罩、声音波纹与包点进度渲染（主界面与模式选择页已预留 `Phase 3 爆破模式` 占位卡片）。
