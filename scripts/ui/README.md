# UI 流程校验（可选，需真实浏览器）

用 Playwright 驱动真实浏览器跑完整业务流程并截图。前置：后端已在 `http://127.0.0.1:8000` 运行。

```bash
./scripts/reset_db.sh                    # 干净演示数据
./scripts/dev_backend.sh &               # 启动后端（同时托管已构建前端）
cd scripts/ui
npm i
npx playwright install --with-deps chromium   # 首次安装浏览器
OUT_DIR=ui-shots node flow.mjs           # 主流程：排料→领料→报工→余料验收
OUT_DIR=ui-shots node extra.mjs          # 两人领同一根 + 项目签收缺件
OUT_DIR=ui-change-shots node change_flow.mjs   # 改制：申请→四类清单预览→批准→裁短→交付核验
```

脚本内的账号与密码见仓库根 `README.md`；每一步截图输出到 `OUT_DIR`。

`change_flow.mjs` 基于种子改制演示需求 `REQ-CHG-DEMO`（P1=3100@X、P2=2600@Y，新 X=2500、新 Y=3000），
跑通「重新匹配」策略：旧标作废、两件各裁 100mm（扣 5mm 锯缝、余段 95mm）、签发新 active 标识、交付件位齐全。

> 无 root 的容器无法 `apt install` 浏览器系统库时，可本地取库后用 `LD_LIBRARY_PATH` 提供：
> `apt-get download` 所需 deb → `dpkg-deb -x` 解压到某目录 →
> `LD_LIBRARY_PATH=<目录>/usr/lib/x86_64-linux-gnu node change_flow.mjs`。
> 正常镜像或本机直接 `npx playwright install --with-deps chromium` 即可。
