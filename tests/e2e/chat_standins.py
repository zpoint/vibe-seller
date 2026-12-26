"""Every platform's stand-in. The interaction tests run against each."""

from tests.e2e.chat_standin_wecom import WeComStandIn

STAND_INS = [WeComStandIn]
