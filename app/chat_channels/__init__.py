"""Chat with Vibe Seller from a workplace IM (two-way).

The other direction from ``app/notifiers`` (group webhooks, send only):
a bot the user owns holds an outbound long connection, so no public
address is needed. A platform is one :class:`~app.chat_channels.base.
ChatAdapter`; binding, the agent conversation and task notifications are
shared (``manager.py``).

Release-readiness touch: no behaviour change; this path triggers every
approval-gated CI suite (CI e2e, Chatbot E2E, Windows Installer).
"""
