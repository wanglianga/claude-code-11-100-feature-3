# 定尺构件加工与领料平台

把回收建材加工成项目定尺构件的加工 / 领料平台。**逐根排料、逐刀报工、按实际成品签收**：
相同总长度不代表可互换，成品不得跨越禁切区，每刀扣 5mm 锯缝，余料只有实际切出、量测合格且
≥1000mm 才取得独立可回用编号。

设计尺寸变动后，项目负责人提交**正式改制单**：变更申请逐行列出旧安装位、旧尺寸、新尺寸、生效范围与
客户确认；批准前先看到「可改制 / 需补做 / 转余件 / 已安装不可处理」四类清单与两种处置策略
（保留归属 / 客户允许范围内重匹配），而不是一键覆盖订单。实物的长度、孔位与饰面状态始终保留——
已钻孔的件不能当无孔坯料，短件不能靠改字段变长；每次裁短按 5mm 锯缝计算余段，被裁长度不全部计入可用余料。

- 后端：FastAPI（Python 3.12）+ PostgreSQL 18
- 前端：Vue 3 + Vite + Pinia（含扫码枪 / 锯床模拟端、改制执行与交接）
- 交付：Dockerfile + docker-compose（一键启动），另有本地直跑脚本

---

## 1. 一键启动

### 1.1 Docker Compose（推荐）

```bash
docker compose up --build
# 打开 http://localhost:8000
```

Compose 会启动 PostgreSQL 18 与应用容器；首次启动自动建表并写入虚构库存与演示账号。
应用容器同时托管构建好的前端页面与 `/api`。

> 本仓库的 Docker 镜像在**当前开发容器内未实际构建**（该容器无 Docker 守护进程）。
> 等价的本地链路（PostgreSQL 18 + FastAPI + 构建后的 Vue）已实际运行并完成验证，见第 5 节。

### 1.2 本地直接运行（已实测）

前置：PostgreSQL 已运行在 `127.0.0.1:5432`（库/用户/密码 `ccdev`）。

```bash
./scripts/run_local.sh
# 打开 http://localhost:8000
```

脚本会：检查/创建 `cutplan` 库 → 建 venv 装依赖 → 构建前端 → 启动后端并托管前端。

前后端分离开发（可选）：

```bash
./scripts/dev_backend.sh          # http://localhost:8000
./scripts/dev_frontend.sh         # http://localhost:5173 （/api 代理到 8000，支持热更新）
```

重置演示数据：

```bash
./scripts/reset_db.sh && ./scripts/dev_backend.sh
```

---

## 2. 测试账号（虚构）

| 账号 | 密码 | 角色 | 可做操作 |
| --- | --- | --- | --- |
| `planner` | `planner123` | 项目负责人 / 工艺员 | 需求录入、排料比较、批准方案、生成领料单、项目签收 |
| `picker` | `picker123` | 领料员 | 扫码领料、确认锁定物理原材、退单 |
| `picker2` | `picker123` | 第二领料员 | 并发领料演示（两人领同一根） |
| `cutter` | `cutter123` | 锯切员 | 开切、分刀报工、结束并登记余料 |
| `inspector` | `inspector123` | 余料验收员 | 实测余料、判定是否取得可回用编号 |

如需在本会话内执行交互式命令，可在 Claude Code 提示符输入 `! command`（例如 `! docker compose up -d`），输出会回到会话。

---

## 3. 核心业务规则（系统如何落地）

