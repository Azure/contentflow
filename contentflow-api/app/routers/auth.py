from fastapi import APIRouter, Depends

from app.core.auth import Principal, get_current_principal
from app.settings import get_settings

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/me")
async def get_me(principal: Principal = Depends(get_current_principal)):
    """The authenticated caller, its roles, and the deployment's governance settings."""
    settings = get_settings()
    return {
        **principal.as_record(),
        "features": {
            "vaults": settings.FEATURE_VAULTS_ENABLED,
            "pipeline_authoring": settings.FEATURE_PIPELINE_AUTHORING_ENABLED,
            "pipeline_approval_required": settings.PIPELINE_APPROVAL_REQUIRED,
            "self_approval_allowed": settings.PIPELINE_ALLOW_SELF_APPROVAL,
        },
    }
