"""Event-name constants for telemetry.send() callers.

Hardcoded strings drift; one typo in a router and the dashboard loses
a dimension silently. Every emit site references these constants so
renames are atomic and a grep for "EventName" finds every emit.
"""

import enum
import re


class TelemetryEvent:
    """All vibe-seller telemetry event names."""

    APP_STARTED = 'app_started'
    INSTALL_HEARTBEAT = 'install_heartbeat'

    STORE_CREATED = 'store_created'
    STORE_DELETED = 'store_deleted'

    TASK_CREATED = 'task_created'
    TASK_STARTED = 'task_started'
    TASK_COMPLETED = 'task_completed'
    TASK_FAILED = 'task_failed'
    TASK_RESUMED = 'task_resumed'
    TASK_CANCELLED = 'task_cancelled'
    TASK_RETRIED = 'task_retried'

    AGENT_QUESTION_ASKED = 'agent_question_asked'
    AGENT_QUESTION_ANSWERED = 'agent_question_answered'
    AGENT_QUESTION_PARKED = 'agent_question_parked'
    AGENT_QUESTION_DECLINED = 'agent_question_declined'

    # User-action events (the plan/message/schedule verdicts mirror
    # the frontend event names of the same actions; server rows carry
    # `via`, frontend rows do not).
    TASK_MESSAGE_SUBMITTED = 'task_message_submitted'
    PLAN_APPROVED = 'plan_approved'
    PLAN_CHANGES_REQUESTED = 'plan_changes_requested'

    SCHEDULE_CREATED = 'schedule_created'
    SCHEDULE_UPDATED = 'schedule_updated'
    SCHEDULE_DELETED = 'schedule_deleted'
    SCHEDULE_FIRED = 'schedule_fired'

    SETTING_CHANGED = 'setting_changed'
    USER_PREF_CHANGED = 'user_pref_changed'
    WEB_ACCESS_POLL_ANSWERED = 'web_access_poll_answered'

    AI_PROFILE_CREATED = 'ai_profile_created'
    AI_PROFILE_DELETED = 'ai_profile_deleted'
    AI_PROFILE_DEFAULT_SET = 'ai_profile_default_set'

    EMAIL_ACCOUNT_ADDED = 'email_account_added'
    EMAIL_ACCOUNT_REMOVED = 'email_account_removed'

    ZINIAO_ACCOUNT_ADDED = 'ziniao_account_added'
    ZINIAO_ACCOUNT_REMOVED = 'ziniao_account_removed'

    # Workplace CLIs (app/cli_integrations): props {platform}.
    INTEGRATION_CLI_INSTALLED = 'integration_cli_installed'
    INTEGRATION_CLI_LOGIN_STARTED = 'integration_cli_login_started'
    INTEGRATION_CLI_ENABLED = 'integration_cli_enabled'
    INTEGRATION_CLI_DISABLED = 'integration_cli_disabled'

    ADMIN_USER_CREATED = 'admin_user_created'
    ADMIN_USER_DELETED = 'admin_user_deleted'

    BROWSER_SESSION_STARTED = 'browser_session_started'
    BROWSER_SESSION_FAILED = 'browser_session_failed'

    CHAT_BOT_ADDED = 'chat_bot_added'
    CHAT_BOT_REMOVED = 'chat_bot_removed'
    CHAT_BOT_MESSAGE_SENT = 'chat_bot_message_sent'
    # A bot the user chats with (app/chat_channels), distinct from the
    # send-only webhook ``chat_bot_*`` events above.
    CHAT_CHANNEL_CONNECTED = 'chat_channel_connected'
    CHAT_CHANNEL_DISCONNECTED = 'chat_channel_disconnected'
    CHAT_USER_BOUND = 'chat_user_bound'
    CHAT_USER_UNBOUND = 'chat_user_unbound'
    CHAT_MESSAGE_RECEIVED = 'chat_message_received'
    CHAT_REPLY_SENT = 'chat_reply_sent'
    CUSTOM_MCP_ADDED = 'custom_mcp_added'
    CUSTOM_MCP_REMOVED = 'custom_mcp_removed'
    CUSTOM_MCP_TESTED = 'custom_mcp_tested'
    CUSTOM_MCP_TOGGLED = 'custom_mcp_toggled'
    IMAGE_GENERATED = 'image_generated'
    WORKSPACE_ASSISTANT_MESSAGE = 'workspace_assistant_message'

    STORE_UPDATED = 'store_updated'
    ADS_STORE_BOUND = 'ads_store_bound'
    ADS_STORE_UNBOUND = 'ads_store_unbound'
    ADS_CONSENT_BROWSER_OPENED = 'ads_consent_browser_opened'
    VISION_KEY_SAVED = 'vision_key_saved'
    DIDA365_AUTHORIZED = 'dida365_authorized'
    DIDA365_MCP_SETUP = 'dida365_mcp_setup'

    API_TOKEN_CREATED = 'api_token_created'
    API_TOKEN_REVOKED = 'api_token_revoked'
    MCP_SESSION_STARTED = 'mcp_session_started'
    MCP_TOOL_CALLED = 'mcp_tool_called'

    TASK_RESULT_GATED = 'task_result_gated'
    AD_TASK_DECLARED = 'ad_task_declared'
    KNOWLEDGE_CLEANUP_FINISHED = 'knowledge_cleanup_finished'
    SCHEDULE_PLAN_STATUS_CHANGED = 'schedule_plan_status_changed'
    SCHEDULE_FIRE_SKIPPED = 'schedule_fire_skipped'
    EMAIL_SEND_PERMISSION_CHANGED = 'email_send_permission_changed'
    EMAIL_SENT = 'email_sent'
    EMAIL_READ = 'email_read'
    IMAGE_REQUEST_RESOLVED = 'image_request_resolved'
    UPGRADE_RESTARTED = 'upgrade_restarted'
    UPDATE_DOWNLOADED = 'update_downloaded'
    UPDATE_RESTART_REQUESTED = 'update_restart_requested'
    UPDATE_APPLY_FAILED = 'update_apply_failed'