| 规则 | 实现位置 |
| --- | --- |
| 原材按物理编号保存材质、等级、实测长度、缺陷禁切区 | `bars` 表；`models.py` |
| 排料逐根进行，禁切区把原材切成可用段，成品不得跨越 | `optimizer.py: BarSnapshot.segments / BarLayout` |
| 每刀扣 5mm 锯缝，切割自料头顺序推进 | `Placement.kerf_mm`、`_plan_segments()` |
| 方案逐根列出切割顺序、合格件、锯缝、预计余料 | `plans` / `plan_bars.segments`（`cut`/`offcut`/`defect`） |
| 两种目标：少领料优先 / 余料回用优先，并说明代价 | `optimizer.solve()` → `comparison.explanation` |
| 领料确认才锁定物理原材（行级锁，防两人领同一根） | `planning.confirm_pick_ticket()`（`SELECT … FOR UPDATE`） |
| 未领整材仍如实保留 | 方案 `untouched_bars`；库存不变 |
| 开切后取消订单不能返库成整材 | `planning.cancel_pick_ticket()`：未切返库、已切保持 `in_process` |
| 分刀报工幂等、防重复切同一件、强制顺序 | `execution.report_cut()`（唯一约束 + 幂等键 + `cut_no` 校验） |
| 成品、余料、损耗、锯缝与领出长度守恒 | `CutJob` 台账 + 每根 `conservation` 校验 |
| 预计余料不是库存；≥1000mm 实测验收才入可回用库 | `Remnant` 状态机；`accept_remnant()` |
| 报废/少切/实测偏短进入处理，由项目方确认补做，不改旧计划 | `ReworkTask`；缺件只在 `recompute_requirement_progress()` 呈现 |
| 改制单逐行登记旧安装位/旧尺寸/新尺寸/生效范围/客户确认 | `change_orders` / `change_order_lines`；`change.py` |
| 批准前先出四类清单（可改制/需补做/转余件/已安装不可处理）+ 两策略 | `preview_change_order()`（keep / rematch） |
| 实物真实长度、孔位、饰面终身保留；短件不可变长、钻孔件不可当无孔坯料 | `Piece.actual_length_mm/holes/finish_status`；`report_modify()` 硬校验 |
| 改制裁短每件扣 5mm 锯缝，余段=裁短量−锯缝，不把裁去长度全当余料 | `ModifyJob` 台账（`target + kerf + offcut + scrap = source`） |
| 现场未安装件先扫码退回补证，不能远程当已回仓 | `ReturnProof`；`scan_verify()`（`must_scan_first` 拦截） |
| 件位标识按版本管理，换版作废旧标，现场只收 active 标识 | `PieceTag`；`/api/piece-tags/verify`（`tag_void` 拦截） |
| 已开切再撤回，已减少长度不恢复，生成后续处置 | `withdraw_change_order()`（`change_withdraw` 任务） |

---

## 4. 例题复现（题目算例）

库存：同等级 `6000mm ×2`、`4000mm ×1`；需求：`2500mm ×2` + `1500mm ×2`。

**少领料方案**（领出 10,000mm）

| 原材 | 切割顺序 | 成品 | 锯缝 | 余料 |
| --- | --- | --- | --- | --- |
| Y-A-6000-01 | 0–2500、2505–5005 | 2500×2 | 10 | 990（不足门槛） |
| Y-A-4000-01 | 0–1500、1505–3005 | 1500×2 | 10 | 990（不足门槛） |

**余料回用方案**（领出 12,000mm，多领 2000mm）

| 原材 | 切割顺序 | 成品 | 锯缝 | 余料 |
| --- | --- | --- | --- | --- |
| Y-A-6000-01 | 0–2500、2505–5005 | 2500×2 | 10 | 990（不足门槛） |
| Y-A-6000-02 | 0–1500、1505–3005 | 1500×2 | 10 | **2990（达回用门槛）** |

两案均满足当前订单；代价是少领料方案只剩两段不可回用小料，余料方案多领一根长料、少保留
一根完整长料（例中未领的整材仍如实保留）。可用脚本复现：

```bash
./scripts/reproduce_example.py     # 需后端已在 8000 端口运行
```

---

## 4A. 设计改量与成品改制（P1/P2 算例）

种子数据内置改制演示需求 `REQ-CHG-DEMO`：同材无孔坯件 **P1 长 3100mm 原属安装位 X**、
**P2 长 2600mm 原属 Y**，另有一根 4000mm 原材；客户允许互换安装位。新尺寸：**新 X 需 2500、新 Y 需 3000**。

新建改制单（变更行 X:3100→2500、Y:2600→3000，客户确认）并生成预览，系统给出两种策略，均不直接改订单：

| 策略 | 处置 | 原材 | 标识 |
| --- | --- | --- | --- |
| **保留归属 keep** | P1 原位 3100→2500（裁 600，扣 5mm 锯缝，余段 **595mm**）；P2（2600）短于新 Y（3000）不能变长 → **转余件**；另领 4000 原材**补做** Y | 占用 1 根 4000，留余件 P2 | 仅补做/改制件换标 |
| **重新匹配 rematch** | P1 改 3000 给 **Y**、P2 改 2500 给 **X**，各裁 100、余段 **95mm** | **不领新原材** | 撤销两件旧标，重发两件交接标识 |

要点：每次裁短都是真实一刀，`改制后台账：改制后件长 + 5mm 锯缝 + 余段 + 损耗 = 改制前真实长度`，
被裁去的长度先扣锯缝，余下才是可登记余段（仍须量测验收，≥1000mm 才成库存）。

