"""Main: the routes around a ban that the independent review of 2026-12-25 found."""
import unittest

import owner_ban_review_cases as cases
import test_owner_bans_main as base

ReviewedRoutes = cases.ReviewedRoutes


class ReviewedMemoryMain(cases.ReviewedMemory, base.Base):
    pass


if __name__ == "__main__":
    unittest.main()
