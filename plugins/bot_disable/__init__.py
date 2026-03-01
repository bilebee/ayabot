"""Bot功能禁用插件 - NoneBot2 版本

通过最高优先级实现在特定群组关闭bot功能的插件
支持管理员动态启用/禁用指定群组的bot响应
"""

from nonebot import on_command, on_message, get_driver
from nonebot.adapters.onebot.v11 import Bot, Event, GroupMessageEvent, PrivateMessageEvent
from nonebot.typing import T_State
from nonebot.permission import Permission, SUPERUSER
from nonebot.plugin import PluginMetadata
from nonebot.exception import IgnoredException
from nonebot.message import event_preprocessor
import json
from pathlib import Path
from typing import Set, Dict
from datetime import datetime, date

# 插件元数据
__plugin_meta__ = PluginMetadata(
    name="bot_disable",
    description="群组Bot功能禁用插件，支持动态控制bot在特定群组的响应",
    usage="""管理员命令：
/禁用bot [群号] - 在指定群组禁用bot功能
/启用bot [群号] - 在指定群组启用bot功能
/查看禁用群组 - 查看所有被禁用的群组列表

特殊命令：
/黙れ射命丸 - 临时禁用当前群bot功能（无需权限，本次运行有效）
/说话射命丸 - 解除当前群的所有禁用状态（包括临时禁用）

功能说明：
- 通过最高优先级事件预处理器拦截消息
- 被禁用的群组中bot不会响应任何命令和消息
- 永久禁用需要管理员权限，临时禁用无需权限
- 支持持久化配置存储（永久禁用）和内存存储（临时禁用）
- Bot重启后临时禁用状态会丢失""",
    supported_adapters={"~onebot.v11"}
)

# 配置管理类
class BotDisableConfig:
    def __init__(self):
        
        # 获取全局配置
        driver = get_driver()
        global_config = driver.config
        self.superusers = global_config.superusers
        
        # 配置文件路径
        self.config_file = Path("data/bot_disable_config.json")
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        
        # 初始化配置文件
        if not self.config_file.exists():
            self._init_config_file()
            
        # 加载禁用群组列表
        self.disabled_groups: Set[str] = set()
        self.temporary_disabled_groups: Dict[str, str] = {}  # 群号:禁用时间戳
        self._load_disabled_groups()
    
    def _init_config_file(self):
        """初始化配置文件"""
        default_config = {
            "disabled_groups": [],
            "temporary_disabled_groups": {}
        }
        with open(self.config_file, 'w', encoding='utf-8') as f:
            json.dump(default_config, f, ensure_ascii=False, indent=4)
    
    def _load_disabled_groups(self):
        """加载禁用群组列表"""
        if self.config_file.exists():
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                    self.disabled_groups = set(config.get("disabled_groups", []))
                    # 临时禁用状态只存在于内存中，不从配置文件加载
                    self.temporary_disabled_groups = {}
            except Exception as e:
                print(f"加载禁用群组配置失败: {e}")
                self.disabled_groups = set()
                self.temporary_disabled_groups = {}
    
    def _save_disabled_groups(self):
        """保存禁用群组列表"""
        try:
            config = {
                "disabled_groups": list(self.disabled_groups),
                "temporary_disabled_groups": self.temporary_disabled_groups
            }
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(config, f, ensure_ascii=False, indent=4)
        except Exception as e:
            print(f"保存禁用群组配置失败: {e}")
    
    def disable_group(self, group_id: str) -> bool:
        """禁用指定群组"""
        if group_id not in self.disabled_groups:
            self.disabled_groups.add(group_id)
            self._save_disabled_groups()
            return True
        return False
    
    def enable_group(self, group_id: str) -> bool:
        """启用指定群组"""
        if group_id in self.disabled_groups:
            self.disabled_groups.remove(group_id)
            self._save_disabled_groups()
            return True
        return False
    
    def is_group_disabled(self, group_id: str) -> bool:
        """检查群组是否被禁用"""
        return group_id in self.disabled_groups
    
    def get_disabled_groups(self) -> list:
        """获取所有被禁用的群组列表"""
        return list(self.disabled_groups)
    
    def temporary_disable_group(self, group_id: str) -> bool:
        """临时禁用指定群组（内存记录，不持久化）"""
        timestamp = datetime.now().isoformat()
        if group_id not in self.temporary_disabled_groups:
            self.temporary_disabled_groups[group_id] = timestamp
            return True
        return False
    
    def is_group_temporarily_disabled(self, group_id: str) -> bool:
        """检查群组是否被临时禁用"""
        return group_id in self.temporary_disabled_groups
    
    def remove_temporary_disable(self, group_id: str) -> bool:
        """移除群组的临时禁用状态"""
        if group_id in self.temporary_disabled_groups:
            del self.temporary_disabled_groups[group_id]
            return True
        return False
    
    def get_temporary_disabled_groups(self) -> list:
        """获取所有临时禁用的群组列表"""
        return list(self.temporary_disabled_groups.keys())

# 创建配置实例
plugin_config = BotDisableConfig()

# 权限检查函数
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

