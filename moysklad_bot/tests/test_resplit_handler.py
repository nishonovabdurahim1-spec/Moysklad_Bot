"""/ajrat buyrug'i: ko'rib chiqish → tasdiq → ajratish."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import resplit as rs
from handlers import resplit as h
from tests.test_resplit import AG, Base


def msg(chat=7):
    return SimpleNamespace(chat=SimpleNamespace(id=chat), answer=AsyncMock())


def call(data, chat=7):
    m = msg(chat)
    m.edit_reply_markup = AsyncMock()
    return SimpleNamespace(data=data, message=m, answer=AsyncMock())


class HandlerTests(Base):
    def setUp(self):
        super().setUp()
        p = patch.object(rs, "find_agent", new=AsyncMock(return_value=AG))
        p.start()
        self.addCleanup(p.stop)
        h._PLANS.clear()

    async def test_preview_does_not_change_anything_then_confirm_applies(self):
        m = msg()
        await h.cmd_ajrat(m, SimpleNamespace(args="Межик сити 01.10.2026 15.12.2026"))
        self.assertFalse(any(c[0] in ("PUT", "POST") for c in self.api.calls))      # ko'rib chiqishda hech narsa o'zgarmaydi
        kb = m.answer.await_args_list[-1].kwargs["reply_markup"]
        self.assertEqual(kb.inline_keyboard[0][0].callback_data, "rs:go")
        c = call("rs:go")
        await h.cb_go(c)
        self.assertEqual(len(self.api.d["a"]["_rows"]), 1)
        self.assertIn("bajarildi <b>2</b>", c.message.answer.await_args_list[-1].args[0])     # ajratish + tashkilot

    async def test_confirm_without_preview_and_cancel(self):
        c = call("rs:go")
        await h.cb_go(c)
        self.assertTrue(c.answer.await_args.kwargs.get("show_alert"))
        self.assertFalse(any(x[0] in ("PUT", "POST") for x in self.api.calls))
        h._PLANS[7] = ["a"]
        await h.cb_no(call("rs:no"))
        self.assertNotIn(7, h._PLANS)

    async def test_bad_args_give_message(self):
        m = msg()
        await h.cmd_ajrat(m, SimpleNamespace(args="15.12.2026"))
        self.assertIn("❌", m.answer.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
