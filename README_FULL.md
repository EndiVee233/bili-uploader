# bilibili 投稿器（Web 版）

一个仿 B 站创作中心「视频投稿」页的本地 Web 应用：浏览器里选视频、填稿件信息、点「立即投稿」，
后端用 Python 标准库直接完成 **选线 → UPOS 分片上传 → 封面上传 → add/v3 提交**，
并支持 B 站海外投稿区（`/en/platform/upload/video/frame` 等）的请求约定。

**零第三方依赖**：只需要 Python 3.10+（开发环境 3.13），不用编译 Rust，也不用装 Flask/requests。

| 首页 | 填写后的表单 |
| --- | --- |
| ![首页](screenshots/home.png) | ![表单](screenshots/form.png) |

| 海外投稿区（`/en/`）投稿成功 | 未登录时的凭据弹窗 |
| --- | --- |
| ![海外模式](screenshots/overseas-en.png) | ![登录](screenshots/login.png) |

> 真实账号实测：用 Firefox 里的海外注册账号（未绑定手机号）跑通了选线 → 上传视频 → 上传封面，
> 但 `add/v3` 被 B 站以 **61001「需要绑定手机号」** 拒绝（`/en/` 与国内模式完全一样），
> 页面会按 `archive/pre` 的 `identify_check` 显示拦截提示（英文模式下提示也是英文）：
>
> | 国内版（中文提示） | 海外版（英文提示 + 英文本地化分区） |
> | --- | --- |
> | ![国内拦截](screenshots/real-gate-zh.png) | ![海外拦截](screenshots/real-gate-en.png) |
>
> 完整对比见工作区根目录 `BILI_CHECK_REPORT.md`。

## 快速开始

```bash
cd bili-uploader

# 1) 直接启动（默认 http://127.0.0.1:8765，自动打开浏览器）
python app.py

# 2) 指定登录凭据（biliup login 生成的 cookies.json，或含 SESSDATA / bili_jct 的 JSON）
python app.py --cookies ../biliup/cookies.json

# 3) 演示模式：不访问 B 站、不产生真实投稿，适合先看界面 / 联调
python app.py --mock
```

启动后如果没有可用凭据，页面会自动弹出「登录 bilibili」弹窗，默认**扫码登录**：

- 用哔哩哔哩 App 扫一扫并确认，后端通过 `passport.bilibili.com/x/passport-login/web/qrcode/generate` 与
  `/poll` 轮询，成功后从 `Set-Cookie` 提取 `SESSDATA` / `bili_jct` 等，写入 `session_cookies.json`；
- 也可切到「粘贴 Cookie」：粘贴浏览器开发者工具里 `member.bilibili.com` 请求的 Cookie 请求头、
  `biliup login` 生成的 `cookies.json` 绝对路径，或 `{"SESSDATA":"...","bili_jct":"..."}` JSON。

凭据持久保存，下次启动自动加载；后台每 10 分钟调一次 `nav` 保活并检测失效，页面每 60 秒巡检登录态，
一旦被 B 站作废会自动清除旧凭据并弹出扫码框。

> `--mock` 演示模式**不读取也不校验任何 Cookie**（账号固定为模拟的「示例UP主」）：此时右上角显示
> 「演示模式（不校验登录）」，点它只会弹出提示，不会打开登录弹窗。要切真实账号，去掉 `--mock` 重新启动即可，
> 之前登录保存的 `session_cookies.json` 会被自动加载。

## 支持的内容

界面上把 biliup `Studio` 支持的字段都放上去了：