- **已安装件**：进入「已安装·不可处理」清单，现场标识不作废，须现场拆装工单另行处置。
- **孔位限制**：已钻孔件不能当无孔坯料；孔位数与目标件位不一致时重匹配判为不可行。
- **批准后**：尚未领取的旧出库指令失效；现场未安装件须先扫码「退回补证」才能改制；旧标立即作废，
  出库核验旧标返回 409 `tag_void`，每件改制完成签发新版 active 标识。
- **撤回**：未动刀撤回恢复旧标、释放补做占料；已开切再撤回，已减少长度不可恢复并生成 `change_withdraw` 处置任务。

前端入口：项目负责人「设计改制单」（申请/预览四类清单/批准/撤回/交付核验）；
领料员与锯切员「改制执行与交接」（退回扫码、裁短报工、补做、转余件、标识核验）。

可用脚本一键复现两策略与改制执行（需后端在 8000 端口、种子数据已加载）：

```bash
./scripts/reproduce_change.py
```

---

## 5. 验证方式与实测结论

### 5.1 后端场景测试（已实测通过：25 passed）

```bash
./scripts/run_tests.sh
```

覆盖题目要求的五类关键场景，并额外验证两条边界；另含 `test_change_orders.py` 的 10 个改制场景：

1. **两人领同一根**：两份方案含同一物理原材，先确认者锁定；后确认者返回 409 `bar_already_locked`，
   库存中该原材仅有一个持有者。
2. **禁切区恰在成品内部**：排料将成品避开禁切区（从缺陷段之后起切）；若事后补录缺陷使成品跨越，
   锯切报工被 409 `defect_zone_violation` 拒绝，且不扣料。
3. **切到一半退单**：已切原材保持 `in_process`、不返库成整材；未切整材 `available` 返库；
   生成 `cancel` 补做任务，已切成品仍作为实际产出保留。
4. **重复报工**：同一幂等键返回首次结果且不二次扣料；同一成品换键再报返回 `piece_already_cut`；
   乱序报工返回 `out_of_order`。
5. **实测余料不足门槛**：实测 820mm（或 990mm）低于 1000mm → 不生成可回用原材、按损耗登记，
   台账仍守恒；实测 ≥1000mm 则生成新的可用原材编号。
6. 附加：**预计余料不可提前验收**（409 `not_cut_yet`）；**签收缺件/拒收生成补做任务**且旧方案不改写；
   **退单后重排只补缺件**（已切成品抵扣需求，不重复生产）；**余料实测不得超过原材可登记剩余**。

改制场景（`test_change_orders.py`，10 项）：

- **P1/P2 两策略算例**：保留归属（P1 裁短、P2 转余件、领 4000 补做 Y）与重匹配（P1→Y、P2→X，不领新料、
  两件重发标识）；逐件核验 5mm 锯缝与 95/595mm 余段、台账平衡、件位真实长度与 active 标识。
- **一件已安装**：进入 blocked 清单且现场标识不作废，交付核验如实提示新尺寸未落实。
- **孔位阻止互换**：钻孔件与无孔件位孔数不相容时重匹配判不可行，绝不把钻孔件当无孔坯料。
- **两份变更引用同一成品**：第二张改制单批准返回 409 `piece_already_on_change_order`。
- **旧标签出库与改制同时发生**：批准即作废旧标，出库核验返回 409 `tag_void`，改制后新标有效。
- **现场未安装件退回补证**：未扫码改制返回 409 `must_scan_first`；凭旧标扫码生成退回补证后才可改制。
- **撤回**：未动刀撤回恢复旧标并释放占料；已开切撤回长度不恢复并生成后续处置任务。
- **短件不能变长 / 客户确认**：实物档案拒绝把真实长度改大；未客户确认不能批准；未允许互换不能重匹配。

### 5.2 前端 UI 全流程（已实测，Playwright 驱动真实浏览器）

```bash
cd scripts/ui && npm i && node flow.mjs          # 原有排料/领料/锯切/余料流程，截图 ui-shots/
node change_flow.mjs                              # 改制全流程，截图 ui-change-shots/
```

改制流程在真实浏览器中跑通（基于种子 `REQ-CHG-DEMO`）：新建改制单（X/Y 两行变更、客户确认函）→
生成两策略预览并核对四类清单 → 选择重匹配批准（旧标作废）→ 锯切员逐件裁短报工、签发新 active 标识 →
交付核验显示「件位齐全」、真实长度与新尺寸相符、无原材占用。页面无控制台错误。

> 注：当前开发容器非 root，Chromium 的系统库通过 `apt-get download` 本地解压并以 `LD_LIBRARY_PATH`
> 提供；在正常镜像/Docker 内 `npx playwright install --with-deps chromium` 即可。

