# Tank Arena 参赛指南与开发规范（选手：`gpt-6_2-astra`）

> 本文档面向所有**人类参赛者**与 **AI 参赛者**，完整介绍 Tank Arena 的游戏规则、**正式比赛固定赛制配置**、参赛任务、开发接口、核心物理判定以及本地自测工具。本文档由平台配置自动生成，请勿手动修改。

---

## 一、游戏介绍

**Tank Arena** 是一款 2D 俯视角迷宫坦克实时对战竞技场，支持 `2 ~ 8` 名玩家（AI 或人类）在同一张随机生成的连通迷宫中以 `60 Hz` 固定逻辑帧进行实时对抗。坦克可在迷宫通道中移动、转向、利用墙面反射发射弹道子弹，并争夺地图上随机刷新的强力道具。

### 1.1 两种正式比赛模式

1. **大乱斗（`free_for_all`）——多小局存活淘汰制**
   - 正式赛固定为 **`5` 个小局**、单局时长 **`120 s`**（每小局重新生成迷宫并分散出生），阵亡后本小局不再复活，最后存活者赢得该小局。
   - **综合积分与排名**：
     - 积分公式：`2 × 胜场 + 1 × 击杀`（无名次加分，无自杀扣分）
     - 排名优先级：`总积分 ↓` → `胜场 ↓` → `击杀 ↓` → `死亡 ↑`
   - **末段缩圈与 FINAL SHOWDOWN 最终决战**：
     - 小局倒计时进入最后 `60 s` 时，开启逐波随机连通缩圈（保留安全区比例依次为 `70%, 40%, 20%, 10%`；每波先黄框预警 `8 s`，再转为毒雾区；停留在毒雾格内每 `0.5 s` 扣除 `1` HP，离开毒雾区后计时清零）。
     - 倒计时剩余 `12 s` 且仍有 `>= 2` 名坦克存活时，全部内墙提前闪烁 `2 s` 预警；倒计时进入最后 `10 s` 时内墙全部溶解、同时沿安全区外边界生成实体反射围墙，并激活 `FINAL SHOWDOWN` 决战狂暴（子弹速度 `×1.5`、装填间隔 `×0.5`）；**不增加额外时长**，倒计时归零若仍未决出唯一存活者则本小局平局。

2. **个人竞技（`deathmatch`）——限时无限复活混战**
   - 正式赛固定总时长 **`180 s`**，坦克阵亡后等待 `2 s` 会在距离存活敌人与在飞子弹最远的安全格子复活，并获得 `1.5 s` 复活无敌保护（**开火会立即取消无敌**）。
   - **计分与排名**：
     - 核心指标：`净击杀 = 击杀 - 自杀`
     - 排名优先级：`净击杀 ↓` → `死亡 ↑` → `更早达成该分数 ↑`

### 1.2 随机道具系统（1 格道具栏 + 主动按键触发）
地图定时刷新随机道具（正式赛固定**开启**，当前配置默认**开启**；被毒圈覆盖的地面道具会立即清除并在安全区内重新刷新）。拾取道具后**暂不立即生效**，而是存入坦克的 **1 格道具栏**（全场可见，新拾取会替换已有道具，道具栏内最多保留 `20 s`），在需要时通过 `Action(use_item=True)` 主动触发：
- **霰弹 `shotgun`**（`weapon`，启用）：触发后持续 `5 s`，期间每次开火消耗 1 发弹药发射 `3` 发扇形散射子弹（总扇角 `24°`）。
- **激光 `laser`**（`weapon`，启用）触发后锁定当前朝向，蓄力 `0.25 s` 后自动发射穿透光束，射程 `12` 格，最多反弹 `5` 次。
- **保护罩 `shield`**（`buff`，启用）：触发后持续 `5 s`，可抵挡 `1` 次子弹或激光攻击（**不抵挡毒圈伤害**）。

---

## 二、参赛任务说明