| 区域 | 字段 |
| --- | --- |
| 上传视频 | 点击「添加视频」弹出 **Windows 原生文件选择框**（可多选作为分 P，逐个填分 P 标题）；服务端直接读取本机路径，不经过浏览器中转 |
| 基本设置 | 标题（80 字）、分区（两级菜单，也支持手动填 `tid`；账号 `type_mode=2` 时自动切换为新版「类型」下拉，来自 `archive/human/type2/list` 并提交 `human_type2`）、标签（回车 / 逗号生成 chips，最多 12 个）、简介（2000 字） |
| 封面 | 上传图片（≤20MB），带 16:9 预览；不上传则交给 B 站自动截帧 |
| 版权与来源 | 自制 / 转载；转载时必填「转载来源」 |
| 更多设置 | 仅自己可见、禁止转载、充电专属、互动视频、精选评论、关闭评论、关闭弹幕、杜比音效、Hi-Res 无损、定时发布（须晚于当前 5 分钟且在 15 天内）、空间动态、活动 ID（`mission_id`） |
| 投稿区与高级设置 | 投稿区语言（国内版 + `en` / `ja` / `zh-Hant` 等 13 种海外前缀）、并发数、分片大小、自定义提交参数（JSON，会合并进 `add/v3` 请求体） |
| 合集与动态视频（新建投稿） | 「加入合集」选合集 / 小节 + 「此稿件不生成更新推送」（`no_disturbance`）+ 「设置为动态视频」（`dynamic_video`）；投稿成功后自动调用合集接口入库 |
| 投稿栏 | 底部「立即投稿」、进度条（阶段 + 百分比 + 文件名）、结果 `aid`/`bvid`、取消 |
| 稿件管理（顶部「稿件管理」） | 列出已投稿件，可按来源「投稿来自 bilibili Global」/「投稿来自哔哩哔哩」筛选、按状态标签筛选、搜索标题、分页；卡片预览封面 / 标题 / 状态 / 时长 / 标签 / 简介 / 播放点赞投币收藏评论 |
| 编辑稿件 | 弹窗预填 `archive/view` 数据：封面（可换）、标题、简介、标签、类型（`human_type2`）、自制 / 转载 + 来源、空间动态、仅自己可见、禁止转载、不生成更新推送、设置为动态视频；提交 `POST /x/vu/web/edit` |
| 已有稿件加入合集 | 弹窗选合集（含集数）、多小节时选小节；先 `episode/verify/batch` 预检，再 `season/section/episodes/add`；已在合集中的稿件会显示 B 站返回原因 |

### 海外投稿区（`/en/` 等）

切换「投稿区语言」后，后端按 B 站 `/en/` 页面的实际行为调整请求（与 biliup 侧的
`crates/biliup/src/uploader/overseas.rs` 是同一套规则）：

- 分区列表改为请求 `GET /x/vupre/web/archive/pre?lang=en`（中文 `ch`、日文 `jp`、其余 `en`）；
- 所有接口追加 `x-bili-locale-json`（`c_locale.language=en`）与
  `x-bili-device-req-json`（`mobi_app=web_i`、`spmid=333.1024`）；
- 投稿 `POST /x/vu/web/add/v3` 追加 `web_location=333.1024`，请求体里补 `csrf`；
- 分区不再必填（`tid` 默认 `0` 即可），但标签至少 1 个（前端会直接拦截提示）。

### 稿件管理 / 编辑 / 加入合集

| 稿件管理（真实账号） | 编辑弹窗 | 加入合集 |
| --- | --- | --- |
| ![稿件管理](screenshots/archive-manage.png) | ![编辑弹窗](screenshots/edit-modal.png) | ![加入合集](screenshots/season-modal.png) |

- 列表请求 `GET /x/web/archives?status=…&pn=…&ps=…&coop=1&interactive=1&client_type=…`：
  `client_type=2` 是「投稿来自 bilibili Global」（稿件字段 `is_from_white_version=true`，由海外投稿区 `/en/`
  的 locale 参数写入），`client_type=1` 是「投稿来自哔哩哔哩」，不传则两者都返回。
- **编辑**：真实 B 站页面对 Global 稿件的「编辑」按钮是置灰的，且 `/en/` 会跳回国内投稿页；
  本工具直接调用 `GET /x/vupre/web/archive/view?topic_grey=1&bvid=…` 取全量稿件数据，再按真实编辑页
  抓包构造的请求体提交 `POST /x/vu/web/edit`（含全部 videos + cid、`new_web_edit=1`、`web_os=1`、
  `human_type2`、`creation_statement` 等；海外 `type_mode=2` 账号不带 `desc_format_id`）。
  已用真实 Global 稿件实测：无改动编辑返回 `code=0`，但稿件会变为「修改内容待审核…」，且连续编辑会触发
  `21540 请求过于频繁`。
