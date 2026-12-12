from fastapi import APIRouter, Depends

from app.core.auth import Principal, get_current_principal
from app.settings import get_settings

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/me")
async def get_me(principal: Principal = Depends(get_current_principal)):
    """The authenticated caller, its roles, the deployment's governance settings and request limits."""
    settings = get_settings()
    return {
        **principal.as_record(),
        "features": {
            "vaults": settings.FEATURE_VAULTS_ENABLED,
            "pipeline_authoring": settings.FEATURE_PIPELINE_AUTHORING_ENABLED,
            "pipeline_approval_required": settings.PIPELINE_APPROVAL_REQUIRED,
            "self_approval_allowed": settings.PIPELINE_ALLOW_SELF_APPROVAL,
        },
        "limits": {
            "upload_max_file_bytes": settings.UPLOAD_MAX_FILE_BYTES,
            "upload_max_files": settings.UPLOAD_MAX_FILES,
            "execution_max_content_items": settings.EXECUTION_MAX_CONTENT_ITEMS,
        },
    }