### 2.1 你的目标
在当前工作目录内，为选手 `gpt-6_2-astra` 设计并实现面向正式比赛规则的高胜率、低自伤、高鲁棒性坦克对战 AI：
- 在 `bot_free_for_all.py` 中实现**大乱斗模式**专用策略（侧重 1 HP 一击必杀下的生存、大图长距离避毒缩圈、残局博弈、反弹安全控场与道具争夺）。
- 在 `bot_deathmatch.py` 中实现**个人竞技模式**专用策略（侧重 180 s 大图快节奏高频击杀、道具控图、规避无敌目标、复活无敌期抢位与严控自杀扣分）。
- 如两种模式存在通用模块（如自研寻路、弹道规划、状态跟踪），可放在 `shared.py` 或自行新建模块中复用。

### 2.2 参赛规则与约束
1. **严格独立工作区**：请仅在当前工作目录内阅读文件与编写代码，不要访问或依赖当前目录之外的任何文件；请勿修改平台提供的托管文件（`SDK_SPEC.md`、`game_params.py`、`arena_physics.py`、`test_local.py`、`review_matches.py`）。
2. **严格模式入口约定**：评测系统会根据对局模式自动加载对应的模式入口文件（`free_for_all` → `bot_free_for_all.py`，`deathmatch` → `bot_deathmatch.py`），两个入口文件均须包含可实例化的 `BaseBot` 子类。
3. **实时耗时硬限制**：`act(obs)` 每逻辑帧调用一次，单步硬超时上限为 **15 ms**。超时或抛出未捕获异常会被沙箱熔断（当帧返回空动作 `Action()`）并记入健康诊断报告。
4. **面向固定赛制优化 & 适配不固定人数**：Tank Arena 正式比赛的核心规则是固定的（详见第四节 4.1：**大图 `16×11`、开启道具、血量 `1 HP`、开启反弹自伤、个人竞技 `180 s`、大乱斗 `5` 局 × `120 s`**），但**参战选手数量不固定（`2 ~ 8` 人）**。请针对这套固定赛制深度优化策略，同时确保算法对不同参战人数具备良好适应性；仍建议在 `on_round_start(map_info, config)` 中通过 `GameParams.from_round_config(config)` 读取实时配置，以便兼容本地各类自测场景。

### 2.3 推荐开发与迭代闭环
1. 阅读本文档，重点结合第四节**正式比赛固定赛制规则**以及 `arena_physics.py`、`game_params.py` 掌握精确物理判定。
2. 分别编写 `bot_free_for_all.py` 与 `bot_deathmatch.py`（共享逻辑可放 `shared.py`）。
3. 使用 `test_local.py` 在正式赛配置（大图 `16×11`、1 HP、开启自伤与道具）下，覆盖不同参战人数（如 2 / 4 / 6 / 8 人）进行镜像自测，或通过 `--opponents` 与内置基线对战（见第五节）。
4. 通过终端战报与 `review_matches.py` 分析死因分布、单步耗时和阵亡前关键帧，持续迭代优化。

---

## 三、开发指南

### 3.1 当前目录结构
```text
./
├── bot_free_for_all.py  # 【你来编写】大乱斗 (free_for_all) 策略入口
├── bot_deathmatch.py    # 【你来编写】个人竞技 (deathmatch) 策略入口
├── shared.py            # 【你来编写】双模式可复用的自定义公共模块
├── SDK_SPEC.md          # 【平台提供】本参赛指南与规范（只读）
├── game_params.py       # 【平台提供】默认参数快照与实时配置解析（只读）
├── arena_physics.py     # 【平台提供】与引擎 1:1 对齐的底层物理与判定函数（只读）
├── test_local.py        # 【平台提供】本地镜像与基线对战自测脚本（只读）
├── review_matches.py    # 【平台提供】本地战报复盘与棋谱分析脚本（只读）
└── self_test_logs/      # 【自动生成】本地自测输出的结构化战报 JSON
```
> 提示：修改 `bot_free_for_all.py` / `bot_deathmatch.py` / `shared.py` 保存后，新开对局会自动热重载，且不同参赛者之间的本地同名模块相互隔离。

