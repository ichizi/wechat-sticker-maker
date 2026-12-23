---
name: wechat-sticker-maker
description: 微信表情包制作与网格切图工具。自动将六宫格、九宫格、十二宫格等拼图裁剪并去底，批量导出符合微信表情开放平台规范的全套素材（240x240 表情主图、50x50 聊天页图标、750x400 详情页横幅、赞赏引导/致谢图、meta.txt 与 info.txt）。当用户需要切图制作微信表情包、去除表情底色或生成微信表情上架素材时使用。
license: MIT
compatibility: Requires Python 3.9+ (Pillow, numpy, rembg, onnxruntime). run.sh requires bash (macOS/Linux); Windows users can invoke python3 scripts/make_stickers.py directly.
metadata:
  version: "1.0.0"
  display-name: "微信表情包制作工具"
---

# 微信表情包制作工具 (WeChat Sticker Maker)

本 Skill 旨在帮助用户快速将设计好的网格拼图（如六宫格、九宫格、十二宫格）自动裁剪并生成符合微信表情开放平台规范的素材。

## 核心功能

*   **自动裁剪**：支持 2x3, 3x2, 3x3, 3x4, 4x3 等多种网格布局。
*   **组件归属裁切**：支持 `--smart-crop`，用于处理“看起来是网格、但人物/文字跨过平均格线”的设计排版图，避免串图和切掉头发/身体。
*   **智能去底**：支持一键自动移除背景（需开启 `--remove-bg` 参数）。
    *   *注意*：本 Skill 内置的去底功能基于 `rembg` (U2Net)，对于简单背景效果尚可，但对于复杂边缘（如发丝、半透明区域）处理可能不如 Photoshop 或专业在线修图工具完美。建议优先生成透明背景的原图，或手动精修后再使用本工具切图。
    *   *经验*：如果原图包含彩色文字和装饰，`--remove-bg` 可能会把文字当背景误删；这类图优先试 `--smart-crop`，只在需要“人物无文字横幅素材”时再用 `--remove-bg`。
*   **规范转换**：
    *   **表情主图**：统一调整为 **240x240** 像素 (PNG)。
    *   **聊天页图标**：统一调整为 **50x50** 像素 (PNG)。
*   **含义词生成**：自动生成 `meta.txt` 文件，预留“含义词”填写位置，方便批量管理。
*   **信息模板生成**：自动生成 `info.txt` 文件，包含【表情名称】、【表情介绍】、【一句话简介】的填写模板及字数限制提示。
*   **候选素材生成**：自动生成【头像/封面图候选】(240x240) 和【聊天页图标候选】(50x50)。聊天页图标会裁成头脸/上半身，避免文字和装饰在手机端过小被驳回。
*   **自动命名**：按照微信规范自动编号 (01, 02, ...)。
*   **预览验收**：默认生成 `preview_checkerboard.jpg`，用于肉眼检查透明背景、串图、主体是否被切掉。
*   **详情页横幅生成**：默认生成 `detail_banner.png` 和 `detail_banner.jpg`，规格为 **750x400**、非透明背景；会尽量只保留横幅表情的人物主体，减少文字和装饰；可用 `--banner-items` 指定横幅使用哪些表情。
*   **赞赏素材生成**：默认生成 `appreciation_guide.jpg` (750x560) 和 `appreciation_thanks.jpg` (750x750)，用于赞赏金额页和赞赏后答谢页。

## 使用指南

### 1. 快速开始 (Quick Start)

无需手动安装依赖，直接运行脚本即可。工具会自动在 `<SKILL_DIR>/.venv` 创建虚拟环境并安装所需依赖（`<SKILL_DIR>` 为本 Skill 所在目录）。

> 环境说明：`run.sh` 适用于 macOS / Linux；Windows 环境请按下方「手动安装」方式直接运行 `python3 "<SKILL_DIR>/scripts/make_stickers.py"`。首次安装依赖或使用 `--remove-bg` 下载去底模型时需要联网。

```bash
# 基本用法：自动处理并生成
bash "<SKILL_DIR>/scripts/run.sh" /path/to/your/grid_image.png

# 常用选项：
# - 自动去底 (需要网络下载模型)
bash "<SKILL_DIR>/scripts/run.sh" /path/to/image.png --remove-bg

# - 指定布局 (例如 3x3)
bash "<SKILL_DIR>/scripts/run.sh" /path/to/image.png --layout 3x3

# - 指定输出目录
bash "<SKILL_DIR>/scripts/run.sh" /path/to/image.png --output ./my_stickers

# - 设计排版图/非严格网格：避免平均切图导致串图
bash "<SKILL_DIR>/scripts/run.sh" /path/to/image.png --layout 4x3 --smart-crop --output ./my_stickers

# - 自动写入含义词
bash "<SKILL_DIR>/scripts/run.sh" /path/to/image.png --layout 4x3 --smart-crop --labels "早呀,在干嘛,亲亲,抱抱,偷看,吃饭饭,好耶,委屈屈,哭哭,晚安,收到,爱你"

# - 指定详情页横幅使用第几张表情
bash "<SKILL_DIR>/scripts/run.sh" /path/to/image.png --layout 4x3 --smart-crop --banner-items 1,5,10

# - 指定聊天页图标使用第几张表情，通常选正脸、少文字、少装饰的一张
bash "<SKILL_DIR>/scripts/run.sh" /path/to/image.png --layout 4x3 --smart-crop --chat-icon-item 12

# - 指定赞赏引导图/致谢图使用哪些表情
bash "<SKILL_DIR>/scripts/run.sh" /path/to/image.png --layout 4x3 --smart-crop --appreciation-guide-items 7,11,12 --appreciation-thanks-items 12,11,7

# - 如果要手工设计横幅，可以跳过自动横幅
bash "<SKILL_DIR>/scripts/run.sh" /path/to/image.png --layout 4x3 --smart-crop --no-banner

# - 如果要手工设计赞赏图，可以跳过自动赞赏图
bash "<SKILL_DIR>/scripts/run.sh" /path/to/image.png --layout 4x3 --smart-crop --no-appreciation
```

