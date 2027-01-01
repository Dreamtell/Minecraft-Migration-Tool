# 互动背景实验台 · 分区创作提示词

在仓库根目录运行 `python Minecraft迁移工具/ui/qt_main/background_fx_demo.py`。未接入作品的分区可直接复制下方对应的完整提示词。两个任务可以并行，完成后重启实验台即可看见新作品。

## DeepSeek

请在 Minecraft 存档迁移工具仓库里，为独立的 PySide6 互动背景实验台实现 DeepSeek 区的三款原创背景。请直接写代码并验证，中文回复。先阅读仓库 AGENTS.md、Minecraft迁移工具/ui/qt_main/background_fx_demo.py、同目录的 background_fx/__init__.py 和 background_fx/gpt.py。

把“看不见的力”画出来。三款都要有静置时的缓慢运动、随鼠标位置连续变化的局部响应、单击后的短暂变化和自然回落。请分别实现以下三种不同的机制。

1. 深海回声。深蓝色海沟里有分层的浮游生物和岩壁。移动光标像扫过一束柔光，附近生物朝光源聚拢。轻点发出声波，波前经过时依次点亮生物和海床轮廓。
2. 引力透镜。让双色星尘在银心周围形成有远近层次的旋臂。移动光标弯曲附近星尘的轨迹，单击产生向外传播的引力波，随后逐渐回到原来的轨道。
3. 晶格潮汐。用带透视和明暗面的棱晶铺成起伏的地表。移动光标抬起一小片晶体，单击让光与高度沿相邻晶格向外传递，像一圈有阻尼的波。

每次写文件前按 AGENTS.md 复查并认领。只新增 Minecraft迁移工具/ui/qt_main/background_fx/deepseek.py 和 tools/test_qt_background_fx_deepseek.py。若需自制素材，文件名用 deepseek_ 前缀并先认领。保留其他分区、宿主、主程序、配置和文档。不要联网或添加依赖。

从 . 导入 Scene。每款继承 Scene，提供不同的 key、中文 title、英文短标题 subtitle 和简短的 move_hint、click_hint。导出 SCENES = (第一款类, 第二款类, 第三款类)。宿主自动发现模块。按 1280×720 坐标绘制，静态内容放 paint_base(p)，在 step(dt) 推进状态，使用 self.time、self.x、self.y、self.hover，click(x, y) 接收单击，draw(p) 只绘制。沿用宿主时钟和移窗缓存，限制粒子与点击队列，避免逐帧遍历所有粒子对、逐像素 Python 循环和重复生成整图。

宿主等比铺满窗口。主体偏离中心时，可用 framing = (横向比例, 纵向比例) 调整左侧和上侧承担的裁切量，范围为 0 到 1。确保在窄窗和超宽窗里仍能看到互动主体，左下标题和右下缩略图留出空间。

用 python Minecraft迁移工具/ui/qt_main/background_fx_demo.py --zone deepseek 启动。逐款切换检查移动、点击、离开、连续点击、空格暂停和 F 纯净预览。用 --scene 1 到 3 和 --shot 将截图保存到仓库外。

用临时配置做回归测试。记录每款的画布尺寸、缩放比例、正常交互时的绘制耗时中位数和第 95 百分位数。模拟拖窗时，先调用 stage.system_drag(True)，连续移动或缩放窗口至少 100 次，期间处理 Qt 事件，最后调用 stage.system_drag(False)。验证拖动过程中 draw 调用数为 0，松手后只在尺寸变化时重建画布，动画从原进度继续。请区分程序化测试和人工体验。

运行新增测试和 tools/test_qt_background_fx_demo.py。报告三款作品的操作方法、改动文件、实测数据和未验证项，按仓库要求留言。不要提交或推送。

## Claude

请在 Minecraft 存档迁移工具仓库的独立 PySide6 互动背景实验台里，完成 Claude 区的三幅可交互原创插画。请直接实现并验证，用中文说明结果。先阅读 AGENTS.md、Minecraft迁移工具/ui/qt_main/background_fx_demo.py 和同目录的 background_fx/__init__.py、background_fx/gpt.py。

请围绕“手作材料的触感”设计一组背景。让纸、墨和玻璃各有自己的运动规律，控制对比度，给左下角标题、右下角缩略图留出呼吸空间。每幅都要有安静的自主运动、实时的鼠标反馈和清楚的点击反馈。请实现以下三幅。

1. 纸鸢长巷。用有纤维纹理的剪纸表现层叠屋檐和远云。光标牵引一只纸鸢，尾带带着惯性跟随。轻点放线，纸鸢顺风爬升再缓慢滑回，线条始终连贯。
2. 墨染竹影。留白的宣纸上，竹叶和浅墨山影有不同的景深。鼠标经过时竹叶依次偏转，单击洇开一滴墨，边缘有自然分叉和干湿层次，稍后淡入纸面。
3. 彩窗午后。以暖色拼花玻璃和铅条勾勒窗格，光标改变投光角度和地面彩色光斑。轻点让选中的玻璃先亮起，再将光依次传给邻近色块。

每次写文件前按 AGENTS.md 复查并认领。只新增 Minecraft迁移工具/ui/qt_main/background_fx/claude.py 和 tools/test_qt_background_fx_claude.py。自制素材如有需要，先认领，使用 claude_ 前缀。不要改宿主、其他分区、主程序、用户配置或文档。保持离线运行，不新增依赖。

从 . 导入 Scene，每幅继承 Scene，提供唯一 key、中文 title、英文短标题 subtitle、简短的 move_hint 和 click_hint。模块导出 SCENES = (第一款类, 第二款类, 第三款类)，宿主自动发现。坐标为 1280×720。把纹理和远景缓存到 paint_base(p)，需要遮挡时设置 layered = True 并实现 paint_cover(p)。在 step(dt) 推进动画，使用 self.time、self.x、self.y、self.hover 表现鼠标靠近和离开，click(x, y) 处理单击。draw(p) 只绘制，限制残留轨迹数量。复用宿主的单时钟与拖窗缓存，不要每帧生成纹理或新建计时器。

画面由宿主等比铺满窗口。主体偏离中心时，用 framing = (横向比例, 纵向比例) 调整左侧和上侧各自的裁切份额，范围为 0 到 1，保证窄窗和超宽窗里都能看见主要互动。

用 python Minecraft迁移工具/ui/qt_main/background_fx_demo.py --zone claude 启动。逐款用 --scene 1 到 3 和 --shot 在仓库外保存预览。核对高分屏的构图和标题可读性，检查移动、点击、离开、连续点击、空格暂停和 F 纯净预览。

用临时配置做回归测试。记录每款的画布尺寸、缩放比例、正常交互时的绘制耗时中位数和第 95 百分位数。模拟拖窗时，先调用 stage.system_drag(True)，连续移动或缩放窗口至少 100 次，期间处理 Qt 事件，最后调用 stage.system_drag(False)。验证拖动过程中 draw 调用数为 0，松手后只在尺寸变化时重建画布，动画从原进度继续。请区分程序化测试和人工体验。

运行新增测试和 tools/test_qt_background_fx_demo.py。报告每幅作品的创意、操作方式、改动清单、实测结果和未验项，按仓库要求留言。不要提交或推送。
