from fastapi import APIRouter, Depends

from backend.api.dependencies import require_roles
from backend.auth.principal import Principal, Role

router = APIRouter()

@router.post("/analyze")
def manual_analyze(principal: Principal = Depends(require_roles(Role.ANALYST))):
    # Stub for manual risk analysis endpoint
    return {"status": "STUB"}
