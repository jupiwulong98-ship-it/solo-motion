# 单人动作短片 · Solo Motion

让 Codex 管理固定人物账号。每个账号保留一张基准人物图，逐条设计不同场景，匹配动作，输出静音竖屏视频、封面和发布文案。审核通过后才打包，不操作平台发布。

## 安装

复制下面这段话给 Codex。安装目录是本仓库中的 [skills/solo-motion](skills/solo-motion)，请安装整个目录。

```text
请使用 $skill-installer 安装 https://github.com/jupiwulong98-ship-it/solo-motion/tree/main/skills/solo-motion 。保留脚本、参考文档和 agents 目录。已存在同名技能就先告诉我，不覆盖。
```

安装后在新对话调用 `$solo-motion`。如果暂时没发现技能，重启 Codex。首次推荐先做离线演练。

```text
$solo-motion 检查这台电脑，指导我配置缺少的组件，初始化工作目录，运行一次离线演练。这次不上传素材、不调用付费服务。
```

也可以[下载仓库 ZIP](https://github.com/jupiwulong98-ship-it/solo-motion/archive/refs/heads/main.zip)，解压后让 Codex 把 `skills/solo-motion` 文件夹完整复制到用户的 Codex 技能目录。默认是 `~/.codex/skills/solo-motion`，如已设置 `CODEX_HOME` 则使用其下的 `skills/solo-motion`。检查该目录下能直接看到 `SKILL.md`。

## 日常对话示例

| 想做什么 | 发给 Codex |
|---|---|
| 建立账号 | 给花店店主小乔建档。用内置生图做一位原创成年人物，我选定后记住她的长相和职业。 |
| 加入动作 | 这段是我的自录动作，允许用于制作和上传。把第 2～12 秒存为侧并步，给我看动作拼图。 |
| 暂停选图 | 给小乔准备今天的短片。先让我看底图和费用，暂不提交。 |
| 网页试片 | 我已用网页生成了这条原片。导入对应制作单，选清晰的封面，输出静音成片和文案，等我审核。 |
| 按日制作 | 给所有启用账号各做今天的一条，场景不重复。先给总报价，按我确认的预算执行。 |
| 返工 | 只把第 3 条的封面改为 4.2 秒那一帧，保留视频、文案和调色。 |

## 先准备什么

- 需要 Python 3.10+、FFmpeg 和 FFprobe，Python 端仅使用标准库。参见[环境检查](skills/solo-motion/references/setup.md)。
- 人物与场景由 Codex 调用可用的 ChatGPT 生图能力，也可导入现成人物图。动作使用获授权的本地视频。分享链接可以登记，文字转写不能替代原视频。
- 运行 `starters` 可在本地绘制三段静音动作草图，供排练、照着自录或单独试验。它们不自动进入真实制作，也不保证每个模型能识别骨架。
- 网页制作可手动导入结果。自动化提供 RunningHub V9、RunningHub 可灵 3.0 Pro、百炼万相 2.2 专业版三个适配器。按已有权限选择。V9 需要先查询公开给账号的实际节点并映射。详见[渠道接入](skills/solo-motion/references/providers.md)。
- 费用由所选平台收取。脚本按提供的价格估算并限制本批预留，平台实际账单另行核对。只有在已授权的素材和金额范围内才提交。不要把密钥或原始凭据粘贴到对话或仓库。
- 数据默认保存在用户主目录的 `SoloMotion`，可另指定独立目录。成片按账号、日期和版本保存在 `deliveries`。默认 1440×2560、30 fps、无音轨，普通缩放不会恢复模型没生成的细节。

## 验证范围

`demo` 使用临时测试图案，从建档、准备、选图、导入原片到验收和打包，演练后自动清理。仓库测试还覆盖模拟云端响应、重复提交拦截、费用、下载恢复、撤权和返工。未进行真实付费模型效果对比，平台接口、调用权益及 Windows 客户机兼容性以现场结果为准。多账号排产按用户指令执行，不安装后台定时任务。

```sh
python3 -B skills/solo-motion/scripts/motion.py doctor
python3 -B skills/solo-motion/scripts/motion.py demo
python3 -B -m unittest discover -s tests -v
```

可查阅 [Skill 入口](skills/solo-motion/SKILL.md) 和 [完整命令](skills/solo-motion/references/commands.md)。
