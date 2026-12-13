"""Helpers for subprocess environments used by tests."""
import os


def child_env(values):
    """Keep Python's shared-library search path when tests intentionally minimize child envs."""
    env = dict(values)
    if "LD_LIBRARY_PATH" in os.environ:
        env.setdefault("LD_LIBRARY_PATH", os.environ["LD_LIBRARY_PATH"])
    return env
