# WeChat Sticker Maker (微信表情包制作助手)

这是一个专为 Agent 流程设计的 Skill，旨在将设计好的网格拼图（如九宫格、六宫格）高效转换为符合[微信表情开放平台](https://sticker.weixin.qq.com/)提交规范的完整素材包。

[表情包生成提示词参考](https://image2.vip/zh/inspirations/generation-e5ee2271-a1cc-4d3c-b538-41d6ef021501) ，更多也可以自己在灵感广场搜索。

## 🧩 核心原理

本 Skill 基于 Python 的图像处理库 `Pillow` 构建，核心处理流程如下：

1.  **智能布局探测 (Layout Detection)**:
    *   脚本会根据输入图片的**宽高比 (Aspect Ratio)** 自动推断网格布局。
    *   例如：宽高比接近 1:1 识别为 **3x3 (九宫格)**；接近 2:3 识别为 **3x2 (六宫格)** 等。
    *   也支持通过参数强制指定布局（如 `2x3`, `3x4`）。

2.  **精确切分 (Precision Slicing)**:
    *   根据计算出的行列数，使用浮点数坐标运算，精确地将原图切割为独立的单元格，避免累积误差。

3.  **组件归属裁切 (Smart Crop)**:
    *   对“看起来是网格，但人物/文字/装饰并不严格落在等分格内”的设计图，使用 `--smart-crop`。
    *   原理是先识别前景连通组件，再按组件重心分配到最近的表情位，避免平均格线把头发、身体或相邻表情切进来。
    *   适合黑底合集、设计排版图、12 宫格但行距不均的素材。

4.  **AI 智能去底 (AI Background Removal)**:
    *   (可选) 集成 `rembg` 库，利用 U2-Net 模型对输入图片进行高精度背景移除，无需手动抠图。
    *   注意：`rembg` 可能会把彩色文字和小装饰误判为背景。带文字表情优先保文字，不能只追求人像干净。

5.  **规范化处理 (Normalization)**:
    *   **主图生成**: 将切片统一缩放至微信要求的 **240x240** 像素，输出为 PNG 格式。
    *   **图标生成**: 同步生成 **50x50** 像素的缩略/聊天页图标。
    *   **候选素材**: 自动提取第一张表情作为“表情专辑封面”和“聊天页图标”的候选图。

6.  **元数据脚手架 (Metadata Scaffolding)**:
    *   自动生成 `meta.txt`: 预填充文件列表，留出“含义词”填写位。
    *   自动生成 `info.txt`: 提供符合字数限制的“名称”、“简介”模板。
    *   默认生成 `preview_checkerboard.jpg`: 在棋盘格上预览透明背景，方便检查串图、切边、误删文字。

7.  **详情页横幅 (Detail Banner)**:
    *   默认生成 `detail_banner.png` 和 `detail_banner.jpg`。
    *   规格固定为 `750x400`，RGB 非透明背景。
    *   默认会尝试只保留横幅表情的人物主体，降低表情文字进入横幅的概率。
    *   可通过 `--banner-items 1,5,10` 指定横幅使用哪些表情，避免选到带文字的表情。

## � 目录结构

Skill 的文件组织结构如下：

```text
wechat-sticker-maker/
├── README.md               # 本说明文档
├── SKILL.md                # Agent Skill 定义及规范引用
├── requirements.txt        # Python 依赖 (Pillow)
└── scripts/
    └── make_stickers.py    # 核心处理脚本
```

运行脚本后，生成的**输出目录**结构如下：

```text
sticker_output/
├── cover_candidate.png     # [候选] 专辑封面/头像 (240x240)
├── chat_icon_candidate.png # [候选] 聊天页图标 (50x50)
├── preview_checkerboard.jpg# 透明背景预览，用于验收
├── detail_banner.png       # 详情页横幅 (750x400, 非透明)
├── detail_banner.jpg       # 详情页横幅 (750x400, 非透明)
├── info.txt                # 专辑信息模板 (名称/简介)
├── meta.txt                # 含义词填写表
├── main/                   # 表情主图目录 (01.png, 02.png...)
└── icon/                   # 聊天图标目录 (01.png, 02.png...)
```

## 💡 最佳实践

为了获得最佳的输出效果，建议遵循以下流程：

### 1. 素材准备
*   **源文件**: 建议使用 **透明背景的 PNG** 图片作为输入源。如果源文件是不透明的 JPG，生成的表情包也会带有背景，不仅不美观，还可能不符合“去底”的建议规范。
*   **分辨率**: 尽量保证源图分辨率足够高。例如做一个九宫格（3x3），源图尺寸建议至少为 `720x720` (即每个格子 240x240)，以确保缩放后清晰度。
*   **安全区**: 设计时注意每个格子的主要内容尽量居中，避免贴边，以免视觉上显拥挤。
*   **先判断是不是真网格**: 如果只是设计上摆成网格，但人物、文字、贴纸跨过平均格线，默认裁切会串图；这时直接用 `--smart-crop`。

### 2. 高效工作流
1.  **触发 Skill**: 让 Agent 处理你的网格拼图。
2.  **完善信息**: 打开生成的 `meta.txt`，快速填入每个表情的含义（如“收到”、“谢谢”）。打开 `info.txt` 填入专辑名称和简介。
3.  **最终检查**: 查看 `preview_checkerboard.jpg`、`cover_candidate.png` 和 `chat_icon_candidate.png`。重点看是否串图、头发/身体被切掉、文字被 AI 去底误删。
4.  **打包上传**: 此时你拥有了上传所需的所有规范素材。

### 3. 经验沉淀
*   **平均网格是弱假设**: 它只适合严格设计稿。一旦发现某几张出现相邻内容，根因通常是裁切边界，不要继续调去底参数，先换 `--smart-crop`。
*   **文字是表情语义主体**: AI 去底把文字吃掉时，结果不合格。带文字表情优先保留文字和白描边。
*   **黑发和黑底会互相干扰**: 需要闭合轮廓、填洞、小噪点清理，而不是单纯提高阈值。
*   **横幅高级感来自取舍**: 微信详情页横幅不要堆可爱素材。参考官方示例：低饱和背景、少量角色、动作线、一个故事道具，比太阳云朵气球积木更高级。
*   **自动横幅只是底线**: 脚本默认输出合规横幅，确保不漏素材；它会尝试保人物去文字，但自动识别并不完美，仍要肉眼看是否有文字、是否像机械拼贴。如果表情带字，用 `--banner-items` 指定无字/少字表情。
*   **横幅规格**: `750x400`，JPG/PNG，非透明背景，避免任何文字，避免白底，文件大于 500KB 会被压缩。

## 🗣️ 自然语言调用示例

在 Agent 环境（如 Claude Code 或 Antigravity）中，你可以使用自然语言直接调用此能力。以下是一些典型的 Prompt 场景：

### 场景一：全自动处理
**User**: "我画了一张九宫格的图 `my_design.png`，帮我把它转换成微信表情包素材。"
**Agent**: (自动识别文件，运行脚本，生成所有素材及 info/meta 文件)

### 场景二：指定布局
**User**: "这个 `funny_cats.jpg` 是一个 2行4列 的拼图，请帮我切分并生成符合微信规范的表情包。"
**Agent**: (调用时补充参数 `--layout 2x4`)

### 场景三：生成及后续指引
**User**: "制作微信表情包需要准备哪些东西？帮我用这张图生成一份草稿。"
**Agent**: (生成素材，并解释生成的 `info.txt` 和 `meta.txt` 用途，指导用户填写含义词)

---

## 🛠️ 命令行使用
如果你希望手动运行脚本：

```bash
# 自动探测布局
python3 scripts/make_stickers.py /path/to/image.png

# 强制指定布局
python3 scripts/make_stickers.py /path/to/image.png --layout 3x3

# 非严格网格/黑底设计排版图
python3 scripts/make_stickers.py /path/to/image.png --layout 4x3 --smart-crop

# 同时写入含义词
python3 scripts/make_stickers.py /path/to/image.png --layout 4x3 --smart-crop --labels "早呀,在干嘛,亲亲,抱抱,偷看,吃饭饭,好耶,委屈屈,哭哭,晚安,收到,爱你"

# 指定详情页横幅使用第几张表情
python3 scripts/make_stickers.py /path/to/image.png --layout 4x3 --smart-crop --banner-items 1,5,10

# 手工设计横幅时跳过自动横幅
python3 scripts/make_stickers.py /path/to/image.png --layout 4x3 --smart-crop --no-banner

# 启用自动去背 (⚠️ 默认关闭，仅在明确需要时使用)
python3 scripts/make_stickers.py /path/to/image.png --remove-bg
```
