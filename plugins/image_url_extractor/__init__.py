"""图片直链提取插件 - OneBot v11适配器版本

回复图片消息并输入'd'获取图片直链
"""

from nonebot import on_message, logger
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, MessageSegment
from nonebot.rule import Rule
from nonebot.typing import T_State
from nonebot.plugin import PluginMetadata

# 插件元数据
__plugin_meta__ = PluginMetadata(
    name="image_url_extractor",
    description="回复图片消息并输入'd'获取图片直链",
    usage="回复图片消息，发送'd'获取直链",
    supported_adapters={"~onebot.v11"}
)

async def image_url_rule(bot: Bot, event: MessageEvent, state: T_State) -> bool:
    """匹配回复图片且内容为'd'的消息"""
    # 获取消息纯文本内容
    plain_text = event.get_plaintext().strip()

    # 检查消息内容是否为"d"
    if plain_text != "d":
        return False

    # 检查是否为回复消息
    reply = event.reply
    if not reply:
        return False

    # OneBot v11: 使用 get_msg API 获取回复的原始消息
    try:
        original_msg = await bot.get_msg(message_id=reply.message_id)

        # 解析消息内容 - message 字段可能是字符串或数组
        from nonebot.adapters.onebot.v11 import Message as MessageClass, MessageSegment
        msg_data = original_msg["message"]

        # 如果是字符串，用 MessageClass 解析
        if isinstance(msg_data, str):
            reply_msg = MessageClass(msg_data)
        # 如果是数组，直接从字典创建 MessageSegment
        elif isinstance(msg_data, list):
            reply_msg = MessageClass()
            for seg_dict in msg_data:
                if isinstance(seg_dict, dict) and "type" in seg_dict:
                    seg_type = seg_dict["type"]
                    seg_data = seg_dict.get("data", {})
                    reply_msg.append(MessageSegment(seg_type, seg_data))
        else:
            reply_msg = MessageClass()

        # 查找图片段
        for segment in reply_msg:
            if segment.type == "image":
                # 尝试获取URL
                image_url = segment.data.get("url")
                if not image_url:
                    # 尝试file字段
                    image_file = segment.data.get("file")
                    if image_file:
                        image_url = image_file

                if image_url:
                    state["image_url"] = image_url
                    logger.info(f"[图片直链] 找到图片URL: {image_url}")
                    return True
    except Exception as e:
        logger.error(f"[图片直链] 获取回复消息时出错: {e}")

    return False

# 创建消息处理器
# priority=10 确保它不会干扰其他插件
image_extractor = on_message(rule=Rule(image_url_rule), priority=10, block=True)

@image_extractor.handle()
async def handle_image_url(bot: Bot, event: MessageEvent, state: T_State):
    """处理图片直链请求"""
    image_url = state.get("image_url")

    if image_url:
        await image_extractor.finish(image_url)
    # 未找到图片时不发送任何消息，只在控制台记录日志
