# 成片和字幕能否从归档取回

用于用户明确选定的非敏感本地样本。先用 `./pos --read-only assets --query media.readback` 检索，已有对应版本时直接复核。只有用户授权制作或传输时才操作相应项目。POS 适配器只读取给定文件和本地索引，不发起渲染、传输、设备登录、采集或发布。

## 按登记键找回两个上传编号

如果登记后没有收到回复，或原工作目录不可用，先在同一索引或[已核对的本机恢复副本](LOCAL_RECOVERY.md)里用原键查询。

```sh
python3 integrations/media_archive.py status --key media-001
```

* registration 是原登记结果，取 asset 作为下文 REF。receipt 是原本地登记回执。reports 给出每个文件当时的名称、尝试编号 attempt、长度和摘要。相同成片可以对应多次归档，不能用文件名或最近一次登记替代。
* 查询只读本地索引，核对请求摘要、登记结果、回执、两个资产版本及对应报告。bytes_match 为 null，表示本次未读文件。旧报告的 contents_verified 仅描述当时的核对。当前存储状态、设备和授权需另查。
* 如已有取回授权，使用原项目的 [drive_download.py](https://github.com/lse872317312010/android-pocket-nas/blob/7b1ada069d4e4e50f0330de957f22634dc8b3cc4/scripts/drive_download.py)，按两个原编号从受信任的只读视图取回到同一个新目录。保持原名，分别确认取回成功后再复核。编号本身不授予读取权限。不要公开报告或尝试编号。
* 查不到时先确认索引位置、快照时间和登记键。上传和 POS 登记分属不同环节。尚未登记时只能按原上传记录向 Pocket NAS 核对。不要据此重复上传、启动设备或替换原文件。

## 复核已有副本

使用固定的 media.readback 引用 REF。RESTORED 是已取回的目录，含 episode.mp4 和 episode.srt。无需原工作区、rclone、显卡或重新制作。

```sh
./pos --read-only trace "$REF"
python3 integrations/media_archive.py review "$REF" --restored "$RESTORED"
```

bytes_match 表示本次两个文件的长度与全量 SHA-256 都符合登记版本和原回读报告。declared 是登记时给出的分镜声明。复核不会重新解码、联系设备或识别视频内容。device_verified 为 false。需要确认设备上当前仍存在正确的副本时，另在已授权的项目环境执行原生回读。

## 首次登记

1. 在独立的 [Local Motion Comic](https://github.com/lse872317312010/local-motion-comic/tree/060a05a90265f9cd0deb8f0ecf0e2b0650c64042) 项目中使用新的输出目录。由项目完成解码与质量验收。TIMELINE 是对应的 timeline.json，ORIGINAL 包含导出的成片和字幕。
2. 按 [Pocket NAS](https://github.com/lse872317312010/android-pocket-nas/tree/7b1ada069d4e4e50f0330de957f22634dc8b3cc4) 的权限与操作规则逐项归档并保留尝试编号。若提交后超时，结果待核对。先用原文件、原位置和同一编号执行 drive_upload.py 的 `--check-attempt`。确认前不要重复上传。编号只用于定位，不能授予访问权。
3. 对每个原件按原编号执行 drive_verify.py。将原生 JSON 分别存为 REPORTS 下的 episode.mp4.verify.json 和 episode.srt.verify.json。用 drive_download.py 取回两件文件到新的空目录 RESTORED。不同内容同名时原生工具可保留带编号的副本，本版适配器仅接受原名一致的成对文件。遇到冲突应先辨认版本，不覆盖已有文件。
4. 使用持有人控制的本地普通文件和目录。分镜限 2 MB，单份报告限 8 KiB。按块读取媒体，默认读预算 60 秒，可在子命令前设 `--timeout 1..300`。预算在读取间检查，阻塞的系统调用可能耗时更长。

```sh
python3 integrations/media_archive.py register --timeline "$TIMELINE" \
    --original "$ORIGINAL" --restored "$RESTORED" --reports "$REPORTS" --key media-001
```

输出含 export、asset 和 receipt。以 asset 作为 REF，用 `./pos --read-only receipt "$RID"` 查 receipt 对应记录。相同输入与同一键返回原结果。另一次归档使用新键。原件摘要及分镜不变时复用原 export，新回读证据单独保存。

* 索引只留分镜摘要、声明的画幅与帧率、每镜头运动类型与帧数、固定文件名、长度、摘要、尝试编号和局部核对结果。尝试编号属于本地索引，不写入公开记录。绝不解析分镜引用的素材路径。
* 两个固定提交标识适配的格式。未签名报告无法认证执行来源。复制一对文件和编写匹配的报告也能满足字节核对，所以记录是本地候选，核验回执待专业确认。这里不证明分镜与成片内容匹配、实际设备、备份独立性、存储寿命、授权或商业交付。
* 任意一项字节或报告不一致时整组不登记。重复尝试编号、缺件、同一原件冒充两份、重复 JSON 字段和非预期字段均拒绝。旧证据保留。

## 真实工具的离线回归

在 Linux 上显式提供上述两个版本的 Git 对象、rclone、FFmpeg 和 ffprobe，以及装有 POS 依赖、NumPy、PyAV、Pillow 和可用 libx264 编码器的 Python 环境。测试只用临时目录、合成色块、测试音与本地存储，不读取已有 rclone 配置。

```sh
MOTION_ROOT="$STUDIO" POCKET_NAS_ROOT="$NAS" python3 -m unittest ecosystem.tests.test_media_native -v
```

测试还会把索引快照恢复到新的暂停目录，按原登记键找回两个尝试编号，取回到另一个空目录并核对。未提供项目时该项跳过。常规跨平台套件单独检查本地文件对账、事务和版本语义。另见[回环断线和回执丢失记录](ACCEPTANCE.md#成片取回断线与本地登记回复丢失)。