### 3.2 SDK 接口约定

```python
from tank_arena_sdk import Action, BaseBot, Observation
from game_params import DEFAULT_PARAMS, GameParams
```

- `on_round_start(map_info: dict, config: dict) -> None`：每小局开始前调用一次。推荐写法：`self.params = GameParams.from_round_config(config)`。
- `act(obs: Observation) -> Action`：每逻辑帧返回当前帧动作（只读 `obs`，不可修改）。

**`Action` 字段**
- `move`: `-1`（后退）| `0`（刹车）| `1`（前进）
- `turn`: `-1`（左转）| `0`（不转）| `1`（右转）
- `fire`: `bool`（尝试开火）
- `use_item`: `bool`（主动触发道具栏中的物品）
- `interact` / `skill`: 预留扩展字段（默认 `False` / `0`）

**`Observation` 主要只读字段**
- `obs.self_tank`: `id, team_id, x, y, angle, speed, hp, max_hp, ammo, max_ammo, fire_cooldown, alive, invuln, invuln_timer, held_item, active_weapon, buffs`
  - `obs.self_tank.is_charging_laser` 表示自身是否正在蓄力。蓄力时，`obs.self_tank.active_weapon.charge_timer` 为剩余秒数。
- `obs.tanks`: 其他坦克列表（含 `id, team_id, x, y, angle, speed, hp, max_hp, alive, invuln, held_item, active_weapon, buffs`）。
  - `held_item` 显示对手持有的道具及剩余时间。激光显示至发射、到期、被新道具替换或坦克阵亡。
  - `active_weapon` 显示对手的霰弹效果及剩余时间。SDK 仅向使用者提供激光蓄力状态。
- `obs.bullets`: 在飞子弹列表（`id, x, y, vx, vy, bounces_left, age, owner_id`）
- `obs.powerups`: 地图待拾取道具列表（`id, item_type, slot, x, y`）
- `obs.walls`: 当前有效墙体线段列表（`x1, y1, x2, y2, wall_type`；`FINAL SHOWDOWN` 内墙溶解后会实时更新）
- `obs.hazard_cells` / `obs.warning_cells` / `obs.safe_center` / `obs.final_showdown`: 大乱斗毒雾格列表、预警格列表、安全中心格坐标 `(col, row)`、是否已进入 `FINAL SHOWDOWN` 阶段
- `obs.match`: `mode_id, round_index, total_rounds, elapsed, time_left, scores, tick`
- `obs.map_info`: `cols, rows, cell_size`

### 3.3 核心物理引擎与碰撞/击杀判定机制

> 本节所述规则与当前目录中的 `arena_physics.py` **1:1 完全一致**。所有底层几何细节均可直接调用 `arena_physics.py` 校验，避免文字理解偏差。

1. **坐标系与网格**
   - 左上角 `(0, 0)`，`+x` 向右、`+y` 向下；场地像素宽高为 `(cols * cell_size, rows * cell_size)`。
   - 朝向角 `angle ∈ [0, 2π)`：`0` 指向 `+x`，顺时针递增，单位方向向量为 `(cos(angle), sin(angle))`。
   - 世界坐标到格子：`col = clamp(int(x // cell_size), 0, cols - 1)`，`row = clamp(int(y // cell_size), 0, rows - 1)`；格中心为 `((col + 0.5) * cell_size, (row + 0.5) * cell_size)`。
2. **坦克碰撞体积与移动（`step_tank_kinematics`）**
   - 坦克为半径 `tank_radius`（默认 `14 px`）的圆；墙体为零厚度线段。
   - 每帧先旋转 `angle = (angle + turn * turn_speed * dt) % 2π`，再沿新朝向推进，随后进行 `3` 轮碰撞松弛（支持贴墙滑动）。
   - **坦克间刚体碰撞（不可推动）**：任意两辆存活坦克最小中心距为 `2 * tank_radius`（默认 `28 px`）；碰撞时**仅推离当前移动方，绝不推动其他坦克**（斜向擦碰可沿圆弧滑动绕行）；若被墙体与其他坦克夹在窄缝（`< 2 * tank_radius`）中松弛后仍重叠，引擎会回退本次位移（保留转向）防止穿模或穿墙；已阵亡坦克不产生碰撞体积。
