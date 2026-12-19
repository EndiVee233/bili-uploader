# B 站海外投稿区（/en/）与国内版实测对比报告

- 时间：2026-12-19 19:0x（GMT+8）
- 账号：Firefox 默认配置里已登录的账号 `_Gímǐnì_`（mid `3747599368587553`，Lv2，`mobile_verified=0`、`email_verified=0`，硬币 2）
- 工具：`bili-uploader/bili.py`（Python 实现的 biliup Web 投稿链路）+ 从 Firefox `cookies.sqlite` 读取的 `.bilibili.com` Cookie
- 测试素材：ffmpeg 生成的 4 秒 480×270 测试视频（91,702 字节）+ 640×360 封面 JPG

## 一、实测过程与结果

| 步骤 | 请求 | 结果 |
| --- | --- | --- |
| 1. 登录态 | `GET api.bilibili.com/x/web-interface/nav` | ✅ `isLogin=true`，Lv2，`mobile_verified=0`、`email_verified=0` |
| 2. 预处理（无 lang） | `GET member.bilibili.com/x/vupre/web/archive/pre` | ✅ 200，`type_mode=2`，20 个一级分区，中文名 |
| 2. 预处理（国内） | 同上 `?lang=ch` + locale 参数 | ✅ 同无 lang，中文名 |
| 2. 预处理（海外） | 同上 `?lang=en` + locale 参数 | ✅ 200，分区名/描述变为英文（`Lifestyle` / `Gaming` / `Funny` …），**id 与层级完全一致**；`identify_check.msg` 也变为英文 |
| 2. 预处理（日本） | 同上 `?lang=jp` + locale 参数 | ✅ 200，分区名与 `identify_check.msg` 变为日文 |
| 3. 选线 | `GET /preupload?r=probe` + 各线路测速 | ✅ 选中最快线路：首次 `probe_version=20250923&upcdn=bda2&zone=cs`，另一次 `upcdn=tx` |
| 4. 申请上传 | `GET /preupload?r=upos&profile=ugcupos/bup&size=91702...` | ✅ `OK=1`，`chunk_size=10485760`，`endpoint=//upos-cs-upcdntx.bilivideo.com`，候选线路 tx/bda2/bldsa/esheep，`upos_uri=upos://ugcever/n261219tx3vrgzjw1jnbos2zcmj6mxmc.mp4` |
| 5. UPOS 上传 | `?uploads` → `PUT` 分片 → 合并（POST parts） | ✅ 视频对象上传成功，`filename=n261219a22s28z1hjrndme13xxghvbru` |
| 6. 上传封面（en 模式） | `POST /x/vu/web/cover/up` + locale 参数 | ✅ 返回 `https://archive.biliimg.com/bfs/archive/88d0ab6cbd679692558074d088ecad76a88d5b0c.jpg` |
| 7. 投稿（海外 en，`tid=0`，仅自己可见） | `POST /x/vu/web/add/v3?web_location=333.1024&x-bili-locale-json=...&x-bili-device-req-json=...&t=...&csrf=...` | ❌ `code=61001`，`message=根据国家实名制认证的相关要求，您需要绑定手机号，才能继续进行操作。` |
| 7. 投稿（海外 en，`tid=21`） | 同上 | ❌ `code=61001`，同一中文提示 |
| 7. 投稿（国内，无 locale 参数，`tid=171`） | `POST /x/vu/web/add/v3?t=...&csrf=...` | ❌ `code=61001`，同一提示 |

结论：**没有产生任何稿件 / bvid**。只有第 5 步的 91KB 视频对象与第 6 步的封面图留在 UPOS/BFS 上（未被任何稿件引用，属于孤立对象）。  
账号 `archive/pre` 中 `myinfo.identify_check = {code: 2, msg: ...}`；`/en/` 前端与国内版是同一份 `videoup` 代码，
同样会因 `identify_check.code != 0` 把「立即投稿」置灰并提示「您尚未完成实名认证，无法使用投稿!」（英文界面下这条前端文案是英文）。
即：**`/en/` 页面本身也不会放行这个未绑手机号的账号。**

## 二、海外版 vs 国内版：实际差异清单