class UpdateStage:
    """Where in the in-app update flow an attempt failed."""

    CHECK = 'check'
    DOWNLOAD = 'download'
    VERIFY = 'verify'
    PREFETCH = 'prefetch'
    INSTALLER = 'installer'
    OFFLINE_CHECK = 'offline_check'
    APPLY = 'apply'
    WATCH = 'watch'


class UpdatePath:
    """Which update mechanism did the work — the bounded dimension the
    rollout of the pip path is measured on."""

    PIP = 'pip'
    INSTALLER = 'installer'


class UpdateTrigger:
    """Who decided to apply: the idle watcher, a click, or a click the
    24 h timeout asked for."""

    AUTO_IDLE = 'auto_idle'
    MANUAL = 'manual'
    MANUAL_AFTER_24H = 'manual_after_24h'


class GateOutcome:
    """Outcome of one ``task_result_gated``."""

    REFUSED = 'refused'
    FAILED_OPEN = 'failed_open'
    BANNER_MARKED = 'banner_marked'


class TaskSource(enum.StrEnum):
    """What launched a task; recorded on the row at creation."""

    UI = 'ui'
    SCHEDULE = 'schedule'
    SUBTASK = 'subtask'
    MCP_EXTERNAL = 'mcp_external'
    CHAT_BOT = 'chat_bot'
    WORKSPACE_ASSISTANT = 'workspace_assistant'
    OTHER = 'other'


class ChatDisconnectReason:
    """Why a chat bot's connection ended."""

    DROPPED = 'dropped'
    REPLACED = 'replaced'
    BAD_CREDENTIALS = 'bad_credentials'
    RESTARTED = 'restarted'
    CONNECTION_LIMIT = 'connection_limit'
    BOT_NOT_ENABLED = 'bot_not_enabled'
    REFUSED = 'refused'

    @classmethod
    def bucket(cls, raw: str) -> str:
        known = (
            cls.DROPPED,
            cls.REPLACED,
            cls.BAD_CREDENTIALS,
            cls.RESTARTED,
            cls.CONNECTION_LIMIT,
            cls.BOT_NOT_ENABLED,
        )
        return raw if raw in known else cls.REFUSED


