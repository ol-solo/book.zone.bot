# -*- coding: utf-8 -*-
"""Запуск всех оффлайн-тестов: python -m tests (или python -m unittest discover -s tests)."""
import sys
import unittest


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    suite = unittest.defaultTestLoader.discover(start_dir="tests", top_level_dir=".")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
