# NEON 游戏授权 404 修复（2026-11-21）

## 原因与证据

诊断编号 `989e70d0a89cd77db2c7ab10` 的 Google 弹窗结果、Firebase 身份核验、续期和再次核验均成功，NEON 网页身份交换也返回 HTTP 200；失败在之后的 `/api/accounts/v3/weblogin/login/webtoken`，HTTP 404。不是这条日志中的 Google 弹窗关闭、Google 验证失败或游戏版本检查失败。

维护者的历史客户端抓包确有该 `webtoken` 路由的 HTTP 200，但不能据此保证现在的接口行为。用无效合成令牌进行单发负向检查，当前该接口返回 HTTP 404，外层 `result_code=000`，内层 `value` 则是 `code/error/message` 错误对象，没有 `access_token`。外层默认码不能视为成功。没有将 404 放行，也没有重放用户令牌。

当前已安装客户端的程序集提供了不同于网页商店的游戏授权流程：

- `Neo.Unity.Neon.Auth.Firebase.dll`，`NeonAuthFirebaseInternal.<LoginAndLinkAsync>d__0`（类型 `0x02000025`）：调用 `/api/accounts/v3/firebase/login`，传入 `provider=FIREBASE`、Firebase `provider_jwt`、`provider_user_srl`；游客为 `GUEST`，不带用户序号。
- `Neo.Unity.Neon.Auth.Firebase.Google.dll` 与 Apple 对应程序集中的登录调用传入上述 `FIREBASE`；包名分别为 `neon.auth.firebase.google` 与 `neon.auth.firebase.apple`。
- `Neo.Unity.Neon.dll` 的 `NeonAuthService.<LoginAsync>d__1`：添加应用参数、安装设备信息及条款状态；`NeonHttp.SetPackage/SetAppStore` 添加包名、版本与商店请求头。
- `Neo.Unity.Neon.Auth.Email.dll`，`NeonAuthEmailInternal.<LoginWithVerifyPinCodeAsync>d__7`（类型 `0x0200001B`）：游戏邮箱验证码直接调用 `/api/accounts/v3/weblogin/login/emailpincode`，并非商店的 `/login/web/emailpincode` 再兑换网页令牌。

当前游戏 Firebase 接口用合成无效令牌单发检查，返回 HTTP 200、业务码 `121`，未发起任何游戏请求。这只证明接口当前可达且能拒绝无效授权，不代表已完成真实 Google／Apple 登录。

## 实现

1. Google／Apple／游客统一使用已核验的 Firebase 游戏授权流程；保留服务端身份、provider、续期 UID 绑定检查。
2. 邮箱使用客户端的游戏验证码接口，单次提交只兑换一次，不在失败时自动换接口重发。
3. 只有成功正文包含有效字符串 `access_token` 才继续原有 `/MaintenanceInfo`、`/LoginUser` 只读角色核对；没有新增签到、领奖、建角或任务。
4. 日志新增明确的 Firebase／邮箱游戏授权阶段，识别 NEON 的内层错误封装。HTTP 404 仍拒绝，提示接口适配问题而非让用户反复授权；日志继续只保存白名单元数据，不保存正文或凭据。
5. 旧诊断编号和历史接口别名继续可读，不修改原失败记录。

## 验证边界

新增真实 `JsonTransport` 配合合成 HTTP 响应的回归测试，覆盖 Google、Apple、游客、邮箱单发兑换、后续只读角色验证，且明确拒绝旧网页商店路径、404 默认成功封装、缺失／异常令牌及失败后自动回退。补充诊断码、日志脱敏和前端导出场景。

没有在无人交互情况下冒称完成新的 Google／Apple 真人授权或邮箱验证码验收。修复加载后，仍需由账号本人在 localhost 登录页完成一次正常授权，以确认其角色能通过实际游戏服务器核验。

本轮完整验证结果：后端 **2070 项通过，0 失败、0 错误、0 跳过**；前端 **20 组 DOM 回归全部通过**，其中登录页 **49 个场景**。修复后的真实 `JsonTransport` 向官方游戏 Firebase 接口发送合成无效令牌，得到 HTTP 200、业务码 `121`，安全日志正确保留阶段与失败码，未记录测试令牌，未继续调用游戏接口。

确认任务、后台查询、排队查询和授权均空闲后已重启实际服务。服务监听 `0.0.0.0:8772`，进程 `29000`，代码指纹 `6e7fbd17391ac741`，`source_changed=false`；重启前后的账号选择、实际连接和原诊断记录保持一致。发行白名单检查包含更新后的运行模块与前端，176 个文件，不包含抓包、会话、授权日志或私有证据；本轮未重新生成 ZIP。

本机忽略目录 `local-validation/neon-404-20261121/` 保存完整回归摘要、HTTP 合成用例输出、脱敏负向检查和服务核验摘要；不应将整个目录用于分发。
