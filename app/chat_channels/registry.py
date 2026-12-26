"""The platforms a chat bot can be connected on."""

from app.chat_channels.base import ChatAdapter
from app.chat_channels.dingtalk import DingTalkAdapter
from app.chat_channels.feishu import FeishuAdapter
from app.chat_channels.slack import SlackAdapter
from app.chat_channels.wecom import WeComAdapter

ADAPTERS: dict[str, type[ChatAdapter]] = {
    WeComAdapter.platform: WeComAdapter,
    FeishuAdapter.platform: FeishuAdapter,
    DingTalkAdapter.platform: DingTalkAdapter,
    SlackAdapter.platform: SlackAdapter,
}
