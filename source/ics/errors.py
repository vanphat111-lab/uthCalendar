class ICSError(Exception):
    """A sanitized error safe to report without headers, URLs or bodies."""

    def __init__(self, code, retry_after=None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


class AuthenticationError(ICSError):
    pass


class RevisionConflict(ICSError):
    pass


class ResourceNotFound(ICSError):
    pass


class ValidationError(ICSError):
    pass


class RateLimited(ICSError):
    pass


class Unavailable(ICSError):
    pass


class ExternalIdConflict(ICSError):
    pass


class ProtocolError(ICSError):
    pass


ERROR_CODES = {
    400: "invalid_request invalid_cursor invalid_revision",
    401: "unauthorized",
    403: "producer_disabled",
    404: "not_found",
    409: "external_id_conflict event_identity_conflict stale_cursor revision_exhausted",
    412: "revision_mismatch",
    413: "request_too_large",
    415: "unsupported_media_type",
    422: "invalid_calendar_data unsupported_calendar_data resource_limit sequence_exhausted",
    428: "revision_required",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
}


def management_error(status, code, retry_after):
    error_type = {
        401: AuthenticationError, 403: AuthenticationError, 404: ResourceNotFound,
        412: RevisionConflict, 429: RateLimited,
    }.get(status, ICSError)
    if status in (400, 413, 415, 422, 428):
        error_type = ValidationError
    elif status >= 500:
        error_type = Unavailable
    elif status == 409 and code == "external_id_conflict":
        error_type = ExternalIdConflict
    if code not in ERROR_CODES.get(status, "").split():
        code = f"http_{status}"
    return error_type(code, retry_after)
