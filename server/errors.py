from fastapi import HTTPException


def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, "details": {}})


def unauthorized(message: str) -> HTTPException:
    return _err(401, "UNAUTHORIZED", message)


def too_many_requests(message: str) -> HTTPException:
    return _err(429, "RATE_LIMITED", message)


def too_large(message: str) -> HTTPException:
    return _err(413, "TOO_LARGE", message)


def not_found(resource: str = "Resource") -> HTTPException:
    return _err(404, "NOT_FOUND", f"{resource} not found.")


def bad_request(message: str) -> HTTPException:
    return _err(400, "INVALID_REQUEST", message)


def forbidden(message: str = "Forbidden.") -> HTTPException:
    return _err(403, "FORBIDDEN", message)


def conflict(message: str) -> HTTPException:
    return _err(409, "CONFLICT", message)


def unprocessable(message: str) -> HTTPException:
    return _err(422, "UNPROCESSABLE", message)
