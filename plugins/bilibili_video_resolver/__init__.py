"""B站视频解析插件 - OneBot v11适配器版本

支持解析B站BV/AV号链接、B23短链接和小程序卡片消息
"""

from nonebot import on_message, logger, get_driver
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, MessageSegment
from nonebot.rule import Rule
from nonebot.typing import T_State
from nonebot.plugin import PluginMetadata
from pydantic import Field

import re
import requests
import base64
import json
import html
from typing import Optional, Dict, Any
from urllib.parse import urlparse, parse_qs
from pathlib import Path

# 添加qrcode库导入
try:
    import qrcode
    from io import BytesIO
    QRCODE_AVAILABLE = True
except ImportError:
    QRCODE_AVAILABLE = False
    logger.warning("[B站解析] 缺少qrcode库，无法生成二维码")

# B站API地址
BILIBILI_API_URL = "https://api.bilibili.com/x/web-interface/view"

# 配置模型
class Config:
    html_render_api_url: str = "http://127.0.0.1:8081/render"

driver = get_driver()

# 获取渲染服务地址
driver_config = driver.config
RENDER_API_URL = getattr(driver_config, "html_render_api_url", None) or Config.html_render_api_url

# 匹配B站链接的正则表达式
# BV号正则表达式 (BV + 10位数字或字母组合)
BV_PATTERN = re.compile(r'(BV[0-9A-Za-z]{10})')
# AV号正则表达式
AV_PATTERN = re.compile(r'[/?\&]av(\d+)')
# B23短链接正则表达式
B23_PATTERN = re.compile(r'(https?://b23\.tv/[0-9A-Za-z]+)')

# HTML模板路径
TEMPLATE_PATH = Path(__file__).parent / "template.html"

# 插件元数据
__plugin_meta__ = PluginMetadata(
    name="bilibili_video_resolver",
    description="B站视频信息解析插件，支持BV/AV号、B23短链接和小程序卡片",
    usage="发送B站链接或分享小程序卡片即可自动解析视频信息",
    supported_adapters={"~onebot.v11"},
    config=Config
)

