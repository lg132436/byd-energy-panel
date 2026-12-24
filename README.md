# BYD车辆能耗与费用面板

BYD车辆能耗与费用面板：充电、加油与月度能耗统计，**前台只读看板 + 独立管理后台**，自托管于 Docker。
手机与桌面浏览器自适应，数据保存在本地 SQLite；当前版本 **2.3**，官方镜像：

```
ghcr.io/lg132436/byd-energy-panel:latest
lg132436/byd-energy-panel:latest
```


## 工作流程

手机截图 / 加油机拍照 → 同步到 NAS（如 Synology Drive） → 监控指定目录 → OCR 识别 → 自动入库

```mermaid
flowchart LR
    A["手机截图 / 加油机拍照"] --> B["同步到 NAS<br/>可用Synology Drive 等"]
    B --> C["监控 NAS 指定目录"]
    C --> D["OCR 识别"]
    D --> E["自动入库"]
```


## 界面预览

> 以下界面截图与输入图片示例仅用于说明功能与输入格式，不含真实个人业务记录；示例图的发布副本已移除 EXIF 元数据。

**前台 PC · 统计总览（深色）**

![前台 PC 统计总览（深色）](docs/screenshots/01-front-pc-dark.png)

| 前台手机 · 统计总览（浅色） | 手机 · 充电明细（浅色） |
|:---:|:---:|
| ![前台手机统计总览（浅色）](docs/screenshots/02-front-mobile-light.png) | ![手机充电明细（浅色）](docs/screenshots/03-mobile-charging-light.png) |

**后台 PC · 充电数据管理（深色）**

![后台 PC 充电数据管理（深色）](docs/screenshots/04-admin-pc-dark.png)

**前台 PC · 页面图表（深色）**

![前台 PC 页面图表（深色）](docs/screenshots/05-front-pc-charts-dark.png)

**前台手机 · 页面图表（浅色）**

![前台手机页面图表（浅色）](docs/screenshots/06-front-mobile-charts-light.png)

### 数据源监控目录截图示例

按业务类型把图片放入 `.env` 中对应变量配置的 NAS 监控目录。点击图片可查看大图：

<table>
  <tr>
    <th align="center" valign="bottom">充电订单截图<br><code>WATCH_CHARGE_DIR</code><br><sub>已支持多种充电平台小程序截图</sub></th>
    <th align="center" valign="bottom">加油机照片<br><code>WATCH_FUEL_DIR</code></th>
    <th align="center" valign="bottom">APP 月报长截图<br><code>WATCH_MONTHLY_DIR</code></th>
  </tr>
  <tr>
    <td align="center" valign="top"><a href="docs/screenshots/07-example-charging-order.jpg"><img src="docs/screenshots/07-example-charging-order.jpg" width="230" alt="充电订单截图示例"></a></td>
    <td align="center" valign="top"><a href="docs/screenshots/08-example-fuel-pump.jpg"><img src="docs/screenshots/08-example-fuel-pump.jpg" width="230" alt="加油机照片示例"></a></td>
    <td align="center" valign="top"><a href="docs/screenshots/09-example-monthly-report.jpg"><img src="docs/screenshots/09-example-monthly-report.jpg" width="150" alt="APP 月报长截图示例"></a></td>
  </tr>
</table>

识别流程只需要把这三类图片放入对应的 NAS 目录（充电订单 / APP 月报 / 加油机照片），不提供前台匿名图片上传接口。

---

## 一、Docker Compose 安装

只需要 Docker 与 Docker Compose v2，**不需要上传源码或本地构建**。
在 NAS / Linux 主机上新建一个目录（例如 `byd-energy-panel`），并**先在该目录下创建空的 `data` 子目录**，再准备以下两个文件：

```bash
mkdir -p byd-energy-panel/data
```

`./data:/data` 是宿主目录绑定挂载，Docker 不会替新部署创建这个宿主目录；漏建时首次启动会报 `Bind mount failed: '.../data' does not exist`。群晖 File Station 里请在部署目录下新建 `data` 文件夹。

### 1. `docker-compose.yml`

