# 非 root 部署与迁移

本部署使用两类账户。服务账户 `astrbot` 管理 AstrBot、邮箱、图库和后台任务。桌面 SSH 账户 `dafeiyu-pc` 只访问共享任务队列。以下步骤由服务器管理员在维护窗口执行。

## 1. 准备账户、程序和数据

- 创建系统组 `dafeiyu-queue`。使用专用的 `astrbot` 用户及同名主组，加入 `dafeiyu-queue` 和 `systemd-journal`。后者供现有看门狗和日报读取 journal。
- 创建无密码登录的专用用户 `dafeiyu-pc`，为 OpenSSH 强制命令保留 `/bin/sh`，只额外加入 `dafeiyu-queue`。该用户的 SSH 登录只允许专用公钥。
- 把代码安装到 `/opt/dafeiyu-mcp`，将 AstrBot 和项目原用的 Python 3.12 依赖安装到 `/opt/astrbot-venv`。两处由 root 管理，两个运行账户均只读。项目代码安装应包含 `*.py` 和 `*.sh`，凭据放在数据目录。
- 创建 `astrbot:astrbot` 所有、权限 `0700` 的 `/var/lib/astrbot` 和 `/var/lib/dafeiyu`。在迁移部署中，先停止旧服务及其 cron，保留原数据作回滚，再复制旧 AstrBot 的 `data/` 到 `/var/lib/astrbot/data/`，以及大肥鱼的 `config.json`、`state.json`、`netease_session.txt`、`data/`、`images/` 和需要保留的状态文件到 `/var/lib/dafeiyu/`。设置新目录所有者和权限，凭据文件使用 `0600`。
- 安装 `dafeiyu-queue.conf` 到 `/etc/tmpfiles.d/`，运行 `sudo systemd-tmpfiles --create /etc/tmpfiles.d/dafeiyu-queue.conf`。它创建 root 所有的队列目录及两个固定文件。若要迁移旧任务，停机期间将旧 `data/pc_tasks.json` 内容复制进已经创建的共享队列文件，保留文件所有者和权限。
- 既有 `/usr/local/bin/astrbot-backup` 由管理员维护。迁移时将打包源改为 `/var/lib/astrbot/data`，输出改为 `/var/backups/astrbot` 并限制该目录只能由管理员和服务账户访问。同步核查 Windows 备份任务的下载路径。

## 2. 配置主人私聊和后台

1. 使用仅部署本项目的 AstrBot 默认配置。设置 Dashboard 仅监听 `127.0.0.1`，并用受保护的管理员账户和管理 SSH 隧道访问 Dashboard 与 WebChat。
2. 使用 QQ 私聊的 `/sid` 获取主人的完整会话 UMO，写入 `/var/lib/dafeiyu/config.json` 的 `owner_umo`。在 AstrBot 默认配置中启用白名单，只保留这条私聊 UMO，并关闭群聊和私聊管理员豁免。不要为这个实例配置其他配置档、会话访问控制覆盖或群聊白名单。stdio MCP 不接收可信的发起人字段，消息授权由 AstrBot 入口完成。
3. 核查邮件、日报和电脑任务汇报的接收会话均为主人私聊。完成后安装并启动 `astrbot.service`，再用管理员运行 `bash /opt/dafeiyu-mcp/register.sh`。MCP 启动及敏感工具调用会检查默认配置。已登录的 Dashboard 管理员也属于此实例的可信操作者。
4. 用服务账户运行 `/opt/astrbot-venv/bin/python /opt/dafeiyu-mcp/set_mail.py` 配置邮箱。通过 stdin 提供账号和应用授权码。现有正常游标会保留。全新邮箱以设置时的最高 UID 为起点，空邮箱以 0 为起点；后续 UIDVALIDITY 变化会写日志并重新检查最近邮件。

## 3. 启用桌面协作和定时任务

- 在 `/etc/ssh/dafeiyu-pc.authorized_keys` 配置桌面端独立公钥，文件由 root 管理。在服务器 `sshd_config` 末尾加上 `dafeiyu-pc.sshd.conf` 中的 Match 段，先运行 `sshd -t` 再重新加载 sshd。保留管理员 SSH 会话完成验证。
- 在 Windows 的 SSH 配置中建立 `ecs-dafeiyu` 别名，填入主机地址和对应的 `IdentityFile`。备份并移除 Codex 中旧的 `[mcp_servers.dafeiyu]`，运行 `node dafeiyu-mcp/register_pc.js`，再重启 Codex 和 Claude。桌面 MCP 提供 `pc_task_list`、`pc_task_claim`、`pc_task_done`。
- 安装 `dafeiyu-pc-report.path` 和对应的服务到 `/etc/systemd/system/`，执行 `systemctl daemon-reload`，启用并启动 `dafeiyu-pc-report.path`。桌面端完成任务后更新请求文件，服务账户再调用 AstrBot 的后台任务。需要手动重试时可启动 `dafeiyu-pc-report.service`。
- 用 `visudo -cf deploy/astrbot-watchdog.sudoers` 校验后将规则安装到 `/etc/sudoers.d/astrbot-watchdog`，权限 `0440`。规则只允许服务账户重启 `astrbot.service`。将 `deploy/dafeiyu-{images,music,watchdog,mail}` 安装到 `/etc/cron.d/`，替换旧的 root 计划。备份计划由管理员单独核查。

## 4. 检查

- 在测试服务器确认服务身份为 `astrbot`，桌面 SSH 只启动任务 MCP，端口转发和终端分配被关闭。
- 用主人私聊和另一个测试会话检查 AstrBot 白名单，再执行一次任务领取和提交，确认由服务账户请求汇报。
- 用服务账户运行 `bash /opt/dafeiyu-mcp/acceptance.sh` 检查上线状态。仓库内可先运行 `python3 -B -m unittest discover -s tests -v`，使用离线测试数据。
