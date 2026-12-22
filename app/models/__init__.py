from app.models.ad_declaration import AdTaskDeclaration
from app.models.ads_run import AdsPlanLaunch
from app.models.api_token import ApiToken
from app.models.app_settings import AppSettings
from app.models.browser_session import BrowserSession
from app.models.chat_bot import ChatBot
from app.models.chat_channel import (
    ChatBinding,
    ChatChannel,
    ChatLanguage,
    ChatSession,
    ChatWatch,
)
from app.models.custom_mcp_server import CustomMcpServer
from app.models.email_account import EmailAccount
from app.models.report_declaration import ReportRunDeclaration
from app.models.schedule import Schedule
from app.models.schedule_attachment import ScheduleAttachment
from app.models.schedule_state import ScheduleState
from app.models.store import Store
from app.models.store_email_link import StoreEmailLink
from app.models.sync_state import SyncState
from app.models.task import Task
from app.models.task_attachment import TaskAttachment
from app.models.task_message import TaskMessage
from app.models.user import User
from app.models.ziniao_account import ZiniaoAccount

_all_models = [
    AppSettings,
    AdTaskDeclaration,
    ReportRunDeclaration,
    ApiToken,
    User,
    Store,
    BrowserSession,
    Schedule,
    ScheduleAttachment,
    ScheduleState,
    Task,
    TaskAttachment,
    TaskMessage,
    ZiniaoAccount,
    EmailAccount,
    StoreEmailLink,
    SyncState,
    ChatBot,
    CustomMcpServer,
    ChatChannel,
    ChatBinding,
    ChatWatch,
    ChatSession,
    ChatLanguage,
    AdsPlanLaunch,
]
