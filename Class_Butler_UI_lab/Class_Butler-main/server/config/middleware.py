import threading
import uuid

_local = threading.local()


def get_trace_id() -> str:
    return getattr(_local, "trace_id", "")


class TraceIdMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        trace_id = request.headers.get("X-Trace-Id") or f"tr_{uuid.uuid4().hex[:12]}"
        _local.trace_id = trace_id
        request.trace_id = trace_id
        response = self.get_response(request)
        response["X-Trace-Id"] = trace_id
        return response
