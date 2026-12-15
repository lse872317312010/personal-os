# 成片和字幕能否从归档取回

用于用户明确选定的非敏感本地样本。先用 `./pos --read-only assets --query media.readback` 检索，已有对应版本时直接复核。只有用户授权制作或传输时才操作相应项目。POS 适配器只读取给定文件和本地索引，不发起渲染、传输、设备登录、采集或发布。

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

查看测试实际状态。未提供项目时该项跳过。常规跨平台套件单独检查本地文件对账、事务和版本语义。
