"""退群加群提示插件 - NoneBot2 版本

支持群成员加入和退出的通知功能，带有CD控制和配置管理
"""

from nonebot import on_notice, on_command, get_driver
from nonebot.adapters.onebot.v11 import Bot, Event, MessageSegment, GroupMessageEvent
from nonebot.typing import T_State
from nonebot.permission import Permission, SUPERUSER
from nonebot.plugin import PluginMetadata
import json
import time
import asyncio
from pathlib import Path
from typing import Dict, List

# 插件元数据
__plugin_meta__ = PluginMetadata(
    name="join_leave_notify",
    description="群成员加入和退出通知插件，支持CD控制和自定义配置",
    usage="""管理员命令：
/设置cd时间 [秒数] - 设置本群的CD时间间隔
/设置欢迎消息 [消息内容] - 设置本群的欢迎消息

功能说明：
- 新成员加入时发送欢迎消息
- 成员退出时进行30分钟汇总统计
- 支持每群独立配置CD时间和欢迎消息
- 仅管理员和超级用户可修改配置""",
    supported_adapters={"~onebot.v11"}
)

# 配置类
class Config:
    # 插件执行优先级
    priority = 10
    
    # 默认CD时间（秒）
    default_cd_time = 300
    
    # 默认欢迎消息
    default_welcome_msg = "新人记得看群公告"

    def __init__(self):
        # 获取全局配置
        driver = get_driver()
        global_config = driver.config
        self.superusers = global_config.superusers
        
        # 配置文件路径
        self.config_file = Path("data/join_leave_config.json")
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        
        # 初始化配置文件
        if not self.config_file.exists():
            self._init_config_file()
    
    def _init_config_file(self):
        """初始化配置文件"""
        default_config = {
            "groups": {}
        }
        with open(self.config_file, 'w', encoding='utf-8') as f:
            json.dump(default_config, f, ensure_ascii=False, indent=4)
    
    def load_config(self):
        """加载配置"""
        if self.config_file.exists():
            with open(self.config_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        return {"groups": {}}
    
    def save_config(self, config_data):
        """保存配置"""
        with open(self.config_file, 'w', encoding='utf-8') as f:
            json.dump(config_data, f, ensure_ascii=False, indent=4)
    
    def get_group_config(self, group_id: str):
        """获取指定群的配置"""
        config = self.load_config()
        group_config = config["groups"].get(group_id, {})
        
        # 返回群组配置，如果未设置则返回默认值
        return {
            "cd_time": group_config.get("cd_time", self.default_cd_time),
            "welcome_msg": group_config.get("welcome_msg", self.default_welcome_msg),
            "last_message_time": group_config.get("last_message_time", 0)
        }
    
    def update_group_cd_time(self, group_id: str, cd_time: int):
        """更新群组CD时间"""
        config = self.load_config()
        if "groups" not in config:
            config["groups"] = {}
        if group_id not in config["groups"]:
            config["groups"][group_id] = {}
        config["groups"][group_id]["cd_time"] = cd_time
        self.save_config(config)
    
    def update_group_welcome_msg(self, group_id: str, welcome_msg: str):
        """更新群组欢迎消息"""
        config = self.load_config()
        if "groups" not in config:
            config["groups"] = {}
        if group_id not in config["groups"]:
            config["groups"][group_id] = {}
        config["groups"][group_id]["welcome_msg"] = welcome_msg
        self.save_config(config)
    
    def update_last_message_time(self, group_id: str, timestamp: float):
        """更新群组最后消息时间"""
        config = self.load_config()
        if "groups" not in config:
            config["groups"] = {}
        if group_id not in config["groups"]:
            config["groups"][group_id] = {}
        config["groups"][group_id]["last_message_time"] = timestamp
        self.save_config(config)

# 创建配置实例
plugin_config = Config()

# 定义管理员或超级用户权限
async def is_group_admin_or_superuser(bot: Bot, event: GroupMessageEvent) -> bool:
    """检查用户是否为群管理员、群主或超级用户"""
    if not isinstance(event, GroupMessageEvent):
        return False
    
    # 检查是否为群管理员或群主
    try:
        member_info = await bot.get_group_member_info(
            group_id=event.group_id,
            user_id=event.user_id,
            no_cache=True
        )
        role = member_info.get('role')
        if role in ["admin", "owner"]:
            return True
    except Exception:
        pass
    
    # 检查是否为超级用户
    superusers = getattr(get_driver().config, 'superusers', set())
    return str(event.user_id) in superusers

GROUP_ADMIN_OR_SUPERUSER = Permission(is_group_admin_or_superuser)

# 存储每个群的退群事件缓存
leave_events_cache: Dict[str, List[dict]] = {}
# 存储每个群的下次发送时间
next_send_time: Dict[str, float] = {}

# 管理员命令：设置CD时间
set_cd_time_cmd = on_command("设置cd时间", aliases={"set_cd_time"}, priority=plugin_config.priority+1, block=True, permission=GROUP_ADMIN_OR_SUPERUSER)

@set_cd_time_cmd.handle()
async def handle_set_cd_time(bot: Bot, event: GroupMessageEvent, state: T_State):
    # 获取命令参数
    raw_command = state.get('_prefix', {}).get('raw_command', '')
    args = str(event.get_message()).strip()
    
    # 从完整消息中去除命令部分，获取参数
    if args.startswith(raw_command):
        args = args[len(raw_command):].strip()
    
    # 检查参数
    if not args:
        await set_cd_time_cmd.finish("请提供CD时间（秒）\n例如：/设置cd时间 60")
        return
    
    try:
        cd_time = int(args)
        if cd_time < 0:
            await set_cd_time_cmd.finish("CD时间必须是正整数")
            return
    except ValueError:
        await set_cd_time_cmd.finish("CD时间必须是一个有效的数字")
        return
    
    # 获取群组ID
    group_id = str(event.group_id)
    
    # 保存配置
    plugin_config.update_group_cd_time(group_id, cd_time)
    await set_cd_time_cmd.finish(f"已将本群CD时间设置为 {cd_time} 秒")

# 管理员命令：设置欢迎消息
set_welcome_msg_cmd = on_command("设置欢迎消息", aliases={"set_welcome_msg"}, priority=plugin_config.priority+1, block=True, permission=GROUP_ADMIN_OR_SUPERUSER)

@set_welcome_msg_cmd.handle()
async def handle_set_welcome_msg(bot: Bot, event: GroupMessageEvent, state: T_State):
    # 获取命令参数
    raw_command = state.get('_prefix', {}).get('raw_command', '')
    args = str(event.get_message()).strip()
    
    # 从完整消息中去除命令部分，获取参数
    if args.startswith(raw_command):
        args = args[len(raw_command):].strip()
    
    # 检查参数
    if not args:
        await set_welcome_msg_cmd.finish("请提供欢迎消息内容\n例如：/设置欢迎消息 欢迎新成员加入本群！")
        return

    # 获取群组ID
    group_id = str(event.group_id)

    # 保存配置
    plugin_config.update_group_welcome_msg(group_id, args)
    await set_welcome_msg_cmd.finish(f"已将本群欢迎消息设置为：\n{args}")

# 检查是否可以发送消息（CD检查）- 仅用于入群消息
def check_join_cd(group_id: str) -> bool:
    current_time = time.time()
    group_config = plugin_config.get_group_config(group_id)
    last_time = group_config.get("last_message_time", 0)
    
    cd_time = group_config.get("cd_time", plugin_config.default_cd_time)
    
    if current_time - last_time >= cd_time:
        # 更新最后一次消息时间
        plugin_config.update_last_message_time(group_id, current_time)
        return True
    else:
        return False

# 处理退群事件缓存
async def delayed_leave_handler(bot: Bot, group_id: str):
    """处理退群事件通知，每30分钟发送一次汇总"""
    # 等待30分钟
    await asyncio.sleep(30 * 60)
    
    # 检查缓存是否存在以及是否有事件
    if group_id in leave_events_cache and len(leave_events_cache[group_id]) > 0:
        leave_count = len(leave_events_cache[group_id])
        
        if leave_count <= 10:
            # 如果退群人数不超过10人，获取每个人的昵称和QQ号
            leave_details = []
            for event_data in leave_events_cache[group_id]:
                try:
                    user_info = await bot.get_stranger_info(user_id=event_data['user_id'])
                    nickname = user_info.get('nickname', f"QQ_{event_data['user_id']}")
                    leave_details.append(f"{nickname}({event_data['user_id']})")
                except Exception:
                    # 如果获取不到用户信息，使用QQ号作为名称
                    leave_details.append(f"QQ_{event_data['user_id']}({event_data['user_id']})")
            
            # 格式化消息
            leave_list_str = ", ".join(leave_details)
            message = f"过去30分钟内有 {leave_count} 名成员离开本群: {leave_list_str}"
        else:
            # 如果退群人数超过10人，只显示数量
            message = f"过去30分钟内有 {leave_count} 名成员离开本群"
        
        # 清空缓存
        del leave_events_cache[group_id]
        
        # 更新下次发送时间
        next_send_time[group_id] = time.time() + 30 * 60
        
        # 发送汇总消息
        try:
            await bot.send_group_msg(
                group_id=int(group_id),
                message=message
            )
        except Exception as e:
            print(f"发送退群汇总消息失败: {e}")

# 通报加群与退群
join_and_leave = on_notice(priority=plugin_config.priority)

@join_and_leave.handle()
async def handle_first_receive(bot: Bot, event: Event):
    try:
        ids = event.get_session_id()
    except:
        pass
    # 如果读取正常没有出错，因为有些notice格式不支持session
    else:
        # 如果这是一条群聊信息
        if ids.startswith("group"):
            _, group_id, user_id = event.get_session_id().split("_")
            
            # 只对列表中的群使用
            description = event.get_event_description()
            values = json.loads(description.replace("'", '"'))
            # 有新人加群
            if values['notice_type'] == 'group_increase':
                # 对入群消息进行CD检查
                if not check_join_cd(group_id):
                    return
                
                # 获取群组特定的欢迎消息
                group_config = plugin_config.get_group_config(group_id)
                welcome_msg = group_config.get("welcome_msg", plugin_config.default_welcome_msg)
                await join_and_leave.finish(welcome_msg)
                    
            # 有人退群
            elif values['notice_type'] == 'group_decrease':                    
                # 初始化缓存
                if group_id not in leave_events_cache:
                    leave_events_cache[group_id] = []
                            
                # 添加退群事件到缓存
                leave_events_cache[group_id].append({
                    'timestamp': time.time(),
                    'user_id': values['user_id'],
                    'operator_id': values.get('operator_id'),  # 踢人操作者ID，如果没有则是自己退群
                    'sub_type': values['sub_type']
                })
                            
                # 检查是否已经有计划的任务，如果没有则启动新任务
                current_time = time.time()
                if group_id not in next_send_time or current_time >= next_send_time[group_id]:
                    # 设置下一次发送时间为30分钟之后
                    next_send_time[group_id] = current_time + 30 * 60
                    # 启动延迟处理任务
                    asyncio.create_task(delayed_leave_handler(bot, group_id))