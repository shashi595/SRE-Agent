"""Read-only tools for the SRE investigation agent.

Every tool is READ-ONLY by design. Mock mode returns fake data so you can
test the agent without access to Splunk / ServiceNow / Prometheus.
Replace the MOCK sections with real API calls when you are ready.
"""
import json
import os
import re
import subprocess

USE_MOCK = os.getenv("USE_MOCK", "true").lower() == "true"
MAX_OUTPUT_CHARS = 4000
SAFE_NAME = re.compile(r"^[a-z0-9-]{1,63}$")  # blocks shell/command injection

# ---------------------------------------------------------------- mock data
MOCK_INCIDENTS = {
    "INC0012345": {
        "number": "INC0012345",
        "opened_at": "2026-11-27T02:14:00Z",
        "service": "payment-svc",
        "namespace": "payments",
        "short_description": "Payment API p99 latency above SLO, intermittent 500s",
        "priority": "P1",
    }
}

MOCK_CHANGES = {
    "payment-svc": [
        {
            "change_id": "CHG0098765",
            "time": "2026-11-27T02:05:00Z",
            "summary": "Deploy payment-svc v2.4. Config: db.pool.maxSize 20 -> 5",
            "implemented_by": "release-pipeline",
        },
        {
            "change_id": "CHG0098101",
            "time": "2026-11-24T10:00:00Z",
            "summary": "Update logging library version",
            "implemented_by": "dev-team-a",
        },
    ]
}

MOCK_ERROR_RATE = {
    "payment-svc": [
        {"time": "01:55", "error_pct": 0.1, "p99_ms": 310},
        {"time": "02:00", "error_pct": 0.1, "p99_ms": 320},
        {"time": "02:05", "error_pct": 0.2, "p99_ms": 340},
        {"time": "02:10", "error_pct": 6.8, "p99_ms": 2900},
        {"time": "02:15", "error_pct": 14.5, "p99_ms": 5200},
    ]
}

MOCK_LOGS = {
    "payment-svc": [
        "02:09:58 INFO  HikariPool-1 - pool stats (total=5, active=5, idle=0, waiting=12)",
        "02:10:03 ERROR HikariPool-1 - Connection is not available, request timed out after 30000ms",
        "02:10:04 ERROR PaymentController - 500 Internal Server Error: SQLTransientConnectionException",
        "02:11:12 ERROR HikariPool-1 - Connection is not available, request timed out after 30000ms",
        "02:12:40 WARN  RetryInterceptor - retry 2/3 for POST /pay",
        "02:14:21 ERROR PaymentController - 500 Internal Server Error: SQLTransientConnectionException",
    ]
}

MOCK_PODS = """NAME                           READY   STATUS    RESTARTS   AGE
payment-svc-7d9f8b6c5-abcde    1/1     Running   0          9m
payment-svc-7d9f8b6c5-fghij    1/1     Running   0          9m
payment-svc-7d9f8b6c5-klmno    1/1     Running   0          9m
(no OOMKilled, no CrashLoopBackOff; pods look healthy but are slow)"""

# ------------------------------------------------------------ safety helpers
def mask(text: str) -> str:
    """Mask obvious sensitive data before it reaches the model."""
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[EMAIL]", text)
    text = re.sub(r"(?i)bearer\s+[a-z0-9\-._~+/]+=*", "Bearer [TOKEN]", text)
    text = re.sub(r"\b\d{13,19}\b", "[NUMBER]", text)
    return text


def limit(text: str) -> str:
    return text if len(text) <= MAX_OUTPUT_CHARS else text[:MAX_OUTPUT_CHARS] + "\n...[truncated]"


def valid(name: str) -> bool:
    return bool(SAFE_NAME.match(name or ""))

# --------------------------------------------------------------------- tools
def get_incident(incident_id: str) -> str:
    # REAL: call ServiceNow Table API (GET /api/now/table/incident?number=...)
    data = MOCK_INCIDENTS.get(incident_id)
    return json.dumps(data) if data else f"No incident found for {incident_id}"


def get_recent_changes(service: str, hours: int = 24) -> str:
    # REAL: call ServiceNow change_request table filtered by CI/service and time
    return json.dumps(MOCK_CHANGES.get(service, []))


def get_error_rate(service: str, window_minutes: int = 30) -> str:
    # REAL: query Prometheus HTTP API, e.g.
    # sum(rate(http_requests_total{service="X",code=~"5.."}[5m])) / sum(rate(http_requests_total{service="X"}[5m]))
    return json.dumps(MOCK_ERROR_RATE.get(service, []))


def search_logs(service: str, query: str = "ERROR", minutes: int = 30) -> str:
    # REAL: call Splunk REST API (POST /services/search/jobs) with a capped time range and row limit
    lines = MOCK_LOGS.get(service, [])
    hits = [l for l in lines if query.lower() in l.lower()] or lines
    return "\n".join(hits[:50])


def get_pod_status(namespace: str, service: str) -> str:
    if not (valid(namespace) and valid(service)):
        return "Invalid namespace or service name."
    if USE_MOCK:
        return MOCK_PODS
    # Real mode: READ-ONLY kubectl, fixed arguments, no shell
    cmd = ["kubectl", "get", "pods", "-n", namespace, "-l", f"app={service}", "-o", "wide"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        return out.stdout or out.stderr
    except Exception as e:  # noqa: BLE001
        return f"kubectl failed: {e}"

# ------------------------------------------------------ tool definitions
TOOLS = [
    {
        "name": "get_incident",
        "description": "Get incident details (service, namespace, start time, description) from ServiceNow by incident number.",
        "input_schema": {
            "type": "object",
            "properties": {"incident_id": {"type": "string", "description": "e.g. INC0012345"}},
            "required": ["incident_id"],
        },
    },
    {
        "name": "get_recent_changes",
        "description": "List recent deployments and change records for a service. Always check this early: most incidents follow a change.",
        "input_schema": {
            "type": "object",
            "properties": {
                "service": {"type": "string"},
                "hours": {"type": "integer", "description": "Look-back window in hours", "default": 24},
            },
            "required": ["service"],
        },
    },
    {
        "name": "get_error_rate",
        "description": "Get error percentage and p99 latency over time for a service, to find when the problem started.",
        "input_schema": {
            "type": "object",
            "properties": {
                "service": {"type": "string"},
                "window_minutes": {"type": "integer", "default": 30},
            },
            "required": ["service"],
        },
    },
    {
        "name": "search_logs",
        "description": "Search application logs for a service (Splunk). Returns at most 50 lines.",
        "input_schema": {
            "type": "object",
            "properties": {
                "service": {"type": "string"},
                "query": {"type": "string", "description": "Keyword, e.g. ERROR or timeout", "default": "ERROR"},
                "minutes": {"type": "integer", "default": 30},
            },
            "required": ["service"],
        },
    },
    {
        "name": "get_pod_status",
        "description": "Show Kubernetes pod status, restarts and age for a service (read-only).",
        "input_schema": {
            "type": "object",
            "properties": {"namespace": {"type": "string"}, "service": {"type": "string"}},
            "required": ["namespace", "service"],
        },
    },
]

REGISTRY = {
    "get_incident": get_incident,
    "get_recent_changes": get_recent_changes,
    "get_error_rate": get_error_rate,
    "search_logs": search_logs,
    "get_pod_status": get_pod_status,
}


def run_tool(name: str, args: dict) -> str:
    fn = REGISTRY.get(name)
    if fn is None:
        return f"Unknown tool: {name}"
    try:
        return limit(mask(str(fn(**args))))
    except Exception as e:  # noqa: BLE001
        return f"Tool error: {e}"
