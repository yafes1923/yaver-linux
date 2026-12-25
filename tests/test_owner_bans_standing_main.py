"""Main: a ban also counts in other chats and in automations that are older than it."""
import unittest

import owner_ban_standing_cases as cases
import test_owner_bans_main as base


class StandingBansMain(cases.StandingBans, base.Base):
    pass


if __name__ == "__main__":
    unittest.main()