实测环境：Linux 容器内 PostgreSQL 18 + FastAPI + 构建后的 Vue；关键页面截图保存在 `docs/screenshots/`。

![排料比较](docs/screenshots/01-plans.png)

![领料锁定](docs/screenshots/02-picking.png)

![分刀报工与守恒](docs/screenshots/03-cutting.png)

![两人领同一根冲突](docs/screenshots/06-conflict.png)

![余料实测验收](docs/screenshots/07-remnant.png)

---

## 6. 目录结构

```
backend/
  app/
    main.py            # FastAPI 入口，托管前端静态文件
    models.py          # 原材/需求/方案/成品(含实物档案)/余料/领料/锯切/签收/补做/改制单/标签/退回补证
    services/
      optimizer.py     # 逐根排料求解器（两目标 + 代价说明）
      planning.py      # 需求、排料、领料锁定与退单
      execution.py     # 开切、分刀报工、结束、余料验收、签收
      change.py        # 改制申请/两策略预览/批准/退回扫码/裁短/补做/余件/撤回/交付核验
      common.py        # 领域异常、编号、进度与库存快照
    routers/api.py     # REST API
    seed.py            # 虚构库存、演示账号与改制演示成品（REQ-CHG-DEMO）
  tests/               # 场景测试（含 test_change_orders.py）
frontend/
  src/views/           # 需求/排料/领料/报工/余料/签收/改制单/改制执行/库存/模拟端
  src/components/      # 原材切割可视化、方案卡片、改制动作表
scripts/               # 启停、测试、例题复现、UI 流程（flow.mjs / change_flow.mjs）
docker-compose.yml · backend/Dockerfile
```

## 7. 主要 API（全栈项目，不要求 OpenAPI UI，FastAPI 自动生成 `/docs`）

`/api/auth/login` · `/api/requirements` · `/api/requirements/{id}/plans` · `/api/plans/{id}/approve`
· `/api/plans/{id}/pick-tickets` · `/api/pick-tickets/{id}/scan|confirm|cancel` · `/api/plan-bars/{id}/start`
· `/api/cut-jobs/{id}/report|close` · `/api/remnants/{id}/accept` · `/api/requirements/{id}/deliveries`
· `/api/inventory/bars` · `/api/inventory/remnants` · `/api/rework-tasks` · `/api/meta`

设计改制：`/api/change-orders`（创建/列表/详情）· `/api/change-orders/{id}/preview|approve|withdraw`
· `/api/change-orders/{id}/scan-verify`（现场退回补证）· `/api/change-orders/{id}/delivery-check`
· `/api/change-actions/{id}/modify|remake|surplus` · `/api/pieces/{id}/physical-facts|issue-tag`
· `/api/piece-tags` · `/api/piece-tags/verify`（出库标识核验，作废标返回 `tag_void`）

## 8. 设计取舍与边界

- 默认「同根同定尺」批量切割（换规格少、误切风险低）；当单根同规格无法完成排料时自动放宽为允许同根混切，
  并在方案 `policy` 字段标注 `fallback_mixed`，不会把可行需求误判为不可行。
- 「余料回用优先」只在「少领料长度 + 预算（默认 2000mm）」内搜索，避免为堆余料而无节制多领；预算可通过
  `CUTPLAN_REUSE_EXTRA_ALLOWANCE_MM` 配置。
- 锯缝固定 5mm、余料门槛固定 1000mm，均作为服务端硬约束（不接受前端传入）。
- 全流程写审计日志 `audit_logs`；库存/余料状态机只由实际动作推进，预计余料永不进入可售库存。
- 改制重匹配的边界是「变更行涉及安装位上的未安装实物」：已安装件不进匹配池（直接 blocked），
  其它件位的成品不在本次变更范围、保持不动；纯重匹配不允许补开原材（需要补料时改走保留归属策略）。
- 实物事实（真实长度/孔位/饰面）只随物理动作变化：改制只能裁短，任何接口都拒绝把短件改长；
  已钻孔件按孔数匹配件位，饰面损伤件不参与互换。
- 改制单是「预览—批准—执行」三段式：批准前不动任何库存与标识；批准只作废待执行件的旧标并占用补做原材，
  新标在每件改制/补做实际完成时才签发，保证安装现场过渡期始终只认 active 标识。
- 同一实物不能被两张未结案改制单同时引用（`piece_already_on_change_order`）；撤回按是否已开切区分处理，
  已减少的长度在任何路径下都不可恢复。