# 最高优先级的事件预处理器 - 核心拦截逻辑
@event_preprocessor
async def bot_disable_interceptor(bot: Bot, event: Event, state: T_State):
    """Bot功能禁用拦截器
    
    在所有其他插件处理消息之前检查群组状态
    如果群组被禁用，检查是否为开启指令，否则抛出IgnoredException阻止后续处理
    """
    # 只处理群消息
    if not isinstance(event, GroupMessageEvent):
        return
    
    group_id = str(event.group_id)
    
    # 检查群组是否被禁用（包括永久和临时禁用）
    if (plugin_config.is_group_disabled(group_id) or 
        plugin_config.is_group_temporarily_disabled(group_id)):
        
        # 获取消息内容，检查是否为开启指令
        message_text = str(event.get_message()).strip()
        
        # 定义开启指令关键词
        enable_commands = ["启用bot", "enable_bot", "说话射命丸"]
        
        # 检查是否包含开启指令
        is_enable_command = any(cmd in message_text for cmd in enable_commands)
        
        # 如果不是开启指令，则阻止处理
        if not is_enable_command:
            raise IgnoredException("Bot功能在该群组已被禁用")
        # 如果是开启指令，则允许通过，让对应的命令处理器处理

# 管理员命令：禁用bot功能
disable_bot_cmd = on_command("禁用bot", aliases={"disable_bot", "闭嘴射命丸"}, 
                           priority=1, 
                           block=True, 
                           permission=GROUP_ADMIN_OR_SUPERUSER)

@disable_bot_cmd.handle()
async def handle_disable_bot(bot: Bot, event: GroupMessageEvent, state: T_State):
    # 获取命令参数
    raw_command = state.get('_prefix', {}).get('raw_command', '')
    args = str(event.get_message()).strip()
    
    # 从完整消息中去除命令部分，获取参数
    if args.startswith(raw_command):
        args = args[len(raw_command):].strip()
    
    # 检查用户权限
    superusers = getattr(get_driver().config, 'superusers', set())
    is_superuser = str(event.user_id) in superusers
    
    # 如果没有指定群号，默认为当前群
    if not args:
        group_id = str(event.group_id)
    else:
        # 非超级用户不能指定群号
        if not is_superuser:
            await disable_bot_cmd.finish("仅超级用户可指定群号进行操作")
            return
        try:
            group_id = str(int(args))  # 验证群号格式
        except ValueError:
            await disable_bot_cmd.finish("请输入正确的群号")
            return
    
    # 执行禁用操作
    if plugin_config.disable_group(group_id):
        await disable_bot_cmd.finish(f"已在群 {group_id} 中禁用bot功能")
    else:
        await disable_bot_cmd.finish(f"群 {group_id} 的bot功能已经是禁用状态")

# 管理员命令：启用bot功能
enable_bot_cmd = on_command("启用bot", aliases={"enable_bot", "说话射命丸"}, 
                          priority=1, 
                          block=True, 
                          permission=GROUP_ADMIN_OR_SUPERUSER)

@enable_bot_cmd.handle()
async def handle_enable_bot(bot: Bot, event: GroupMessageEvent, state: T_State):
    # 获取命令参数
    raw_command = state.get('_prefix', {}).get('raw_command', '')
    args = str(event.get_message()).strip()
    
    # 从完整消息中去除命令部分，获取参数
    if args.startswith(raw_command):
        args = args[len(raw_command):].strip()
    
    # 检查用户权限
    superusers = getattr(get_driver().config, 'superusers', set())
    is_superuser = str(event.user_id) in superusers
    
    # 如果没有指定群号，默认为当前群
    if not args:
        group_id = str(event.group_id)
    else:
        # 非超级用户不能指定群号
        if not is_superuser:
            await enable_bot_cmd.finish("仅超级用户可指定群号进行操作")
            return
        try:
            group_id = str(int(args))  # 验证群号格式
        except ValueError:
            await enable_bot_cmd.finish("请输入正确的群号")
            return
    
    # 执行启用操作（同时移除永久和临时禁用）
    permanent_enabled = plugin_config.enable_group(group_id)
    
    # 检查并移除临时禁用
    temporary_enabled = plugin_config.remove_temporary_disable(group_id)
    
    # 返回结果
    if permanent_enabled or temporary_enabled:
        if permanent_enabled and temporary_enabled:
            await enable_bot_cmd.finish(f"ayaya")
        elif permanent_enabled:
            await enable_bot_cmd.finish(f"ayaya")
        else:
            await enable_bot_cmd.finish(f"ayaya")
    else:
        await enable_bot_cmd.finish(f"ayaya")

# 特殊命令：临时禁用bot功能（无需权限检查）
temporary_disable_cmd = on_command("黙れ射命丸", priority=1, block=True)

@temporary_disable_cmd.handle()
async def handle_temporary_disable(bot: Bot, event: GroupMessageEvent):
    group_id = str(event.group_id)
    
    # 执行临时禁用操作
    if plugin_config.temporary_disable_group(group_id):
        await temporary_disable_cmd.finish(f"ayaya")
    else:
        await temporary_disable_cmd.finish(f"ayaya")

# 管理员命令：查看禁用群组列表
show_disabled_cmd = on_command("查看禁用群组", aliases={"show_disabled_groups"}, 
                             priority=1, 
                             block=True, 
                             permission=GROUP_ADMIN_OR_SUPERUSER)

@show_disabled_cmd.handle()
async def handle_show_disabled(bot: Bot, event: GroupMessageEvent):
    disabled_groups = plugin_config.get_disabled_groups()
    temporary_disabled_groups = plugin_config.get_temporary_disabled_groups()
    
    if not disabled_groups and not temporary_disabled_groups:
        await show_disabled_cmd.finish("当前没有被禁用的群组")
    else:
        result = []
        if disabled_groups:
            permanent_list = "\n".join([f"- {gid} (永久禁用)" for gid in sorted(disabled_groups)])
            result.append(f"永久禁用的群组：\n{permanent_list}")
        if temporary_disabled_groups:
            temp_list = "\n".join([f"- {gid} (临时禁用)" for gid in sorted(temporary_disabled_groups)])
            result.append(f"临时禁用的群组：\n{temp_list}")
        
        await show_disabled_cmd.finish("\n\n".join(result))