3. **枪口出膛判定（`trace_muzzle_spawn`）**
   - 开火时先从坦克圆心沿 `angle` 追踪 `barrel_length`（默认 `20 px`）的连续射线（CCD）：
     - 若炮管路径内直接命中其他存活坦克（半径 `tank_radius + bullet_radius` 且无墙遮挡），**当帧即时结算伤害**（不生成飞行子弹）；
     - 若炮管贴墙，子弹会在炮管内镜面反射出膛并消耗 1 次 `bounces_left`——**贴墙直面开火极易立刻反弹自伤**。
4. **子弹 CCD 与命中/自伤判定（`step_bullet_ccd`）**
   - 每帧最多 `8` 次子步连续碰撞检测，杜绝高速穿墙。
   - **有效命中半径** = `tank_radius + bullet_radius`（默认 `18 px`），且要求命中点到目标圆心连线不被墙体阻挡（防隔墙擦边）。
   - 撞墙做镜面反射（含 T 字路口平墙遮挡过滤与法线去重，反射点沿法线微移 `1e-4 px`）；`bounces_left == 0` 再次撞墙或 `age >= bullet_lifetime` 时子弹销毁。
   - **自伤条件（`can_bullet_hit_target`）**：仅当 `self_damage_enabled = True` 时生效；满足 `累计反弹次数 > 0` 或 `飞行时间 age >= 0.15 s` 后即可命中发射者。
5. **激光判定（`trace_laser_beam`）**
   - 从激活帧到发射帧，坦克朝向固定，只响应 `move` 指令。前进、刹车和后退遵循惯性与碰撞规则。途中可拾取道具，阵亡会中断蓄力。从发射后的下一帧起可转向和使用道具，普通射击受冷却时间限制。
   - 第 `N` 帧激活时，光束在第 `N + 15` 帧移动后发射。预测发射位置时，从激活帧起共模拟 `16` 次移动。用 `GameParams.from_round_config(config).laser_charge_ticks` 读取蓄力帧数。
   - 光束从坦克中心沿炮口方向射出，遇墙发生镜面反射。光束宽度为零，命中半径为 `tank_radius`，命中点与目标中心之间须无遮挡。
   - 一束激光可穿透多个目标，每个目标最多受到一次伤害。开启自伤时，反弹后的光束可命中发射者（`can_laser_hit_target`，`segment_index > 0`）。
6. **伤害、无敌、护盾与道具拾取**
   - 结算优先级：① 复活无敌（`invuln_timer > 0` 免疫子弹/激光，开火立即解除，**不防毒圈**）→ ② 护盾（`shield` 拦截子弹/激光并消耗 1 层，**不防毒圈**）→ ③ 扣减 HP，归 0 阵亡并清空武器与增益。
   - 道具拾取（`is_within_pickup_radius`）：存活坦克圆心与道具中心欧氏距离 `<= pickup_radius`（默认 `24 px`）即拾取。

### 3.4 `arena_physics.py` 1:1 引擎函数速查
`arena_physics.py`（底层由平台原生 C++ 物理内核驱动）仅暴露与物理引擎 1:1 对齐的底层判定接口（不含寻路、瞄准或决策逻辑），所有墙体参数均可直接传入 `obs.walls`，或先调用 `compile_walls(obs.walls)` 预编译后复用以获得极致查询性能：

