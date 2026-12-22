# 群晖 NAS 部署指南（Container Manager）

官方镜像：`ghcr.io/lg132436/byd-energy-panel:latest`（`linux/amd64`，跟随正式 Release 更新，便于 Container Manager 检测更新；如需可复现部署可固定到具体版本 tag 或镜像 digest）。
普通安装**不需要上传源码、不需要本地构建，也不需要 SSH**。完整 `docker-compose.yml` 与 `.env` 内容见 [README.md](../README.md) 的「Docker Compose 安装」。

## 一、准备部署目录

1. 在 File Station 中新建部署目录，例如 `/volume2/docker/byd-energy-panel`。
2. **在部署目录内先新建 `data` 子目录**（例如 `/volume2/docker/byd-energy-panel/data`）。`./data:/data` 是宿主目录绑定挂载，Docker 不会自动创建它；漏建时首次 `docker compose up -d` 会报 `Bind mount failed: '.../data' does not exist`。
3. 按 README 在该目录放入两个文件：
   - `docker-compose.yml`：直接复制 README 中给出的完整内容；
   - `.env`：复制 README 中的 `.env` 内容并修改。
4. `.env` 至少设置：
   - `BYD_ADMIN_PASSWORD`：管理员首次登录密码；
   - `WATCH_CHARGE_DIR`、`WATCH_MONTHLY_DIR`、`WATCH_FUEL_DIR`：三个真实数据源目录。
5. 确认 `data` 与三个数据源目录真实存在，并允许容器读写；预建的 `data` 会被 compose 挂载为 `/data`。

> 当前官方镜像只发布 `linux/amd64`，适用于 x86_64 群晖。ARM 机型请参考 README 从源码构建。

## 二、创建 Container Manager 项目

1. 打开 DSM → **Container Manager** → **项目** → **新增**。
2. 填写：
   - 项目名称：`byd-energy-panel`
   - 路径：`/volume2/docker/byd-energy-panel`
   - 来源：**使用现有的 docker-compose.yml**
3. 按向导继续并完成创建。系统会识别编排并**从 GHCR 拉取 latest 镜像**（当前版本 2.2）后启动，无需选择本地构建。
4. 如果向导中有环境变量页面，可留空，直接使用同目录 `.env`。

## 三、访问与检查

- 前台：`http://<NAS-IP>:25678/`
- 后台：`http://<NAS-IP>:25678/admin`（如果改过 `BYD_ADMIN_PATH`，用新路径）
- 健康检查：浏览器打开 `http://<NAS-IP>:25678/api/health`，应返回 `"status":"ok"` 与 `"version":"2.2"`。
- 容器状态：Container Manager → 容器 → `byd-energy-panel`，应显示运行中 / healthy。

公网访问请使用 HTTPS 反向代理，只映射 Web 端口；不要公开 DSM、SSH 或后台管理端口。

## 四、数据目录与权限

compose 使用以下挂载：

| 容器内路径 | 来源 | 用途 |
|---|---|---|
| `/data` | 部署目录 `./data`（需预建） | SQLite 数据库、备份、日志、上传文件 |
| `/photos/charge` | `.env` 的 `WATCH_CHARGE_DIR` | 充电订单截图 |
| `/photos/monthly` | `.env` 的 `WATCH_MONTHLY_DIR` | APP 月报截图 |
| `/photos/fuel` | `.env` 的 `WATCH_FUEL_DIR` | 加油机照片 |

如果后台提示目录不存在或没有读取权限，在 File Station 检查目录路径、共享权限，并确认容器运行用户（UID 1000）对相关目录有读写权限。

## 五、升级

1. 升级前先在后台「数据管理」点「立即备份」，并保留部署目录的 `./data`。
2. 查看新版本变更后，将 `docker-compose.yml` 中的镜像更新为您审阅过的发布 tag 或 digest，再拉取。
3. 在 Container Manager 的项目里停止项目，重新执行项目的构建/启动操作（让系统拉取最新镜像）；不同 DSM 版本菜单名称可能略有不同。
4. 如果用本机 Docker Compose 命令升级，在部署目录执行：

```bash
docker compose pull
docker compose up -d
```

5. 打开前台确认数据仍在，再打开后台确认能登录、记录数正常。

数据库在宿主 `./data` 下，升级镜像或重建容器不会丢数据；后台路径、密码哈希、页面品牌等设置也都保存在数据库中。

## 六、常见问题

**后台路径打不开？**
可在浏览器访问 `http://<NAS-IP>:25678/api/admin/config` 查看当前的 `admin_path`；部署后修改过的路径以数据库为准。

**后台提示入口未启用？**
数据库与环境变量都没有管理员密码。在 `.env` 补上 `BYD_ADMIN_PASSWORD` 后，在 Container Manager 重启/重新创建项目；首次启动会把密码转成哈希存入数据库。

**改了 `.env` 里的密码为什么不生效？**
`BYD_ADMIN_PASSWORD` 只在数据库还没有密码时作为初始种子；之后请在后台「系统设置 → 管理员安全设置」修改。

**容器一直不 healthy？**
在 Container Manager 查看项目日志。常见原因是 `/data` 无写权限（见第四节）、`.env` 的 `WATCH_*_DIR` 未填、宿主端口被占用（修改 `WEB_PORT`）。

**日志里显示的前端异常或旧缓存？**
镜像自带已构建前端；`index.html` / `admin.html` 以 `no-store` 返回，普通刷新即可。如果使用了「添加到主屏幕」的独立窗口，关闭后重新打开。

**版本与更新在哪看？**
侧栏底部显示 `管理后台 v2.2`。登录后台后会自动检查 `BYD_UPDATE_REPO` 对应 GitHub 仓库的最新正式 Release（每 6 小时最多一次），有新版本时版本号旁会显示「有新版本」按钮，点击跳到「系统设置 → 版本与更新」面板；也可手动点「检查更新」。只提示，不自动升级。
