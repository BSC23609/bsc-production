"""Errors the user can act on (shown as a red message on screen)."""


class BizError(Exception):
    """A problem the user can fix."""


class PostingOff(BizError):
    """Posting to SAP is switched off in config.ini; nothing was sent."""