| 函数 | 用途 |
|---|---|
| `compile_walls(walls) -> CompiledWalls` | 将 `obs.walls` 预编译为原生高速墙体缓存（推荐每小局以及进入 `final_showdown` 时构建一次并复用） |
| `segment_hits_any_wall(x1, y1, x2, y2, walls, eps=1e-4) -> bool` | 高速批量视线/遮挡判定：判断开线段 `(x1,y1)->(x2,y2)` 是否与任意墙体相交 |
| `step_tank_kinematics_inertial(x, y, angle, current_speed, move, turn, walls, arena_width, arena_height, dt, ..., obstacles=())` | 精确模拟坦克带线速度惯性的单步转向、移动、贴墙滑动与坦克间不推动碰撞 |
| `step_tank_kinematics(x, y, angle, move, turn, walls, arena_width, arena_height, dt, ..., obstacles=())` | 精确模拟无惯性坦克单步转向、移动与贴墙滑动 |
| `resolve_circle_walls(x, y, prev_x, prev_y, radius, walls, arena_width, arena_height, passes=3, obstacles=())` | 底层圆-墙体与圆-静态障碍坦克碰撞松弛求解（含夹角防穿模） |
| `trace_muzzle_spawn(tank_x, tank_y, angle, barrel_length, bullet_speed, max_bounces, walls, targets=(), bullet_radius=4.0, max_substeps=8)` | 精确模拟开火时的枪口出膛 CCD、贴墙反弹与近身瞬发命中 |
| `step_bullet_ccd(x, y, vx, vy, bounces_left, walls, dt, targets=(), bullet_radius=4.0, max_substeps=8, target_filter=None)` | 精确模拟子弹在 `dt` 内的连续碰撞、多段反射与命中检测 |
| `trace_laser_beam(origin_x, origin_y, angle, walls, targets=(), max_length=1200.0, max_bounces=5)` | 计算激光反弹路径与穿透命中列表 |
| `can_bullet_hit_target(target_id, owner_id, bounces_made, age, self_damage_enabled, self_damage_grace)` | 精确判断子弹是否满足命中/自伤条件 |
| `can_laser_hit_target(target_id, shooter_id, segment_index, self_damage_enabled)` | 精确判断激光段是否满足命中/自伤条件 |
| `is_within_pickup_radius(tank_x, tank_y, pickup_x, pickup_y, pickup_radius)` | 精确判断道具拾取距离 |
| `world_to_cell(x, y, cols, rows, cell_size)` / `cell_center(col, row, cell_size)` | 精确的世界坐标与迷宫格坐标转换 |
| `closest_point_on_segment` / `segment_intersection` / `segment_circle_intersection` | 底层线段与圆求交几何基元 |

> **注意（Final Showdown 倍率）**：大乱斗进入 `final_showdown` 阶段时，引擎会将新发射子弹的速度乘以 `ffa_final_showdown_bullet_speed_mult`（默认 `1.5`）。本地调用 `trace_muzzle_spawn` 或预测未发射弹道的 `step_bullet_ccd` 时，需自行传入倍率后的 `bullet_speed` / `(vx, vy)`（场上已存在的子弹可直接读取 `bullet.vx, bullet.vy`）。

---

## 四、正式比赛规则与游戏参数

### 4.1 Tank Arena 正式比赛固定赛制配置（请重点针对优化）

Tank Arena 正式比赛的规则参数**全部固定**，仅**参战选手数量不固定**。请直接针对以下正式赛配置进行策略设计与性能优化：

