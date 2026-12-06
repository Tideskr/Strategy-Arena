# 独立生产部署与上线自检指南

> [!IMPORTANT]
> 请先完整阅读 [SECURITY.md](../SECURITY.md)。以下步骤必须由**实际控制对应基础设施的独立托管方**执行，切勿部署在参赛开发者个人机器上。本仓库及 CI 不会自动部署任何可信托管端服务。

---

## 1. 可信托管方：主机、密钥与沙箱镜像

### 1.1 准备专用主机

在独立专用 Linux 主机安装 **Python 3.12**、**OpenSSL 3**、**Docker** 及经过验收的 **gVisor `runsc`**（参见 [gVisor 官方 Docker 安装指南](https://gvisor.dev/docs/user_guide/quick_start/docker/)）。

创建系统账号 `arena` 和 `arena-publish`，各自使用同名主组。

> [!CAUTION]
> Docker 守护进程权限近似宿主机 root 权限，严禁向任何参赛者开放主机、Docker 或数据目录访问权限。

### 1.2 生成并隔离 Ed25519 签名密钥

在可信主机上创建 `/etc/strategy-arena`（`root:arena`、`0750`）。生成私钥并将其设为 `arena-publish:arena-publish`、`0600`，通过发布账号导出公钥：

```sh
(umask 077; openssl genpkey -algorithm Ed25519 -out /etc/strategy-arena/standings-ed25519.pem)
chown arena-publish:arena-publish /etc/strategy-arena/standings-ed25519.pem
runuser -u arena-publish -g arena-publish -G arena -- python3.12 -m arena.signing public-key /etc/strategy-arena/standings-ed25519.pem > arena-public-key.json
```

- 通过独立可信渠道向参与者公布 **公钥 JSON 及 `key_id` 指纹**。
- **私钥仅保留在可信主机**（权限 `0600`），严禁上传至 Cloudflare、Git、公开附件或容器镜像。
- 参照 [deploy/signing.env.example](../deploy/signing.env.example) 安装属主专属的 `/etc/strategy-arena-signing.env` 供发布进程读取（镜像同步令牌与 Ed25519 签名私钥为两套独立凭据）。

### 1.3 构建并固定来宾沙箱镜像

在可信构建机重新构建当前版本来宾镜像（旧版本握手协议会被拒绝）：

```sh
docker build -f deploy/Dockerfile -t strategy-arena-guest .
docker image inspect --format '{{.Id}}' strategy-arena-guest
```

记录返回的固定镜像 ID（或经审计的仓库 digest）、基础镜像摘要、Python 补丁版本与部署提交 SHA。升级版本前，应等待旧版本完成已冻结场次，切勿在评测中途切换引擎或镜像。

---

## 2. 公开榜单层：Cloudflare Worker 与 D1

1. **初始化 D1 数据库**（已有生产 D1 时直接沿用）：
   ```sh
   cd web
   npm ci
   npx wrangler d1 create strategy-arena   # 将返回的 database_id 写入 web/wrangler.jsonc
   npx wrangler d1 migrations apply DB --remote
   ```
2. **配置同步令牌与可信公钥**：
   - 使用 `npx wrangler secret put ARENA_PUBLISH_TOKEN` 写入高熵同步令牌（≥ 32 字符，仅与可信发布方共享）。
   - 配置 `ARENA_SIGNING_PUBLIC_KEYS`（可通过 Worker 变量或同名 secret 注入）：填入公钥 JSON 中的 **`spki`** 字段（无需私钥），支持逗号分隔最多 8 把公钥。缺少可信公钥或签名无效时，Worker 将拒绝接收任何新榜单。
3. **部署并核验**：
   ```sh
   npx wrangler deploy
   ```
   - 核实公开域名仅提供总榜浏览与签名下载，不存在源码上传或小组认证接口。
   - 使用独立渠道取得的公钥文件与下载的 `arena-YYYY-MM-DD.json` 测试离线验签。
   - **密钥轮换顺序**：先独立分发新公钥 → 向 Worker 添加新公钥 pin → 待旧钥所有未发布场次完成后切换签名私钥 → 为展示历史签名榜单保留旧公钥 pin。不要覆盖已发布日，也不回溯补签 v1 历史。参考 [Cloudflare Workers 文档](https://developers.cloudflare.com/workers/local-development/)。

> [!NOTE]
> 本仓库的 `Deploy Arena public site` 工作流可在 `main` 的 CI 成功后更新 `arena.skr.moe`，也可手动运行。在 GitHub 的 `arena-public` 环境中配置 `CLOUDFLARE_ACCOUNT_ID`、`ARENA_D1_ID` 两个变量和 `CLOUDFLARE_API_TOKEN` 密钥，并将环境限制到 `main`。工作流沿用现有 D1、同步令牌和榜单签名公钥；评测进程及私钥仍由独立托管方管理。

`arena.skr.moe` 的代理 DNS 记录指向托管主机。Cloudflare 将 `arena.skr.moe/*` 交给榜单 Worker，并以一条不绑定脚本的 `arena.skr.moe/submit*` 路由将控制台请求交给托管主机。

---

## 3. 可信服务运行、守护与容量配置

1. **安装代码与环境变量**：
   - 发布单元的补充组 `arena` 用于访问私库和冻结时读取参考策略。如配置参考策略文件，设置 `arena:arena` 和 `0640`。
   - 将发布提交部署至仅 root 可写的 `/opt/strategy-arena`。将固定镜像记录为 `ARENA_SANDBOX_IMAGE=sha256:…`，提交 SHA 记录为 `ARENA_REVISION=…`，写入该发布目录下仅 root 可写且服务账号可读的 `release.env`。
   - 参照 [.env.example](../.env.example) 创建仅 root 可读的 `/etc/strategy-arena.env`，禁止在生产设 `ARENA_DEMO=1`。将 `/var/lib/strategy-arena` 设为 `arena:arena` 和 `2770`，SQLite 主文件及已有 WAL/SHM 设为 `arena:arena` 和 `0660`。新库需先创建空文件并设好权限。已有 `.tick.lock` 归 `arena-publish` 所有，`.work.lock` 归 `arena` 所有，各自使用 `0600`。
   - API 和评测账号 `arena` 通过限定命令管理 Arena 来宾。安装 `deploy/strategy-arena-docker` 到 `/usr/local/sbin/strategy-arena-docker`（`root:root`、`0755`），将 `deploy/sandbox-bin/docker` 设为可执行，并用 `visudo -cf` 检查 `deploy/strategy-arena-docker.sudoers` 后安装到 `/etc/sudoers.d/strategy-arena-docker`（`root:root`、`0440`）。移除 `arena` 的 `docker` 组权限。发布账号不需要任何 Docker 权限。
   - 从 Windows 打包后，确认归档中两个 Docker 入口与 `deploy/backup-sqlite.py` 使用 LF 换行。仓库通过 `.gitattributes` 固定这些文件的换行格式。
2. **启用 systemd 服务与反向代理**：
   - 安装 [deploy/](../deploy/) 下的 systemd 单元并核对 Python 路径：启动 `strategy-arena-api.service`，启用 `strategy-arena-tick.timer`（每分钟第 0 秒执行冻结与发布同步）和 `strategy-arena-worker.timer`（第 15 秒独立执行/恢复评测）。
   - 参照 [deploy/nginx.example.conf](../deploy/nginx.example.conf) 配置可信 TLS 网关、36 KiB 请求体上限、速率/并发限制与缓冲，确保日志不记录 `Authorization` 头、请求体或源码内容。
   - 对 Cloudflare 代理直连源站的虚拟主机，安装并启用 [deploy/nginx.cloudflare-real-ip.conf](../deploy/nginx.cloudflare-real-ip.conf)，使 Nginx 限流和传给 API 的 `X-Real-IP` 使用 `CF-Connecting-IP`。部署时核对 IPv4 和 IPv6 网段，随 [Cloudflare 官方列表](https://www.cloudflare.com/ips/) 更新，只信任这些回源地址提供的头。Nginx 需包含 [realip 模块](https://nginx.org/en/docs/http/ngx_http_realip_module.html)。
   - `arena.skr.moe` 的网关将 `/submit` 重定向到 `/submit/`，并将 `/submit/` 下的请求去掉该前缀后转发至回环地址 `127.0.0.1:8788`。CLI 可直接使用 `https://arena.skr.moe/submit`。
   - 控制台使用 `ARENA_WORKER_ORIGIN` 链接到公开总榜与参赛指南。管理后台和提交控制台分属不同域名时，为 API 设置 `ARENA_CONSOLE_URL`，值为托管方用来分发邀请的完整控制台 URL。参赛者通过独立渠道核对该地址。
3. **日常运维与检查点恢复**：
   - 发放邀请：`python -m arena.scheduler invite <group>`；查询进度：`python -m arena.scheduler status`；配置未来联赛参数：`python -m arena.scheduler configure deploy/league.example.json`。
   - 升级到 2026 课程规则时，先部署支持 `arena-rules-4` 的公开 Worker，再切换私有服务及其固定摘要沙箱镜像。切换前完成仍在评测的旧规则场次，并用新版沙箱校验在赛组的当前版本。通过校验的现有策略可继续参赛。
   - [管理员后台](https://arena.skr.moe/admin/) 可签发和重新签发邀请、查看小组与评测进度，以及对照今日与下次冻结的赛制。批量签发使用起始组号和数量，一次为连续的新组号签发。待激活邀请码和已激活的小组访问令牌各为对应小组保留一个名额。邀请码只在签发结果中显示，签发记录保存时间、操作者和组号。
   - 若访问令牌泄露，补发时勾选「同时立即吊销旧令牌」。该操作会保留小组的参赛开关和留存版本。常规补发在新邀请码激活时替换令牌。
   - 默认检查点间隔 `ARENA_CHECKPOINT_MATCHES=16`（可调 `1–128`）；强杀恢复最多重放 15 场已完成对局加 1 场进行中对局，不重打已记账种子。
   - 未完成的冻结场次需要清单中记录的代码摘要、发布标识和镜像。升级托管服务前先确认没有待恢复的正式场次；恢复旧场次时使用它固定的发布和镜像。
   - 用 `deploy/backup-sqlite.py --db <私库路径> --out <备份目录>` 运行在线备份。使用能读取数据库并在私库目录创建 WAL/SHM 的托管账号，确保数据库空闲且辅助文件不存在时也能备份。备份文件权限为 `0600`；SQLite 源连接使用 [只读 WAL 模式](https://www.sqlite.org/wal.html#read_only_databases)。
4. **保守容量基线**：
   - 建议先以 `ARENA_PARALLEL=1`、`ARENA_MAX_LIVE_GUESTS=52` 启动；需降载时**优先降低并行种子数，再考虑降低来宾缓存上限**（洗牌赛程下过低的缓存上限会剧增冷启动次数）。详见 [docs/performance.md](performance.md)。
5. **孤儿容器处置**：
   - 若 Docker 重启或评测进程异常中止后残留带 `io.strategy-arena.eval-scope` 标签的容器，评测器将拒绝启动新批次（不影响时钟与发布服务）。运维须先停止评测 timer 与服务，核实容器来源后再定向清理，切勿批量删除无关容器。

---

### 管理员后台

- 在 Cloudflare 为 `arena.skr.moe/admin*` 添加不绑定 Worker 的路由，并为 `/admin` 路径启用严格源站 TLS 校验。将 Cloudflare Access 应用限定到 `arena.skr.moe/admin/access`，允许托管方账号登录。
- 在可信主机的 API 运行环境安装 `deploy/admin-requirements.txt`，为 API 服务设置 `ARENA_ADMIN_ISSUER`、`ARENA_ADMIN_AUDIENCE`、`ARENA_ADMIN_EMAIL`、`ARENA_ADMIN_ORIGIN` 和 `ARENA_ADMIN_PASSWORD_USER`。应用收到 Cloudflare Access 令牌后核验签名、签发方、受众、有效期和管理员邮箱。
- 在 Arena 的 TLS 虚拟主机中包含 [deploy/nginx.admin.conf](../deploy/nginx.admin.conf)。若基于独立域名示例部署，用该片段替换示例里的两条 `/admin` 拦截，沿用示例的 `http` 级限流区。将密码以 bcrypt 哈希保存到仅 Nginx 服务可读的 `/etc/nginx/arena-admin.htpasswd`。密码入口通过 Nginx 校验后才向回环 API 写入管理员身份头。保留配置中的 `/submit/admin` 拦截，并保持 API 仅监听回环地址。

## 4. 上线前生产自检与闸门

在目标可信主机上，使用**实际评测服务账号**执行生产自检（无需提交策略或启动联赛）：

```sh
cd /opt/strategy-arena
image=$(python3.12 -c "import runpy; print(runpy.run_path('deploy/strategy-arena-docker')['pinned_image']())")
runuser -u arena -- env PATH="$PWD/deploy/sandbox-bin:/usr/bin:/bin" \
  ARENA_SANDBOX_IMAGE="$image" python3.12 -m arena.sandbox_check
# 追加 --json 可输出结构化 code、stage、message、exit_code
```

该命令不会拉取镜像、修改 Docker 配置或自动降级，完整验证守护进程权限、`runsc` 注册路径、固定镜像摘要、真实容器握手、参考决策与清理闭环：

| 退出码 | 故障阶段与含义 |
|---|---|
| `0` | 全部自检项通过（唯一允许放行上线的状态） |
| `10–12` | Docker CLI 未安装、当前账号无权限或 daemon 不可访问 |
| `20–21` | `runsc` 未注册或运行时配置指向不符 |
| `30–32` | 镜像 digest 未固定、本地缺失或检查失败 |
| `40–43` | 容器启动失败、来宾握手版本不匹配（需重建并重新固定镜像）、决策或清理失败 |

### 完整上线闸门清单

- 由有直接 Docker 管理权限的运维账号执行实机沙箱隔离测试：`ARENA_RUNSC_TESTS=1 python -m unittest tests.test_runsc -v`
- 执行实机 `runsc` 基准压测：`python -m tests.benchmark --mode runsc --profile mixed --groups 47 --rounds 8 --seeds 5 --parallel 1`
- 使用合规慢策略样本评估窗口余量，并演练主机重启、备份恢复与孤儿容器处置流程
- 确认 TLS、速率限制、独立渠道公钥分发及课程组正式许可

> [!NOTE]
> 仓库的 [Sandbox CI](../.github/workflows/sandbox-ci.yml) 在 GitHub Ubuntu 24.04 runner 上使用真实稳定版 `runsc` 与生产镜像执行零跳过隔离测试与 4 组重型 / 16 组双种子混合压测，并上传实测证据 `sandbox-ci-evidence`。但 CI 通过仅验证镜像与代码行为，**不等同于目标托管主机的容量验收**。
>
> 说明：宿主 `pids-limit=64` 仅用于承载 gVisor/`runsc` 自身运行时线程；来宾在编译策略前会装载额外 `seccomp` 过滤器，禁止策略代码创建任何进程或线程（需要支持来宾 seccomp 的 x86-64 或 ARM64 Linux 环境）。
