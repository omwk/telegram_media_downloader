
<h1 align="center">电报资源下载</h1>

<p align="center">
<a href="https://github.com/tangyoha/telegram_media_downloader/actions"><img alt="Unittest" src="https://github.com/tangyoha/telegram_media_downloader/workflows/Unittest/badge.svg"></a>
<a href="https://codecov.io/gh/tangyoha/telegram_media_downloader"><img alt="Coverage Status" src="https://codecov.io/gh/tangyoha/telegram_media_downloader/branch/master/graph/badge.svg"></a>
<a href="https://github.com/tangyoha/telegram_media_downloader/blob/master/LICENSE"><img alt="License: MIT" src="https://black.readthedocs.io/en/stable/_static/license.svg"></a>
<a href="https://github.com/python/black"><img alt="Code style: black" src="https://img.shields.io/badge/code%20style-black-000000.svg"></a>
<a href="https://github.com/tangyoha/telegram_media_downloader/releases">
<img alt="Code style: black" src="https://img.shields.io/github/v/release/tangyoha/telegram_media_downloader?display_name=tag">
</a>
</p>

<h3 align="center">
  <a href="./README.md">English</a><span> · </span>
  <a href="https://github.com/tangyoha/telegram_media_downloader/discussions/categories/ideas">新功能请求</a>
  <span> · </span>
  <a href="https://github.com/tangyoha/telegram_media_downloader/issues">报告bug</a>
  <span> · </span>
  帮助: <a href="https://github.com/tangyoha/telegram_media_downloader/discussions">讨论</a>
  <span> & </span>
  <a href="https://t.me/TeegramMediaDownload">电报讨论群</a>
</h3>

<br />

<table>
  <tr>
    <td align="center" valign="middle" width="220">
      <a href="https://www.swiftproxy.net/?ref=tangyoha" target="_blank">
        <img src="./screenshot/swiftproxy_logo.png" alt="Swiftproxy" width="185" />
      </a>
    </td>
    <td valign="middle">
      <sub>赞助商</sub><br />
      <a href="https://www.swiftproxy.net/?ref=tangyoha" target="_blank"><strong>Swiftproxy</strong></a> 提供覆盖全球 220 多个地区的 9000 万+ 优质住宅 IP，支持动态和静态住宅代理，帮助用户实现跨地区 Telegram 访问和媒体下载。住宅代理流量永不过期，用完为止。提供免费测试，使用优惠码 <code>PROXY90</code> 可享 9 折优惠。
    </td>
  </tr>
</table>

## 概述

> 支持两种默认运行

* 机器人运行，从机器人下发命令`下载`或者`转发`

* 作为一个一次性的下载工具下载

### 界面

#### 网页

> 运行后打开浏览器访问`localhost:5000`
> 如果是远程机器需要配置web_host: 0.0.0.0


<img alt="Code style: black" style="width:100%; high:60%;" src="./screenshot/web_ui.gif"/>

### 机器人