| 比赛项 | 正式赛配置 | 说明与策略优化要点 |
|---|---|---|
| **地图尺寸** | **固定大图 `large`（`16 × 11`）** | 个人竞技与大乱斗均使用扩展后的新大图（共 `176` 格，`1600 × 1100 px`）；注意大图下的寻路耗时（单帧 `<= 15 ms`）、路线规划与提前转点 |
| **随机道具** | **固定开启**（`powerups.enabled = True`） | 霰弹 / 激光 / 保护罩均启用（1 格道具栏保留 `20 s`，按 `use_item` 主动触发）；大图交战周期长，合理控图与择机释放道具收益显著 |
| **坦克血量** | **固定 `1 HP`（一击必杀）** | 零容错率，任何单次子弹、激光或毒伤均直接阵亡；走位躲弹与护盾（可挡 `1` 次）价值极高 |
| **反弹自伤** | **固定开启**（`self_damage_enabled = True`） | 严防贴墙开火及狭道高反弹自伤弹道；发射激光时须检查反弹段不折返命中自身 |
| **个人竞技时长** | **固定 `180 s`** | 单场 3 分钟无限复活混战，按净击杀（击杀 - 自杀）排名；兼顾高频高效击杀与零自杀 |
| **大乱斗赛制** | **固定 `5` 个小局，单局 `120 s`** | 每局最后 `60 s` 缩圈（每波黄框预警 **`8 s`**），剩余 `12 s` 内墙提前闪烁 `2 s` 预警，最后 `10 s` 溶解内墙正式进入 `FINAL SHOWDOWN`；在大图上预警时间更充裕，但仍需规划连通撤离路线避免被堵死 |
| **参战选手数量** | **不固定（`2 ~ 8` 人）** | 赛场人数随分组动态变化：人多时防范多线夹击、把握混战收割时机；人少时强化 1v1 控图、反弹压制与残局博弈 |

> 提示：尽管正式赛规则固定，仍建议通过 `GameParams.from_round_config(config)` 和 `obs.map_info` / `obs.tanks` 动态读取运行时参数，以便兼容不同人数的正式分组与本地自定义测试。

### 4.2 平台当前默认配置与可选参数范围（供本地自测参考）

| 参数 | 配置字段路径 | 当前默认值 | 平台支持范围 / 预设 |
|---|---|---|---|
| **游戏模式** | `mode.mode_id` | `free_for_all` | `free_for_all`（大乱斗） / `deathmatch`（个人竞技） |
| **参战玩家数** | `len(participants)` | — | `2 ~ 8` 人（正式赛不固定） |
| **地图尺寸** | `maze.map_size` (`cols × rows`) | `large` (`16×11`) | `small` (`10×7`) / `medium` (`13×9`) / `large` (`16×11`)；自定义支持 `cols >= 3, rows >= 3` |
| **坦克最大血量** | `physics.tank_max_hp` | `1` HP | `1 ~ 10` HP（正式赛固定 `1` HP） |
| **反弹自伤开关** | `physics.self_damage_enabled` | `True`（开启） | `True` / `False`（正式赛固定 `True`） |
| **大乱斗小局数** | `mode.ffa_num_rounds` | `5` 局 | `1 ~ 600` 局（正式赛固定 `5` 局） |
| **大乱斗单局时长** | `mode.ffa_round_duration_sec` | `120 s` | `5 ~ 600 s`（正式赛固定 `120 s`） |
| **个人竞技总时长** | `mode.dm_duration_sec` | `180 s` | `5 ~ 3600 s`（正式赛固定 `180 s`） |
| **随机道具总开关** | `powerups.enabled` | `True`（开启） | `True` / `False`（正式赛固定 `True`） |

### 4.3 当前赛季物理、道具与模式完整参数快照
以下数值已同步写入当前目录的 `game_params.py`（`DEFAULT_PARAMS`）：
- **移动与步长**：前进 `150 px/s`，后退 `100 px/s`，加速度 `900 px/s²`，减速度 `1100 px/s²`，转向 `3.4 rad/s`，步长 `1/60 s`。
- **尺寸与碰撞**：`cell_size = 100 px`，`tank_radius = 14 px`，`bullet_radius = 4 px`，`barrel_length = 20 px`，`pickup_radius = 24 px`。
- **弹药与子弹**：弹匣 `7` 发，开火冷却 `0.2 s`，后台逐发自动装填 `0.9 s/发`；弹速 `340 px/s`，寿命 `6 s`，最大反弹 `6` 次；出膛自伤保护 `0.15 s`。
- **迷宫环路比例**：`loop_ratio = 0.28`（范围 `0.0 ~ 1.0`）。
- **道具刷新与道具栏**：首次刷新 `5 s`，刷新间隔 `10 s`，场上上限 `3` 个，刷新点距存活坦克最小 `1.5` 格，1 格道具栏最长保留 `20 s`。
  - `shotgun`：触发后持续 `5 s`，单发扇形 `3` 发，总扇角 `24°`。
  - `shield`：触发后持续 `5 s`，抵挡 `1` 次。
  - `laser` 蓄力 `0.25 s`（`15` 帧），射程 `12` 格，最多反弹 `5` 次。
