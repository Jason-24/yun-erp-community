# Modified by Yun-ERP maintainers. Rebuilt from the readable source at 3611402.
"""Resolve cross-module calls through the public service without eager cycles."""


def __getattr__(name):
    from services import publish_service
    return getattr(publish_service, name)
