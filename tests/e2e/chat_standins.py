"""Every platform's stand-in. The interaction tests run against each."""

from tests.e2e.chat_standin_dingtalk import DingTalkStandIn
from tests.e2e.chat_standin_feishu import FeishuStandIn
from tests.e2e.chat_standin_slack import SlackStandIn
from tests.e2e.chat_standin_wecom import WeComStandIn

STAND_INS = [WeComStandIn, FeishuStandIn, DingTalkStandIn, SlackStandIn]