### 2. (可选) 手动安装 / Windows 用法

如果您希望手动管理环境或在 Windows 下运行：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r "<SKILL_DIR>/requirements.txt"
python3 "<SKILL_DIR>/scripts/make_stickers.py" ...
```

### 3. 输出结果

脚本将在输出目录下生成三个文件夹和更多文件：
*   `main/`: 存放 **表情主图** (240x240)
*   `icon/`: 存放 **表情缩略图标** (50x50, 这里的icon指每张表情的缩略图，非聊天页单一图标)
*   `meta.txt`: **含义词配置表** (格式：`01.png [请输入表情含义]`)
*   `info.txt`: **专辑信息模板** (包含名称、简介模板)
*   `cover_candidate.png`: **封面图候选** (240x240, 取自第1张)
*   `chat_icon_candidate.png`: **聊天页图标候选** (50x50, 默认取最后一张并裁成头脸/上半身)
*   `preview_checkerboard.jpg`: **透明背景预览图**，用于检查串图、切边、残留噪点
*   `detail_banner.png`: **详情页横幅** (750x400, PNG, 非透明背景)
*   `detail_banner.jpg`: **详情页横幅** (750x400, JPG, 非透明背景)
*   `appreciation_guide.jpg`: **赞赏引导图** (750x560, JPG)
*   `appreciation_thanks.jpg`: **赞赏致谢图** (750x750, JPG)

## 处理判断原则

每次处理前先判断源图属于哪类：

1. **严格网格图**：每个表情完整落在等分格内，用默认平均裁切即可。
2. **设计排版图**：看起来是 3x4/4x3，但人物、文字、装饰贴近或跨过格线，必须优先用 `--smart-crop`。
3. **黑底合集图**：不要直接等分缩放成黑底方块。优先生成透明 PNG，并用 `preview_checkerboard.jpg` 检查。
4. **带文字/装饰的表情**：文字是语义主体，不能被 AI 去底误删。若 `--remove-bg` 删除了文字，改用 `--smart-crop` 或透明原图。

## 聊天页图标经验

聊天页图标只有 50x50，在手机端非常小。不要把完整表情直接缩小成图标，否则文字、太阳、爱心等装饰会糊成噪声，容易被驳回。

更稳的做法：

*   只保留角色头脸或上半身。
*   去掉所有文字和非必要装饰。
*   让脸占据图标主体，保留透明背景。
*   如果默认图标不理想，用 `--chat-icon-item` 指定正脸、少文字、少装饰的一张。

## 横幅经验

微信详情页横幅规格：`750x400`，JPG/PNG，非透明背景，避免文字，避免白底，文件大于 500KB 会被压缩。

脚本会默认生成一张合规横幅，作为不漏交的底线产物。横幅仍必须肉眼验收，因为自动脚本无法可靠识别所有中文文字和审美问题。

横幅不是单张表情的机械拼贴。更高质量的方向：

*   少元素，强叙事：参考官方示例，角色动作明确，比堆太阳、云朵、气球、积木更高级。
*   背景克制：低饱和底色、少量运动线或故事道具，比“可爱素材背景”更稳。
*   人物差异化：选择问候、亲亲、点赞、晚安、鼓掌等明显不同姿态，避免一排相似头像。
*   禁止文字：横幅里不要出现表情文字、标题、宣传语。自动横幅会尝试保人物去文字，但不能 100% 保证；若仍有文字，用 `--banner-items` 换成无字/少字表情，或手工重做横幅。
*   不透明背景：横幅必须 RGB/JPG 或非透明 PNG。

## 赞赏图经验

微信赞赏素材包括两张：

*   `appreciation_guide.jpg`: 赞赏引导图，750x560，JPG，用于选择赞赏金额页面。
*   `appreciation_thanks.jpg`: 赞赏致谢图，750x750，JPG，用于赞赏后答谢页面。

处理原则：

*   风格必须和表情一致。
*   内容必须和表情相关，不要加入金币、二维码、按钮、付款暗示等无关元素。
*   引导图偏“鼓励/喜欢/支持”的情绪；致谢图偏“谢谢/开心/分享”的情绪。
*   文件大于 500KB 会被压缩，导出前检查大小。

## 验收清单

交付前必须检查：

*   `main/*.png` 是否全部 240x240。
*   `icon/*.png` 是否全部 50x50。
*   主图是否有透明通道。
*   `chat_icon_candidate.png` 是否没有文字和多余装饰，50x50 下仍能识别。
*   `preview_checkerboard.jpg` 中是否有相邻表情串入、头发/身体被切掉、文字被误删。
*   `meta.txt` 是否有含义词。
*   如果交付完整专辑素材，是否包含 `detail_banner.png` 和 `detail_banner.jpg`。
*   是否包含 `appreciation_guide.jpg`、`appreciation_thanks.jpg`，且尺寸分别为 750x560、750x750，JPG，低于 500KB。

## 规范参考

*   [微信表情制作规范](https://sticker.weixin.qq.com/cgi-bin/mmemoticon-bin/readtemplate?t=guide/index.html#/makingSpecifications#specifications_stickers)
