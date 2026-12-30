# 命令与状态速查

在安装的 Skill 目录中调用 `python3 -B scripts/motion.py --home "项目绝对路径" 子命令`。Windows 可用 `py -3 -B scripts/motion.py`。下方省略前缀，数字、路径、日期、估价均为示例。编号从本次 JSON 输出读取，不复用示例。`--help` 查看完整参数。输入文件用本地绝对路径，返回相对路径均从项目根目录解析。命令行参数用安全的参数数组传入，用户文本、平台字段和文件名不要拼成 Shell 代码。

## 账号与素材

```text
doctor
init
list accounts
account --name "花店小乔" --role "花店店主" --traits "42岁，短卷发，圆脸" --image "人物.jpg" --authorized
source "https://example.org/example" --note "侧并步，待导入视频"
list sources
starters
motion "本人录制.mp4" --label "侧并步，手臂外展" --start 2 --seconds 10 --authorized
list motions
manage pause account 1
manage resume account 1
manage revoke motion 1
```

`account`、`motion`、`stage` 需要确认相应使用权才传 `--authorized`，有限期加 `--until YYYY-MM-DD`。支持 JPG、PNG、WebP，动作和原片支持 MP4、MOV、AVI。`source` 登记 HTTPS 分享页并丢弃查询串，遇到依赖参数的链接先取得公开作品固定链接。动作有来源记录时加 `--source 编号`。相同动作内容和选段重复导入会返回旧记录。撤回授权可指定 `account`、`motion` 或 `job`，不删除文件，也不意味着能撤销已上传内容；提醒用户暂停使用已导出的关联作品。

`starters` 可按需在项目 `guides` 中绘制侧并步摆臂、原地踏步举手、交叉点步三段原创静音动作草图。优先让用户照着自录，或在用户要求测试骨架兼容性时，选定一段再用 `motion` 导入。不得把草图的成功导出当作真实动作迁移已通过。

## 排产和制图

```text
list jobs --account 1
plan --account 1 --count 1 --mode select
show 1
stage 1 --image "雨后门廊.jpg" --scene "雨后门廊，橄榄绿围裙" --authorized
choose 1 --sha 当前候选图的image_sha
```

`plan` 不带参数时按本地日期对所有启用账号排产，每号一条。可加 `--day YYYY-MM-DD`、`--motion 2`、`--count 3`。数量是当天每个账号的目标总数，重复规划不会再生成已有序号。`--mode auto` 是默认，`select` 要求选图确认。已有任务保持原来的方式和动作。未提交任务如需更换动作，先取消未用预留，再明确调用 redo，旧任务将标记为 superseded。

`show` 查人物参考图 `profile.ref`、动作拼图 `motion.preview`、工作目录 `job.folder`、版本和事件。`stage` 将规范化后的 `image.jpg` 和 `motion.mp4` 放在该目录。未提交时可重做 stage，原报价随之失效。非竖屏素材等比留边，需满屏时重新构图。`selecting` 需要先展示底图再执行 choose，自动模式到 `ready` 直接进入下步。

## 原片入口，二选一

网页或外部原片用 `manual 1 --file "网页原片.mp4" --authorized`。这不会请求云端。先确认对应作品选图已完成。

API 路线先按 [配置说明](providers.md) 设置，涉及真实上传和扣费的命令必须先获授权。下面的金额仅演示参数格式。

```text
quote 1 2 --provider wan --currency CNY --cost 6.00 6.00
submit 报价号 --currency CNY --cap 12 --limit 1 --approve
status 报价号
poll 1 --wait 600
settle 1 --currency CNY --cost 6
cancel 报价号
```

- `quote` 接受多个已就绪的作品编号，一次一种渠道 `wan`、`v9` 或 `kling`。核对当天费率，按计划秒数给每条总估价。相同金额可以只填一个。单位用 `CNY` 元或 `RH` 平台点，均最多两位小数。展示所有选中项及拟上传文件。缺少真实价格时停在核价前。
- `submit` 只在用户授权范围内运行。`--cap` 是本报价总上限，脚本可拦住超过上限的预估，无法替代平台扣费上限。默认先提交一条。逐条运行时继续用同一报价号、单位和上限，提交后查原号。每次只领取尚未创建的预留行。有一项不明先核对。`status` 返回 `estimate` 和 `actual` 为单位的百分之一，`null` 表示未对账。
- `poll` 不带等待时查询一次。`running` 继续查原号，`download` 只恢复同一原片。`unknown` 和重启遗留的 `submitting` 先核平台记录，确认是原任务后用 `resolve 1 --remote 原任务号 --confirmed` 恢复查询。仅取得明确未创建的证据后，才用 `resolve 1 --not-created --confirmed`，不会自动重做。已知原号且下载地址过期，可从原平台手工保存同一结果，用 `manual 1 --file "恢复.mp4" --remote 原任务号 --authorized` 导入。
- `cancel` 只撤销剩余预留行，不能撤销在途任务。`settle` 只按实际账单登记，单位同报价。平台已完成但用户不满意依然可能计费。原始结果地址、凭据及回执不要发到聊天。

## 后期、验收、返工

```text
finish 1 --title "花店门口的两步舞" --body "收步时刚好停在花桶旁边。" --tags "#花店日常 #侧并步" --at 4.2
show 1
review 1 --version 1 --verdict approved --note "客户看完确认"
```

`raw` 表示已有原片。`show` 的 raw 事件给出原片拼图。检查后选择封面时间点。默认 `--profile 2k --effects natural`，可选 `1080p` 和 `none`。成片静音，30 fps，等比缩放，默认轻度调色、锐化和暗角。封面 1080×1920。输出目录含 `video.mp4`、`cover.jpg`、`copy.txt`。`review` 只能确认当前版本。通过后另存 `manifest.json` 和文件副本至 `deliveries`。已交付的旧版不自动删除，告知用户采用哪一版。

客户拒绝时执行 `review 1 --version 1 --verdict rejected --note "第4秒手部变形"`，拒绝本身不触发重做。只有客户提出返工才执行对应步骤。

| 修改 | 做法 |
|---|---|
| 文案、封面或调色 | 只换封面用 `finish 1 --at 3.5`，只改正文用 `finish 1 --body "新正文"`。保留其余参数和视频字节，生成新待审版本。调色改变会重新编码 |
| 仅重新生成或同图同动作换模型 | `redo 1 --change generation --reason "确认重做"`，复用底图和选段 |
| 换场景 | `redo 1 --change scene --reason "改为花店室内"`，新编号重新 stage |
| 换动作 | `redo 1 --change motion --motion 2 --reason "改成摆臂"`，按新动作重做底图。不指定编号则自动选择另一动作 |

所有 redo 保留旧任务，产生新编号。付费前仍需独立核价，选图模式在更换底图后重新确认。