# AV转BV的映射表和算法
def av_to_bv(av_id: int) -> str:
    """将AV号转换为BV号"""
    table = 'fZodR9XQDSUm21yCkr6zBqiveYah8bt4xsWpHnJE7jL5VG3guMTKNPAwcF'
    tr = {}
    for i in range(58):
        tr[table[i]] = i
    s = [1, 0, 8, 5, 4, 0, 8, 7, 2, 0, 1]
    enc = lambda x: (x ^ 177451812) + 8728348608
    x = enc(av_id)
    r = list('BV1  4 1 7  ')
    for i in range(10):
        r[s[i]] = table[x // 58 ** i % 58]
    return ''.join(r)

def extract_bv_from_text(text: str) -> Optional[str]:
    """从文本中提取BV号"""
    if not text:
        return None

    # 处理转义字符
    clean_text = text.replace('\\/', '/').replace('\\\\', '\\').replace('\\"', '"')
    clean_text = clean_text.replace('\\:', ':').replace('\\=', '=').replace('\\?', '?').replace('\\&', '&')
    clean_text = clean_text.replace('\\.', '.').replace('\\#', '#').replace('\\+', '+')

    # 检查B23短链接
    b23_match = B23_PATTERN.search(clean_text)
    if b23_match:
        b23_url = b23_match.group(0)
        try:
            response = requests.head(b23_url, allow_redirects=True, timeout=10)
            final_url = response.url
            bv_match = BV_PATTERN.search(final_url)
            if bv_match:
                return bv_match.group(1)
        except Exception as e:
            logger.debug(f"[B站解析] 展开短链接失败: {e}")
            return None

    # 检查BV号
    bv_match = BV_PATTERN.search(clean_text)
    if bv_match:
        return bv_match.group(1)

    # 检查AV号
    av_match = AV_PATTERN.search(clean_text)
    if av_match:
        av_id = av_match.group(1)
        return av_to_bv(int(av_id))

    return None

def format_number(num: int) -> str:
    """格式化数字显示，例如 10000 -> 1万"""
    if num >= 100000000:
        return f"{num / 100000000:.1f}亿"
    elif num >= 10000:
        return f"{num / 10000:.1f}万"
    else:
        return str(num)

def seconds_to_duration(seconds: int) -> str:
    """将秒数转换为时:分:秒格式"""
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60

    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    else:
        return f"{minutes:02d}:{secs:02d}"

def format_timestamp(timestamp: int) -> str:
    """格式化时间戳为可读的时间"""
    import datetime
    dt = datetime.datetime.fromtimestamp(timestamp)
    return dt.strftime("%Y-%m-%d %H:%M:%S")

async def get_bilibili_comments(aid: int) -> list:
    """获取B站视频评论"""
    try:
        url = "https://api.bilibili.com/x/v2/reply/main"
        params = {
            "type": 1,
            "oid": aid,
            "mode": 3,
            "ps": 3
        }
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        response = requests.get(url, params=params, headers=headers, timeout=5)
        if response.status_code == 200:
            data = response.json()
            if data.get("code") == 0:
                replies = data.get("data", {}).get("replies", [])
                if not replies:
                    params["mode"] = 2
                    response = requests.get(url, params=params, headers=headers, timeout=5)
                    if response.status_code == 200:
                        data = response.json()
                        replies = data.get("data", {}).get("replies", [])

                result = []
                for r in replies:
                    if not r: continue
                    content = r.get("content", {}).get("message", "")
                    content = content.replace("[", "&#91;").replace("]", "&#93;")
                    result.append({
                        "uname": r.get("member", {}).get("uname", ""),
                        "avatar": r.get("member", {}).get("avatar", ""),
                        "content": content
                    })
                return result
    except Exception as e:
        logger.warning(f"[B站解析] 获取评论失败: {e}")
    return []

async def get_uploader_card(mid: int) -> dict:
    """获取UP主名片信息"""
    try:
        url = "https://api.bilibili.com/x/web-interface/card"
        params = {"mid": mid}
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        response = requests.get(url, params=params, headers=headers, timeout=5)
        if response.status_code == 200:
            data = response.json()
            if data.get("code") == 0:
                card = data.get("data", {}).get("card", {})
                return {
                    "sign": card.get("sign", "")
                }
    except Exception as e:
        logger.warning(f"[B站解析] 获取UP主信息失败: {e}")
    return {}

async def get_bilibili_video_info(bvid: str) -> Optional[Dict[str, Any]]:
    """获取B站视频信息"""
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Referer': 'https://www.bilibili.com/'
        }
        params = {"bvid": bvid}

        response = requests.get(BILIBILI_API_URL, params=params, headers=headers, timeout=10)

        if response.status_code == 200:
            data = response.json()

            if data.get("code") == 0:
                video_data = data.get("data", {})
                owner = video_data.get("owner", {})
                stat = video_data.get("stat", {})

                aid = video_data.get("aid")
                mid = owner.get("mid")

                comments = await get_bilibili_comments(aid) if aid else []
                uploader_card = await get_uploader_card(mid) if mid else {}

                info = {
                    "bvid": bvid,
                    "title": video_data.get("title", "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
                    "cover_url": video_data.get("pic", ""),
                    "desc": video_data.get("desc", "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
                    "duration": seconds_to_duration(video_data.get("duration", 0)),
                    "view": format_number(stat.get("view", 0)),
                    "danmaku": format_number(stat.get("danmaku", 0)),
                    "like": format_number(stat.get("like", 0)),
                    "favorite": format_number(stat.get("favorite", 0)),
                    "coin": format_number(stat.get("coin", 0)),
                    "share": format_number(stat.get("share", 0)),
                    "uploader_name": owner.get("name", "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
                    "uploader_avatar": owner.get("face", ""),
                    "uploader_uid": owner.get("mid", ""),
                    "uploader_sign": uploader_card.get("sign", ""),
                    "publish_time": format_timestamp(video_data.get("pubtime", 0)),
                    "tname": video_data.get("tname", ""),
                    "comments": comments
                }
                return info
        return None
    except Exception as e:
        return None

async def render_html_to_image(html_content: str) -> Optional[bytes]:
    """使用外部服务渲染HTML为图片"""
    logger.info("[渲染服务] 开始渲染HTML为图片")

    try:
        render_resp = requests.post(
            RENDER_API_URL,
            json={
                "html": html_content,
                "width": 1000,
                "height": 300,
                "scale_factor": 1.5,
                "selector": ".container"
            },
            timeout=15
        )

        if render_resp.status_code == 200:
            logger.info(f"[渲染服务] 渲染成功，图片大小: {len(render_resp.content)} bytes")
            return render_resp.content
        else:
            logger.warning(f"[渲染服务] 渲染失败，状态码: {render_resp.status_code}")
        return None
    except Exception as e:
        logger.error(f"[渲染服务] 渲染图片时发生异常: {e}")
        return None

async def generate_qr_code(url: str) -> Optional[str]:
    """生成二维码并返回Base64编码的字符串"""
    if not QRCODE_AVAILABLE:
        return None

    try:
        qr = qrcode.QRCode(version=1, box_size=10, border=5)
        qr.add_data(url)
        qr.make(fit=True)

        img = qr.make_image(fill_color="black", back_color="white")

        buffered = BytesIO()
        img.save(buffered, format="PNG")
        img_str = base64.b64encode(buffered.getvalue()).decode()

        return f"data:image/png;base64,{img_str}"
    except Exception as e:
        logger.error(f"[B站解析] 生成二维码失败: {e}")
        return None

async def generate_video_card(video_info: Dict[str, Any]) -> Optional[MessageSegment]:
    """生成视频信息卡片图片"""
    try:
        bvid = video_info.get("bvid", "")
        video_url = f"https://www.bilibili.com/video/{bvid}" if bvid else ""

        qr_code_base64 = await generate_qr_code(video_url) if video_url else ""

        tname = video_info.get("tname", "")
        tags_html = ""
        if tname:
            tags_html = f'<div class="tag-item">{tname}</div>'

        comments = video_info.get("comments", [])
        comments_html = ""
        for c in comments:
            comments_html += f"""
            <div class="comment-item">
                <img class="comment-avatar" src="{c['avatar']}">
                <div class="comment-content">
                    <div class="comment-user">{c['uname']}</div>
                    <div class="comment-text">{c['content']}</div>
                </div>
            </div>
            """

        if not TEMPLATE_PATH.exists():
            logger.error("[B站解析] 模板文件不存在")
            return None

        template_content = TEMPLATE_PATH.read_text(encoding="utf-8")

        replacements = {
            "{cover_url}": video_info.get("cover_url", ""),
            "{duration}": video_info.get("duration", "00:00"),
            "{title}": video_info.get("title", ""),
            "{desc}": video_info.get("desc", ""),
            "{view}": video_info.get("view", "0"),
            "{danmaku}": video_info.get("danmaku", "0"),
            "{like}": video_info.get("like", "0"),
            "{coin}": video_info.get("coin", "0"),
            "{favorite}": video_info.get("favorite", "0"),
            "{share}": video_info.get("share", "0"),
            "{uploader_avatar}": video_info.get("uploader_avatar", ""),
            "{uploader_name}": video_info.get("uploader_name", ""),
            "{uploader_uid}": video_info.get("uploader_uid", ""),
            "{uploader_sign}": video_info.get("uploader_sign", ""),
            "{bvid}": video_info.get("bvid", ""),
            "{publish_time}": video_info.get("publish_time", ""),
            "{tags_html}": tags_html,
            "{comments_html}": comments_html,
            "{qr_code}": qr_code_base64 if qr_code_base64 else ""
        }

        html_content = template_content
        for key, value in replacements.items():
            html_content = html_content.replace(key, str(value))

        img_bytes = await render_html_to_image(html_content)
        if img_bytes:
            b64_str = base64.b64encode(img_bytes).decode()
            return MessageSegment.image(f"base64://{b64_str}")
        return None
    except Exception as e:
        logger.error(f"[B站解析] 生成视频卡片失败: {e}")
        return None

async def bilibili_rule(bot: Bot, event: MessageEvent, state: T_State) -> bool:
    """匹配包含B站链接或小程序的消息"""
    message_str = str(event.get_message())
    message_id = event.message_id

    logger.info(f"[B站解析] 收到消息: {message_str[:100]}...")

    # 处理HTML转义字符
    processed_message = html.unescape(message_str)

    # 优先检查JSON卡片消息（OneBot v11格式）
    segment_count = 0
    for segment in event.get_message():
        segment_count += 1
        logger.info(f"[B站解析] 消息段 {segment_count} - 类型: {segment.type}")
        logger.info(f"[B站解析] 消息段数据: {segment.data}")

        if segment.type == "json":
            try:
                json_str = segment.data.get("data", "{}")
                logger.info(f"[B站解析] JSON原始数据: {json_str[:300]}...")
                json_data = json.loads(json_str)

                # 检查是否为B站小程序卡片
                prompt = json_data.get("prompt", "")
                logger.info(f"[B站解析] 卡片prompt: {prompt}")

                # 获取 detail_1 信息
                meta = json_data.get("meta", {})
                detail_1 = meta.get("detail_1", {})
                logger.info(f"[B站解析] detail_1: {detail_1}")

                # 检查是否为B站卡片（检查 prompt 或 detail_1.title）
                app_title = detail_1.get("title", "")
                logger.info(f"[B站解析] detail_1.title: {app_title}")

                is_bilibili = "哔哩哔哩" in prompt or "Bilibili" in prompt or "哔哩哔哩" in app_title or "Bilibili" in app_title
                logger.info(f"[B站解析] 是否为B站卡片: {is_bilibili}")

                if is_bilibili:
                    logger.info(f"[B站解析] ✓ 检测到B站小程序卡片")

                    qqdocurl = detail_1.get("qqdocurl", "")
                    logger.info(f"[B站解析] qqdocurl: {qqdocurl}")

                    if qqdocurl:
                        logger.info(f"[B站解析] 从卡片提取URL: {qqdocurl}")
                        bv_id = extract_bv_from_text(qqdocurl)
                        logger.info(f"[B站解析] 提取到的BV号: {bv_id}")
                        if bv_id:
                            state["bvid"] = bv_id
                            state["is_miniprogram"] = True
                            logger.info(f"[B站解析] ✓ 成功从小程序卡片提取到BV号: {bv_id}")
                            return True
                else:
                    logger.info(f"[B站解析] ✗ 不是B站卡片，prompt: {prompt}, title: {app_title}")
            except json.JSONDecodeError as e:
                logger.error(f"[B站解析] ✗ JSON解析失败: {e}")
            except Exception as e:
                logger.error(f"[B站解析] ✗ 处理JSON卡片时出错: {e}")
                import traceback
                traceback.print_exc()

    # 直接搜索BV号
    bv_matches = BV_PATTERN.findall(processed_message)

    if bv_matches:
        bv_id = bv_matches[0]
        bv_end_pos = processed_message.find(bv_id) + len(bv_id)
        if bv_end_pos >= len(processed_message) or not processed_message[bv_end_pos].isalnum():
            logger.debug(f"[B站解析] 在消息中找到BV号匹配: {bv_matches}")
            state["bvid"] = bv_id
            logger.info(f"[B站解析] 找到BV号: {bv_id}")
            return True

    # 检查B23短链接
    b23_match = B23_PATTERN.search(processed_message)
    if b23_match:
        b23_url = b23_match.group(0)
        try:
            response = requests.head(b23_url, allow_redirects=True, timeout=10)
            final_url = response.url
            bv_match = BV_PATTERN.search(final_url)
            if bv_match:
                bv_id = bv_match.group(1)
                state["bvid"] = bv_id
                logger.info(f"[B站解析] 从B23短链接提取到BV号: {bv_id}")
                return True
        except Exception as e:
            logger.debug(f"[B站解析] 展开短链接失败: {e}")

    # 检查AV号
    av_match = AV_PATTERN.search(processed_message)
    if av_match:
        av_id = av_match.group(1)
        bv_id = av_to_bv(int(av_id))
        state["bvid"] = bv_id
        logger.info(f"[B站解析] 从AV号转换得到BV号: {bv_id}")
        return True

    return False

# 创建消息处理器
bilibili_parser = on_message(rule=Rule(bilibili_rule), priority=5, block=False)

@bilibili_parser.handle()
async def handle_bilibili_link(bot: Bot, event: MessageEvent, state: T_State):
    """处理B站链接消息"""
    bvid = state.get("bvid")
    is_miniprogram = state.get("is_miniprogram", False)

    if not bvid:
        return

    # 如果是小程序卡片，只发送BV号
    if is_miniprogram:
        await bilibili_parser.send(MessageSegment.text(f"{bvid}"))
        return

    # 获取视频信息
    video_info = await get_bilibili_video_info(bvid)
    if not video_info:
        return

    # 生成并发送卡片图片
    card_image = await generate_video_card(video_info)
    if card_image:
        await bilibili_parser.send(card_image)
