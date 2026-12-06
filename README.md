# Strategy Arena｜学生内部策略联赛

面向学生自愿参加的**每日重复囚徒困境策略联赛**系统，采用**可信托管评测层**与**公开只读榜单层**物理分离架构，并通过 Ed25519 签名保障公开榜单与评测清单的可独立核验性。

> [!IMPORTANT]
> 本系统完全独立于课程正式评测，**不能用于证明达到课程基准或替代任何官方成绩**。在课程组明确允许且独立托管方完成上线验收之前，不应向学生公开开放。

---

## 文档导航

| 文档 | 说明 |
|---|---|
| [PROTOCOL.md](PROTOCOL.md) | 私有提交 API、公开 Worker API、Ed25519 签名格式与离线验签说明 |
| [SECURITY.md](SECURITY.md) | 信任边界、课程检查层 vs `runsc` 沙箱隔离层、密钥与威胁模型 |
| [PRIVACY.md](PRIVACY.md) | 数据收集范围、公开与私有隔离边界、留存周期与退出删除规则 |
| [docs/deploy.md](docs/deploy.md) | 独立托管主机与 Cloudflare Worker/D1 生产部署与上线自检指南 |
| [docs/performance.md](docs/performance.md) | 本地与 GitHub Actions `runsc` 压测记录、容器池容量估算 |

---

## 系统架构：双服务物理隔离

```text
参赛小组 ──(独立渠道核验 HTTPS 域名)──> 可信托管控制台 / CLI (arena/api.py)
                                          │ 私有 SQLite · 版本库 · 源码
                                          ├─ 00:00 冻结 → 00:01 Python 评测（每组/每种子独立 runsc）
                                          └─ 08:00 后仅推送脱敏签名总榜 ──> Cloudflare Worker / D1 ──> 公开总榜
```

- **职责分离**：浏览器提交直连可信托管方；公开站点不接收源码、邀请码或小组令牌。
- **最小权限**：可信托管方直接向各组发放一次性邀请码；公开站管理员不具备可信环境权限。
- **运维隔离**：规则配置、邀请码签发与进度查询仅由可信主机 CLI 或经 Cloudflare Access / 独立密码保护的托管方管理员后台（`/admin/`）完成，不向参赛开发者开放控制权限。
- **原生静态前端**：公开榜单（`web/public/`）与小组控制台（`arena/static/`）均为原生 HTML/CSS/ES Modules，无构建依赖与 Cookie；控制台访问令牌仅留存于页面内存，刷新即清空。

---

## 联赛规则与每日时间线

### 每日调度节奏（北京时间 UTC+8）

| 时间 | 阶段 | 行为说明 |
|---|---|---|
| **00:00** | 名单与版本冻结 | 在单一事务中锁定 **00:00 之前**通过验证的最新有效版本；等于或晚于边界的提交顺延至次日。无更新则沿用旧版，无效提交不覆盖有效版。 |
| **00:01** | 启动隔离评测 | 独立评测 worker 按冻结清单逐种子执行；不阻塞时钟与发布服务。每批完整对局落盘检查点，故障重试不重打已完成种子与已落盘批次。 |
| **06:00** | 运维目标窗口 | 常规运维以 06:00 前完成评测为目标，预留 2 小时用于重试与校验（不承诺所有慢策略均可压入窗口）。 |
| **08:00** | 签名发布总榜 | 08:00 前公开站仅同步非敏感状态，绝不转发榜单或种子；08:00 后仅在全部种子完成时发布完整签名总榜，否则显示延迟。 |
| **冻结后 48 小时** | 过期停止重试 | 仍未完成的场次标记过期并停止重试，**绝不发布缺少种子的残缺排行榜**。已发布日榜不可被后续导入覆盖。 |

### 默认博弈与计分规则

- **赛程结构**：默认 **8 轮**、每轮两两各对抗 1 次、每场 **25 步**、**5 个独立随机种子**；双方基于同一回合前状态同时决策；默认五种子总分相加，采用 `1, 2, 2, 4` 竞赛并列排名。
- **收益矩阵检查值**（策略接收 9 个位置参数，仅返回 `'c'` 或 `'b'`）：
  - 双方全程合作：**`+70`**
  - 双方全程背叛：**`-45`**
  - 单方全程背叛：**`+120`**
- **容错降级**：单步超时（500 ms）、异常或非法返回时，本步记为合作 `'c'`；同组在单个种子内累计出错 **3 次**后，该种子剩余步骤直接默认合作。

> [!WARNING]
- 新场次采用 2026 年课程官方调试包的赛程、收益和历史算法。每轮洗牌与历史遮蔽共用同一随机流。历史在对局结束后立即更新，两份历史在一场内固定，按行位置抽样并同步遮蔽。
- 策略的模块级 `random` 在每个种子内独立起流，以 `seed * 1000 + 组号` 初始化，并在容器复用、回收和检查点恢复时续接。需要在本地复现的策略可使用显式种子的 `random.Random`。
- 调试包未指定助教端的随机种子、汇总办法、课程基准或奖励判定。Arena 日榜默认将 5 个独立种子的分数相加，托管方可配置种子数量、固定种子、汇总方式和不计分强基准表演赛。

### 策略检查与隔离边界