```yaml
# BYD车辆能耗与费用面板 —— 官方 Docker Compose 部署（2.3）
#
# 普通安装：直接拉取 GHCR 镜像，无需源码和本地构建
#   mkdir -p data           # 必须先建宿主数据目录，否则启动会 Bind mount failed
#   cp .env.example .env    # 填管理员密码与三个 WATCH_*_DIR
#   docker compose pull
#   docker compose up -d
#
# 升级：备份 ./data 后直接执行（无需改 tag）
#   docker compose pull && docker compose up -d
#
# 访问：前台 http://<NAS-IP>:25678/ ，后台 http://<NAS-IP>:25678/admin
# 首次启动请务必修改默认后台路径与管理员密码，公网访问请置于 TLS 反向代理之后。
#
# 维护者从源码构建（会叠加 docker-compose.build.yml）：
#   docker compose -f docker-compose.yml -f docker-compose.build.yml -p byd-energy-panel up -d --build
#
# 镜像：ghcr.io/lg132436/byd-energy-panel:latest （linux/amd64，跟随正式 Release 更新）

services:
  # 服务名（compose 内部标识，也是日志前缀）
  byd-energy-panel:
    # 使用可变的 latest 标签，便于群晖 Container Manager 检测新版本；main 分支只推 sha-* / edge。
    image: ghcr.io/lg132436/byd-energy-panel:latest
    pull_policy: missing
    container_name: byd-energy-panel
    restart: unless-stopped

    ports:
      # 宿主端口:容器端口。容器内固定 8000，宿主端口由 .env 的 WEB_PORT 决定。
      - "${WEB_PORT:-25678}:8000"

    environment:
      # 容器时区
      TZ: ${TZ:-Asia/Shanghai}
      # 公网部署由自有反向代理覆盖来源地址后开启（默认不信任请求头）。
      BYD_ENV: ${BYD_ENV:-production}
      BYD_TRUST_PROXY_HEADERS: ${BYD_TRUST_PROXY_HEADERS:-0}
      # 数据根目录（容器内路径，与下面 volumes 的挂载点一致）
      BYD_DATA_DIR: /data
      # SQLite 数据库文件位置
      BYD_DB_PATH: /data/byd-energy-panel.db
      # 自动备份 / 应用日志 / 上传文件目录
      BYD_BACKUP_DIR: /data/backups
      BYD_LOG_DIR: /data/logs
      BYD_UPLOAD_DIR: /data/uploads
      # 管理员密码「初始种子」：仅当数据库里还没有密码时生效
      BYD_ADMIN_PASSWORD: ${BYD_ADMIN_PASSWORD:-}
      BYD_ADMIN_PATH: ${BYD_ADMIN_PATH:-admin}
      # 更新检测：GitHub 仓库 owner/repo；公开仓库无需 token
      BYD_UPDATE_REPO: ${BYD_UPDATE_REPO:-lg132436/byd-energy-panel}
      # AI 外部接口主机白名单（只允许 HTTPS；需要其它供应商时显式添加）
      BYD_AI_ALLOWED_HOSTS: ${BYD_AI_ALLOWED_HOSTS:-api.deepseek.com}

    volumes:
      # 数据目录（库、备份、日志、上传文件都在这里，容器重建不丢）
      - ./data:/data

      # ---- 三个数据源目录（宿主路径由 .env 的 WATCH_*_DIR 指定）----
      - "${WATCH_CHARGE_DIR}:/photos/charge:rw"
      - "${WATCH_MONTHLY_DIR}:/photos/monthly:rw"
      - "${WATCH_FUEL_DIR}:/photos/fuel:rw"

    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://127.0.0.1:8000/api/health"]
      interval: 10s
      timeout: 5s
      start_period: 5s
      retries: 3

    # 纵深加固：应用以 root 入口对齐 /data 属主后 setpriv 降权，因此保留执行
    # setpriv/chown 所需的最小能力；其余能力全部丢弃，禁止再提权。
    read_only: true
    tmpfs:
      - /tmp:rw,noexec,nosuid,size=256m
    cap_drop:
      - ALL
    cap_add:
      - CHOWN
      - DAC_OVERRIDE
      - SETGID
      - SETUID
    security_opt:
      - no-new-privileges:true
    pids_limit: 256
    mem_limit: 1536m
    stop_grace_period: 20s

    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "5"
```

### 2. `.env`

