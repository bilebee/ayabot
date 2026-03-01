"""抽签插件 - NoneBot2 版本

支持命令和关键词触发的抽签功能，每日每人限抽一次
"""

from nonebot import on_command, on_message
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, GroupMessageEvent, MessageSegment
from nonebot.rule import Rule
from nonebot.typing import T_State
from nonebot.plugin import PluginMetadata
from pathlib import Path
import hashlib
import re
from datetime import datetime
import json
import random
from typing import Dict, Optional

# 插件元数据
__plugin_meta__ = PluginMetadata(
    name="draw_lottery",
    description="抽签插件，支持每日一次的抽签功能",
    usage="""命令方式：
/draw 或 /抽签 或 /求签 或 /幻存神签 - 触发抽签

关键词触发：
发送"幻存神签"可触发抽签（需单独一行）

说明：
- 每个用户每天只能抽签一次
- 结果基于用户ID和日期生成，保证一致性
- 支持图片形式展示抽签结果""",
    supported_adapters={"~onebot.v11"}
)

# 抽签命令 - 仅用于响应命令形式的请求
draw_cmd = on_command("抽签", aliases={"求签", "draw", "幻存神签"}, priority=5, block=True)

# 定义一个规则函数，判断是否触发"抽签"功能
async def draw_rule(event: MessageEvent, state: T_State) -> bool:
    """
    判断是否触发"抽签"功能的规则
    触发条件：消息内容严格等于"幻存神签"
    """
    plain_text = event.get_plaintext().strip()
    # 仅当消息严格等于"幻存神签"时触发（后面有其他字符则不触发）
    return plain_text == "幻存神签"

# 抽签消息处理器 - 用于无命令前缀触发
draw_msg = on_message(rule=Rule(draw_rule), priority=10, block=True)

# 内存中存储用户今日抽签状态（程序重启后重置）
user_draw_cache: Dict[str, str] = {}

# 获取今天是第几天（格式为YYYY-MM-DD）
def get_today_str() -> str:
    return datetime.now().strftime('%Y-%m-%d')

# 通过用户ID和当前日期生成伪随机种子
def generate_seed(user_id: int) -> int:
    today = get_today_str()
    seed_str = f"{user_id}_{today}"
    # 使用hashlib生成一个大整数作为随机种子
    hash_obj = hashlib.md5(seed_str.encode())
    seed_int = int(hash_obj.hexdigest(), 16)
    return seed_int

# 获取抽签图片列表
def get_draw_images(draw_dir: Path) -> list:
    if not draw_dir.exists():
        draw_dir.mkdir(exist_ok=True)
        return []
    
    # 支持的图片格式
    img_extensions = ['.jpg', '.jpeg', '.png', '.gif', '.bmp']
    images = []
    
    for ext in img_extensions:
        images.extend(list(draw_dir.glob(f'*{ext}')))
        images.extend(list(draw_dir.glob(f'*{ext.upper()}')))
    
    # 尝试从文件名中提取数字并按数字排序；没有数字的按文件名排序放在后面
    def _extract_number(path: Path) -> Optional[int]:
        m = re.search(r"(\d+)", path.stem)
        return int(m.group(1)) if m else None

    numbered = []
    non_numbered = []
    for p in images:
        num = _extract_number(p)
        if num is None:
            non_numbered.append(p)
        else:
            numbered.append((num, p))

    if numbered:
        numbered.sort(key=lambda x: x[0])
        sorted_images = [p for (_, p) in numbered] + sorted(non_numbered, key=lambda p: p.name)
    else:
        sorted_images = sorted(images, key=lambda p: p.name)

    return sorted_images

# 检查用户今天是否已经抽过签
def check_user_already_drawn(user_id: str, today: str) -> bool:
    if user_id in user_draw_cache:
        last_draw_date = user_draw_cache[user_id]
        return last_draw_date == today
    return False

@draw_cmd.handle()
async def handle_draw_cmd(bot: Bot, event: GroupMessageEvent):
    user_id = event.user_id
    user_id_str = str(user_id)
    today = get_today_str()

    # 检查用户今天是否已经抽过签
    if check_user_already_drawn(user_id_str, today):
        # 读取已有结果并发送
        result = await perform_draw(user_id_str, today)
        if result:
            msg = MessageSegment.at(user_id) + " 今天你已经抽过签了，当日结果是不会变的哦~\n" + MessageSegment.image(result)
        else:
            msg = MessageSegment.at(user_id) + " 今天你已经抽过签了，但当前无可用数据。"
        await draw_cmd.finish(msg)

    # 执行抽签逻辑并发送结果
    result = await perform_draw(user_id_str, today)
    if result:
        await draw_cmd.finish(MessageSegment.image(result))
    else:
        await draw_cmd.finish("数据未初始化")

@draw_msg.handle()
async def handle_draw_msg(bot: Bot, event: GroupMessageEvent):
    # 检查是否是命令形式或者被at了
    is_command = event.get_plaintext().startswith(("/", ".", "!")) or \
                 event.to_me
    
    user_id = event.user_id
    user_id_str = str(user_id)
    today = get_today_str()
    
    # 用户是否已经抽过签
    if check_user_already_drawn(user_id_str, today):
        result = await perform_draw(user_id_str, today)
        if result:
            msg = MessageSegment.at(user_id) + " 今天你已经抽过签了，当日结果是不会变的哦~\n" + MessageSegment.image(result)
        else:
            msg = MessageSegment.at(user_id) + " 今天你已经抽过签了，但当前无可用数据。"
        await draw_msg.finish(msg)
        return
    
    # 检查是否有图片可以抽签
    draw_dir = Path(__file__).parent / "images"
    images = get_draw_images(draw_dir)
    
    if not images:
        if is_command:  # 只有在是命令形式或被at时才发送错误提示
            await draw_msg.finish("数据未初始化")
        else:
            # 不是命令形式，直接结束处理，不发送任何消息
            await draw_msg.finish()
        return
    
    # 执行抽签逻辑并发送结果
    result = await perform_draw(user_id_str, today)
    if result:
        await draw_msg.finish(MessageSegment.image(result))
    else:
        await draw_msg.finish("数据未初始化")

# 执行实际的抽签逻辑
# 返回值: 选中的图片路径，如果目录无图则返回 None
async def perform_draw(user_id_str: str, today: str) -> Optional[Path]:
    # 设置随机种子
    seed = generate_seed(int(user_id_str))
    random.seed(seed)
    
    # 获取抽签图片目录
    draw_dir = Path(__file__).parent / "images"
    images = get_draw_images(draw_dir)
    
    if not images:
        # 这种情况理论上不应该发生，因为调用此函数前应已检查
        return None
    
    # 从图片数量中随机选择一张
    num_images = len(images)
    if num_images > 0:
        selected_index = seed % num_images
        selected_image = images[selected_index]
        # 更新用户的抽签记录到内存缓存
        user_draw_cache[user_id_str] = today
        return selected_image
    return None