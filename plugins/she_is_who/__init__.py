"""图片标签识别插件 - OneBot v11适配器版本

使用WD14标签器识别图片中的角色和标签
"""

from nonebot import logger, on_message, on_command, get_driver
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, Message, MessageSegment
from nonebot.params import ArgStr, CommandArg
from nonebot.rule import Rule
from nonebot.matcher import Matcher
from nonebot.plugin import PluginMetadata

import requests
import json
import base64
import os
from typing import Optional, Dict, List, Tuple

# 配置模型
class Config:
    html_render_api_url: str = "http://127.0.0.1:8081/render"
    wd14_tag_api_url: str = "http://127.0.0.1:8087/interrogate"

driver = get_driver()

# 获取配置
driver_config = driver.config
RENDER_API_URL = getattr(driver_config, "html_render_api_url", None) or Config.html_render_api_url
WD14_API_URL = getattr(driver_config, "wd14_tag_api_url", None) or Config.wd14_tag_api_url

# 插件元数据
__plugin_meta__ = PluginMetadata(
    name="she_is_who",
    description="图片角色和标签识别插件，使用WD14标签器",
    usage="回复图片，发送'她是谁'、'你是谁'或'标签'进行识别",
    supported_adapters={"~onebot.v11"},
    config=Config
)

# 引入模板引擎
try:
    from jinja2 import Template
    JINJA_AVAILABLE = True
except ImportError:
    JINJA_AVAILABLE = False
    print("[她到底是谁] 缺少 jinja2 库，无法拼接HTML")

# 别名存储
_tag_aliases: Dict[str, str] = {}
_tag_translations: Dict[str, str] = {}
_tag_merge_map: Dict[str, str] = {}

HTML_TEMPLATE = ""

def load_html_template():
    """从文件加载HTML模板"""
    template_path = os.path.join(os.path.dirname(__file__), "template.html")
    if os.path.exists(template_path):
        with open(template_path, "r", encoding="utf-8") as f:
            return f.read()
    else:
        logger.error("[HTML模板] 找不到模板文件")
        return ""

HTML_TEMPLATE = load_html_template()

def load_aliases():
    """加载用户自定义别名"""
    csv_path = os.path.join(os.path.dirname(__file__), "tag_aliases.csv")
    if not os.path.exists(csv_path): return
    with open(csv_path, "r", encoding="utf-8") as f:
        for line in f.readlines()[1:]:
            parts = line.strip().split(",")
            if len(parts) >= 2: _tag_aliases[parts[0]] = parts[1]

def load_tag_translations():
    """加载标签翻译数据"""
    filename = "processed_tags_ok.csv"
    file_path = os.path.join(os.path.dirname(__file__), "tag_data", filename)

    if not os.path.exists(file_path):
        print(f"[标签翻译] 文件 {filename} 不存在")
        return

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            next(f)
            for line in f:
                parts = line.strip().split(",", 1)
                if len(parts) >= 2:
                    tag, translation = parts[0], parts[1]
                    if translation.strip():
                        _tag_translations[tag] = translation
    except Exception as e:
        print(f"[标签翻译] 加载 {filename} 时出错: {e}")

def get_alias(tag: str) -> str:
    """获取标签别名"""
    if tag in _tag_aliases:
        return _tag_aliases[tag]
    if tag in _tag_translations:
        translation = _tag_translations[tag]
        options = []
        comma_splits = translation.split(',')
        for part in comma_splits:
            space_splits = part.split(' ')
            options.extend(space_splits)

        for option in options:
            option = option.strip()
            if any('\u4e00' <= char <= '\u9fff' for char in option):
                return option

        for option in options:
            option = option.strip()
            if option:
                return option

        return tag

    return tag

