# 在新电脑上开始

先说清要改哪些设置。优先复用已有依赖，只有获得授权才安装或更改系统。脚本不依赖 pip 包，FFmpeg 负责本地处理，动作生成可使用云端，无需预先租用 GPU。

1. **检查 Python。** Windows 用 `py -3 --version` 或 `python --version`，macOS 用 `python3 --version`。需要 3.10 以上。缺失时引导操作者使用 [Python 官方下载](https://www.python.org/downloads/)。
2. **检查媒体工具。** 运行 `ffmpeg -version`、`ffprobe -version`。从 [FFmpeg 下载页](https://ffmpeg.org/download.html) 选择本机版本。Windows 将同时含 ffmpeg.exe 与 ffprobe.exe 的 bin 目录加入用户 PATH。macOS 已有 Homebrew 时可使用 `brew install ffmpeg`。完全重启 Codex 后复查 `doctor`。缺编码器时换有 libx264、MJPEG 的完整构建。
3. **离线演练。** 运行 `demo`。期望 `demo=passed`、`cloud_calls=0`、`audio=false`、成品尺寸 1440×2560、交付清单包含四个文件。合成测试输出自动清理。出现目录错误时先检查当前用户的临时目录、写权限和剩余空间。
4. **选择数据位置。** 项目应在可写本地磁盘。项目内 `motion.sqlite` 记录日程、授权、任务和版本，`assets` 是按内容保存的原始文件副本，`moves` 和 `jobs` 是预览与工作文件，`deliveries` 是通过审核的版本。用户可将本次资料放进 `inbox`。停止所有任务后整体备份或迁移目录。更新 Skill 不移动项目。
5. **选一条路线。** 打开 [渠道配置](providers.md)。优先已有服务。没有权限时，可以先用平台网页生成，保留原片并注明来源。没有可上传素材时，先用自录或获得许可的动作文件。若缺底图，可用内置生图。授权、费用未明时仍可离线演练。

## 第一次真实试片

用同一张新底图和一段有授权的约 10 秒静音选段，先测一条。观察脸与衣服、手脚完整、落脚时间、背景和结尾。记录网页或 API、实际参数、原片分辨率、等待时间、账单和用户反馈。若用户要求用同一组素材再测一个渠道，使用 `redo --change generation`，独立报价。单条效果不代表批量产能。输出分辨率放大不代表原始细节增加。
