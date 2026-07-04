# TGKF Simple Center

一个尽量简单、可直接落地的 Python 版 Telegram 客服机器人。

## 当前能力

- 只处理机器人私聊消息
- 群组、超级群、频道消息全部忽略
- 客户消息会转发给管理员
- 管理员直接回复转发消息时，机器人会自动回给对应客户
- 管理员直接发送一条新消息时，机器人会给出客户选择按钮，点选后发送
- 发送结果只在对话框里提示，不再弹窗
- 使用 SQLite 保存客户记录和消息映射
- 使用长轮询启动，不依赖 Docker、域名或 webhook

## 当前交互

### 客户侧

- 客户私聊机器人发送消息
- 如果发送 `/start`，机器人返回欢迎语
- 其他消息会转发给所有管理员

### 管理员侧

#### 方式一：直接回复客户消息

- 管理员在机器人转发过来的客户消息下直接回复
- 机器人会把该回复发给对应客户
- 成功后会在对话框里提示 `已发送给 ...`

#### 方式二：直接发送新消息

- 管理员直接给机器人发送一条新消息
- 机器人返回“请选择要发送的客户”按钮列表
- 点选客户后，消息发送给对应客户
- 成功后只保留对话框文字反馈，不弹白色提醒框

### 转发样式

- 管理员看到的客户头部格式为：`客户：昵称 (TG_ID)`
- 不再显示“类型：文本 / 图片 / 文件”等字段

## 目录

- `app.py`：主程序
- `.env.example`：环境变量示例
- `requirements.txt`：依赖列表
- `.gitignore`：忽略规则
- `logs/`：运行日志目录
- `scripts/`：启动、停止辅助脚本

## 快速开始

```powershell
cd D:\codex\脚本\tgkf_simple_center
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python app.py
```

如果你想在后台运行并把日志写入 `logs/`：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_bot.ps1
```

## 配置项

- `BOT_TOKEN`：机器人 Token
- `ADMIN_IDS`：管理员 Telegram ID，多个用逗号分隔
- `WELCOME_TEXT`：客户发送 `/start` 时的欢迎语
- `DB_PATH`：SQLite 数据库路径，默认 `tgkf.db`
- `RECENT_USER_PAGE_SIZE`：客户按钮每页数量，建议 `5-8`

## 注意事项

- 管理员必须在和机器人的私聊窗口里操作
- 同一个 Token 只能有一个长轮询实例运行，否则 Telegram 会报 `Conflict`
- 当前工作目录如果 SQLite 初始化失败，程序会自动回退到系统临时目录保存数据库
- 后台运行日志会写入 `logs/` 目录

## Linux 常驻运行示例

```ini
[Unit]
Description=TGKF Simple Center Bot
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=/srv/tgkf_simple_center
ExecStart=/srv/tgkf_simple_center/.venv/bin/python /srv/tgkf_simple_center/app.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```