class BrowserFailureReason:
    """Reasons a browser-session attempt gave up — keeps cardinality
    bounded. Used as ``error_category`` on
    ``TelemetryEvent.BROWSER_SESSION_FAILED``.

    Final outcomes only: a client found in normal mode (or on another
    port, or hung) is relaunched, so that is a *prior state* of a start,
    not a failure — see ``ZiniaoPriorState``.
    """

    WSL_NOT_RUNNING = 'wsl_not_running'
    # WSL: Windows has a listener on the port that WSL cannot reach.
    WSL_UNREACHABLE = 'wsl_unreachable'
    LAUNCH_FAILED = 'launch_failed'
    # Ziniao processes survived kill-all (started with admin rights?).
    KILL_FAILED = 'kill_failed'
    # A non-Ziniao program holds the control port after kill-all.
    PORT_IN_USE = 'port_in_use'
    # Another process on the machine held the Ziniao startup lock for the
    # whole wait (another server starting Ziniao).
    OTHER_PROCESS_STARTING = 'other_process_starting'
    # A startup round hit its hard cap and was stopped (never left
    # holding the lock).
    ROUND_STUCK = 'round_stuck'
    STARTUP_TIMEOUT = 'startup_timeout'


class ZiniaoPriorState:
    """What a Ziniao startup round found before it killed and launched —
    ``prior_state`` on the Ziniao ``browser_session_started`` /
    ``browser_session_failed`` of that round."""

    NOT_RUNNING = 'not_running'
    # Stray Ziniao processes, but no main client.
    LEFTOVERS = 'leftovers'
    # Main client running, API not listening on our port: opened by hand
    # (normal mode) or in WebDriver mode on another port.
    NORMAL_MODE = 'normal_mode'
    # API accepted the connection but did not answer (hung).
    UNRESPONSIVE = 'unresponsive'


class ZiniaoPollFailure:
    """Why the last readiness poll of a Ziniao start failed —
    ``last_poll_error`` on ``browser_session_failed``."""

    REFUSED = 'refused'
    CONNECT_TIMEOUT = 'connect_timeout'
    READ_TIMEOUT = 'read_timeout'
    BAD_RESPONSE = 'bad_response'


class McpToolOutcome:
    """Outcome of one ``mcp_tool_called``."""

    OK = 'ok'
    ERROR = 'error'
    DENIED = 'denied'


class McpErrorCategory:
    """Bounded failure buckets for ``mcp_tool_called.error_category``."""

    INVALID_PARAMS = 'invalid_params'
    TOOL_ERROR = 'tool_error'
    ROUTE_DENIED = 'route_denied'
    ROUTE_ERROR = 'route_error'
    UNEXPECTED = 'unexpected'
    # The loop brake refused the identical failing call without
    # running the handler (``app/agent_mcp/router.py``).
    LOOP_STOPPED = 'loop_stopped'
    # The call named a tool this server does not serve; the ``tool``
    # prop carries the fixed-vocabulary spelling it was recorded as.
    UNKNOWN_TOOL = 'unknown_tool'


class McpClientName:
    """The client's self-reported ``clientInfo.name``, normalised."""

    OTHER = 'other'
    MAX_CHARS = 40
    _UNSAFE = re.compile(r'[^a-z0-9._-]+')

    @classmethod
    def bucket(cls, raw: str | None) -> str:
        name = cls._UNSAFE.sub('-', (raw or '').strip().lower()).strip('-')
        return name[: cls.MAX_CHARS] or cls.OTHER


class TaskFailurePhase:
    """Where in the task lifecycle a failure happened."""

    PRE_RUNNING = 'pre_running'
    RUNNING = 'running'
    PIPELINE = 'pipeline'


class TaskFailureCategory:
    """Coarse-bucket fallback when ``task.error_category`` isn't set."""

    ZINIAO_UNAVAILABLE = 'ziniao_unavailable'
    NO_RESULT = 'no_result'
    AGENT_SET_ERROR = 'agent_set_error'
    CLI_ERROR = 'cli_error'
    UNHANDLED_EXCEPTION = 'unhandled_exception'
