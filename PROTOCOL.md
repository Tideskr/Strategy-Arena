# 协议

## 独立托管方 API（不经过 Worker）

由托管方以独立 HTTPS 域名提供，响应为 JSON、禁止缓存。小组访问请求使用 Authorization: Bearer，凭据只能识别其绑定组，不能指定其它组号。地址通过独立渠道核验，不从公开网站发现。

| 请求 | 请求体 | 结果 |
|---|---|---|
| POST /api/enroll | JSON {invite} | 201 {group, token}；邀请只能使用一次 |
| POST /api/strategy | 原始 UTF-8 字节，application/octet-stream，32 KiB | 201 {id, sha256}；验证失败 422，保留原版本 |
| GET /api/me | 无 | 本组状态、有效和冻结版本、提交历史与已公布场次的本组错误 |
| POST /api/membership | JSON {active: boolean} | 下次冻结生效 |
| POST /api/restore | JSON {version: id} | 仅限本组留存版本，下次冻结生效 |
| POST /api/delete | JSON {confirm: true} | 立即撤销凭据，按保留规则清理 |

私有 DB 在单一事务里选取北京时间 00:00 **之前**完成验证并提交的最后有效版本；等于边界的提交进次日。Manifest 按日固定版本 ID、哈希、评测器哈希/发布标识、锁定的 OCI 镜像、宿主 Python 版本、调度及遮蔽配置、重试规则、种子与发生时间。镜像 ID 应记录对应的来宾 Python 版本。策略不能读取清单或其他版本。评测种子为 0 至 2^53−1，JSON 可以精确传输。

## 公开 Worker API（不接收源码）

- GET /api/league?day=YYYY-MM-DD：今日/指定日的公开状态，最终公开总榜包含名次变化，返回最近日期索引。
- POST /api/import：仅独立托管方持发布 bearer 令牌调用，被拒绝的请求不落库。仅认可 day/status/groups/rounds/seed_count/aggregation，发布后才额外允许 seeds/rows；rows 只有 group/score/rank。请求严格限制 8 KiB。
- 独立托管方先在 08:00 检查发布日期再推送最终结果；Worker 也按自己的时间拒绝提前导入。相同最终结果重复导入幂等，其他最终结果报冲突。Worker Cron 在 UTC 16:00/00:00 创建状态占位，不发送任何指令给托管方。托管方定时器才是真实调度源。

若公开站/Worker 被攻破，可以影响公开内容的可信度，不能通过任何同步端点索取源码或私有明细。为发布方准备单独的密钥，不与任何小组凭据复用。
