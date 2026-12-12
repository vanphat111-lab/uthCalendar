class ICSError(Exception):
    """A sanitized error safe to report without headers, URLs or bodies."""

    def __init__(self, code, retry_after=None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


class RateLimited(ICSError):
    pass


class Unavailable(ICSError):
    pass


class ProtocolError(ICSError):
    pass
