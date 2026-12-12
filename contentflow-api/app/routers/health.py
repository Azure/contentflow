"""
Health router for exposing health check endpoints.
"""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from typing import Dict, Any

from app.core.auth import Role, require_roles
from app.services.health_service import HealthService, SystemHealth, ServiceHealth
from app.dependencies import get_health_service

# Detailed dependency health reveals internal topology; anonymous probes use /healthz and /readyz.
router = APIRouter(prefix="/health", tags=["health"], dependencies=[Depends(require_roles(Role.READER))])

@router.get("/", response_model=SystemHealth)
@router.get("", response_model=SystemHealth, include_in_schema=False)
async def health(health_service: HealthService = Depends(get_health_service)):
    """
    Detailed health check that tests all configured services.
    This endpoint checks connectivity to Cosmos DB, Azure Storage, and Azure App Configuration.
    """
    try:
        system_health = await health_service.check_all_services()
     
        return JSONResponse(
            content=system_health.model_dump(),
            status_code=200
        )
        
    except Exception as e:
        raise HTTPException(status_code=503, detail="Health check failed")

@router.get("/{service_name}", response_model=ServiceHealth)
async def service_health(service_name: str, health_service: HealthService = Depends(get_health_service)):
    """
    Check the health of a specific service.
    
    Available services:
    - cosmos_db: Azure Cosmos DB connectivity
    - storage_queue: Azure Storage Queue connectivity  
    - app_config: Azure App Configuration connectivity
    """
    try:
        service_health_result = await health_service.check_service_health(service_name)
        
        return JSONResponse(
            content=service_health_result.model_dump(),
            status_code=200
        )

    except Exception as e:
        raise HTTPException(status_code=503, detail="Service health check failed")