| 维度 | 国内版 `/platform/...` | 海外 `/en/platform/...` | 备注 / 依据 |
| --- | --- | --- | --- |
| 页面与资源 | 同一份 HTML / `videoup` 微应用 | 完全相同 | 两 URL 返回 8239 字节相同 HTML |
| 后端接口 | `member.bilibili.com/x/vu/web/add/v3` 等 | 完全相同 | `/en/` 只改前端请求参数 |
| 请求附加参数 | `t`、`csrf` | 额外带 `web_location=333.1024`、`x-bili-locale-json`、`x-bili-device-req-json`（`mobi_app=web_i`、`spmid=333.1024`）；POST 体里也补 `csrf` | 实测 + 前端代码 |
| `archive/pre` | 无 `lang` 或 `lang=ch` | `lang=en`（日文 `jp`，其余 `en`）+ locale 参数 | 实测 |
| 分区数据 | 中文：生活 / 游戏 / 娱乐 … 搞笑(id=138) | **同一批 id、同一棵树**，仅 `name`/`description` 本地化：Lifestyle / Gaming / Entertainment … Funny(id=138)；日文模式为日文 | 实测，20 个一级分区一一对应 |
| 账号限制提示 | 中文：`根据国家实名制认证的相关要求，您需要绑定手机号…` | `identify_check.msg` 随 `lang` 本地化：`According to national real-name authentication requirements, you must bind a mobile number to proceed.` | 实测，`/en/` 下 `archive/pre?lang=en` 返回英文 |
| 提交接口错误信息 | 中文 | **仍是中文**（`add/v3` 返回的 61001 提示未跟随 locale） | 实测 |
| 分区 / 标签校验（前端） | 需要选分区；标签必填条件：`tag_gray != 1` | 不要求分区（`tid=0` 可过前端校验）；标签必填条件：`isOverseas || tag_gray != 1` | 前端代码；本账号 `tag_gray=0`，两种模式下标签都必填，分区仅国内必填 |
| 选填功能 | 充电、联合投稿、AI 标签、部分封面/播放器等 | 海外模式隐藏上述入口（`isOverseas` 分支） | 前端代码 |
| 账号级门槛（能否投稿） | `identify_check.code != 0` → 前端禁用 + `add/v3` 返回 61001 | **完全相同**：同一份 `myinfo.identify_check`，`add/v3` 同样 61001 | 实测两种模式都失败 |
| 定时发布窗口 | `myinfo.deftime_msg`：距当前 **≥5 分钟且 ≤15 天**（`deftime` / `deftime_end` 给出绝对边界；前端初始默认 4h 会被服务端值覆盖） | 相同（`deftime_msg` 在 `lang=en` 下也没翻译，仍是中文） | 实测；biliup 里的「≥4 小时」与本账号实际规则不一致 |
| 分区模式 | 本账号 `type_mode=2`：前端隐藏旧两级分区，未选时 `tid` 提交 21、不传 `desc_format_id`，改从 `/x/vupre/web/archive/human/type2/list` 取 30 个新类型并提交 `human_type2` | 相同（`type_mode=2` 与语言无关） | 实测 `archive/pre` + 前端代码；具体 `human_type2` 提交尚未实测到 |

## 三、对投稿器的改动

- `/api/pre` 现在会解析 `archive/pre` 的账号级信息（`identify_check`、`type_mode`、`deftime` 等）返回给前端；
- 当 `identify_check.code != 0` 时，侧栏显示限制提示并禁用「立即投稿」（与 B 站页一致；切到 `en` 时提示随接口变为英文）；
- 定时发布校验按实测窗口改为「≥ 5 分钟且 ≤ 15 天」（前端 + 后端 + 单测同步更新）；
- 测试增至 21 项全部通过；真实账号 UI 截图见 `bili-uploader/screenshots/real-gate-zh.png` / `real-gate-en.png`。

## 四、要真正完成一次投稿还需要什么

1. 在 B 站账号安全中心给该账号**绑定手机号**（`identify_check.code` 变 0 后即可提交）；
2. `type_mode=2` 已适配：`/api/pre` 附带 `/x/vupre/web/archive/human/type2/list` 的 30 个类型（随 `lang` 本地化），
   国内版显示必选的「类型」下拉并写入 `human_type2`（未选旧分区时 `tid=21`、不传 `desc_format_id`），
   海外版不要求选择（默认 `human_type2=-1`）；
3. 之后可用 `python bili-uploader/app.py`（或带 `--cookies <cookies.json>`）在页面里直接实测；
   本次已验证到 `add/v3` 之前的全部真实链路（选线、preupload、UPOS 分片、封面），
   并另用已实名认证账号（`identify_check.code=0`）验证页面可正常进入投稿状态、选择新版类型。
   > 说明：2026-12-19 19:1x 复测时，真实模式下自动加载了页面里登录保存的已实名账号
   > （`EndiVee233`，Lv3，`mobile_verified=1`，`identify_check.msg="已实名认证"`），
   > 该账号下「当前账号无法投稿」拦截条不出现、投稿按钮可用，最终提交留给页面实测。

## 五、后续：稿件管理 / 编辑 / 合集（2026-12-19 晚补充）

- 视频管理页的「投稿来自 bilibili Global / 投稿来自哔哩哔哩」来自 `GET /x/web/archives` 的 `client_type`
  （2 = bilibili Global，1 = 哔哩哔哩，不传返回全部）；对应稿件字段 `is_from_white_version=true`（海外 `/en/` 模式下提交的稿件）。
- 实测该稿件（aid 117812764870506 / BV1QPULzvEMk，2 个分 P）在国内管理页「编辑」按钮置灰；但直接打开
  `/platform/upload/video/frame?type=edit&bvid=…` 可加载编辑表单。按真实编辑页捕获的请求体（含 videos/cid、
  `new_web_edit:1`、`web_os:1`、不带 `desc_format_id`）调用 `POST /x/vu/web/edit`，**无改动编辑返回 code 0**，
  稿件变为「修改内容待审核…」（state -6），几分钟后回到「稿件仅自己可见」（-50）。
- 连续快速编辑会返回 `21540 请求过于频繁，请稍后再试`。
- 在编辑请求体里额外带 `no_disturbance:1` / `dynamic_video:1`，接口返回 code 0，但 `archive/view` 中两字段仍为 0，
  **未被持久化**（B 站编辑页也把「此稿件不生成更新推送」置灰）；这两项只在新建投稿的 `add/v3`（`no_disturbance`）
  或满足充电动态小视频条件时生效。
- 合集：`X2/creative/web/seasons` 返回 26 个合集（Frosted、JudeLow、HeartlessHorizon 等）；
  `season/section/episode/verify/batch?aids=…` 对新稿件返回 code 0 与 `cid=44587418791`（已入合集的老稿件返回 20083）。
  加入合集用 `season/section/episodes/add`，请求体 `{sectionId, episodes:[{title,aid,cid,charging_pay,member_first}]}`。
- 本工具已加入：顶部「稿件管理」列表（来源筛选/状态/搜索/分页/预览）、编辑弹窗、加入合集弹窗，
  投稿页新增「合集与动态视频」卡片；真实账号页面已只读验证列表、编辑预填、合集下拉（未替用户点击最终提交）。