def merge_tags(tags_dict: Dict[str, float]) -> Dict[str, float]:
    """合并指向同一内容的标签并计算平均置信度"""
    merged = {}
    tag_groups = {}

    for tag, score in tags_dict.items():
        main_tag = _tag_merge_map.get(tag, tag)
        if main_tag not in tag_groups:
            tag_groups[main_tag] = []
        tag_groups[main_tag].append((tag, score))

    for main_tag, tag_scores in tag_groups.items():
        avg_score = sum(score for _, score in tag_scores) / len(tag_scores)
        merged[main_tag] = avg_score

    return merged

def add_alias(tag: str, alias: str):
    """添加标签别名"""
    _tag_aliases[tag] = alias
    csv_path = os.path.join(os.path.dirname(__file__), "tag_aliases.csv")
    lines = []
    if os.path.exists(csv_path):
        with open(csv_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

    found = False
    for i, line in enumerate(lines):
        if line.startswith(tag + ","):
            lines[i] = f"{tag},{alias}\n"
            found = True
            break
    if not found:
        lines.append(f"{tag},{alias}\n")

    with open(csv_path, "w", encoding="utf-8") as f:
        f.writelines(lines)

load_aliases()
load_tag_translations()

async def render_html_to_image(html_content: str) -> bytes:
    """使用外部服务渲染 HTML 为图片"""
    if not JINJA_AVAILABLE:
        raise RuntimeError("Jinja2 not installed")

    try:
        render_resp = requests.post(
            RENDER_API_URL,
            json={
                "html": html_content,
                "width": 400,
                "scale_factor": 2.0,
                "selector": ".container"
            },
            timeout=10
        )

        if render_resp.status_code == 200:
            return render_resp.content
        else:
            print(f"[Render Error] Status: {render_resp.status_code}, Detail: {render_resp.text}")
            raise RuntimeError("渲染服务出错")
    except requests.exceptions.ConnectionError:
        raise RuntimeError("渲染服务未启动 (Connect Error)")

async def she_is_who_rule(bot: Bot, event: MessageEvent) -> bool:
    """匹配'她是谁'类型的消息"""
    plain_text = event.get_plaintext().strip()
    return plain_text.startswith(("她是谁", "你是谁", "标签")) and event.reply is not None

async def process_image_recognition(bot: Bot, event: MessageEvent) -> Optional[MessageSegment]:
    """处理图片识别"""
    reply = event.reply
    if not reply:
        logger.warning("[她到底是谁] 没有检测到回复消息")
        return None

    logger.info(f"[她到底是谁] 检测到回复消息，message_id: {reply.message_id}")

    try:
        # 使用 get_msg API 获取被回复的消息
        original_msg = await bot.get_msg(message_id=reply.message_id)
        logger.info(f"[她到底是谁] 获取到原始消息，类型: {type(original_msg)}")

        # 解析消息内容 - message 字段可能是字符串或数组
        from nonebot.adapters.onebot.v11 import Message as MessageClass, MessageSegment
        msg_data = original_msg["message"]
        logger.info(f"[她到底是谁] 消息数据类型: {type(msg_data)}, 内容: {str(msg_data)[:200]}...")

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
                    # 直接构造 MessageSegment
                    reply_msg.append(MessageSegment(seg_type, seg_data))
        else:
            reply_msg = MessageClass()

        # 提取第一个图片
        image_url = None
        for segment in reply_msg:
            if segment.type == "image":
                image_url = segment.data.get("url")
                if not image_url:
                    image_file = segment.data.get("file")
                    if image_file:
                        image_url = image_file
                if image_url:
                    break

        if not image_url:
            logger.warning("[她到底是谁] 未在回复消息中找到图片")
            return None

        logger.info(f"[她到底是谁] 找到图片URL: {image_url}")

        # 下载图片
        response = requests.get(image_url, timeout=20)
        if response.status_code != 200:
            return None

        image_b64 = base64.b64encode(response.content).decode('utf-8')

        # 调用 WD14 API（使用配置的端点）
        api_response = requests.post(
            WD14_API_URL,
            json={
                "image": image_b64,
                "threshold": 0.35
            },
            timeout=40
        )

        if api_response.status_code != 200:
            print(f"API调用失败: {api_response.status_code}")
            return None

        result = api_response.json()

        # 兼容性处理
        if "ratings" in result: result["rating"] = result.pop("ratings")
        if "characters" in result: result["character"] = result.pop("characters")
        if "tags" in result: result["general"] = result.pop("tags")

        # 数据提取
        rating_tags_raw = result.get("rating", {})
        char_tags_raw = result.get("character", {})
        general_tags_raw = result.get("general", {})

        # 合并重复标签
        char_tags_merged = merge_tags(char_tags_raw)
        general_tags_merged = merge_tags(general_tags_raw)

        # 过滤与排序 - 评级
        valid_ratings = []
        rating_translations = {
            "general": "全年龄",
            "sensitive": "敏感",
            "questionable": "可疑",
            "explicit": "成人"
        }
        for tag, score in rating_tags_raw.items():
            valid_ratings.append({
                "name": tag,
                "name_zh": rating_translations.get(tag, tag),
                "score": score
            })
        valid_ratings.sort(key=lambda x: x["score"], reverse=True)

        # 过滤与排序 - 角色
        valid_chars = []
        for tag, score in char_tags_merged.items():
            if score >= 0.5:
                valid_chars.append({
                    "original": tag,
                    "translation": get_alias(tag),
                    "score": score
                })
        valid_chars.sort(key=lambda x: x["score"], reverse=True)

        # 过滤与排序 - 普通标签
        valid_generals = []
        for tag, score in general_tags_merged.items():
            if score >= 0.35:
                translation = get_alias(tag)
                valid_generals.append({
                    "original": tag,
                    "translation": translation,
                    "score": score
                })
        valid_generals.sort(key=lambda x: x["score"], reverse=True)

        if not valid_ratings and not valid_chars and not valid_generals:
            return MessageSegment.text("什么都没看出来呢...")

        # 生成渲染图
        if JINJA_AVAILABLE:
            rating_data = valid_ratings
            char_data = valid_chars
            gen_data = valid_generals[:40]

            template = Template(HTML_TEMPLATE)
            html_content = template.render(ratings=rating_data, characters=char_data, generals=gen_data)

            print("[Debug] 正在调用外部渲染服务...")
            try:
                img_bytes = await render_html_to_image(html_content)
                b64_str = base64.b64encode(img_bytes).decode()
                return MessageSegment.image(f"base64://{b64_str}")
            except RuntimeError as e:
                logger.error(f"[她到底是谁] 渲染失败: {e}")
                return None
        else:
            return None

    except Exception as e:
        print(f"[她到底是谁] 错误: {e}")
        import traceback
        traceback.print_exc()
        return None

she_is_who = on_message(rule=Rule(she_is_who_rule), priority=3, block=True)

@she_is_who.handle()
async def handle_she_is_who(bot: Bot, event: MessageEvent):
    """处理她是谁命令"""
    logger.info(f"[她到底是谁] 开始处理图片识别请求")
    res = await process_image_recognition(bot, event)
    if res:
        logger.info(f"[她到底是谁] 识别成功，发送结果")
        await she_is_who.finish(res)
    # 识别失败时不发送任何消息，只在控制台记录日志

# 别名设置指令
set_alias = on_command("设置角色别名", priority=3, block=True)

@set_alias.handle()
async def handle_set_alias(matcher: Matcher, args: Message = CommandArg()):
    plain_text = args.extract_plain_text().strip()
    if plain_text:
        matcher.set_arg("alias_args", args)

@set_alias.got("alias_args", prompt="格式：标签=别名")
async def handle_alias_args(event: MessageEvent, alias_args: Message = ArgStr()):
    alias_str = alias_args.extract_plain_text().strip() if isinstance(alias_args, Message) else alias_args.strip()

    if "=" not in alias_str:
        await set_alias.finish("格式错误")

    tag, alias = alias_str.split("=", 1)
    add_alias(tag.strip(), alias.strip())
    await set_alias.finish(f"已设置: {tag.strip()} -> {alias.strip()}")
