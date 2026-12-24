"""«/» menyusi: har bir buyruqning ishlovchisi bor, adminlarga to'liq ro'yxat, boshqalarga faqat /start."""
import asyncio
import re
from types import SimpleNamespace

import bot_commands
import config
from handlers import all_routers
from handlers.start import HELP


def _registered() -> set[str]:
    names = set()
    for r in all_routers:
        for h in r.message.handlers:
            for f in h.filters or []:
                cmds = getattr(f.callback, "commands", None)
                for c in cmds or ():
                    names.add(getattr(c, "command", c))
    return names | {"start"}


def test_every_menu_command_has_a_handler():
    have = _registered()
    missing = [c for c, _ in bot_commands.ADMIN_COMMANDS if c not in have]
    assert not missing, missing


def test_names_and_descriptions_valid():
    for c, d in bot_commands.ADMIN_COMMANDS:
        assert re.fullmatch(r"[a-z0-9_]{1,32}", c) and 3 <= len(d) <= 256
    assert len({c for c, _ in bot_commands.ADMIN_COMMANDS}) == len(bot_commands.ADMIN_COMMANDS) <= 100


def test_install_scopes(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_IDS", {1, 2})
    calls = []

    async def set_my_commands(cmds, scope=None):
        calls.append((scope.type, getattr(scope, "chat_id", None), [c.command for c in cmds]))
        if getattr(scope, "chat_id", None) == 2:
            raise RuntimeError("chat not found")       # bitta admin xatosi boshqalarini to'xtatmaydi
    asyncio.run(bot_commands.install(SimpleNamespace(set_my_commands=set_my_commands)))
    assert calls[0] == ("default", None, ["start"])
    assert calls[1][1] == 1 and "oqish" in calls[1][2] and len(calls) == 3


def test_help_fits_one_message():
    assert len(HELP) < 4000 and "/oqish" in HELP and "/kirim_guruh" in HELP
