"""Where each store browser keeps a login, and what it does differently.

For the agent: the line of a store's own browser goes into every task of
that store, beside the general sign-in rule
(``app/prompts/browser_failure_rules.md``), so a question to the user can
say where to save what is missing. Only what was seen in the client or its
own help belongs here. Keyed like the vendor registry.
"""

LOGIN_NOTES: dict[str, str] = {
    'bitbrowser': (
        'the user saves the account and password in the BitBrowser client, '
        'in this profile. It fills in no 2FA code, even with the key saved '
        'there, and hosts no passkeys: the user does those steps in the '
        'window, do not offer to save them.'
    ),
    'feikua': (
        'the user saves the account and password in the Feikua client under '
        '「编辑店铺」 (「店铺账号」, 「店铺密码」) and the 2FA key under 「店铺管理 → 二步验证」, then '
        'the store has to be opened again. On macOS the script can press '
        'the hosted passkey only while the screen is unlocked and when '
        'macOS allows Vibe Seller to control the computer (Accessibility): '
        'name both when it could not. A page saying 「该网站暂不支持访问」 is not a '
        'login problem: the Feikua account needs real-name verification to '
        'open that website.'
    ),
    'wenmai': (
        'the user saves the account and password in the Wenmai client under '
        '「编辑」 of this store, and the 2FA key and the passkey under its 「更多」 '
        'menu (「验证管理」, 「passkey管理」).'
    ),
    'yuehulian': (
        'the user saves the account and password in the Yuehulian client, '
        'in the settings of this store, and is filled in only on the '
        'website address set there: when the script finds nothing filled, '
        'run it once more with the address the user gave, or else with the '
        'other address of that marketplace. It cannot keep a 2FA key: the '
        'user enters that code in the window, do not offer to save it.'
    ),
    'zhanfu': (
        'the user saves the account and password in the Zhanfu client, in '
        'the settings of this store. It hosts passkeys for Amazon and '
        'Microsoft pages only.'
    ),
    'ziniao': (
        'the user saves the account, password, 2FA key and passkey in the '
        'Ziniao client, on this account (「账号详情」). More about it: '
        '`knowledge/project/common/ziniao-browser.md`.'
    ),
}