```dotenv
# 复制为 .env 后按需修改（docker compose 会自动读取同目录的 .env）

# Web 访问端口（宿主侧）。默认 25678，可按需修改。
WEB_PORT=25678

# 时区
TZ=Asia/Shanghai

# 管理员密码（首次初始化种子）。
# 只在数据库里还没有密码时生效：容器首次启动会把它转成 PBKDF2 哈希存进数据库，
# 之后请在后台「系统设置 → 管理员安全设置」里改密码；改这个变量不会覆盖已保存的密码。
# 数据库和环境变量都没有密码时，后台入口对所有人关闭（不会无密码可进）。
BYD_ADMIN_PASSWORD=
BYD_TRUST_PROXY_HEADERS=0
# AI 接口主机白名单：只允许 HTTPS；需要其它 OpenAI 兼容供应商时用逗号追加主机名
BYD_AI_ALLOWED_HOSTS=api.deepseek.com

# 后台入口的初始路径（默认 admin → http://<host>:<port>/admin）。
# 部署后可在后台「系统设置 → 后台访问设置」里改，改完立即生效；
# 那时的权威值在数据库里，这个变量只作为"数据库没有设置时"的兜底。
BYD_ADMIN_PATH=admin

# 更新检测：GitHub 仓库 owner/repo；系统设置「检查更新」读取最新正式 Release。
BYD_UPDATE_REPO=lg132436/byd-energy-panel

# ---------------------------------------------------------------------------
# 三个数据源目录（手机截图 / 加油机照片 / APP 月报所在的 NAS 宿主目录）
# ---------------------------------------------------------------------------
#
# ⚠ 这三项必须填（没有默认值）。漏填时 `docker compose up` 会报 invalid spec / empty section，
#   看到这类错误先检查这里是否配置了真实存在的宿主目录。
#
# 填的是 NAS / Linux 上的宿主路径，会挂载到容器内对应目录：
#       宿主 ${WATCH_CHARGE_DIR}   → 容器 /photos/charge
#       宿主 ${WATCH_MONTHLY_DIR}  → 容器 /photos/monthly
#       宿主 ${WATCH_FUEL_DIR}     → 容器 /photos/fuel
#
# 容器内那三个路径由程序内置（与挂载点必然一致），**不需要在 compose 里另配**。
# 后台「系统设置 → 数据源目录监控」里显示的也是容器内路径，不是这里的宿主路径。
#
# 下面只是示例路径，请改成你自己的真实目录（建议目录已存在且有读写权限）：
WATCH_CHARGE_DIR=/volume1/photos/byd-energy/charge
WATCH_MONTHLY_DIR=/volume1/photos/byd-energy/monthly
WATCH_FUEL_DIR=/volume1/photos/byd-energy/fuel
```

至少填写 `BYD_ADMIN_PASSWORD` 与三个 `WATCH_*_DIR`（改成自己的真实目录）。
`WEB_PORT` 默认 `25678`，可按需修改；内网自用可直接访问 `http://<主机>:25678/`。
公网访问请配置 TLS 反向代理，不要把数据库端口或 NAS 管理端口直接公开。

### 3. 启动

```bash
docker compose pull
docker compose up -d
```

- 前台：`http://<主机>:25678/`
- 后台：`http://<主机>:25678/admin`（初始路径由 `BYD_ADMIN_PATH` 决定）
- 首次启动后请在后台「系统设置」修改管理员密码与后台路径。
- 官方镜像发布 `linux/amd64`。Compose 默认使用可变的 `:latest`（每次正式 Release 更新，便于群晖 Container Manager 检测更新）；`main` 分支只推送 `:edge` 与不可变 `:sha-<commit>`，不会更新 `:latest`。如需完全可复现部署，请固定到具体版本 tag 或镜像 digest。升级前请先审阅新版本的安全变更。

### 4. 更新

升级前先备份 `./data` 或后台「数据管理」里的数据库备份；然后直接拉取最新镜像（不需要改 tag）：

```bash
docker compose pull
docker compose up -d
```

数据目录 `./data` 会保留。登录后台后会自动检查 GitHub 最新正式 Release（每 6 小时最多一次，也可在「系统设置 → 版本与更新」手动点「检查更新」）；发现新版本时侧栏版本号旁会显示「有新版本」按钮，点击直达更新面板。更新检测只提示，真正升级请执行上面的 pull/up。

---

## 二、主要功能

### 前台（只读）

| 页面 | 内容 |
|---|---|
| 统计总览 | 12 项 KPI、7 张图表、月份范围筛选、深浅主题；底部口径说明可在后台编辑 |
| 充电明细 | 分页、日期 / 关键字 / 金额筛选、排序、点 ID 看详情 |
| 加油明细 | 同上，另支持油品标号筛选 |
| 全部明细 | 统一视图 `v_all_transactions`、类型筛选、按月汇总 |
| 月综合统计 | 月份筛选、排序、年月跳转到该月全部明细 |
| 通知中心 | 未处理角标、状态 / 严重程度 / 类别筛选、通知详情与关联流水 |

### 后台（需登录）

