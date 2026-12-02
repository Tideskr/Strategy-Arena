# 独立部署

请先阅读 [SECURITY.md](../SECURITY.md)。以下步骤由**真实控制对应服务的人员**执行，不是在参赛开发者机器上部署。代码仓库和 CI 不部署生产。

## 可信托管方：密钥与主机

1. 在专用 Linux 主机安装 Python 3.12、OpenSSL 3、Docker 和经过验收的 runsc。按 [gVisor 官方 Docker 指南](https://gvisor.dev/docs/user_guide/quick_start/docker/) 注册 runsc。不要让参赛者访问 Docker、数据目录或主机。Docker 权限接近宿主机管理权限。
2. 在可信主机、以发布服务能读取的身份，生成签名私钥。下面文件需为 0600，所在目录也要限制访问。示例中的 `/etc/strategy-arena` 需由部署管理员创建并设好权限：

   ```sh
   (umask 077; openssl genpkey -algorithm Ed25519 -out /etc/strategy-arena/standings-ed25519.pem)
   python -m arena.signing public-key /etc/strategy-arena/standings-ed25519.pem > arena-public-key.json
   ```

   独立渠道发布 **公钥 JSON 及 key_id 指纹**。私钥留在可信主机，不能上传到 Cloudflare、Git、项目附件或容器镜像。把 [signing.env.example](../deploy/signing.env.example) 安装为 owner-only 的 `/etc/strategy-arena-signing.env`，供发布进程读取。镜像同步令牌与签名钥是两回事。
3. 在可信构建机重建本版来宾（旧来宾握手会拒绝）：`docker build -f deploy/Dockerfile -t strategy-arena-guest .`。用 `docker image inspect --format '{{.Id}}' strategy-arena-guest` 得到固定镜像 ID，或指定经审计的仓库 digest。记录基镜像摘要、Python 补丁版本和部署提交；部署新版本前，先让旧版完成已冻结场次，不在运行中换引擎/镜像。

## 公开方：Worker 与 D1

1. 在 web/ 执行 npm ci，再执行 `npx wrangler d1 create strategy-arena`，把返回 ID 填入 wrangler.jsonc；已有 D1 沿用数据库。运行 `npx wrangler d1 migrations apply DB --remote`。
2. 用 `npx wrangler secret put ARENA_PUBLISH_TOKEN` 设置独立高熵同步令牌（≥32 字符），只与可信发布方共享。`ARENA_SIGNING_PUBLIC_KEYS` 填公钥 JSON 的 **spki** 字段（无需任何私钥），支持逗号分隔、最多 8 把可信公钥，可作为 Worker 配置变量或由 Wrangler 同名 secret 注入。执行 `npx wrangler deploy`。缺可信公钥或签名错误时不会接受新榜单。
3. 确认域名只提供公开榜单及签名下载，没有上传源码或小组认证入口。测试用独立取得的公钥和下载文件验证真实场次。换钥时先独立分发新公钥，再给 Worker 加新 pin，等旧钥待发布场次完成后切换签名钥；为展示旧签名榜单保留旧公钥。不要改已发布日或补签 v1 历史。参考 [Cloudflare Workers 本地开发](https://developers.cloudflare.com/workers/local-development/)。

本仓库的 `Deploy Arena public site` 工作流可在 `main` 的 CI 成功后更新 `arena.skr.moe`，也可手动运行。
在 GitHub 的 `arena-public` 环境中配置 `CLOUDFLARE_ACCOUNT_ID`、`ARENA_D1_ID` 两个变量和 `CLOUDFLARE_API_TOKEN` 密钥，并将环境限制到 `main`。
工作流沿用现有 D1、同步令牌和榜单签名公钥。评测进程及私钥由独立托管方管理。

## 运行与容量

1. 把发布提交放入只读代码目录 `/opt/strategy-arena`，建立专用服务账户 `arena` 和 owner-only 的 `/var/lib/strategy-arena`。参照 `.env.example` 配置权限 0600 的 `/etc/strategy-arena.env`：私库、固定镜像、提交 SHA、Worker HTTPS 域名及发布令牌。**生产禁止 ARENA_DEMO=1**。已包含的 systemd 配置只给发布服务读取签名环境文件，API/评测服务不需要这些凭据；这不意味着对同一宿主账户或宿主管理员有额外隔离。
2. 安装 deploy/ 中的 systemd 单元，检查 Python 解释器路径，启动 `strategy-arena-api.service`，并启用 `strategy-arena-tick.timer` 和 `strategy-arena-worker.timer`。前者每分钟第 0 秒做冻结/发布，后者第 15 秒独立启动/恢复评测。北京时间 00:01 前不评测，08:00 前不发布总榜。发布每次最多尝试三个镜像请求；其事务锁不覆盖签名或网络。用 Nginx 示例配置可信 TLS、36 KiB 请求上限、连接数/请求速率、缓冲；检查网关不会记录 Authorization、请求体或策略文件。
3. 可信方签发一组一枚的邀请，通过独立渠道公布 HTTPS 域名及保留政策。用 `python -m arena.scheduler status` 看进度，`configure deploy/league.example.json` 配置未来联赛。两角色分别持锁。正常检查点间隔 `ARENA_CHECKPOINT_MATCHES=16` 场（可设 1–128），可恢复到最近完整对局。运行异常捕获时尝试保存最后一场完整比赛；强杀后最多重放 15 场已完成对局和一场正在进行的对局（默认）。回退不重打已记账的种子。
4. 先用 `ARENA_PARALLEL=1`，`ARENA_MAX_LIVE_GUESTS=52`（每种子上限，容器按需启动）。优先减种子并行度，再考虑降低来宾上限；上限太低在洗牌赛程会大幅增加冷启动。见 [实测数据](performance.md)。容量估计需另为验证、Docker/runsc 进程和系统留余量，与本地 IPC 测到的 RSS 不同。
5. Docker 重启或强杀后，评测器如果发现有本部署标记的容器将拒绝启动新批次，但不影响时钟/公开服务。独立运维先停评测 timer 和服务，检查来源和 `io.strategy-arena.eval-scope` 标签，只清理已确认的孤儿，确认无运行任务后再恢复。不要批量清理不属于本部署的容器。

## 上线闸门

在独立托管方真实主机执行 `ARENA_RUNSC_TESTS=1 python -m unittest tests.test_runsc -v`，并用 `python -m tests.benchmark --mode runsc --profile mixed --groups 47 --rounds 8 --seeds 5 --parallel 1` 实测，先评估资源余量再提高并行度。验证 TLS、资源配额、隔离和签名；带真实的合规慢策略抽样压测，演练主机重启、备份删除与旧冻结场次恢复。确认课程组许可再开放。开发/CI 跳过的 runsc 测试不是已通过的上线凭证。

### 生产自检与 CI

用**实际评测服务账号**在可信主机运行（不需要提交策略或启动联赛）：

```sh
image=$(docker image inspect --format '{{.Id}}' strategy-arena-guest)
ARENA_SANDBOX_IMAGE="$image" python -m arena.sandbox_check
# 添加 --json 取得 code、stage、message、exit_code
```

此命令不会拉取镜像、修改 Docker 配置或降级。它检查 daemon 与权限、runsc 注册指向、本地 digest 镜像和真实生产命令的握手、参考决策与清理。退出码 `10–12` 区分 CLI 未安装、权限和 daemon 不可访问；`20–21` 区分 runsc 未注册或配置不符；`30–32` 区分镜像未固定、缺失或查询失败；`40–43` 区分容器启动失败、镜像握手版本不匹配、决策和清理失败。只有退出码 `0` 代表该主机的自检通过。对镜像版本不匹配应重建并重新固定 digest，不修改握手检查。

[独立 Sandbox CI](https://github.com/Tideskr/Strategy-Arena/actions/workflows/sandbox-ci.yml) 在 GitHub Ubuntu 24.04 runner 上，按 gVisor [官方安装文档](https://gvisor.dev/docs/user_guide/install/) 从签名 APT 仓库安装稳定版 runsc，并使用项目实际生产镜像和参数。它拒绝跳过任何生产测试，使用公开合成策略进行 4 组重型和 16 组双种子混合压测。Actions 摘要和 `sandbox-ci-evidence` artifact 记录实测证据：运行时版本、镜像 ID、生产测试和失败诊断、总用时、容器冷启动分位数、超时及异常、宿主评测进程树 RSS、以及 Docker 容器内存采样。Docker 内存采样不等价于整台 runner 的峰值；只有实际获取非空内存采样才通过压测。该运行不读取生产密钥或真实提交；也不等同于目标评测主机已通过容量验收。

runsc 的宿主 PID cgroup 会计入 gVisor 自身线程。新镜像在加载策略前使用额外的 seccomp 过滤器拒绝所有来宾进程和线程创建；只给运行时开销保留 64 项宿主任务额度。96 MiB、单 CPU、禁网、只读及默认 OCI/运行时 seccomp 等原有限制保持不变。需要 x86-64 或 ARM64 Linux 和支持来宾 seccomp 的 runsc。