- **加入合集**：先 `GET /x2/creative/web/season/section/episode/verify/batch?aids=…` 拿到 `cid` 与是否可加入
  （如已在合集中返回 `20083`），再 `POST /x2/creative/web/season/section/episodes/add`，
  请求体 `{sectionId, episodes:[{title, aid, cid, charging_pay, member_first}]}`；合集列表来自
  `GET /x2/creative/web/seasons?pn=1&ps=50&order=desc&sort=mtime&filter=1`。
- **关于 `no_disturbance` / `dynamic_video`**：编辑弹窗里可以勾选，会随 `/x/vu/web/edit` 一起提交；
  但实测这两个字段对普通已发布 / 非充电稿件**不会持久化**（B 站编辑页本身也把「此稿件不生成更新推送」置灰，
  动态视频需满足充电动态小视频条件）。新建投稿时 `no_disturbance` 会按真实投稿页逻辑随 `add/v3` 提交，
  `dynamic_video=1` 也会一并发送（是否生效由 B 站决定）。

## 工作方式

点击「添加视频」时，浏览器调用 `POST /api/pick-files`，服务端弹出 Windows 原生文件选择框
（多选）；选中后仅把绝对路径注册为 token（`POST /api/local_video`），**不复制文件、不经浏览器中转**。
封面同理（`POST /api/pick-cover` 返回 base64 data URL 供预览）。之后后台线程直接从本机读取文件执行：

```
GET  /preupload?r=probe                并发测速各线路，选延迟最低的一条（失败回退 bldsa）
GET  /preupload?{line}&name&size...    申请上传，拿到 endpoint / upos_uri / auth / chunk_size
POST {upload_url}?uploads&output=json  初始化 UPOS 上传，拿 upload_id
PUT  {upload_url}?uploadId&partNumber… 分片并发 PUT（默认并发 3、分片用服务端返回值）
POST {upload_url}?name&uploadId…       合并分片，返回视频 filename（即 cid 来源）
POST /x/vu/web/cover/up                上传封面（base64 data URI 表单）
POST /x/vu/web/add/v3                  提交稿件（海外模式附加 locale 参数）
POST /x/vu/web/edit                    编辑已有稿件（Global / 国内稿件通用）
GET  /x/web/archives                   稿件管理列表（client_type 区分 Global / 国内来源）
GET  /x/vupre/web/archive/view         稿件详情（编辑弹窗预填）
GET  /x2/creative/web/seasons          合集列表
GET  /x2/creative/web/season/section/episode/verify/batch   预检稿件能否加入合集并取 cid
POST /x2/creative/web/season/section/episodes/add          把稿件加入合集小节（新建投稿成功后也会自动调用）
```

### 接口一览（`app.py`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/status` | 登录状态（`nav`）与账号信息 |
| POST | `/api/login/qrcode` | 申请登录二维码（`url` + `qrcode_key`） |
| GET | `/api/login/qrcode/poll?key=…` | 轮询扫码状态，成功时保存新 Cookie |
| POST | `/api/cookies` | 校验并保存 Cookie（支持 Cookie 头 / JSON / 文件路径） |
| POST | `/api/logout` | 清除凭据 |
| GET | `/api/pre?lang=en` | 代理 `archive/pre`，归一化成 `[{id,name,children:[{id,name,descr}]}]` |
| POST | `/api/upload_video?name=…` | 浏览器上传的原始视频流转存到 `uploads/` |
| POST | `/api/local_video` | 登记本机已存在的视频路径 |
| POST | `/api/submit` | 校验参数并启动投稿任务，返回 `job_id` |
| GET | `/api/job/<id>` | 任务进度：`state/stage/percent/detail/result/error` |
| POST | `/api/job/<id>/cancel` | 请求取消上传 |
| GET | `/api/archives?pn=&ps=&status=&client_type=&keyword=` | 稿件管理列表（归一化卡片数据 + 分页） |
| GET | `/api/archive/view?bvid=` | 稿件详情 + 合集状态（能否加入、cid、已在合集原因） |
| POST | `/api/archive/edit` | 编辑稿件 `{bvid, changes, cover_data?, lang?}`；换封面会先上传再写入 |
| GET | `/api/seasons` | 账号下合集 / 小节列表（含集数） |
| POST | `/api/archive/season` | 把已有稿件加入合集 `{bvid, section_id}` |

