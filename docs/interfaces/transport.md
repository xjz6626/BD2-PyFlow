# HTTP 发送与特殊封装证据

以下 token 均来自本机 2.38.11 主程序集；反编译副本只保存在 `local-validation/2026-11-15/client-audit`。

| 环节 | 客户端证据 | Python 对应 |
| --- | --- | --- |
| 路由名 | 请求包装类 setter `0x0601904D` 读取 IMessage 的运行时类型名；`0x06019059` 去掉 Request/Response | 接口清单的路径推导；正式发送仍须具体业务审核 |
| 普通发送入口 | NetworkManager.Send `0x06018FC6` | APIClient.send_request |
| HTTP/鉴权 | 发送协程 `0x06018FC9`，UnityWebRequest.Put，cookie、b2_app_version、b2_bundle_version、market_type | 复用现有配置和 headers |
| 动态请求加密 | `0x06018FC9` 先 base64(protobuf)，再 AESEncrypt256；`0x06018FBE` CBC/PKCS7/零 IV | 现有 login_module.encrypt_data/decrypt_data |
| 特殊免密请求 | NetworkManager 字段 `_nonEncryptPacketList` | MaintenanceInfo、ServerInfo、ServerNowTime、NoticeInfo；不能套用普通会话封装 |
| 固定客户端密钥请求 | `_encryptFixPacketList` | LoginUser、JoinUser；复用已有登录实现，不在文档复制密钥 |
| 批量 | NetworkManager.BatchRequest；路径 `/BatchRequest`；JSON 数组加密，各子项 requestData 为 base64 protobuf | APIClient.send_batch_request；每个子项使用同一序号分配器 |
| 公共设备配置 | UserDeviceInfo.RefreshDeviceInfo `0x060040DA` | POST `https://mt.bd2.pmang.cloud/StateCheckInfoJson`，JSON `{seq}`；尚未新增 Python 封装 |
| 设计表 CDN | `0x06018FC0` / `0x06018FC1` | 动态根地址与版本 + `/release/common-dbdata.info` / `.bin`；沿用既有解密证据，未新增下载验证 |
| TCP 会话 | NetworkTCPManager.StartConnectNetTCP `0x06019086` | 单独待实现；不能把 Network.TCP CS 消息映射为 PUT 路由 |

回包 HTTP 200 不是业务成功。必须检查外层业务码，再解密解析对应消息；空数据只证明当前空分支，不能证明领取或消耗业务。超时后的状态变更结果是不确定状态，不能自动再次执行。

客户端与 Python 的完整启动流程仍待对齐。当前仅复用原登录实现和现有有效会话，并确认了 IntroUI 的库存子流程，未声明新登录/注册/回连流程完整完成。
