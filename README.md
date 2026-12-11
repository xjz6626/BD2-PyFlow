# BD2-PyFlow

> 面向《棕色尘埃2》(Brown Dust 2) 的协议级自动化工具与本地 WebUI 控制台。

BD2-PyFlow 不模拟点击、不注入客户端，而是在本机直接按游戏协议收发请求，把日常清理、资源消耗、养成与活动挑战整合进一个运行在你自己电脑上的网页控制台。所有账号凭证只保存在本机。

> [!WARNING]
> 本项目仅供学习与协议研究。使用第三方工具可能违反游戏服务条款并导致账号受限，风险由使用者自行承担。详见文末[免责声明](#免责声明)。

---

## 目录

- [主要功能](#主要功能)
- [快速开始](#快速开始)
- [目录结构与核心架构](#目录结构与核心架构)
- [版本更新与打包](#版本更新与打包)
- [测试](#测试)
- [安全与隐私](#安全与隐私)
- [免责声明](#免责声明)

---

## 主要功能

### 15 个 WebUI 功能模块

| 分类 | 模块 |
| --- | --- |
| 日常收益 | 收菜、任务奖励、派遣、狩猎副本 |
| 抽卡与养成 | 抽卡、角色养成、装备 |
| 商店与经济 | 常驻商店 |
| 战斗玩法 | 活动、镜中之战（竞技场）、常驻周期挑战 |
| 社交与生活 | 好感约会、公会、生活收藏 |
| 系统 | 账号系统（登录、多账号、版本更新） |

页面优先显示本地缓存并按需只读同步；后台不会擅自登录或领奖。每一步执行都会实时记录 HTTP 状态、业务码、耗时与请求序号，实际获得的物品以弹窗展示。

### 核心能力

- **一键每日全流程**：可保存的每日清单，按步骤执行，支持中途停止；中断后可从断点“继续剩余日常步骤”，不会重复消耗。
- **网页多账号官方授权登录**：支持 Google、Apple、邮箱验证码与游客四种官方授权方式，无需先安装游戏；账号可添加、切换、更新与移除。
- **活动按属性自动克制选队**：根据当前敌方属性，从普通预设中按角色实际属性选出净克制优势最高的队伍，套用并核对站位、出手顺序、服装与装备后再出战。无有效预设时说明原因并停止。
- **免费资源自动清理**：默认用完免费米饭（金币本）、免费火把（自动选择库存最少属性石对应的已解锁副本）、免费竞技场券、活动 AP 与好感咨询次数；预算、目标与竞技场倍率均可调整。
- **角色养成与立绘/图标**：按正式持有角色展示卡片，支持属性、星级、等级区间多维筛选与多种排序；头像、装备、材料图标与立绘可从本机客户端提取。
- **装备精炼与配装制作**：属性精炼、专武主属性切换、预算内强化与分解、五槽配装、制作与中间炼金计划。
- **常驻周期挑战与生活收藏**：按各模式规则执行并在网络异常后恢复原局；生活收藏含钓鱼图鉴等玩法（见 [钓鱼与收藏](docs/fishing-collection.md)）。
- **游戏版本热更新适配**：游戏更新后在网页一键读取本机客户端、生成并校验新数据、自动重启并核对加载结果，失败自动回退。

---

## 快速开始

### 方式一：发行包（推荐普通用户）

1. 安装 **Python 3.11 及以上**（建议 3.13），安装时勾选 Python Launcher。
2. 将完整发行包解压到任意可写目录。
3. 双击 `start-webui.cmd`。首次启动会自动在项目目录下创建 `.venv` 并安装依赖。
4. 浏览器打开 **<http://localhost:8772/login>**，选择账号原本绑定的登录方式完成官方授权，确认角色信息后点击“使用此账号”。

> [!TIP]
> Google / Apple 授权请务必使用 `localhost` 访问；`127.0.0.1` 或局域网 IP 不是官方允许的来源。

完整包已内置经过校验的设计库、协议、地图数据、图标与立绘，启动时自动从 `data/content` 加载，无需安装游戏即可登录。

### 方式二：源码运行

```powershell
git clone https://github.com/xjz6626/BD2-PyFlow.git
cd BD2-PyFlow

# 创建 .venv 并安装 WebUI 依赖（requirements-webui.txt）
./install-webui.ps1

# 启动（默认端口 8772）
./start-webui.ps1
```

| 脚本 | 作用 |
| --- | --- |
| `start-webui.cmd` / `start-webui.ps1` | 启动服务，首次运行自动安装依赖 |
| `restart-webui.cmd` / `restart-webui.ps1` | 等待当前任务结束后安全重启，并核对新代码已加载；`-CheckOnly` 仅检查，`-Port 8773` 自定义端口 |
| `stop-webui.cmd` | 等待任务结束后停止服务 |

也可直接运行：

```powershell
.venv\Scripts\python.exe -X utf8 backend/webui.py --port 8772
```

> [!NOTE]
> 源码仓库**不包含**应用级协议参数与游戏数据基线。维护者需自行准备 `backend/login_protocol.private.json` 并通过版本更新流程生成数据，详见 [网页登录与账号管理](docs/web-login.md)。切勿把个人令牌当作发行配置。

### 局域网访问与安全

- 服务默认监听 `0.0.0.0:8772`，但**未配置网页访问密码时，远端设备无法读取账号或执行任何操作**。
- 需要局域网访问时，在服务端设置独立的环境变量 `BD2_WEB_PASSWORD`（至少 16 个字符），然后重启服务。
- 局域网访问仍强制执行同源校验与 CSRF 防护。
- 只允许本机访问时：

  ```powershell
  ./start-webui.ps1 -ListenAddress 127.0.0.1
  ./restart-webui.ps1 -ListenAddress 127.0.0.1
  ```

---

## 目录结构与核心架构

```text
BD2-PyFlow/
├── backend/                 # 服务端与业务逻辑
│   ├── webui.py             # WebUI 入口（Flask）
│   ├── api_client.py        # 游戏 API 客户端：加解密、请求序号、只读重试
│   ├── neon_auth.py         # 官方账号授权（Firebase / 邮箱验证码）
│   ├── web_accounts.py      # 本机多账号管理
│   ├── web_access.py        # 局域网访问密码、同源与 CSRF 防护
│   ├── assistant_*.py       # 各功能模块（每日、活动、养成、装备、商店……）
│   ├── battle_engine/       # Python 战斗计算引擎（随机数、数值、目标选择等）
│   ├── content_update.py    # 游戏版本更新与数据候选管理
│   ├── *_routes.json        # 协议路由绑定与静态数据
│   ├── protos.proto         # Protobuf 协议定义
│   ├── config.example.py    # 配置模板
│   ├── static/ templates/   # 前端页面与脚本
│   └── tests/               # 自动化测试
├── tools/                   # 数据提取、版本适配、校验与打包工具
├── docs/                    # 使用文档、接口覆盖与验证记录
├── de/                      # 早期协议解密示例（已脱敏）
├── install-webui.ps1        # 安装依赖
├── start-webui.* / restart-webui.* / stop-webui.cmd
└── requirements-webui.txt   # WebUI 运行依赖
```

### 通信加解密流程

游戏请求体为多层封装的 Protobuf：

```mermaid
graph LR
    A[Protobuf 对象] -->|序列化| B[Bytes]
    B -->|Base64| C[字符串]
    C -->|AES 加密| D[密文]
    D -->|Base64| E[请求载荷]
```

响应中的 `data` 字段按相反顺序解开：`Base64 → AES 解密 → Base64 → Protobuf`。

密钥分两级：

1. **登录阶段**：使用应用级固定密钥加密登录请求。该参数只从本机私有文件读取，**仓库中不包含真实值**。
2. **会话阶段**：登录成功后从响应中取得本次会话的动态密钥，后续业务请求均使用该密钥。会话信息仅缓存在本机。

---

## 版本更新与打包

### 游戏更新后的适配

1. 用官方启动器更新游戏，进入游戏完成资源下载后退出。
2. 在 WebUI 打开 **账号与系统 → 一键版本更新**，点击“一键更新并生效”。
3. 工具会读取本机客户端、比对官方版本、生成并校验数据候选、切换数据并自动重启，最后核对新进程确实加载了目标数据；失败自动恢复旧数据。

仅替换活动或卡池配置时通常可一键完成；新玩法类型、协议不兼容变化或战斗程序集改变时仍需适配代码。详见 [快速对接新活动与卡池](docs/quick-content-adapter.md)，命令行方式：

```powershell
.venv\Scripts\python.exe -X utf8 tools\prepare_content_update.py --status
```

### 构建发行包

```powershell
.venv\Scripts\python.exe -X utf8 tools\build_webui_release.py --output dist\BD2-PyFlow-webui-YYYYMMDD-full.zip
```

打包工具采用**白名单**：只收录 WebUI 实际依赖的模块、前端资源、启动脚本与已校验的数据基线；遇到源码中的私有字面量、个人字段或本机路径时直接失败；拒绝覆盖已有文件。账号、会话、抓包、本机证据与测试均不会进入发行包。

---

## 测试

```powershell
.venv\Scripts\python.exe -X utf8 -m unittest discover -s backend\tests -v
```

更多接口覆盖与验证记录见 [docs/interfaces](docs/interfaces/README.md)。

---

## 安全与隐私

- 账号授权材料、游戏会话与运行记录**只保存在本机**，不会上传到任何第三方服务。
- 以下内容已被 `.gitignore` 忽略，**严禁提交或分发**：
  - `backend/login_protocol.private.json`、`backend/login_module.py`、`backend/config_local.py` 及任何 `*.private.*` 文件
  - `backend/session_cache.json`、`backend/bd2_session.json`、`*.dpapi`
  - `captures/`（抓包）、`local-validation/`（本机验证与运行记录）、`dist/`（发行包）
  - `backend/static/game-icons/`（从本机客户端提取的游戏美术资源，不得再分发）
- 个人角色 ID 等本机设置请写入 `backend/config_local.py`，它会覆盖 `backend/config.py` 中的占位值。
- 提交 Issue 或 PR 前，请确认日志、截图与样例中不含令牌、Cookie、角色 ID 或本机路径。

---

## 免责声明

- 本项目仅用于学习、研究网络协议与软件工程实践，与游戏开发商及运营商无任何关联。
- 《棕色尘埃2》及相关名称、美术资源的权利归其各自所有者。
- 使用本项目可能违反游戏服务条款，并可能导致账号警告、封禁或数据损失；作者不对任何直接或间接后果承担责任。
- 请勿将本项目用于商业用途或任何损害他人利益的行为。