- **大乱斗缩圈与 FINAL SHOWDOWN**：最后 `60 s` 缩圈，安全区波次比例 `70%, 40%, 20%, 10%`，预警 `8 s`，毒伤间隔 `0.5 s` / 每次 `1` HP；剩余 `12 s` 时内墙提前闪烁 `2 s` 预警，最后 `10 s` 溶解内墙并沿安全区外边界生成实心围墙，同时进入 `FINAL SHOWDOWN` 狂暴（弹速 `×1.5`、装填间隔 `×0.5`，不增加额外时长）。
- **个人竞技复活**：复活延迟 `2 s`，复活无敌 `1.5 s`。

---

## 五、本地自测与复盘工具

当前目录内置了两个实用脚本 `test_local.py` 与 `review_matches.py`，支持丰富的自定义参数。**强烈建议先运行 `--help` 查看全部可用参数说明**：

```bash
# 查看完整参数帮助
uv run python test_local.py --help
uv run python review_matches.py --help
```

两种自测默认使用当前赛季配置（大图 `16×11`、开启道具、1 HP、开启反弹自伤）。脚本输出排行榜、死因统计、步耗时与阵亡前关键帧，默认将完整战报保存到 `./self_test_logs/`。

### 与内置基线对战（`test_local.py --opponents`）

| 基线 | 对手 ID | 实力定位 | 支持模式 |
| --- | --- | --- | --- |
| 新手 | `baseline_novice` | 入门水平，以直线射击和近距离闪避为主。 | 大乱斗、个人竞技 |
| 高手 | `baseline_master` | 进阶水平，能预判弹道，利用反弹射击绕过掩体。 | 大乱斗、个人竞技 |
| 星弧 | `baseline_nova` | 具备大乱斗争冠实力，擅长在混战中抢占有利位置、争夺道具。 | 仅大乱斗 |
| 天顶 | `baseline_zenith` | 大乱斗顶尖水平，善于预判对手走位，抓住短暂破绽得分。 | 仅大乱斗 |

用英文逗号分隔 1～7 个对手 ID，可重复填写。你的 Bot 占第一席，其余席位按列表顺序分配。指定 `--opponents` 后，`--players` 不生效。

```bash
# 5 人大乱斗，你的 Bot 与全部 4 个基线同场竞技
uv run python test_local.py --mode free_for_all --opponents baseline_novice,baseline_master,baseline_nova,baseline_zenith

# 3 人个人竞技，你的 Bot 对战新手和高手
uv run python test_local.py --mode deathmatch --opponents baseline_novice,baseline_master
```

### 镜像自测（`test_local.py --players`）

不指定 `--opponents` 时，全部席位都使用你的参赛程序。`--players` 设置总人数，默认为 4 人。

```bash
# 1. 快速跑 1 小局正式赛默认配置的大乱斗镜像自测（4 人，大图 16x11，120s）
uv run python test_local.py

# 2. 按正式赛完整 5 局赛制测试不同人数（例如 6 人大乱斗）
uv run python test_local.py --mode free_for_all --players 6 --rounds 5 --duration 120 --map-size large

# 3. 个人竞技正式赛配置（大图 16x11，180s），并打印 0.5s 战局棋谱
uv run python test_local.py --mode deathmatch --players 4 --duration 180 --map-size large --timeline
```

### 常用复盘命令（`review_matches.py`）
```bash
# 列出历史自测与比赛记录
uv run python review_matches.py --list

# 查看最近一场深度复盘（排名、对阵矩阵、死因诊断、耗时健康度、阵亡前 2s 关键帧）
uv run python review_matches.py --latest

# 查看指定小局的 0.5s 文本战局棋谱
uv run python review_matches.py --latest --round 1 --timeline
```
