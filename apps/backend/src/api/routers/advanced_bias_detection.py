"""
Advanced Bias Detection API Routes
Provides endpoints for sophisticated bias detection methods
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from typing import Dict, List, Optional, Any
from pydantic import BaseModel, Field
import hashlib
import json
import logging
from datetime import datetime

from ..services.advanced_bias_detection_service import (
    AdvancedBiasDetectionService,
    BiasType,
    AnalysisMethod
)

from config.auth import TokenData, get_current_active_user
from database.connection import get_db
from api.routes.ai_governance import (
    CLOSED_RISK_STATUSES,
    _authenticated_actor,
    _caller_org,
    _enforce_org_scope,
    _require_system_access,
    _risk_score,
)
from src.application.services import bias_analysis_store as store

logger = logging.getLogger(__name__)

# Stateless analysis of the request body; the caller only has to be signed in.
router = APIRouter(
    prefix="/advanced-bias-detection",
    tags=["Advanced Bias Detection"],
    dependencies=[Depends(get_current_active_user), Depends(_enforce_org_scope)],
)

# Initialize service
advanced_bias_service = AdvancedBiasDetectionService()

KINDS = {"causal", "counterfactual", "intersectional", "adversarial", "temporal", "contextual"}

# Request/Response Models
class CausalAnalysisRequest(BaseModel):
    """Request model for causal bias analysis"""
    system_id: Optional[str] = Field(None, description="Store the result against this AI system")
    data: List[Dict[str, Any]] = Field(..., description="Input data for analysis")
    treatment_variable: str = Field(..., description="Variable representing the treatment/intervention")
    outcome_variable: str = Field(..., description="Variable representing the outcome")
    protected_attributes: List[str] = Field(..., description="List of protected attributes to analyze")
    confounders: Optional[List[str]] = Field(None, description="Optional list of confounding variables")

class CounterfactualAnalysisRequest(BaseModel):
    """Request model for counterfactual bias analysis"""
    system_id: Optional[str] = Field(None, description="Store the result against this AI system")
    model_predictions: List[Dict[str, Any]] = Field(..., description="Model predictions with features")
    protected_attributes: List[str] = Field(..., description="List of protected attributes")
    intervention_strategy: str = Field("minimal", description="Strategy for counterfactual generation")

class IntersectionalAnalysisRequest(BaseModel):
    """Request model for intersectional bias analysis"""
    system_id: Optional[str] = Field(None, description="Store the result against this AI system")
    data: List[Dict[str, Any]] = Field(..., description="Input data")
    intersection_groups: List[List[str]] = Field(..., description="List of intersectional group combinations")
    outcome_variable: str = Field(..., description="Variable to analyze for bias")

class AdversarialTestingRequest(BaseModel):
    """Request model for adversarial bias testing"""
    system_id: Optional[str] = Field(None, description="Store the result against this AI system")
    model_predictions: List[Dict[str, Any]] = Field(..., description="Model predictions to test")
    attack_vectors: List[str] = Field(..., description="List of attack vectors to test")
    protected_attributes: List[str] = Field(..., description="Protected attributes to focus on")

class TemporalAnalysisRequest(BaseModel):
    """Request model for temporal bias analysis"""
    system_id: Optional[str] = Field(None, description="Store the result against this AI system")
    time_series_data: List[Dict[str, Any]] = Field(..., description="Time series data")
    time_column: str = Field(..., description="Column containing time information")
    outcome_variable: str = Field(..., description="Variable to analyze")
    protected_attributes: List[str] = Field(..., description="Protected attributes to monitor")

class ContextualAnalysisRequest(BaseModel):
    """Request model for contextual bias analysis"""
    system_id: Optional[str] = Field(None, description="Store the result against this AI system")
    data: List[Dict[str, Any]] = Field(..., description="Input data")
    context_features: List[str] = Field(..., description="Features representing different contexts")
    protected_attributes: List[str] = Field(..., description="Protected attributes")
    outcome_variable: str = Field(..., description="Variable to analyze")

class AnalysisResponse(BaseModel):
    """Response model for bias analysis results"""
    success: bool
    analysis_id: str
    timestamp: datetime
    bias_type: str
    analysis_method: str
    overall_bias_score: float
    confidence_level: Optional[float] = None
    recommendations: List[str]
    risk_assessment: Dict[str, Any]
    metadata: Dict[str, Any]
    stored_id: Optional[str] = None  # set when stored against a system
    finding_id: Optional[str] = None
    stored_url: Optional[str] = Field(None, description="Authenticated GET path for the saved analysis")


# Preserve the short names consumed by existing readers. Only these method
# settings and the three below are copied into the reproducible input summary.
_SUMMARY_KEYS = {
    "treatment_variable": "treatment",
    "outcome_variable": "outcome",
    "protected_attributes": "attributes",
    "intersection_groups": "groups",
    "attack_vectors": "attack_vectors",
    "context_features": "contexts",
}
_OPTION_KEYS = (*_SUMMARY_KEYS, "confounders", "intervention_strategy", "time_column")


def _stored_inputs(rows: List[Dict[str, Any]], metadata: Dict[str, Any]) -> Dict[str, Any]:
    """Hash only the validated row array, keeping row order and sorting all object keys.

    Use Python's compact JSON with native Unicode, UTF-8 and finite numbers.
    Options come from the method's effective settings, including its defaults.
    """
    try:
        encoded = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Analysis rows must be valid UTF-8 JSON with finite numbers") from exc
    return {
        "rows": len(rows),
        **{label: metadata[name] for name, label in _SUMMARY_KEYS.items() if name in metadata},
        "options": {name: metadata[name] for name in _OPTION_KEYS if name in metadata},
        "rows_sha256": hashlib.sha256(encoded).hexdigest(),
    }


def _respond(result: Any, kind: str, http: Request, user: TokenData, db: Session, system_id: Optional[str], rows: List[Dict[str, Any]]) -> AnalysisResponse:
    """The response; stored against the system, with a finding on high risk, when a system was given."""
    response = AnalysisResponse(
        success=True, analysis_id=result.analysis_id, timestamp=result.timestamp, bias_type=result.bias_type.value,
        analysis_method=result.analysis_method.value, overall_bias_score=result.overall_bias_score,
        confidence_level=result.confidence_level, recommendations=result.recommendations,
        risk_assessment=result.risk_assessment, metadata=result.metadata,
    )
    if system_id:
        severity = str(result.risk_assessment.get("risk_level") or "").lower() or None
        out = store.record(
            db, org_id=_caller_org(http), system_id=system_id, kind=kind,
            inputs=_stored_inputs(rows, result.metadata),
            result=json.loads(response.model_dump_json()), verdict=store.verdict_for(severity), severity=severity,
            actor=_authenticated_actor(user), closed_statuses=list(CLOSED_RISK_STATUSES), risk_score=_risk_score("high", "likely"),
        )
        response = response.model_copy(update={
            "stored_id": out["id"],
            "stored_url": http.url_for("stored_advanced_bias_analysis", stored_id=out["id"]).path,
            "finding_id": out["findingId"],
        })
    return response


def _check_system(db: Session, user: TokenData, system_id: Optional[str]) -> None:
    if system_id:
        _require_system_access(db, system_id, user, mutate=True)


@router.get("/systems/{system_id}/analyses", summary="Stored analyses for one AI system, latest first")
def list_analyses(system_id: str, http: Request, current_user: TokenData = Depends(get_current_active_user), db: Session = Depends(get_db)):
    _require_system_access(db, system_id, current_user)
    return store.list_for_system(db, _caller_org(http), system_id, sorted(KINDS))


@router.get("/analyses/{stored_id}", name="stored_advanced_bias_analysis", summary="One stored analysis with its full result")
def get_analysis(stored_id: str, http: Request, current_user: TokenData = Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = store.get_one(db, _caller_org(http), stored_id, sorted(KINDS))
    if not row:
        raise HTTPException(status_code=404, detail="Analysis not found")
    return row


@router.get("/", summary="Get advanced bias detection capabilities")
async def get_capabilities():
    """Get summary of advanced bias detection capabilities"""
    try:
        summary = await advanced_bias_service.get_analysis_summary()
        return {
            "success": True,
            "capabilities": summary,
            "timestamp": datetime.now()
        }
    except Exception as e:
        logger.error(f"Error getting capabilities: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error getting capabilities: {str(e)}")

@router.post("/causal-analysis", response_model=AnalysisResponse, summary="Perform causal bias analysis")
async def analyze_causal_bias(request: CausalAnalysisRequest, http: Request, current_user: TokenData = Depends(get_current_active_user), db: Session = Depends(get_db)):
    """
    Perform causal analysis to detect bias in treatment effects
    
    This endpoint analyzes causal relationships between treatments and outcomes
    while controlling for protected attributes and confounding variables.
    """
    _check_system(db, current_user, request.system_id)
    try:
        logger.info(f"Starting causal bias analysis for treatment: {request.treatment_variable}")
        
        result = await advanced_bias_service.analyze_causal_bias(
            data=request.data,
            treatment_variable=request.treatment_variable,
            outcome_variable=request.outcome_variable,
            protected_attributes=request.protected_attributes,
            confounders=request.confounders
        )
        
        return _respond(result, "causal", http, current_user, db, request.system_id, request.data)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in causal bias analysis: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error in causal bias analysis: {str(e)}")

@router.post("/counterfactual-analysis", response_model=AnalysisResponse, summary="Perform counterfactual bias analysis")
async def analyze_counterfactual_bias(request: CounterfactualAnalysisRequest, http: Request, current_user: TokenData = Depends(get_current_active_user), db: Session = Depends(get_db)):
    """
    Perform counterfactual analysis to detect bias
    
    This endpoint generates counterfactual explanations to understand
    how changing protected attributes would affect model predictions.
    """
    _check_system(db, current_user, request.system_id)
    try:
        logger.info("Starting counterfactual bias analysis")
        
        result = await advanced_bias_service.analyze_counterfactual_bias(
            model_predictions=request.model_predictions,
            protected_attributes=request.protected_attributes,
            intervention_strategy=request.intervention_strategy
        )
        
        return _respond(result, "counterfactual", http, current_user, db, request.system_id, request.model_predictions)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in counterfactual bias analysis: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error in counterfactual bias analysis: {str(e)}")

@router.post("/intersectional-analysis", response_model=AnalysisResponse, summary="Perform intersectional bias analysis")
async def analyze_intersectional_bias(request: IntersectionalAnalysisRequest, http: Request, current_user: TokenData = Depends(get_current_active_user), db: Session = Depends(get_db)):
    """
    Perform intersectional bias analysis
    
    This endpoint analyzes bias across multiple protected attributes
    simultaneously to detect compound and intersectional effects.
    """
    _check_system(db, current_user, request.system_id)
    try:
        logger.info("Starting intersectional bias analysis")
        
        result = await advanced_bias_service.analyze_intersectional_bias(
            data=request.data,
            intersection_groups=request.intersection_groups,
            outcome_variable=request.outcome_variable
        )
        
        return _respond(result, "intersectional", http, current_user, db, request.system_id, request.data)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in intersectional bias analysis: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error in intersectional bias analysis: {str(e)}")

@router.post("/adversarial-testing", response_model=AnalysisResponse, summary="Perform adversarial bias testing")
async def analyze_adversarial_bias(request: AdversarialTestingRequest, http: Request, current_user: TokenData = Depends(get_current_active_user), db: Session = Depends(get_db)):
    """
    Perform adversarial bias testing
    
    This endpoint tests model robustness against adversarial attacks
    that could amplify bias or exploit vulnerabilities.
    """
    _check_system(db, current_user, request.system_id)
    try:
        logger.info("Starting adversarial bias testing")
        
        result = await advanced_bias_service.analyze_adversarial_bias(
            model_predictions=request.model_predictions,
            attack_vectors=request.attack_vectors,
            protected_attributes=request.protected_attributes
        )
        
        return _respond(result, "adversarial", http, current_user, db, request.system_id, request.model_predictions)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in adversarial bias testing: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error in adversarial bias testing: {str(e)}")

@router.post("/temporal-analysis", response_model=AnalysisResponse, summary="Perform temporal bias analysis")
async def analyze_temporal_bias(request: TemporalAnalysisRequest, http: Request, current_user: TokenData = Depends(get_current_active_user), db: Session = Depends(get_db)):
    """
    Perform temporal bias analysis
    
    This endpoint analyzes bias over time, detecting concept drift,
    seasonality effects, and temporal fairness issues.
    """
    _check_system(db, current_user, request.system_id)
    try:
        logger.info("Starting temporal bias analysis")
        
        result = await advanced_bias_service.analyze_temporal_bias(
            time_series_data=request.time_series_data,
            time_column=request.time_column,
            outcome_variable=request.outcome_variable,
            protected_attributes=request.protected_attributes
        )
        
        return _respond(result, "temporal", http, current_user, db, request.system_id, request.time_series_data)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in temporal bias analysis: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error in temporal bias analysis: {str(e)}")

@router.post("/contextual-analysis", response_model=AnalysisResponse, summary="Perform contextual bias analysis")
async def analyze_contextual_bias(request: ContextualAnalysisRequest, http: Request, current_user: TokenData = Depends(get_current_active_user), db: Session = Depends(get_db)):
    """
    Perform contextual bias analysis
    
    This endpoint analyzes bias across different contexts, domains,
    and cultural settings to detect context-sensitive fairness issues.
    """
    _check_system(db, current_user, request.system_id)
    try:
        logger.info("Starting contextual bias analysis")
        
        result = await advanced_bias_service.analyze_contextual_bias(
            data=request.data,
            context_features=request.context_features,
            protected_attributes=request.protected_attributes,
            outcome_variable=request.outcome_variable
        )
        
        return _respond(result, "contextual", http, current_user, db, request.system_id, request.data)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in contextual bias analysis: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error in contextual bias analysis: {str(e)}")

@router.get("/bias-types", summary="Get available bias types")
def get_bias_types():
    """Get list of available bias types for analysis"""
    try:
        return {
            "success": True,
            "bias_types": [
                {
                    "type": bias_type.value,
                    "description": bias_type.value.replace("_", " ").title()
                }
                for bias_type in BiasType
            ],
            "timestamp": datetime.now()
        }
    except Exception as e:
        logger.error(f"Error getting bias types: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error getting bias types: {str(e)}")

@router.get("/analysis-methods", summary="Get available analysis methods")
def get_analysis_methods():
    """Get list of available analysis methods"""
    try:
        return {
            "success": True,
            "analysis_methods": [
                {
                    "method": method.value,
                    "description": method.value.replace("_", " ").title()
                }
                for method in AnalysisMethod
            ],
            "timestamp": datetime.now()
        }
    except Exception as e:
        logger.error(f"Error getting analysis methods: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error getting analysis methods: {str(e)}")

@router.get("/health", summary="Health check for advanced bias detection service")
async def health_check():
    """Health check endpoint for advanced bias detection service"""
    try:
        # Test service initialization
        summary = await advanced_bias_service.get_analysis_summary()
        
        return {
            "success": True,
            "status": "healthy",
            "service": "advanced_bias_detection",
            "capabilities": len(summary.get("available_methods", [])),
            "dependencies": summary.get("dependencies", {}),
            "timestamp": datetime.now()
        }
    except Exception as e:
        logger.error(f"Health check failed: {str(e)}")
        return JSONResponse(status_code=503, content=jsonable_encoder({
            "success": False,
            "status": "unhealthy",
            "service": "advanced_bias_detection",
            "error": "Health check failed; see the server log",
            "timestamp": datetime.now()
        }))
