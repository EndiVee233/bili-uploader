# biliup 适配 B 站英文 / 海外投稿区（`/en/platform/upload/video/frame`）

## 1. 这个「新投稿界面」到底是什么

- `https://member.bilibili.com/en/platform/upload/video/frame` 与
  `https://member.bilibili.com/platform/upload/video/frame` 返回**同一份 HTML**（8239 字节，完全相同），
  登录态检查都会跳 `passport.bilibili.com`，未登录返回也是同一套登录页。
- 真正的投稿应用是外层页面加载的 `videoup` 微应用（`https://member.bilibili.com/york/videoup/?new`，
  国内路径 / `en` 路径拿到的是同一份 `videoup` 资源）。
- 区别在 `videoup` 前端里的 `isOverseasByPath`：只要 URL 路径首段是以下语言之一就判定为 **overseas**：
  `en`、`th`、`vi`、`id`、`ja`、`zh-Hant`、`zh-Hans`、`ar`、`pt`、`es`、`tr`、`ru`、`ms`。
  所以 `/en/...` 就是 B 站主站体系下的「海外模式」投稿页，**不是** `bilibili.tv` 那套独立国际站接口。

## 2. 前端在 overseas 模式下做了什么（从 `videoup` 打包产物核对）

请求层（`videoup` 的 axios 实例拦截器）：

- 所有请求追加查询参数：
  - `x-bili-locale-json`：`{"c_locale":{"language":"en"},"always_translate":true}`（非 `zh-Hans` 时 true）
  - `x-bili-device-req-json`：`{"platform":"web","device":"pc","mobi_app":"web_i","spmid":"333.1024"}`
    （海外页 `mobi_app` 是 `web_i`，国内是 `web_cn`）
  - `t=<毫秒时间戳>`
- 所有 POST：请求体里也补一份 `csrf`（同时 query 带 `csrf`）。
- 投稿预处理：`GET /x/vupre/web/archive/pre?lang=en`（中文 `ch`、日文 `jp`、其余 `en`）。
- Web 投稿：`POST //member.bilibili.com/x/vu/web/add/v3?web_location=333.1024&...`
- 封面：`POST /x/vu/web/cover/up`；编辑：`POST /x/vu/web/edit`。
- 上传申请（`preupload`）走的是未加拦截器的原生 axios，**不带** locale 参数；
  请求参数为 `name / r=upos / profile=<服务端 /x/vupre/web/profile?scene=transAndConv 返回的 profile.upload> / ssl=0 / version=2.14.0.0 / build=2140000 / size / webVersion=2.14.0`。

表单校验（overseas 分支）：

- **不要求选择分区**（`tid` 校验只在 `!isOverseas` 时执行；新建稿件 `tid` 初始值是 `0`）。
- **标签必填**（`k1(isOverseas, tag_gray) = isOverseas || tag_gray !== 1`）。
- 部分国内功能在海外模式下隐藏（充电、联合投稿、AI 标签/活动标签、部分封面/播放器设置等）。

## 3. biliup 侧改动

新增 `crates/biliup/src/uploader/overseas.rs`，集中海外投稿区的参数约定，并接入投稿链路：

| 位置 | 改动 |
| --- | --- |
| `uploader/overseas.rs` | `normalize_lang` / `pre_lang` / `locale_json` / `device_req_json` / `submit_query` / `edit_query` / `cover_query` / `web_body` + 单元测试 |
| `uploader/bilibili.rs` `Studio` | 新增 `lang: Option<String>`（`--lang`，YAML 里 `lang: en`），序列化时跳过、不进入投稿 JSON；新增 `Studio::overseas_lang()` / `apply_overseas_defaults()` |
| `BiliBili::submit_by_web` | 海外模式带 `web_location` + locale 参数，请求体补 `csrf`；国内模式参数与原来完全一致 |
| `BiliBili::edit_by_web` / `send_web_edit` | 海外模式带 locale 参数、请求体补 `csrf` |
| `BiliBili::cover_up_for` | 海外模式带 locale 参数 + `t` + `csrf`；`cover_up` 保持原行为 |
| `BiliBili::archive_pre_for` | 海外模式请求 `archive/pre?lang=en&x-bili-locale-json=...&x-bili-device-req-json=...&t=...` |
| CLI `biliup upload` | 指定 `--lang en` 时默认 `submit` 切到 `web`（原本默认 `app`），`tid` 的 CLI 默认值 `171` 归零为 `0`（仍可用 `--tid` 显式覆盖） |
| 配置文件 | 每个 streamer 可写 `lang: en`，未指定 `--submit` 时同样默认走 Web |
| 服务端 `/bili/archive/pre` | 支持可选 `?lang=en` 查询海外投稿区的预处理数据 |

## 4. 用法

```bash
# 命令行：英文投稿区（不传 --tid 时默认 tid=0，不提交国内分区）
biliup --user-cookie cookies.json upload --lang en \
  --title "My video" --tag "life,daily" --desc "hello" video.mp4

# 指定分区/标签等照旧；仍然可以显式选接口
biliup upload --lang en --submit web --tid 0 --tag "a,b" video.mp4
```

```yaml
# config.yaml（biliup upload -c config.yaml）
streamers:
  "*.mp4":
    lang: en
    title: "My video"
    tid: 0
    tag: "life,daily"
    cover: cover.jpg
```

说明：`lang` 接受 `en`、`en-US`、`ja` 等海外前缀；`zh` / `zh-CN` / `ch` / `cn` 等国内写法会被视为国内版。

## 5. 尚未覆盖 / 未验证

- 没有海外账号做端到端实测；以上请求格式完全对齐当前 `/en/` 页面前端产物，
  但服务端对海外账号的实际校验（尤其是 `tid=0` 是否可省略/必须、`desc_format_id`、
  `profile` 是否必须用 `ugcfx/bup`）需要真实账号抓包确认。
- `preupload` 仍使用 biliup 原有的 `r=upos&profile=ugcupos/bup`（不传视频元数据），
  没有改成投稿页的 `ugcfx/bup` + metadata 流程；如果海外账号在直传线路或 profile 上有限制，需要再补。
- WebUI 的上传模板（`uploadstreamers` 表 / `UploadStreamer`）还没有 `lang` 列，
  目前只在 CLI 与 YAML 配置路径生效；WebUI 的 `/bili/archive/pre?lang=en` 已可用。
- 编辑已有稿件（`edit_archive` / `biliup edit`）未带海外参数，只覆盖 `edit_by_web(Studio)`。
