# bili-uploader

高仿 bilibili 创作中心「视频投稿」页的本地 Web 投稿器，基于 Python 标准库（无第三方依赖）。
界面为极简版：顶栏仅保留账号显示与「视频投稿 / 稿件管理」两个入口，主体是发布视频表单。

支持国内投稿区与英文等海外投稿区（`/en/platform/upload/video/frame`）、多 P 上传、封面、定时发布、
稿件管理 / 编辑 / 加入合集，以及 B 站投稿链路的完整本地实现（选线 → preupload → UPOS 分片上传 → 封面 → add/v3）。

**视频与封面都通过 Windows 原生文件选择框从本机选取**，不经过浏览器中转：点击「添加视频」弹出系统对话框
（可多选作为分 P），服务端直接读取本机绝对路径上传；「添加封面」同理。原生对话框由 `ctypes` 调用
`comdlg32.GetOpenFileNameW` 实现，无需 tkinter / PowerShell。

- 详细使用说明见 [README.md](README.md)
- B 站海外投稿接口逆向与实测记录见 [docs/](docs/)
- 对应的 biliup 海外适配补丁见 [patches/](patches/)（可应用于 biliup 上游仓库）

## 快速开始

```bash
python app.py --mock              # 演示模式（不向 B 站提交）
python app.py                     # 真实模式（页面右上角粘贴 Cookie）
```

打开 `http://127.0.0.1:8765/`，未登录时会自动弹出**扫码登录**二维码：用哔哩哔哩 App 扫一扫并确认即可。
登录凭据会持久保存到 `session_cookies.json`，后台每 10 分钟保活一次；若 Cookie 被 B 站作废，页面会自动检测并弹出扫码框。也可以切到「粘贴 Cookie」手动输入。

> 注意：`session_cookies.json`（如你自己保存）含明文凭据，已在 `.gitignore` 中排除，请勿提交。

我也不知道我为什么要做这个
