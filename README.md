# Strategy Arena｜学生内部策略联赛

Strategy Arena 每日对自愿参加的小组运行重复囚徒困境联赛。它独立于课程正式评测，**不能用来证明达到课程基准或获得任何官方成绩**。在课程组确认允许与独立托管方验收前，不应向学生开放。

## 两个独立服务

```text
小组 ──独立核验 HTTPS 域名──> 可信托管控制台 / CLI
                                │ 私有 SQLite、版本、源码
                                ├─ 冻结 → Python 评测 → 每组/每种子独立 runsc
                                └─ 只推送允许公开的信息 ──> Worker / D1 ──> 总榜
```

浏览器上传直接到可信托管方；公开网站不接收源文件或小组凭据。可信方将邀请码直接交给对应组。公开站的管理员没有可信环境权限。配置未来规则、发邀请码和查询运行进度由可信托管方的 CLI 完成，避免把这些权力赋予参赛开发者。

## 本地开发（仅运行仓库自带的示例）

需要 Linux、Python 3.12、Node 22.12+（CI 使用 Node 24）。两个终端：

```sh
# 终端 1：公开层
cd web
npm ci
npx wrangler d1 migrations apply DB --local
npx wrangler dev --ip 127.0.0.1 --port 8787 --var ARENA_PUBLISH_TOKEN:local-demo-only-replace-in-production-0000
```

```sh
# 终端 2：可信层，在仓库根目录
export ARENA_DEMO=1 ARENA_WORKER_ORIGIN=http://127.0.0.1:8787
export ARENA_PUBLISH_TOKEN=local-demo-only-replace-in-production-0000
python -m arena.scheduler invite 1 # 另发一个给组 2，至少两组才有对局
python -m arena.api                # 浏览器打开 http://127.0.0.1:8788
```

用上面的口令分别在本地控制台激活两组，提交 examples/ 中的策略。仓库根目录另开终端，带相同环境运行 `python -m arena.scheduler tick` 或 `python -m arena.scheduler status`。演示同样遵守真实时间，午夜之后验证通过的版本进次日；要快速走完两个联赛，请用下面的端到端测试。提交 CLI：`python -m arena.client http://127.0.0.1:8788 --local-demo submit examples/allc.py`。访问令牌不放命令行；浏览器刷新后要重新输入令牌。

## 规则和时间

默认 8 轮、每轮两两各对抗一次、每场 25 步，双方基于相同的回合前状态决策；五个独立种子，总分相加，使用 1、2、2、4 并列排名。策略包含九个参数，只返回 `c/b`。给定收益表的三个检查值是合作 70、双方背叛 −45、单方全程背叛 120。出错本步算合作，同组在单种子内累计三次后此种子剩余决策直接合作。

北京时间 00:00 冻结名单和已验证版本，00:01 起运行。没有更新就沿用旧版，无效提交不覆盖有效版。08:00 前只同步非敏感状态，不转发榜单和种子；08:00 后完整结果才发布，否则显示延迟。已发布日榜不能被后续导入覆盖。重试使用同一清单和种子，已完整的轮和种子无需重打；未完成轮重放。最长两天左右仍未完成则停止重试；不会发布缺少种子的排行榜。运维窗口以 06:00 前完成为目标，后两小时可重试和校验；不承诺所有参赛策略都能压入窗口。

**本平台设定，不冒充官方规则**：默认遮蔽率 20%，匹配内固定、两份历史同步逐位置遮蔽；对局完立即写入最近 20 场历史；每轮独立洗牌；调度、遮蔽、决策随机流分开；默认每日独立随机生成种子，亦可固定；策略的随机状态是逐决策的本地状态，不与其他组共享。配置支持冻结到轮首、逐调用重新遮蔽、固定顺序、种子数、固定种子、总和/最大值及合成基准策略的可选权重；默认不加基准，若加则默认建议同权且不进榜。正式 2023 基准未实现，也没有实现官方五次的奖励判定。未取得可读的官方调试包，本项目未做官方兼容性验收。仓库只包含实现和基础示例，不包含课程附件、他组代码或真实提交。

接口、D1 字段和时间约定见 [PROTOCOL.md](PROTOCOL.md)。沙箱政策比官方接口更窄：仅 math/random 的公开子集、普通函数和不可变模块字面量；每次调用新建全局命名空间，超时或进程异常会丢弃该进程。运行时包含序列化、调度和 IPC，运行环境差异或超时会妨碍逐位重现。

## 验证

```sh
python -m unittest discover -s tests -v
(cd web && npm ci && npm run check && npm test)
python -m tests.e2e
python -m tests.benchmark --mode local-wire --groups 47 --rounds 8 --seeds 5 --parallel 3
# 仅在独立托管方已装好 runsc 且配置镜像时：
ARENA_RUNSC_TESTS=1 python -m unittest tests.test_runsc -v
python -m tests.benchmark --mode runsc --groups 47 --rounds 8 --seeds 5 --parallel 2
```

性能记录：[docs/performance.md](docs/performance.md)。

## 部署

参阅 [docs/deploy.md](docs/deploy.md)、[SECURITY.md](SECURITY.md)、[PRIVACY.md](PRIVACY.md)。部署所需：独立评测 Linux、正确配置且经测试的 Docker/runsc、独立核验的 HTTPS 域名、可信方控制的访问与备份策略、Cloudflare Worker 和 D1、同步令牌、时间同步，以及课程组许可。没有任何生产服务随本仓库自动部署。