- Arena 接收单份 UTF-8（无 BOM）策略代码，组号由令牌确定。课程校验版本 `2026.11.08-2` 使用与调试包一致的静态判定和四个试跑用例，生产策略由 `runsc` 沙箱隔离执行。
- 每次决策重新创建策略全局命名空间；发生超时或进程异常时立即丢弃该来宾实例。宿主机时序抖动或超时可能影响逐位复现。
- 任一种子内累计三次错误时，发榜后在本组控制台和管理员工作台标记需人工复核。
- 每份已发布总榜均附带同时覆盖**排行榜**与**脱敏评测清单**的 Ed25519 签名（可下载离线独立验证；历史 v1 榜单标注未签名）。**签名仅证明托管方签发，不构成官方规则认证。**

---

## 本地开发快速上手（仅演示模式）

> [!NOTE]
> 完整本地演示运行环境要求：**Linux**、**Python 3.12**、**OpenSSL 3**、**Node 22.12+**（CI 使用 Node 24）。演示模式（`ARENA_DEMO=1`）仅允许运行仓库 `examples/` 中的内置示例，禁止用于生产。

### 1. 生成本地演示用 Ed25519 签名密钥

在仓库根目录执行：

```sh
mkdir -p private
(umask 077; openssl genpkey -algorithm Ed25519 -out private/demo-signing.pem)
python -m arena.signing public-key private/demo-signing.pem > private/demo-public.json
python -c 'import json; print(json.load(open("private/demo-public.json"))["spki"])'
```

记下最后一行输出的 `spki` 字符串，供下方公开 Worker 使用。

### 2. 启动公开榜单层（终端 1）

```sh
cd web
npm ci
npx wrangler d1 migrations apply DB --local
npx wrangler dev --ip 127.0.0.1 --port 8787 \
  --var ARENA_PUBLISH_TOKEN:local-demo-only-replace-in-production-0000 \
  --var 'ARENA_SIGNING_PUBLIC_KEYS:<粘贴上方输出的 spki>'
```

浏览器访问 `http://127.0.0.1:8787` 查看公开总榜。

### 3. 启动可信托管层（终端 2，仓库根目录）

```sh
export ARENA_DEMO=1
export ARENA_WORKER_ORIGIN=http://127.0.0.1:8787
export ARENA_PUBLISH_TOKEN=local-demo-only-replace-in-production-0000
export ARENA_SIGNING_KEY="$PWD/private/demo-signing.pem"

# 至少签发两组邀请码才可形成对局
python -m arena.scheduler invite 1
python -m arena.scheduler invite 2

# 启动私有托管控制台与 API
python -m arena.api
```

浏览器访问 `http://127.0.0.1:8788`，分别用两组邀请码激活账号。提交 `examples/` 中的示例策略。

### 4. 运行调度、评测与 CLI 提交

在仓库根目录另开终端（导出上述相同环境变量）：

```sh
python -m arena.scheduler tick    # 执行冻结、过期检查与公开镜像同步
python -m arena.scheduler work    # 独立执行已冻结场次的评测任务
python -m arena.scheduler status  # 查看最近 14 天运行与种子进度

# 亦可使用独立 CLI 提交策略（令牌通过交互输入，不出现在命令行参数）
python -m arena.client http://127.0.0.1:8788 --local-demo submit examples/allc.py
```

> 提示：本地演示同样遵守真实北京时间，午夜后验证通过的版本将顺延至次日。如需在几秒内走完两天完整冻结→评测→签名发布闭环，请直接运行下方的端到端测试 `python -m tests.e2e`。

---

## 自动化验证与基准测试

```sh
# 1. Python 单元测试
python -m unittest discover -s tests -v

# 2. Worker 类型检查、服务端与前端逻辑测试
(cd web && npm ci && npm run check && npm test)

# 3. 完整双服务 HTTP 端到端测试（私有 API → 评测 → Ed25519 签名 → 本地 Worker/D1）
python -m tests.e2e

# 4. 47 组本地 IPC 混合负载基准测试
python -m tests.benchmark --mode local-wire --profile mixed --groups 47 --rounds 8 --seeds 5 --parallel 2

# 5. 生产 runsc 隔离测试与基准（仅在已配置 runsc 与固定镜像的独立主机运行）
ARENA_RUNSC_TESTS=1 python -m unittest tests.test_runsc -v
python -m tests.benchmark --mode runsc --groups 47 --rounds 8 --seeds 5 --parallel 2
```

详细性能实测与容量测算见 [docs/performance.md](docs/performance.md)。

---

## 生产部署前提

配置了 `arena-public` 环境后，GitHub Actions 会在 `main` 的 CI 成功时自动部署公开榜单 Worker。提交 API、评测和签名发布服务由独立托管方部署。部署生产环境前，请完整阅读 [docs/deploy.md](docs/deploy.md)、[SECURITY.md](SECURITY.md) 与 [PRIVACY.md](PRIVACY.md)，并确保已具备：

1. 独立专用 Linux 评测主机与经过验收的 Docker / `runsc` 环境；
2. 独立渠道可核验的 HTTPS 域名，以及可信方专属的访问控制与加密备份策略；
3. 独立配置的 Cloudflare Worker / D1、高熵同步令牌与 Ed25519 公钥（**私钥仅保留在可信主机**）；
4. 主机时钟同步机制，以及课程组的正式许可。
