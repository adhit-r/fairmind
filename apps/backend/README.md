#  FairMind Backend - Modern Bias Detection & Explainability

**Complete AI Governance Platform with Advanced Bias Detection and Explainability**

##  **What This Is**
- **Modern LLM Bias Detection** with latest 2025 research methods
- **Multimodal Bias Analysis** for Image, Audio, Video, and Text generation
- **Explainability Integration** with CometLLM, DeepEval, Arize Phoenix
- **Comprehensive Evaluation Pipeline** with human-in-the-loop validation
- **45+ API Endpoints** for complete bias detection and monitoring
- **Real-time Monitoring** with alerting and compliance reporting

##  **Quick Start**

### Local development

Follow the [repository quickstart](../../README.md#quickstart) for database setup, environment variables and the frontend proxy.

### Updating dependencies

CI and the backend image share `uv.lock`. After reviewing a dependency update, regenerate the hashed installation file from this directory with uv 0.9.20.

```bash
uv lock
uv export --locked --no-dev --no-emit-project --no-header --no-annotate -o requirements.txt
```

### Production deployment

The [Lightsail guide](../../deploy/lightsail/README.md) covers the backend, worker API,
frontend, deployment checks, backups and recovery. The Next.js frontend serves API
requests under `/api/proxy` on the application host.

Use a direct PostgreSQL connection or session pooling for the API. Scheduled work
uses session advisory locks across commits. Transaction pooling can separate a job
from the connection holding its lock.

##  **Clean File Structure**
```
backend/
├── start_phase2_backend.py    #  Main Phase 2 backend
├── requirements.txt            #  All dependencies
├── test_phase2.py             #  Phase 2 testing
├── test_phase2.py             #  Phase 2 testing
├── api/                       #  API package
│   ├── routes/                #  API endpoints
│   ├── services/              #  Business logic
│   └── models/                #  Data models
├── sample_datasets/           #  Sample data for testing
├── models/                    #  Trained ML models
├── simulation_results/        #  Simulation results
└── uploads/                   #  Dataset uploads
```

##  **API Endpoints (45+ Total)**

### **Core System**
- `GET /` - System overview with all features
- `GET /health` - Health check with endpoint status
- `GET /api/system/status` - Detailed system status
- `GET /api/system/demo` - Demo information

### **Modern and multimodal bias detection (unmounted)**
The `/api/v1/modern-bias/*` and `/api/v1/multimodal-bias/*` routers are not mounted: they ran uncalibrated evaluators outside the evidence contract. WEAT and SEAT now run as the catalogue evaluation engine EV-FAI-05 through `POST /packs/evaluations/{id}/runs`. Image, audio, video and cross-modal checks wait for the P3 modality packs.

### **Modern Tools Integration (12 endpoints)**
- `POST /api/v1/modern-tools/integrate` - Integrate external tools
- `GET /api/v1/modern-tools/status` - Tool integration status
- `POST /api/v1/modern-tools/cometllm` - CometLLM integration
- `POST /api/v1/modern-tools/deepeval` - DeepEval integration
- `GET /api/v1/modern-tools/performance` - Performance metrics

### **Comprehensive Evaluation Pipeline (12 endpoints)**
- `POST /api/v1/comprehensive-evaluation/run` - Run full evaluation
- `GET /api/v1/comprehensive-evaluation/status` - Pipeline status
- `GET /api/v1/comprehensive-evaluation/results` - Get results
- `POST /api/v1/comprehensive-evaluation/monitoring` - Real-time monitoring

### **Traditional Features (Legacy)**
- `POST /api/v1/simulations/run` - Run ML simulation
- `POST /api/v1/datasets/upload` - Upload dataset
- `POST /api/v1/bias/detect` - Traditional bias detection

## Testing

Set `FAIRMIND_TEST_POSTGRES_URL` to a disposable local PostgreSQL 14 server on which
the test role can create and drop databases. The integration job also runs the
migration, worker and release tests on PostgreSQL 18. Keep this separate from
application data.

```bash
ENVIRONMENT=development uv run --frozen --extra test pytest -q -rfEs tests --ignore=tests/e2e -m "not quarantine"
```

See the [test workflow](../../.github/workflows/tests.yml) for the PostgreSQL 18 subset
and the separate Docker sandbox job. Run `bash tooling/smoke_release_images.sh BACKEND_IMAGE FRONTEND_IMAGE`
from the repository root to check a pair of locally available images through the proxy.

##  **Documentation**

### **Modern Bias Detection**
- **[MODERN_BIAS_DETECTION_GUIDE.md](../../docs/development/MODERN_BIAS_DETECTION_GUIDE.md)** - Complete usage guide
- **[MULTIMODAL_BIAS_DETECTION_SUMMARY.md](../../docs/development/MULTIMODAL_BIAS_DETECTION_SUMMARY.md)** - Multimodal analysis guide
- **[IMPLEMENTATION_SUMMARY.md](./IMPLEMENTATION_SUMMARY.md)** - Technical implementation details
- **[COMPLETE_IMPLEMENTATION_SUMMARY.md](./COMPLETE_IMPLEMENTATION_SUMMARY.md)** - Comprehensive overview

### **Traditional Documentation**

- **API Docs**: http://localhost:8000/docs (when running locally)
- **Implementation**: `docs/implementation/PHASE2_IMPLEMENTATION_GUIDE.md`

##  **Key Features**

### **Modern LLM Bias Detection**
- **WEAT & SEAT**: Word and sentence embedding association tests
- **Minimal Pairs**: Behavioral bias detection through controlled comparisons
- **Red Teaming**: Adversarial testing for bias discovery
- **Statistical Rigor**: Bootstrap confidence intervals and permutation tests

### **Multimodal Bias Analysis**
- **Image Generation**: Demographic representation, object detection, scene bias
- **Audio Generation**: Voice characteristics, accent bias, content analysis
- **Video Generation**: Motion bias, temporal analysis, activity recognition
- **Cross-Modal**: Interaction effects and stereotype amplification

### **Explainability Integration**
- **CometLLM**: Prompt-level explainability and attention visualization
- **DeepEval**: Comprehensive LLM evaluation framework
- **Arize Phoenix**: LLM observability and monitoring
- **AWS SageMaker Clarify**: Enterprise-grade bias detection

---

** FairMind Backend is the most advanced AI bias detection platform available!**

*Built with the latest 2025 research in AI fairness and explainability for production-ready AI governance.*
