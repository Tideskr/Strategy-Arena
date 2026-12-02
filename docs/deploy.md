# 独立部署

请先阅读 SECURITY.md。以下步骤由**真实控制对应服务的人员**执行，不是在参赛开发者机器上部署。默认未部署生产。

## 公开方

1. 在 web/ 执行 npm ci，再用 `npx wrangler d1 create strategy-arena` 创建 D1，把返回 ID 填入 wrangler.jsonc。
2. `npx wrangler d1 migrations apply DB --remote`；`npx wrangler secret put ARENA_PUBLISH_TOKEN` 设置独立高熵令牌（≥32 字符，仅可信发布方和公开镜像需要）；`npx wrangler deploy`。
3. 用独立地区访问成品公开 URL，确认只有榜单、没有上传或认证入口。封禁不需要的 Worker 路由和账号权限，保留可审核的部署记录。参考 [Cloudflare 本地开发文档](https://developers.cloudflare.com/workers/local-development/) 和 [Wrangler 配置](https://developers.cloudflare.com/workers/wrangler/configuration/)。

## 可信托管方

1. 在不托管其他敏感工作的专用 Linux 主机安装 Python 3.12、Docker、经测试的 runsc，参见 [gVisor Docker 官方文档](https://gvisor.dev/docs/user_guide/quick_start/docker/)。配置 Docker 的 runsc 运行时，确认不会退回默认运行时。镜像在经审核的构建机上构建：`docker build -f deploy/Dockerfile -t strategy-arena-guest .`。使用 `docker image inspect --format '{{.Id}}' strategy-arena-guest` 的结果作为本地不可变 ID；也可部署经审计的镜像仓库 digest。记录基镜像 digest、Python 补丁版本和部署 Git SHA，生产可用明确的 FROM digest 构建。关闭对不受信任账户开放的 Docker socket；服务账户若有 Docker 权限，按取得宿主高权限对待。
2. 把仓库以只读发布形式放在 /opt/strategy-arena，建立专用运行账户 arena 和 owner-only 的 /var/lib/strategy-arena。复制 .env.example 字段到 /etc/strategy-arena.env，设置文件权限 0600，配置私库、正式镜像 ID、提交 SHA、Worker HTTPS 域名和发布令牌；**不要设置 ARENA_DEMO=1**。生产建议先用 1 个种子进程压测，再按总 CPU/内存选择并发，最多 5；每个活跃种子会复用至多 52 个隔离容器。启动前测量实际 Docker/runsc RSS 和吞吐，不要使用本地 Demo 数据代替。
3. 按套用 deploy/ 里的 systemd 单元，检查 Python 路径与目录。启动 `strategy-arena-api.service` 和 `strategy-arena-tick.timer`。系统时钟同步，API/TLS 网关保持在同一可信管理域。网关建议配置 36 KiB 请求体上限、连接数/请求速率、上传请求缓冲、维护证书，禁止记录 Authorization、请求体与响应体。使用示例 Nginx 配置时替换域名和证书路径。
4. 通过独立渠道把准确 HTTPS 域名、公布的数据保留期限和一组一枚的邀请发给参与者。可信方用 `python -m arena.scheduler invite 1` 等命令生成邀请，`status` 查看恢复/种子完成状态，`configure deploy/league.example.json` 设定未来联赛。部署新版本应避开未完成场次；旧场次需旧版评测器、镜像和冻结配置，否则推迟，不混用版本。
5. 上线闸门：用实际托管环境执行 runsc 测试与全量压测；验证 TLS、软硬件资源上限、禁网、错误日志过滤、反向代理不记录源码，确认异常退出后没有残留容器，演练中断恢复、备份与删除，核实课程组许可。常规监控宿主容量、时间同步和队列进度。若 Docker 故障，先停评测服务，再按 arena- 前缀清理确认属于本系统的孤儿容器，不要删除其他容器。

CI 不部署、不会接触课程参赛代码。实际生产可信隔离和容量仍需托管方在目标环境验收。