> 需要配置bot_token,具体参考[文档](https://github.com/tangyoha/telegram_media_downloader/wiki/%E5%A6%82%E4%BD%95%E4%BD%BF%E7%94%A8%E6%9C%BA%E5%99%A8%E4%BA%BA%E4%B8%8B%E8%BD%BD)


<img alt="Code style: black" style="width:60%; high:30%; " src="./screenshot/bot.gif"/>

### 支持

| 类别         | 支持                                     |
| ------------ | ---------------------------------------- |
| 语言         | `Python 3.7` 及以上                      |
| 下载媒体类型 | 音频、文档、照片、视频、video_note、语音 |

### 版本发布计划

* [v2.2.0](https://github.com/tangyoha/telegram_media_downloader/issues/2)

## 安装

对于具有 `make` 可用性的 *nix 操作系统发行版

```sh
git clone https://github.com/tangyoha/telegram_media_downloader.git
cd telegram_media_downloader
make install
```

对于没有内置 `make` 的 Windows

```sh
git clone https://github.com/tangyoha/telegram_media_downloader.git
cd telegram_media_downloader
pip3 install -r requirements.txt
```
## Docker容器
> 更详细安装教程请查看wiki

本分支包含 Web 管理后台和 SQLite 持久化，**不能再使用上游镜像**。有两种安装方式：

### 方式 A：GitHub 构建镜像，NAS 只拉取（推荐，无终端构建）

仓库里的 `.github/workflows/docker-ghcr.yml` 会在推送到 `master` 或打 `v*` 标签时，把镜像构建并发布到 GitHub Container Registry：

```
ghcr.io/omwk/telegram_media_downloader:latest
```

第一次使用需要：
1. 确认仓库的 Actions 已启用。
2. 推送后进入 GitHub 仓库 → **Packages** → 找到 `telegram_media_downloader`，把包可见性改为 **Public**（ GitHub 容器镜像默认私有）。
3. 等 Actions 跑完（绿色对勾），镜像就可以拉取了。

NAS 上只需要：
```sh
mkdir -p downloads log sessions temp data rclone
# 从仓库下载 config.yaml / data.yaml 并使用 docker-compose.ghcr.yml
docker compose -f docker-compose.ghcr.yml pull
docker compose -f docker-compose.ghcr.yml up -d
```

如果 NAS 没有终端，也可以直接在 Docker 管理界面添加容器：
- 镜像：`ghcr.io/omwk/telegram_media_downloader:latest`
- 网络：**host 模式**（不要做端口映射，见下方说明）
- 挂载目录参考 `docker-compose.ghcr.yml`：`downloads`、`config.yaml`、`data.yaml`、`data`、`log`、`sessions`、`temp`、`rclone`

> **为什么要 host 网络**：部分 NAS（如 fnOS）的 Docker 桥接/NAT 转发存在问题——容器端口用 `5101:5001` 映射后，NAS 本机 `curl 127.0.0.1` 正常，但局域网其它机器访问会超时。改用 host 网络后容器直接绑定 NAS 的端口（默认 `5505`），可正常访问。host 模式下不要再填端口映射，Web 端口改在 `config.yaml` 的 `web_port` 里设置。

升级时只需重新拉取镜像并重建容器：
```sh
docker compose -f docker-compose.ghcr.yml pull
docker compose -f docker-compose.ghcr.yml down
docker compose -f docker-compose.ghcr.yml up -d
```

### 方式 B：在机器上本地构建

```sh
git clone https://github.com/omwk/telegram_media_downloader.git
cd telegram_media_downloader

# 必须在仓库根目录执行，确保 Dockerfile 就在当前目录
mkdir -p downloads log sessions temp data rclone

# 按需修改配置。后台端口默认 5505，docker-compose.yml 已映射 5505:5505
vi config.yaml

docker compose up -d --build
```

说明：
- `docker-compose.yml` 使用 `build: .` + `pull_policy: build`，只本地构建；`docker-compose.ghcr.yml` 只拉取 GHCR 镜像，不构建。
- `docker-compose.ghcr.yml` 使用 `network_mode: host`（host 网络），解决部分 NAS 上桥接端口外部不可达的问题；Web 端口在 `config.yaml` 的 `web_port` 中修改。
- `data/` 已挂载，SQLite 数据库、配置和任务进度会在重启后保留。
- 前端构建产物已随仓库提交，容器内无需 Node/npm。
- rclone 配置挂载为项目内 `./rclone/`，不依赖 `$HOME` 环境变量。
- 若报 `open Dockerfile: no such file or directory`，说明当前目录不是仓库根目录，请先 `cd telegram_media_downloader`。

## 升级安装

```sh
cd telegram_media_downloader
pip3 install -r requirements.txt
```

## 配置

所有配置都通过 config.yaml 文件传递​​给 `Telegram Media Downloader`。

**获取您的 API 密钥：**
第一步需要您获得有效的 Telegram API 密钥（API id/hash pair）：

1. 访问 [https://my.telegram.org/apps](https://my.telegram.org/apps) 并使用您的 Telegram 帐户登录。
2. 填写表格以注册新的 Telegram 应用程序。
3. 完成！ API 密钥由两部分组成：**api_id** 和**api_hash**。

**获取聊天ID：**
> 如果你需要下载收藏夹的内容请填`me`

**1。使用网络电报：**

1. 打开 <https://web.telegram.org/?legacy=1#/im>
2. 现在转到聊天/频道，您将看到 URL 类似

- `https://web.telegram.org/?legacy=1#/im?p=u853521067_2449618633394` 这里 `853521067` 是聊天 ID。
- `https://web.telegram.org/?legacy=1#/im?p=@somename` 这里的 `somename` 是聊天 ID。
- `https://web.telegram.org/?legacy=1#/im?p=s1301254321_6925449697188775560` 此处取 `1301254321` 并将 `-100` 添加到 id => `-1001301254321` 的开头。
- `https://web.telegram.org/?legacy=1#/im?p=c1301254321_6925449697188775560` 此处取 `1301254321` 并将 `-100` 添加到 id => `-1001301254321` 的开头。

**2。使用机器人：**
1.使用[@username_to_id_bot](https://t.me/username_to_id_bot)获取chat_id
    - 几乎所有电报用户：将用户名发送给机器人或将他们的消息转发给机器人
    - 任何聊天：发送聊天用户名或复制并发送其加入聊天链接到机器人
    - 公共或私人频道：与聊天相同，只需复制并发送给机器人
    - 任何电报机器人的 ID

Bot 链接行为：
- 发送**带消息 ID** 的链接（如 `https://t.me/channel/6579`）会下载这条消息中所有符合媒体类型配置的资源；如果这条消息是相册/媒体组（同一条帖子含多个视频或图片），会自动展开并分别下载组内每一个文件。
- 发送**不带消息 ID** 的频道/群组链接（如 `https://t.me/channel` 或 `https://t.me/c/123456789`）会批量下载最近 200 条消息中符合当前媒体类型配置的资源（默认 200 是防止大频道误操作一次入队过多任务）。
- 需要指定更大范围时用 `/download https://t.me/channel 起始消息ID 结束消息ID`，`结束消息ID` 为 0 表示直到最新消息。
- 收到消息链接后 Bot 不会额外回复说明文字，只推送任务进度。任务 ID 会持久化保存，重启程序后继续递增，不再从 1 开始。

### 配置文件

```yaml
api_hash: your_api_hash
api_id: your_api_id
bot_token: your_bot_token
chat:
- chat_id: telegram_chat_id
  last_read_message_id: 0
  download_filter: message_date >= 2022-12-01 00:00:00 and message_date <= 2023-01-17 00:00:00
- chat_id: telegram_chat_id_2
  last_read_message_id: 0
# 我们将ids_to_retry移到data.yaml
ids_to_retry: []
media_types:
- audio
- document
- photo
- video
- voice
- animation #gif
file_formats:
  audio:
  - all
  document:
  - pdf
  - epub
  video:
  - mp4
save_path: D:\telegram_media_downloader
file_path_prefix:
- chat_title
- media_datetime
upload_drive:
  enable_upload_file: true
  remote_dir: drive:/telegram
  before_upload_file_zip: True
  after_upload_file_delete: True
hide_file_name: true
file_name_prefix:
- message_id
- file_name
file_name_prefix_split: ' - '
max_download_task: 5
web_host: 127.0.0.1
web_port: 5000
web_login_secret: 123
allowed_user_ids:
- 'me'
date_format: '%Y_%m'
enable_download_txt: false
```

- **api_hash** - 你从电报应用程序获得的 api_hash
- **api_id** - 您从电报应用程序获得的 api_id
- **bot_token** - 你的机器人凭证
- **chat** -  多频道
  - `chat_id` -  您要下载媒体的聊天/频道的 ID。你从上述步骤中得到的。
  - `download_filter` - 下载过滤器, 查阅 [如何使用过滤器](https://github.com/tangyoha/telegram_media_downloader/wiki/%E5%A6%82%E4%BD%95%E4%BD%BF%E7%94%A8%E8%BF%87%E6%BB%A4%E5%99%A8)
  - `last_read_message_id` -如果这是您第一次阅读频道，请将其设置为“0”，或者如果您已经使用此脚本下载媒体，它将有一些数字，这些数字会在脚本成功执行后自动更新。不要改变它。
- **chat_id** - 您要下载媒体的聊天/频道的 ID。你从上述步骤中得到的。
- **last_read_message_id** - 如果这是您第一次阅读频道，请将其设置为“0”，或者如果您已经使用此脚本下载媒体，它将有一些数字，这些数字会在脚本成功执行后自动更新。不要改变它。
- **ids_to_retry** - `保持原样。`下载器脚本使用它来跟踪所有跳过的下载，以便在下次执行脚本时可以下载它。
- **media_types** - 要下载的媒体类型，您可以更新要下载的媒体类型，它可以是一种或任何可用类型。
- **file_formats** - 为支持的媒体类型（“音频”、“文档”和“视频”）下载的文件类型。默认格式为“all”，下载所有文件。
- **save_path** - 你想存储下载文件的根目录
- **file_path_prefix** - 存储文件子文件夹，列表的顺序不定，可以随机组合
  - `chat_title`      - 聊天频道或者群组标题, 如果找不到标题则为配置文件中的`chat_id`
  - `media_datetime`  - 资源的发布时间
  - `media_type`      - 资源类型，类型查阅 `media_types`
- **upload_drive** - 您可以将文件上传到云盘
  - `enable_upload_file` - [必填]启用上传文件，默认为`false`
  - `remote_dir` - [必填]你上传的地方
  - `upload_adapter` - [必填]上传文件适配器，可以为`rclone`,`aligo`。如果为`rclone`，则支持rclone所有支持上传的服务器，如果为aligo，则支持上传阿里云盘
  - `rclone_path`，如果配置`upload_adapter`为`rclone`则为必填，`rclone`的可执行目录，查阅 [如何使用rclone](https://github.com/tangyoha/telegram_media_downloader/wiki/Rclone)
  - `before_upload_file_zip` - 上传前压缩文件，默认为`false`
  - `after_upload_file_delete` - 上传成功后删除文件，默认为`false`
- **file_name_prefix** - 自定义文件名称,使用和 **file_path_prefix** 一样
  - `message_id` - 消息id
  - `file_name` - 文件名称（可能为空）
  - `caption` - 消息的标题（可能为空）
- **file_name_prefix_split** - 自定义文件名称分割符号，默认为` - `
- **max_download_task** - 最大任务下载任务个数，默认为5个。
- **hide_file_name** - 是否隐藏web界面文件名称，默认`false`
- **web_host** - web界面地址
- **web_port** - web界面端口
- **language** - 应用语言，默认为英文(`EN`),可选`ZH`（中文）,`RU`,`UA`
- **web_login_secret** - 网页登录密码，如果不配置则访问网页不需要登录
- **log_level** - 默认日志等级，请参阅 `logging._nameToLevel`
- **forward_limit** - 限制每分钟转发次数，默认为33，默认请不要修改该参数
- **allowed_user_ids** - 允许哪些人使用机器人，默认登录账号可以使用，带@的名称请加单引号
- **date_format** - 支持自定义配置file_path_prefix中media_datetime的格式，具体格式查看 [python-datetime](https://docs.python.org/zh-cn/3/library/time.html)
- **enable_download_txt** 启用下载txt文件，默认`false`

## 执行

```sh
python3 media_downloader.py
```

所有下载的媒体都将存储在`save_path`根目录下。
具体位置参考如下：

```yaml
file_path_prefix:
  - chat_title
  - media_datetime
  - media_type
```

视频下载完整目录为：`save_path`/`chat_title`/`media_datetime`/`media_type`。
列表的顺序不定，可以随机组合。
如果配置为空，则所有文件保存在`save_path`下。

## 代理

该项目目前支持 socks4、socks5、http 代理。要使用它，请将以下内容添加到`config.yaml`文件的底部

```yaml
proxy:
  scheme: socks5
  hostname: 127.0.0.1
  port: 1234
  username: 你的用户名（无则删除该行）
  password: 你的密码（无则删除该行）
```

如果您的代理不需要授权，您可以省略用户名和密码。然后代理将自动启用。

## 贡献

### 贡献指南

通读我们的[贡献指南](./CONTRIBUTING.md)，了解我们的提交流程、编码规则等。

### 想帮忙？

想要提交错误、贡献一些代码或改进文档？出色的！阅读我们的 [贡献指南](./CONTRIBUTING.md)。

### 行为守则

帮助我们保持 Telegram Media Downloader 的开放性和包容性。请阅读并遵守我们的[行为准则](./CODE_OF_CONDUCT.md)。


### 赞助

<p>
<img alt="Code style: black" style="width:30%" src="./screenshot/alipay.JPG">
<img alt="Code style: black" style="width:30%" src="./screenshot/wechat.JPG">
</p>

## Web 管理后台（本地改造版）

本项目已扩展出一个基于 Vue 3 + Vite 的现代化管理后台，后端使用 Flask + SQLite。

### 功能

- **配置管理**：在网页中修改 API ID/Hash、Bot Token、代理、媒体类型、保存路径、chat 列表等；关键配置会提示重启生效。
- **Telegram 登录**：支持手机号 + 验证码登录，以及 Telegram 官方二维码登录（手机 Telegram 扫码确认）。未登录时程序会先进入后台等待授权，登录完成后自动继续启动下载服务。
- **概览**：查看 Telegram 登录状态、下载总数、成功/失败数、累计下载量、实时速度和当前任务数。
- **下载任务**：实时查看正在下载的文件、进度条、速度和开始时间。
- **历史记录**：按状态、关键词筛选下载记录，支持分页。
- **文件管理**：支持「目录浏览」和「资源库」两种视图。目录浏览可逐级进入文件夹；资源库按文件索引展示全部文件。两者都支持按视频 / 图片 / 音频 / 文本 / 压缩包 / 其他类型筛选，文本、图片、视频、音频可直接在线查看，也可下载。删除有二次确认：普通文件/空目录直接确认；**非空目录必须输入 `DELETE 文件夹名`**（批量删除包含非空目录时输入 `DELETE N ITEMS`）才会执行，服务端也会再次校验。支持多选批量删除，一次最多 100 项。
- **管理密码**：可在「配置管理」页设置后台密码；未设置时后台直接访问。要取消密码保护，在「配置管理」页点「清除密码」按钮即可，立即生效、无需重启。忘记密码导致无法登录时，可在 `config.yaml` 中添加 `reset_admin_password: true` 并重启程序，启动后会自动清除密码，并把该配置改回 `false`，避免下次重启再次清除。该开关每次启动都直接从 `config.yaml` 读取，不受 SQLite 中已保存配置的影响。

### 使用

```bash
# 首次构建前端（需要 Node.js 18+）
cd webui
npm install
npm run build
cd ..

# 启动程序
python media_downloader.py
```

浏览器打开 `http://127.0.0.1:5505`（端口可在 config.yaml 或后台配置页修改；空配置或模板配置也会进入此页面）。

如果 Telegram 尚未登录，后台会显示登录页，按提示完成手机号或二维码登录即可；session 保存在 `sessions/media_downloader.session`。

配置和下载记录保存在 `data/app.db`，`config.yaml` 仍作为首次启动模板和可读备份。修改 `api_id`、`api_hash`、`bot_token`、代理或 Web 端口后需要重启程序。

并发配置有两个层次：`max_download_task`（默认 5）是后台同时处理的下载任务 worker 数；`max_concurrent_transmissions`（默认 `max_download_task * 5`，即 25）是 Pyrogram 单个客户端同时进行的分片传输上限。`max_download_task` 已在后台「配置」→「下载任务」中提供 **1-5 下拉选择**，修改并保存后会自动重启下载任务并重新加载该值；`max_concurrent_transmissions` 会按新值自动重算。因此“下载中”数量不等于真实网络速度：排队、等待消息、已中断但仍保留进度的任务都可能显示为非完成状态，只有状态为**下载中**且速度大于 0 时才在真实传输。

后台配置页已重新整理为「Telegram 与后台 / 下载任务 / 保存位置与文件名 / 下载内容 / Bot 与消息处理 / 云上传 / 代理 / 日志与调试」几类，并把隐藏文件名、连接超时、广告过滤、云上传等原本只能改 YAML 的项目补充进来。每个配置项旁边都有 `?` 悬停说明；原先笼统的「高级配置」已拆成直白分组，复杂项（订阅频道 JSON、按频道广告文字）保留 JSON 输入但附有示例和说明。

后台「概览」会展示 Telegram 账号的 `用户名 / First Name / 手机号 / User ID`。session 文件存在不代表授权仍然有效：程序启动时会让 Pyrogram 连接 Telegram 并调用 `get_me()` 做真实校验。若 session 被撤销或过期（如 `SessionExpired`、`AuthKeyUnregistered`、`AuthKeyInvalid`、`UserDeleted`），后台会显示「会话已失效」，清除本地过期 session 并停在登录页等待重新授权。

后台右上角提供「重启程序」按钮，可在不中断 Web 服务的情况下重新加载配置并重启下载/Bot 任务。「Telegram 登录」页在已登录状态下提供「退出 Telegram 登录」按钮，会自动清除本地 session、重启程序并进入等待登录状态，无需手动删除 `sessions` 文件。

下载任务会写入 SQLite 队列表，重启后自动重新入队并继续下载；中断的进度会标记为 `interrupted` 并保留，不会像以前那样被清空。Pyrogram 默认每次都从 0 开始写临时文件，本项目已将其下载处理替换为可续传版本：重启时读取 `temp/` 下已有分片的 1 MiB 对齐偏移，从该偏移继续请求文件分片并追加写入，因此不会重新从头下载。若 Telegram 暂时无法返回消息，任务会继续留在队列里等待下次重试，不会被误判为失败而删除。

通过 Bot 转发/链接提交的任务在重启后也能正确续传：恢复时会根据任务来源自动选择 Bot 客户端或用户客户端重新拉取消息，并用正确的客户端继续下载。恢复的 Bot 任务会重新标记为运行中，因此 Bot 私聊里的进度消息也会继续实时更新（含进度条、速度和百分比）。

「下载任务」页分为两个标签页：**进行中（含排队）** 显示排队中、下载中和中断的任务及实时进度；**已完成 / 中断** 显示成功、失败、跳过、取消、中断的历史记录，可按状态筛选。同一任务不会同时出现在两个标签页。

任务操作：页面右上角可**暂停 / 恢复整个下载队列**；每行还提供**单任务暂停 / 恢复**（只暂停当前任务且不丢失已下载分片）、**继续下载**（把 `interrupted` 任务按原有 `.temp` 偏移重新入队）、**取消**（终止正在进行的下载，保留记录为 `cancelled`）和**删除**（彻底移除任务、进度与历史记录，不可恢复）按钮。文件名称只显示基础名，不再显示完整磁盘路径。

失败和中断的任务会在「错误原因」列显示具体原因（例如媒体类型被配置过滤、重试 3 次仍失败、程序重启导致任务中断），鼠标悬停可查看完整文本。只有状态为**下载中**且速度大于 0 时才计算「预计剩余时间」，按剩余字节除以当前速度估算，其他状态显示 `—`。

任务页顶部提供多选：**全选本页**与每行复选框后可批量执行**暂停 / 恢复 / 重试 / 删除**，一次最多处理 100 个任务；批量删除前会二次确认，部分失败会在页面顶部列出具体任务号。批量重试会把失败任务重新置为排队并清空错误原因，已有 `.temp` 分片仍可续传。

历史记录以 `(chat_id, message_id)` 为唯一键，同一个任务多次重试或恢复只保留最新一条；旧库中已有的重复记录会在启动时自动迁移清理，不会再次出现多条相同文件名。

**秒传（复用本地相同文件）**：文件名不一致也可以命中。下载前先用 Telegram 的 `file_unique_id` + 文件大小查本地索引，命中后直接复用；对升级前已存在、没有唯一 ID 的文件，则按**完全相同的字节大小**找候选，并只请求 Telegram 文件前 1 MiB 计算内容指纹，指纹一致才复用，大小相同但内容不同的文件不会被误判。命中后会把已有文件硬链接（失败时复制）到本次生成的文件名，并清理残留的 `.temp`，任务历史与任务页会显示「秒传」标记。可在「配置 → 下载任务」关闭秒传，或调整“秒传扫描的最小文件大小”（默认 8 MiB；小于该值只走唯一 ID 精确匹配，避免为小文件额外请求网络）。

`interrupted` 通常在程序启动时由 `mark_progress_interrupted()` 标记：上一次运行尚未完成的任务会先被置为中断，然后启动流程再尝试重新入队。若任务在重新入队后仍未完成就再次重启，它会再次显示为中断；旧数据可能没有队列表记录，此时「继续下载」会按进度信息重建最小队列项并继续。任务页也做了去重，避免启动恢复与手动点击同时把同一消息放入两个 worker。

概览中的「下载记录」与历史页一致；成功、失败、跳过、中断、取消分别计数。「累计下载」统计实际写入磁盘的字节数，中断任务已下载的部分也会计入，不再因为历史记录未填写 `file_size` 而显示 0 B。

> 注意：只能运行一个程序实例。同时启动多个实例会争用同一个 Telegram session 和 `data/app.db`，导致 `database is locked`、消息拉取失败等问题。
