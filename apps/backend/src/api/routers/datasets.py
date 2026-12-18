"""
Dataset Management API Routes
Handles dataset uploads and cleanup
"""

from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Depends
from typing import Dict, Any, Optional
import logging
from pydantic import BaseModel

# Import services
from ..services.dataset_service import dataset_service

from api.routes.org_scope import org_member, org_mutator
from config.auth import require_admin
from src.application.services.governance_assurance_service import OrgMembership

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/datasets", tags=["datasets"], dependencies=[Depends(org_member)])

class DatasetResponse(BaseModel):
    """Response model for dataset operations"""
    success: bool
    dataset: Optional[Dict[str, Any]] = None
    message: Optional[str] = None
    error: Optional[str] = None

@router.post("/upload", response_model=DatasetResponse)
async def upload_dataset(
    file: UploadFile = File(...),
    name: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    m: OrgMembership = Depends(org_mutator),
):
    """
    Store CSV or Parquet bytes on the API host and return metadata and inferred schema.

    Organisation write access is required. This route offers no file download
    or retention guarantee. Retain your original for future evaluations.
    """
    try:
        logger.info(f"Dataset upload started: {file.filename}")
        
        # Upload and process dataset
        result = await dataset_service.upload_dataset(
            file=file,
            name=name,
            description=description,
            owner_id=m.user_id,
        )
        
        if result["success"]:
            logger.info(f"Dataset uploaded successfully: {result['dataset']['id']}")
            return DatasetResponse(
                success=True,
                dataset=result["dataset"],
                message="Dataset uploaded successfully"
            )
        else:
            raise HTTPException(status_code=500, detail="Upload failed")
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Dataset upload failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# Cleanup walks the one shared upload directory, so it is a platform-admin job.
@router.post("/cleanup", dependencies=[Depends(require_admin)])
async def cleanup_old_datasets(max_age_days: int = 30):
    """
    Clean up old dataset files
    
    This endpoint:
    - Removes files older than specified days
    - Cleans up storage space
    - Returns cleanup summary
    """
    try:
        result = await dataset_service.cleanup_old_datasets(max_age_days)
        return result
        
    except Exception as e:
        logger.error(f"Dataset cleanup failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))