## 文件结构

```
bili-uploader/
├── app.py            # HTTP 服务：静态页面 + /api/*，任务与临时文件管理
├── bili.py           # B 站协议客户端（纯标准库）：Cookie/选线/UPOS/封面/add/v3 + 海外约定
├── static/
│   ├── index.html    # 投稿页结构
│   ├── style.css     # B 站创作中心风格样式
│   └── app.js        # 交互逻辑（无框架）
├── test_bili.py      # 13 个测试：纯函数 + 本地假 B 站端到端上传集成测试
├── test_app.py       # 7 个测试：提交参数校验（分区/标签/定时/封面/自定义参数等）
└── screenshots/      # 界面截图
```

## 测试

```bash
# 后端单元测试 + 本地假 B 站集成测试（29 项）
python -m unittest discover -v

# 演示模式起服务后，可用浏览器或 Playwright 走完整 UI 流程
python app.py --mock
```

`test_bili.py` 覆盖：语言归一化、`pre_lang`、国内 / 海外 query 与 `csrf` 注入、
Cookie 三种格式解析、提交 payload 组装、封面 MIME 嗅探；
以及国内投稿全链路（3 分片边界 `[4,4,2]`、选线、封面、`add/v3`）和海外 `en` 投稿全链路。
`test_app.py` 覆盖 `/api/submit` 的参数校验（海外标签必填 / 分区可选、国内分区必填、转载来源、
封面 data URL、定时窗口、自定义 JSON、分 P 默认标题），`clean_edit_changes` 的编辑参数校验与类型转换，
以及列表条目归一化。`test_bili.py` 另外覆盖编辑载荷构造（`build_edit_payload`）、
新建投稿的合集 / 动态视频字段，以及 `--mock` 下的稿件编辑 / 合集流程。

## 限制与注意

- 账号能否投稿以 `archive/pre` 的 `myinfo.identify_check` 为准：`code != 0`（如实测账号的
  `code=2`：需绑定手机号）时页面会显示提示并禁用「立即投稿」，此时 `add/v3` 也会返回 `61001`。
  没有手机号的海外注册账号目前无法在 `member.bilibili.com`（含 `/en/`）完成投稿，需先在 B 站账号
  安全中心绑定手机号。
- 已用真实账号验证到 `add/v3` 之前的所有步骤（选线、preupload、UPOS 分片上传、封面上传）；
  实测两个真实账号的 `archive/pre` 都返回 `type_mode=2`，已按前端逻辑适配新版类型
  （`/api/pre?lang=` 会附带 `human_types`，国内必选、海外不要求，提交带 `human_type2`、
  未选旧分区时 `tid=21`、不传 `desc_format_id`）。用已实名认证账号（`identify_check.code=0`）
  打开页面可正常选择类型并点投稿；**最终 `add/v3` 成功返回 `bvid` 的完整链路仍待实测**。
- 协议实现对齐 biliup 的 Web 投稿代码与 `/en/` 页面前端产物，若 B 站接口有变动以实际返回为准
  （错误信息会原样显示在进度框和 toast 中）。
- 仅供本机使用：服务默认只监听 `127.0.0.1`，API 没有鉴权，**不要绑到公网地址**；原生文件选择框在服务端（本机）弹出并读取本机文件，也依赖这一点。
- 原生文件选择框依赖 Windows（`comdlg32`）；非 Windows 环境下 `/api/pick-files` 会返回错误提示。
- 支持扫码登录（推荐）与粘贴 Cookie；`session_cookies.json` 明文保存凭据，请注意保管。
- 每次提交一个稿件（多文件即多 P）；编辑已有稿件、草稿、字幕、合集等不在本 UI 范围内（biliup 仍提供对应 CLI）。