- 管理概览、充电数据管理、加油数据管理、月综合统计
- 通知与异常、OCR 异常管理（查看原图与 OCR 原文、人工核对入库、重跑识别）
- 数据管理（数据库备份、下载、检查、恢复、删除备份、上传恢复）
- 系统设置（后台路径、管理员密码、页面品牌、统计口径文案、数据源目录监控、版本与更新）
- 运行日志、可选 AI 解析配置

### 目录监控与 OCR

- 三个监控目录：充电订单截图、APP 月报截图、加油机照片；**目录决定业务类型**。
- 支持自动 OCR 识别、校验、判重、入库；不确定的结果进入「OCR 异常管理」由人工核对，不写脏数据。
- 监控目录路径由 Compose 的 `WATCH_*_DIR` 挂载固定，后台只允许切换开关和轮询间隔。
- 加油机数码管照片可选用 PaddleOCR 引擎：在后台对应卡片下载依赖后生效；未安装时转人工录入，不影响充电与月报识别。

### 图片与删除

- 编辑订单页支持**更换图片**与**删除图片**；删除图片会解除当前记录关联并按引用情况清理原图文件（同一图片仍被其他记录引用时只解绑、保留文件）。
- 普通「删除记录」只删除对应业务记录，不会自动删除监控目录中的原图；需要清图请在编辑页使用「删除图片」。

---

## 三、配置项（`.env`）

| 变量 | 说明 | 默认 / 要求 |
|---|---|---|
| `WEB_PORT` | 宿主访问端口 | `25678` |
| `TZ` | 时区 | `Asia/Shanghai` |
| `BYD_ADMIN_PASSWORD` | 管理员密码首次初始化种子 | 必填；之后以后台修改为准 |
| `BYD_ADMIN_PATH` | 后台入口初始路径 | `admin` |
| `BYD_TRUST_PROXY_HEADERS` | 是否信任反向代理来源头 | `0` |
| `WATCH_CHARGE_DIR` | 充电订单截图宿主目录 | 必填 |
| `WATCH_MONTHLY_DIR` | APP 月报截图宿主目录 | 必填 |
| `WATCH_FUEL_DIR` | 加油机照片宿主目录 | 必填 |
| `BYD_UPDATE_REPO` | 检查更新使用的 GitHub 仓库 | `lg132436/byd-energy-panel` |
| `BYD_AI_ALLOWED_HOSTS` | AI 接口允许访问的 HTTPS 主机名白名单（逗号分隔） | `api.deepseek.com` |

> 管理员密码以 PBKDF2 哈希保存在数据库中：`BYD_ADMIN_PASSWORD` 只在数据库尚无密码时生效，之后请在后台修改。
> 后台路径保存后以数据库为准，`BYD_ADMIN_PATH` 只是数据库无设置时的兜底。
> 数据库恢复属于高风险操作：需要再次输入当前管理员密码，成功后全部管理员会话会被注销。
> AI 接口只接受 HTTPS 且主机必须在 `BYD_AI_ALLOWED_HOSTS` 白名单中；默认仅放行 `api.deepseek.com`。

---

## 四、数据与备份

- 数据库：`data/byd-energy-panel.db`（SQLite，统一保存业务数据、设置、通知和图片台账）。
- 接口返回与界面显示约定：没有数据为 `NULL`、页面显示空白；明确的 0 仍显示为 0。
- 后台「数据管理」支持立即备份、下载、恢复与删除备份；升级或迁移前建议先做一份备份。
- 本次容器挂载 `./data:/data`，容器重建不会丢失数据。

---

## 五、本地开发与源码构建

本机开发（默认端口同样为 `25678`）：

```powershell
python scripts\bootstrap_deps.py
pwsh -File scripts\build_frontend.ps1
$env:BYD_ADMIN_PASSWORD = "换成你自己的密码"
pwsh -File scripts\run_dev.ps1
# 前台 http://127.0.0.1:25678/
# 后台 http://127.0.0.1:25678/admin
```

测试：

```powershell
cd backend
$env:PYTHONPATH = "..\.pydeps"
python -m pytest tests -q -p no:cacheprovider
```

从源码构建镜像（开发者 / 维护者，需要完整源码）：

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml -p byd-energy-panel up -d --build
```

该方式构建本地镜像 `byd-energy-panel:2.3`，不会推送 GHCR；普通用户直接使用上面的 GHCR 拉取安装即可。
部署权限在服务端校验：写接口、后台范围和数据下载需要 `X-Admin-Token`；`BYD_ENV=production` 时关闭交互式 API 文档 `/docs`。

---

## 许可证

本项目采用 [GNU Affero General Public License v3.0](LICENSE) 授权。
