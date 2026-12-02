"""Errors that are safe to expose through the HTTP API."""


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class AdbCommandError(Exception):
    """An ADB operation failed; command output is intentionally not exposed."""


class AdbTimeoutError(AdbCommandError):
    pass


class AdbBusyError(Exception):
    pass


class DeviceUnavailableError(Exception):
    pass


class AmbiguousDeviceError(Exception):
    pass


class StorageLimitError(Exception):
    pass
