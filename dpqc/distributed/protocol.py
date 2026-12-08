"""Protocol constants shared by coordinator and worker."""
API_PREFIX = "/api/v1"
AUTH_HEADER = "X-DPQC-Token"

# Coordinator endpoints
EP_REGISTER = f"{API_PREFIX}/workers/register"
EP_HEARTBEAT = f"{API_PREFIX}/workers/heartbeat"
# Worker endpoints
EP_WORKER_VERIFY = f"{API_PREFIX}/jobs/verify"
EP_WORKER_STATUS = f"{API_PREFIX}/status"
EP_WORKER_FAULT = f"{API_PREFIX}/admin/fault"

VERDICT_ACCEPTED = "ACCEPTED"
VERDICT_REJECTED = "REJECTED"
VERDICT_ERROR = "ERROR"          # input unusable: NOT a cryptographic verdict

MAX_JOBS_PER_BATCH = 1000
MAX_BODY_BYTES = 32 * 1024 * 1024

SCHEDULING_POLICIES = ("round_robin", "random", "least_outstanding", "capability_aware")
