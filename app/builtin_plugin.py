"""The OSS builtin plugin — core registers itself through the registry.

Every gate, PreToolUse guard, browser backend, and skill source that
ships in OSS core is registered here, through the exact same
:class:`~app.plugins.ExtensionContext` API a plugin uses. This
dogfoods the contract (the registry is never empty) and is the single
place core's contributions are declared.

Core registers only its own, customer-agnostic contributions. Customer
gates/guards/skills (e.g. ad-audit completeness for a specific platform,
a money-transfer guard) arrive via externally-installed plugin wheels,
never from here.
"""

from __future__ import annotations

from app.ai.bash_safety import check_bid_value_shape, check_dangerous_kill
from app.ai.image_guards import check_local_image_edit
from app.ai.stop_gates import (
    ad_changes,
    ad_coverage,
    listing_upload_gate as upload_verdict,
)
from app.browser.adapters.adspower_backend import (
    ADSPOWER_VENDOR,
    AdsPowerBackend,
)
from app.browser.adapters.bitbrowser import (
    BITBROWSER_VENDOR,
    BitBrowserBackend,
)
from app.browser.adapters.hubstudio import (
    HUBSTUDIO_VENDOR,
    HubStudioBackend,
)
from app.browser.adapters.wenmai import (
    WENMAI_VENDOR,
    WenmaiBackend,
)
from app.browser.adapters.yuehulian import (
    YUEHULIAN_VENDOR,
    YuehulianBackend,
)
from app.browser.chrome import CHROME_VENDOR, ChromeBackend
from app.browser.winchrome import WINCHROME_VENDOR, WinChromeBackend
from app.browser.ziniao import ZINIAO_VENDOR, ZiniaoBackend
from app.plugins import ExtensionContext, Plugin
from app.routers.yuehulian import router as yuehulian_compat_router


class BuiltinPlugin(Plugin):
    """OSS core, registered as the always-present builtin plugin.

    Note: core's own ``app/skills`` dir is synced directly by
    ``skills_sync`` (it is not a plugin contribution); plugins register
    ADDITIONAL skill dirs via ``ctx.register_skill_source``.
    """

    @property
    def name(self) -> str:
        return 'builtin'

    def install(self, ctx: ExtensionContext) -> None:
        self._install_gates(ctx)
        self._install_pretool_gates(ctx)
        self._install_browser_backends(ctx)

    @staticmethod
    def _install_gates(ctx: ExtensionContext) -> None:
        # Ad-audit gates stay core-registered for now (pending relocation
        # into amazon-ads/gates/). The review-collect gates now ship in
        # review-collect/gates/ and are discovered + loaded once by the
        # skill-gate loader at startup, so they are NOT registered here.
        ctx.register_gate('ad_changes', ad_changes)
        ctx.register_gate('ad_coverage', ad_coverage)
        # The listing upload verdict is skill-bound like these: only a
        # session that loaded amazon-listing (which declares
        # `gates: [upload_verdict]`) faces it. It used to run as an
        # unconditional probe of every task's workspace at every submit.
        ctx.register_gate('upload_verdict', upload_verdict)

    @staticmethod
    def _install_pretool_gates(ctx: ExtensionContext) -> None:
        # First deny wins: kill → bid value → local-image edit.
        ctx.register_pretool_gate(
            'Bash safety',
            lambda cmd, task_dir, catalog_read: check_dangerous_kill(cmd),
        )
        ctx.register_pretool_gate(
            'Bid-value sanity',
            lambda cmd, task_dir, catalog_read: check_bid_value_shape(
                cmd, task_dir
            ),
        )
        ctx.register_pretool_gate(
            'Local-image edit',
            lambda cmd, task_dir, catalog_read: check_local_image_edit(cmd),
        )

    @staticmethod
    def _install_browser_backends(ctx: ExtensionContext) -> None:
        # Every backend registers with its vendor spec where it has one:
        # the spec is what the generic routes / UI / manager read, so this
        # list is the single place core's vendors are declared.
        ctx.register_browser_backend('chrome', ChromeBackend, CHROME_VENDOR)
        ctx.register_browser_backend(
            'winchrome', WinChromeBackend, WINCHROME_VENDOR
        )
        ctx.register_browser_backend('ziniao', ZiniaoBackend, ZINIAO_VENDOR)
        ctx.register_browser_backend(
            'yuehulian', YuehulianBackend, YUEHULIAN_VENDOR
        )
        ctx.register_browser_backend(
            'adspower', AdsPowerBackend, ADSPOWER_VENDOR
        )
        ctx.register_browser_backend('wenmai', WenmaiBackend, WENMAI_VENDOR)
        ctx.register_browser_backend(
            'bitbrowser', BitBrowserBackend, BITBROWSER_VENDOR
        )
        ctx.register_browser_backend(
            'hubstudio', HubStudioBackend, HUBSTUDIO_VENDOR
        )
        # The /api/yuehulian compat aliases (see app/routers/yuehulian.py)
        # are a vendor contribution: mounting them here keeps main.py
        # vendor-neutral. They go away with that compat route.
        ctx.register_router(yuehulian_compat_router)
